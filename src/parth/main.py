import asyncio
import json
import time
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from parth.agent.audit import SQLiteAuditStore
from parth.agent.loop import AgentLoop
from parth.agent.guards import IdempotencyGuard
from parth.agent.session import AgentSession, InMemoryTTLSessionStore
from parth.config import get_settings
from parth.identity import IdentityError, verify_hs256
from parth.llm.openrouter import OpenRouterProvider
from parth.llm.router import RoleBasedRouter
from parth.llm.stubs import AnthropicProvider, GeminiProvider
from parth.observability import configure_logging, log
from parth.playbooks.store import SQLitePlaybookStore
from parth.protocol import (
    CancelMessage,
    ConfirmMessage,
    Hello,
    ResumeMessage,
    ToolResultMessage,
    UserMessage,
    parse_client_message,
    server_message,
)
from parth.tenants.config import TenantConfig, TenantConfigLoader
from parth.tools.executor import BrowserToolExecutor
from parth.llm.base import ToolResult

BASE_DIR = Path(__file__).resolve().parents[2]
settings = get_settings()
configure_logging(settings.log_level)
tenant_loader = TenantConfigLoader(BASE_DIR / "tenants.yaml")
session_store = InMemoryTTLSessionStore()
idempotency_guard = IdempotencyGuard()
playbook_store = SQLitePlaybookStore(settings.database_path)
audit_store = SQLiteAuditStore(settings.database_path)
app = FastAPI(title="Parth Agent", version="0.1.0")


def _read_manifest(tenant: TenantConfig, app_id: str) -> dict[str, Any]:
    app_config = tenant.apps.get(app_id, {})
    manifest_path = app_config.get("manifest")
    if not manifest_path:
        return {}
    path = (BASE_DIR / manifest_path).resolve()
    try:
        path.relative_to(BASE_DIR.resolve())
    except ValueError as exc:
        raise ValueError("Manifest path must stay inside the project directory") from exc
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data


def _make_router(tenant: TenantConfig):
    providers = {}
    models = {}
    for role in ("agent", "teach", "cheap"):
        config = tenant.models.get(role)
        provider_name = config.provider if config else "openrouter"
        model = (config.model if config else "") or settings.openrouter_model
        models[role] = model
        if provider_name == "openrouter":
            # An empty env model is deliberately treated as unconfigured, even if a tenant
            # file accidentally contains a placeholder model.
            effective_model = model if settings.openrouter_model else ""
            providers[role] = OpenRouterProvider(
                settings.openrouter_api_key,
                effective_model,
                settings.request_timeout_seconds,
                settings.openrouter_fallback_model,
            )
            if not settings.openrouter_model:
                models[role] = ""
        elif provider_name == "anthropic":
            providers[role] = AnthropicProvider()
        elif provider_name == "gemini":
            providers[role] = GeminiProvider()
        else:
            raise ValueError(f"Unsupported provider in tenant config: {provider_name}")
    return RoleBasedRouter(providers, models)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    tenant_id: str | None = None
    user: dict[str, Any] = {}
    tenant: TenantConfig | None = None
    app_id = "demo-hrms"
    user_locale = "en"
    verified = False
    live_sessions: dict[str, AgentSession] = {}
    pending: dict[str, asyncio.Future] = {}
    active_task: asyncio.Task | None = None

    async def send(payload: dict[str, Any]) -> None:
        await websocket.send_json(payload)

    async def send_tool_request(session: AgentSession, call_id: str, name: str, args: dict[str, Any]) -> ToolResult:
        future = asyncio.get_running_loop().create_future()
        pending[call_id] = future
        session.metadata["pending_tool"] = {"call_id": call_id, "name": name}
        try:
            await send(server_message("tool_request", call_id=call_id, name=name, args=args))
            return await future
        finally:
            pending.pop(call_id, None)
            session.metadata.pop("pending_tool", None)

    try:
        while True:
            payload = await websocket.receive_json()
            try:
                message = parse_client_message(payload)
            except (ValueError, TypeError) as exc:
                await send(server_message("error", code="INVALID_MESSAGE", message=str(exc)))
                continue

            if isinstance(message, Hello):
                try:
                    app_id = message.app_id
                    user_locale = message.locale
                    claims = verify_hs256(message.token, settings.identity_jwt_secret) if message.token else None
                    tenant_id = str(claims.get("tenant_id")) if claims else message.tenant_id
                    tenant = tenant_loader.get(tenant_id)
                    if tenant is None:
                        raise IdentityError("Unknown tenant")
                    if claims is not None:
                        exp = claims.get("exp")
                        if exp is not None and float(exp) <= time.time():
                            raise IdentityError("Identity token has expired")
                        verified = True
                        user = {
                            "id": str(claims.get("sub", "")),
                            "name": str(claims.get("name", message.user.get("name", ""))),
                            "role": str(claims.get("role", message.user.get("role", ""))),
                        }
                    else:
                        if settings.require_verified_identity:
                            raise IdentityError("Verified identity is required")
                        verified = False
                        user = message.user
                        log.info("unverified_identity", tenant_id=tenant_id, user_id=str(user.get("id", user.get("name", "unknown"))))
                    await send(server_message("state", state="idle"))
                except (IdentityError, ValueError, TypeError) as exc:
                    await send(server_message("error", code="IDENTITY_ERROR", message=str(exc)))
                    await websocket.close(code=1008)
                    return
                continue

            if tenant is None or tenant_id is None:
                await send(server_message("error", code="HELLO_REQUIRED", message="Send hello before other messages."))
                continue

            if isinstance(message, ToolResultMessage):
                future = pending.get(message.call_id)
                if future and not future.done():
                    future.set_result(ToolResult(message.call_id, message.result, message.is_error))
                continue
            if isinstance(message, ConfirmMessage):
                future = pending.get(message.action_id)
                if future and not future.done():
                    future.set_result(message.approved)
                continue
            if isinstance(message, CancelMessage):
                if active_task and not active_task.done():
                    active_task.cancel()
                continue
            if isinstance(message, ResumeMessage):
                session = session_store.get(tenant_id, message.session_id)
                if session is None:
                    await send(server_message("error", code="SESSION_NOT_FOUND", message="Session not found."))
                elif message.interrupted:
                    session.metadata.pop("pending_tool", None)
                    await send(server_message(
                        "assistant_text",
                        text="Did you complete the interrupted action manually? Tell me what happened before I continue.",
                        final=True,
                    ))
                else:
                    await send(server_message("state", state="idle"))
                continue
            if isinstance(message, UserMessage):
                if active_task and not active_task.done():
                    await send(server_message("notice", text="A task is already running. Cancel it before starting another."))
                    continue
                session = session_store.get(tenant_id, message.session_id)
                if session is None:
                    session = AgentSession(
                        message.session_id,
                        tenant_id,
                        str(user.get("id", user.get("name", "unverified-user"))),
                        app_id,
                        locale=user_locale,
                        verified=verified,
                    )
                    session_store.put(session)
                live_sessions[session.session_id] = session
                try:
                    manifest = _read_manifest(tenant, session.app_id)
                except (OSError, ValueError, yaml.YAMLError) as exc:
                    await send(server_message("error", code="MANIFEST_ERROR", message=str(exc)))
                    continue
                task_text = message.text
                task_context = message.context
                router = _make_router(tenant)
                agent = AgentLoop(
                    router,
                    slow_notice_seconds=settings.slow_llm_notice_seconds,
                    idempotency_guard=idempotency_guard,
                    audit_record=audit_store.record,
                )
                executor = BrowserToolExecutor(
                    lambda call_id, name, args: send_tool_request(session, call_id, name, args),
                    timeout_seconds=8.0,
                )

                async def confirm_action(action_id: str, summary: str) -> bool:
                    future = asyncio.get_running_loop().create_future()
                    pending[action_id] = future
                    session.pending_action_id = action_id
                    try:
                        return bool(await asyncio.wait_for(future, timeout=120))
                    except asyncio.TimeoutError:
                        return False
                    finally:
                        pending.pop(action_id, None)

                async def task_runner(text: str = task_text, context: dict[str, Any] = task_context) -> None:
                    try:
                        await agent.run_task(
                            session,
                            text,
                            context,
                            send,
                            executor.execute,
                            confirm_action,
                            allowed_domains=manifest.get("allowed_domains", []),
                            sensitive_keywords=manifest.get("sensitive_action_keywords", []),
                        )
                    finally:
                        session.pending_action_id = None

                active_task = asyncio.create_task(task_runner())

    except WebSocketDisconnect:
        pass
    finally:
        if active_task and not active_task.done():
            for session in live_sessions.values():
                if session.metadata.get("pending_tool"):
                    session.metadata["interrupted"] = True
            active_task.cancel()
            try:
                await active_task
            except asyncio.CancelledError:
                pass


import asyncio
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
import yaml
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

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
    OpenRouterKeyMessage,
    ResumeMessage,
    ToolResultMessage,
    UserMessage,
    parse_client_message,
    server_message,
)
from parth.tenants.config import TenantConfig, TenantConfigLoader
from parth.tools.executor import BrowserToolExecutor
from parth.llm.base import ToolResult
from parth.training.api import create_training_router
from parth.training.models import JobProfile, TenantUser
from parth.training.privacy import contains_resume_data
from parth.training.service import TrainingService
from parth.training.store import SQLiteTrainingStore

BASE_DIR = Path(__file__).resolve().parents[2]
settings = get_settings()
configure_logging(settings.log_level)
tenant_loader = TenantConfigLoader(BASE_DIR / "tenants.yaml")
session_store = InMemoryTTLSessionStore()
idempotency_guard = IdempotencyGuard()
playbook_store = SQLitePlaybookStore(settings.database_path)
audit_store = SQLiteAuditStore(settings.database_path)
training_store = SQLiteTrainingStore(settings.database_path)
app = FastAPI(title="Parth Agent", version="0.1.0")
app.include_router(create_training_router(training_store, tenant_loader, settings.identity_jwt_secret))


def _configure_cors(application: FastAPI) -> None:
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[] if settings.unrestricted_mode else settings.allowed_origin_list,
        allow_origin_regex=".*" if settings.unrestricted_mode else None,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


_configure_cors(app)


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


def _llm_timeout() -> float:
    try:
        timeout = float(settings.llm_timeout.strip()) if settings.llm_timeout.strip() else settings.request_timeout_seconds
    except ValueError as exc:
        raise ValueError("LLM_TIMEOUT must be a positive number.") from exc
    if timeout <= 0:
        raise ValueError("LLM_TIMEOUT must be a positive number.")
    return timeout


def _llm_max_tokens() -> int | None:
    if not settings.llm_max_tokens.strip():
        return None
    try:
        max_tokens = int(settings.llm_max_tokens)
    except ValueError as exc:
        raise ValueError("LLM_MAX_TOKENS must be a positive integer.") from exc
    if max_tokens <= 0:
        raise ValueError("LLM_MAX_TOKENS must be a positive integer.")
    return max_tokens


def _llm_fallbacks(base_url: str, api_key: str, allow_global_fallbacks: bool) -> list[tuple[str, str, str]]:
    fallbacks = []
    if allow_global_fallbacks and settings.llm_fallbacks.strip():
        dotenv = dotenv_values(".env")
        for entry in settings.llm_fallbacks.split(","):
            parts = [part.strip() for part in entry.split("|")]
            if len(parts) != 3 or not all(parts):
                raise ValueError("LLM_FALLBACKS entries must use base_url|model|ENV_NAME_OF_KEY.")
            fallback_url, fallback_model, key_name = parts
            fallback_key = os.environ.get(key_name) or dotenv.get(key_name) or ""
            fallbacks.append((fallback_url, fallback_model, fallback_key))
    elif settings.openrouter_fallback_model:
        fallbacks.append((base_url, settings.openrouter_fallback_model, api_key))
    return fallbacks


def _make_router(
    tenant: TenantConfig,
    api_key_override: str | None = None,
    tenant_id: str | None = None,
):
    providers = {}
    models = {}
    base_url = settings.llm_base_url.strip() or OpenRouterProvider.default_base_url
    platform_api_key = settings.llm_api_key or settings.openrouter_api_key
    global_model = settings.llm_model or settings.openrouter_model
    timeout = _llm_timeout()
    max_tokens = _llm_max_tokens()
    for role in ("agent", "teach", "cheap"):
        config = tenant.models.get(role)
        provider_name = config.provider if config else "openrouter"
        if api_key_override is not None and role == "agent" and provider_name != "openrouter":
            raise ValueError("Resume processing requires an OpenAI-compatible agent model.")
        model = (config.model if config else "") or global_model
        models[role] = model if global_model else ""
        if provider_name == "openrouter":
            effective_model = model if global_model else ""
            api_key = api_key_override if api_key_override is not None and role == "agent" else platform_api_key
            fallbacks = _llm_fallbacks(
                base_url,
                api_key,
                api_key_override is None or tenant_id == "demo",
            )
            providers[role] = OpenRouterProvider(
                api_key,
                effective_model,
                timeout,
                client=None,
                base_url=base_url,
                max_tokens=max_tokens,
                fallbacks=fallbacks,
            )
        elif provider_name == "anthropic":
            providers[role] = AnthropicProvider()
        elif provider_name == "gemini":
            providers[role] = GeminiProvider()
        else:
            raise ValueError(f"Unsupported provider in tenant config: {provider_name}")
    return RoleBasedRouter(providers, models)


def _tenant_openrouter_key(tenant_id: str) -> str:
    platform_api_key = settings.llm_api_key or settings.openrouter_api_key
    if not settings.tenant_openrouter_api_keys_json:
        return platform_api_key if tenant_id == "demo" else ""
    try:
        credentials = json.loads(settings.tenant_openrouter_api_keys_json)
    except json.JSONDecodeError as exc:
        raise ValueError("TENANT_OPENROUTER_API_KEYS_JSON must be a JSON object.") from exc
    if not isinstance(credentials, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in credentials.items()
    ):
        raise ValueError("TENANT_OPENROUTER_API_KEYS_JSON must map tenant IDs to API keys.")
    tenant_key = credentials.get(tenant_id, "")
    if tenant_key:
        return tenant_key
    return platform_api_key if tenant_id == "demo" else ""


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    tenant_id: str | None = None
    session_id: str | None = None
    origin = (websocket.headers.get("origin") or "").rstrip("/")
    if not settings.unrestricted_mode and origin not in settings.allowed_origin_list:
        close_reason = f"Origin {origin or '(missing)'} is not allowed"
        await websocket.close(code=1008, reason=close_reason)
        log.info(
            "connection closed",
            close_code=1008,
            close_reason=close_reason,
            tenant_id=tenant_id,
            session_id=session_id,
        )
        return
    user: dict[str, Any] = {}
    tenant: TenantConfig | None = None
    app_id = "demo-hrms"
    user_locale = "en"
    verified = False
    live_sessions: dict[str, AgentSession] = {}
    pending: dict[str, asyncio.Future] = {}
    pending_api_keys: dict[str, asyncio.Future] = {}
    active_task: asyncio.Task | None = None
    close_code: int | None = None
    close_reason = ""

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

    async def request_openrouter_key() -> str | None:
        request_id = str(uuid.uuid4())
        future = asyncio.get_running_loop().create_future()
        pending_api_keys[request_id] = future
        try:
            await send(server_message(
                "openrouter_key_request",
                request_id=request_id,
                prompt="OpenRouter credits are exhausted. Enter a replacement API key to retry this task.",
            ))
            return await future
        finally:
            pending_api_keys.pop(request_id, None)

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
                        user_id = str(claims.get("sub", ""))
                        if not user_id:
                            raise IdentityError("Verified identity token must include a subject.")
                        claimed_profiles = claims.get("job_profiles", [])
                        if not isinstance(claimed_profiles, list) or not all(
                            isinstance(profile_id, str) for profile_id in claimed_profiles
                        ):
                            raise IdentityError("Invalid job_profiles identity claim.")
                        verified = True
                        seeded_profiles = [
                            JobProfile(
                                tenant_id=tenant_id,
                                id=profile_id,
                                name=profile_id.replace("-", " ").title(),
                            )
                            for profile_id in claimed_profiles
                        ]
                        registered = training_store.bootstrap_verified_user(
                            TenantUser(
                                tenant_id=tenant_id,
                                user_id=user_id,
                                display_name=str(claims.get("name", user_id)),
                                portal_role=str(claims.get("role", "")),
                                job_profiles=claimed_profiles,
                                team=str(claims["team"]) if claims.get("team") is not None else None,
                            ),
                            seeded_profiles,
                        )
                        user = {
                            "id": registered.user_id,
                            "name": registered.display_name,
                            "role": registered.portal_role,
                        }
                    else:
                        if settings.require_verified_identity:
                            raise IdentityError("Verified identity is required")
                        verified = False
                        user = message.user
                        log.info("unverified_identity", tenant_id=tenant_id, user_id=str(user.get("id", user.get("name", "unknown"))))
                    await send(server_message(
                        "hello_ack",
                        allowed_origins=["*"] if settings.unrestricted_mode else settings.allowed_origin_list,
                        tenant_id=tenant_id,
                        verified=verified,
                    ))
                    await send(server_message("state", state="idle"))
                except (IdentityError, ValueError, TypeError) as exc:
                    await send(server_message("error", code="IDENTITY_ERROR", message=str(exc)))
                    close_code = 1008
                    close_reason = str(exc)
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
            if isinstance(message, OpenRouterKeyMessage):
                future = pending_api_keys.get(message.request_id)
                if future and not future.done():
                    api_key = message.api_key.strip()
                    if len(api_key) > 4096:
                        await send(server_message(
                            "error",
                            code="OPENROUTER_KEY_INVALID",
                            message="The OpenRouter API key is too long.",
                        ))
                    else:
                        future.set_result(api_key or None)
                continue
            if isinstance(message, CancelMessage):
                if active_task and not active_task.done():
                    active_task.cancel()
                continue
            if isinstance(message, ResumeMessage):
                session_id = message.session_id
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
                session_id = message.session_id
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
                training_user = training_store.get_user(tenant_id, session.user_id) if verified else None
                training_service = TrainingService(training_store, tenant) if training_user else None
                if training_service and training_user:
                    restricted_playbook = training_service.find_inaccessible_playbook(training_user, task_text)
                    if restricted_playbook:
                        _, refusal = training_service.request_access(
                            training_user, restricted_playbook, locale=user_locale
                        )
                        await send(server_message("assistant_text", text=refusal, final=True))
                        await send(server_message("state", state="idle"))
                        continue
                resume_task = contains_resume_data({"text": task_text, "context": task_context})
                try:
                    tenant_byok_key = _tenant_openrouter_key(tenant_id) if tenant.allow_resume_text_to_llm else ""
                except ValueError as exc:
                    await send(server_message("error", code="TENANT_CREDENTIAL_CONFIG", message=str(exc)))
                    await send(server_message("state", state="idle"))
                    continue
                if resume_task and not tenant.allow_resume_text_to_llm:
                    await send(server_message(
                        "assistant_text",
                        text="This tenant has not enabled sending resume data to an AI model. Ask your tenant admin to enable it with a tenant-owned API credential.",
                        final=True,
                    ))
                    await send(server_message("state", state="idle"))
                    continue
                if resume_task and not tenant_byok_key:
                    await send(server_message(
                        "assistant_text",
                        text="Resume processing is enabled, but the tenant-owned OpenRouter credential is not configured.",
                        final=True,
                    ))
                    await send(server_message("state", state="idle"))
                    continue
                resume_data_allowed = tenant.allow_resume_text_to_llm and bool(tenant_byok_key)
                if resume_data_allowed and tenant.models.get("agent", None) and tenant.models["agent"].provider != "openrouter":
                    await send(server_message(
                        "assistant_text",
                        text="Resume processing currently requires OpenRouter configured with this tenant's own API credential.",
                        final=True,
                    ))
                    await send(server_message("state", state="idle"))
                    continue
                training_context = (
                    training_service.prompt_context(training_user, allow_resume_data=resume_data_allowed)
                    if training_service and training_user else ""
                )
                def resolve_playbook(item_id: str):
                    if training_service is None or training_user is None:
                        return None, "Verified identity is required to use scoped playbooks."
                    accessible = training_service.resolve_playbook(training_user, item_id)
                    if accessible:
                        return accessible, None
                    restricted = training_store.get_item(tenant_id, item_id, approved_only=True)
                    if restricted and restricted.kind == "playbook" and restricted.scope_type == "job_profile":
                        _, refusal = training_service.request_access(
                            training_user, restricted, locale=user_locale
                        )
                        return None, refusal
                    return None, "No approved playbook is available to this user."

                router = _make_router(
                    tenant,
                    tenant_byok_key if resume_data_allowed else None,
                    tenant_id=tenant_id,
                )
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
                            allowed_domains=(
                                None if settings.unrestricted_mode
                                else manifest.get("allowed_domains", [])
                            ),
                            sensitive_keywords=manifest.get("sensitive_action_keywords", []),
                            training_context=training_context,
                            resolve_playbook=resolve_playbook if training_service else None,
                            resume_data_allowed=resume_data_allowed,
                            request_openrouter_key=request_openrouter_key,
                        )
                    finally:
                        session.pending_action_id = None

                active_task = asyncio.create_task(task_runner())

    except WebSocketDisconnect as exc:
        close_code = exc.code
        close_reason = getattr(exc, "reason", "") or ""
    finally:
        log.info(
            "connection closed",
            close_code=close_code,
            close_reason=close_reason,
            tenant_id=tenant_id,
            session_id=session_id,
        )
        if active_task and not active_task.done():
            for session in live_sessions.values():
                if session.metadata.get("pending_tool"):
                    session.metadata["interrupted"] = True
            active_task.cancel()
            try:
                await active_task
            except asyncio.CancelledError:
                pass


app.mount("/widget", StaticFiles(directory=BASE_DIR / "widget", html=True), name="widget")


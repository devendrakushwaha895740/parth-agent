import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from parth.config import get_settings
from parth.llm.base import LlmProvider, LlmResponse
from parth.llm.openrouter import OpenRouterProvider, QuotaExceededError
from parth.llm.router import RoleBasedRouter
from parth.main import _configure_cors, _tenant_openrouter_key, app, tenant_loader
from parth.tenants.config import ModelConfig, TenantConfig


class ImmediateProvider(LlmProvider):
    async def complete(self, messages, tools):
        return LlmResponse(content="Processed.")


class QuotaOnceProvider(OpenRouterProvider):
    def __init__(self):
        super().__init__("old-key", "test-model")

    async def complete(self, messages, tools):
        if self.api_key == "old-key":
            raise QuotaExceededError("OpenRouter quota or credits are exhausted.")
        return LlmResponse(content="Processed after recovery.")


def test_demo_resume_passes_guard_and_another_tenant_is_blocked(monkeypatch):
    monkeypatch.setattr("parth.main.settings.llm_api_key", "test-platform-key")
    monkeypatch.setattr("parth.main.settings.tenant_openrouter_api_keys_json", "")
    monkeypatch.setitem(
        tenant_loader._tenants,
        "tenant-b",
        TenantConfig(models={"agent": ModelConfig(provider="openrouter", model="test-model")}),
    )
    monkeypatch.setattr(
        "parth.main._make_router",
        lambda tenant, api_key_override=None, tenant_id=None: RoleBasedRouter(
            {"agent": ImmediateProvider()},
            {"agent": "test-model"},
        ),
    )

    assert tenant_loader.get("demo").allow_resume_text_to_llm
    assert _tenant_openrouter_key("demo") == "test-platform-key"

    responses = {}
    origin = get_settings().allowed_origin_list[0]
    for tenant_id in ("demo", "tenant-b"):
        with TestClient(app).websocket_connect("/ws", headers={"origin": origin}) as websocket:
            websocket.send_json({
                "type": "hello",
                "tenant_id": tenant_id,
                "user": {"name": "Widget test", "role": "tester"},
                "app_id": "demo-hrms",
            })
            assert websocket.receive_json()["type"] == "hello_ack"
            websocket.send_json({
                "type": "user_message",
                "session_id": f"resume-{tenant_id}",
                "text": "Review this candidate",
                "context": {"resume_text": "Candidate experience and education details from their resume."},
            })
            while True:
                event = websocket.receive_json()
                if event["type"] == "assistant_text":
                    responses[tenant_id] = event["text"]
                    break

    assert responses["demo"] == "Processed."
    assert "not enabled sending resume data" in responses["tenant-b"]


def test_widget_static_entry_is_served():
    response = TestClient(app).get("/widget/parth.js")
    assert response.status_code == 200
    assert "import(`${config.widgetBase}/app.js`)" in response.text


def test_widget_self_check_page_is_served():
    response = TestClient(app).get("/widget/test/index.html")
    assert response.status_code == 200
    assert "Parth generic UI test portal" in response.text


def test_hello_ack_includes_the_allowed_portal_origins():
    origin = "https://localhost:7177"
    assert origin in get_settings().allowed_origin_list
    client = TestClient(app)
    cors_response = client.options(
        "/health",
        headers={"origin": origin, "access-control-request-method": "GET"},
    )
    assert cors_response.headers["access-control-allow-origin"] == origin
    with client.websocket_connect("/ws", headers={"origin": origin}) as websocket:
        websocket.send_json({
            "type": "hello",
            "tenant_id": "demo",
            "user": {"name": "Widget test", "role": "tester"},
            "app_id": "demo-hrms",
            "locale": "en"
        })
        response = websocket.receive_json()
    assert response["type"] == "hello_ack"
    assert origin in response["allowed_origins"] or "*" in response["allowed_origins"]


def test_websocket_rejects_an_unlisted_origin_when_restricted(monkeypatch):
    monkeypatch.setattr("parth.main.settings.unrestricted_mode", False)
    origin = f"http://untrusted-{uuid.uuid4().hex}.invalid"
    with pytest.raises(WebSocketDisconnect) as error:
        with TestClient(app).websocket_connect("/ws", headers={"origin": origin}) as websocket:
            websocket.receive_json()
    assert error.value.code == 1008


def test_unrestricted_mode_allows_any_cors_origin(monkeypatch):
    monkeypatch.setattr("parth.main.settings.unrestricted_mode", True)
    cors_app = FastAPI()
    _configure_cors(cors_app)
    origin = "https://dotnet-app.example.test"
    response = TestClient(cors_app).options(
        "/health",
        headers={
            "origin": origin,
            "access-control-request-method": "GET",
        },
    )
    assert response.headers["access-control-allow-origin"] == origin


def test_unrestricted_mode_accepts_any_origin_and_recovers_key_in_active_task(monkeypatch):
    monkeypatch.setattr("parth.main.settings.unrestricted_mode", True)
    provider = QuotaOnceProvider()
    monkeypatch.setattr(
        "parth.main._make_router",
        lambda tenant, api_key_override=None, tenant_id=None: RoleBasedRouter(
            {"agent": provider},
            {"agent": "test-model"},
        ),
    )
    client = TestClient(app)
    secret = "replacement-key-for-testing"

    with client.websocket_connect("/ws", headers={"origin": "https://dotnet-app.example.test"}) as websocket:
        websocket.send_json({
            "type": "hello",
            "tenant_id": "demo",
            "user": {"name": "Widget test", "role": "tester"},
            "app_id": "demo-hrms",
        })
        hello_ack = websocket.receive_json()
        assert hello_ack["type"] == "hello_ack"
        assert hello_ack["allowed_origins"] == ["*"]
        assert websocket.receive_json()["type"] == "state"

        websocket.send_json({
            "type": "user_message",
            "session_id": "quota-recovery-session",
            "text": "continue the task",
            "context": {},
        })
        while True:
            event = websocket.receive_json()
            if event["type"] == "openrouter_key_request":
                assert secret not in repr(event)
                websocket.send_json({
                    "type": "openrouter_key",
                    "request_id": event["request_id"],
                    "api_key": secret,
                })
                break

        received = []
        while True:
            event = websocket.receive_json()
            received.append(event)
            if event.get("type") == "assistant_text":
                break

    assert next(event for event in received if event["type"] == "assistant_text")["text"] == "Processed after recovery."
    assert secret not in repr(received)
    assert provider.api_key == secret

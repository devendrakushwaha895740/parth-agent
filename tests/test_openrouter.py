import httpx
import pytest
import time

from parth.agent.loop import AgentLoop
from parth.agent.session import AgentSession
from parth.llm.base import Message
from parth.llm.openrouter import OpenRouterProvider, ProviderError, QuotaExceededError


@pytest.fixture(autouse=True)
def clear_provider_cooldowns():
    OpenRouterProvider._provider_cooldowns.clear()
    yield
    OpenRouterProvider._provider_cooldowns.clear()
from parth.llm.router import RoleBasedRouter


def _success_response():
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": "ok"}}]},
    )


@pytest.mark.asyncio
async def test_rate_limit_falls_back_to_next_openai_compatible_endpoint():
    requested_hosts = []

    async def respond(request):
        requested_hosts.append(request.url.host)
        if request.url.host == "primary.example":
            return httpx.Response(429, headers={"Retry-After": "3600"})
        return _success_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenRouterProvider(
            "test-primary-key",
            "primary-model",
            client=client,
            base_url="https://primary.example/v1",
            fallbacks=[("https://backup.example/v1", "backup-model", "test-backup-key")],
        )
        response = await provider.complete([Message("user", "hello")], [])

    assert response.content == "ok"
    assert requested_hosts == ["primary.example", "backup.example"]
    assert provider._cooldowns["primary.example"] >= time.monotonic() + 3500


@pytest.mark.asyncio
async def test_failed_provider_is_skipped_during_its_cooldown():
    requested_hosts = []

    async def respond(request):
        requested_hosts.append(request.url.host)
        if request.url.host == "primary.example":
            return httpx.Response(503)
        return _success_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenRouterProvider(
            "test-primary-key",
            "primary-model",
            client=client,
            base_url="https://primary.example/v1",
            fallbacks=[("https://backup.example/v1", "backup-model", "test-backup-key")],
        )
        await provider.complete([Message("user", "first")], [])
        second_provider = OpenRouterProvider(
            "test-primary-key",
            "primary-model",
            client=client,
            base_url="https://primary.example/v1",
            fallbacks=[("https://backup.example/v1", "backup-model", "test-backup-key")],
        )
        await second_provider.complete([Message("user", "second")], [])

    assert requested_hosts == [
        "primary.example",
        "backup.example",
        "backup.example",
    ]


@pytest.mark.asyncio
async def test_malformed_tool_call_json_is_reported_from_http_response():
    async def respond(request):
        return httpx.Response(
            200,
            json={
                "choices": [{
                    "message": {
                        "tool_calls": [{
                            "id": "bad",
                            "function": {"name": "click", "arguments": "{not-json"},
                        }],
                    },
                }],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenRouterProvider("test-key", "test-model", client=client)
        response = await provider.complete([Message("user", "click")], [])

    assert response.tool_calls[0].parse_error


@pytest.mark.asyncio
async def test_tool_calling_unsupported_error_is_returned_to_chat():
    async def respond(request):
        return httpx.Response(
            400,
            json={"error": {"message": "This model does not support tools."}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenRouterProvider("test-key", "test-model", client=client)
        router = RoleBasedRouter({"agent": provider}, {"agent": "test-model"})
        agent = AgentLoop(router)
        events = []

        async def emit(event):
            events.append(event)

        await agent.run_task(
            AgentSession("session-1", "tenant-a", "user-1", "demo-hrms"),
            "hello",
            {},
            emit,
            None,
            None,
        )

    error = next(event for event in events if event["type"] == "assistant_text")
    assert error["text"] == "This model does not support tool calling, choose another model"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "payload"),
    [
        (402, {"error": {"message": "Payment required"}}),
        (403, {"error": {"message": "Your credits are exhausted"}}),
        (429, {"error": {"message": "Quota exceeded"}}),
    ],
)
async def test_quota_exhaustion_prompts_for_key_and_retries_pending_task(status_code, payload):
    authorization_headers = []

    async def respond(request):
        authorization_headers.append(request.headers["Authorization"])
        if request.headers["Authorization"] == "Bearer old-key":
            return httpx.Response(status_code, json=payload)
        return _success_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenRouterProvider("old-key", "test-model", client=client)
        router = RoleBasedRouter({"agent": provider}, {"agent": "test-model"})
        agent = AgentLoop(router)
        events = []
        requests = []

        async def emit(event):
            events.append(event)

        async def request_key():
            requests.append(True)
            return "replacement-key"

        await agent.run_task(
            AgentSession("session-key-recovery", "tenant-a", "user-1", "demo-hrms"),
            "continue",
            {},
            emit,
            None,
            None,
            request_openrouter_key=request_key,
        )

    answer = next(event for event in events if event["type"] == "assistant_text")
    assert answer["text"] == "ok"
    assert requests == [True]
    assert authorization_headers == ["Bearer old-key", "Bearer replacement-key"]
    assert provider.api_key == "replacement-key"
    assert "replacement-key" not in repr(events)

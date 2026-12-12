import asyncio

import pytest

from parth.agent.guards import ActionDenied, DomainPolicy, IdempotencyGuard
from parth.agent.loop import AgentLoop
from parth.agent.session import AgentSession
from parth.llm.base import LlmProvider, LlmResponse, ToolCall, ToolResult
from parth.llm.openrouter import OpenRouterProvider
from parth.llm.router import RoleBasedRouter
from parth.playbooks.models import Playbook
from parth.playbooks.store import SQLitePlaybookStore


class ScriptedProvider(LlmProvider):
    def __init__(self, responses, delay=0):
        self.responses = list(responses)
        self.delay = delay
        self.seen_messages = []

    async def complete(self, messages, tools):
        self.seen_messages.append(messages)
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.responses.pop(0)


class SecondFakeProvider(ScriptedProvider):
    pass


def make_loop(provider, model="test-model", **kwargs):
    router = RoleBasedRouter({"agent": provider}, {"agent": model})
    return AgentLoop(router, **kwargs)


def make_session(session_id="session-1"):
    return AgentSession(session_id, "tenant-a", "user-1", "demo-hrms")


async def collect_event(events, event):
    events.append(event)


def test_domain_policy_allows_only_configured_localhost_https_origin():
    policy = DomainPolicy(["https://localhost:7177"])

    policy.check("https://localhost:7177/dashboard")
    for url in ("http://localhost:7177/", "https://localhost:7178/"):
        with pytest.raises(ActionDenied):
            policy.check(url)


@pytest.mark.parametrize("allowed_domains", [None, []])
def test_empty_domain_policy_allows_any_http_origin(allowed_domains):
    policy = DomainPolicy(allowed_domains)
    policy.check("https://portal.example.test/dashboard")
    policy.check("http://localhost:5000/")
    with pytest.raises(ActionDenied):
        policy.check("javascript:alert(1)")
    with pytest.raises(ActionDenied):
        policy.check("https://portal.example.test:invalid/")


@pytest.mark.asyncio
async def test_simple_answer():
    provider = ScriptedProvider([LlmResponse(content="Done.")])
    events = []
    await make_loop(provider).run_task(make_session(), "hello", {}, lambda e: collect_event(events, e), None, None)
    answer = next(event for event in events if event["type"] == "assistant_text")
    assert answer["text"] == "Done."
    assert answer["final"] is True


@pytest.mark.asyncio
async def test_multistep_action_requires_confirmation_before_submit():
    provider = ScriptedProvider([
        LlmResponse(tool_calls=[ToolCall("read", "read_page")]),
        LlmResponse(tool_calls=[ToolCall("submit", "click", {"ref": "submit-ref"})]),
        LlmResponse(content="Submitted."),
    ])
    events = []
    calls = []
    confirmed = []
    snapshot = {"url": "https://hrms.example.com/form", "title": "Form", "elements": [
        {"ref": "submit-ref", "role": "button", "label": "Submit application", "value": "", "state": "enabled"}
    ]}

    async def execute(name, args):
        calls.append((name, args))
        return ToolResult(name, snapshot if name == "read_page" else {"ok": True})

    async def confirm(action_id, summary):
        confirmed.append((action_id, summary, len(calls)))
        return True

    await make_loop(provider).run_task(
        make_session(), "submit the form", {}, lambda e: collect_event(events, e),
        execute, confirm, allowed_domains=["hrms.example.com"],
    )
    submit_index = next(i for i, (name, _) in enumerate(calls) if name == "click")
    assert confirmed and confirmed[0][2] == submit_index
    assert [name for name, _ in calls] == ["read_page", "click", "read_page"]
    assert any(event["type"] == "confirm_request" for event in events)


@pytest.mark.asyncio
async def test_sensitive_click_denied_never_reaches_browser():
    provider = ScriptedProvider([
        LlmResponse(tool_calls=[ToolCall("read", "read_page")]),
        LlmResponse(tool_calls=[ToolCall("submit", "click", {"ref": "danger"})]),
        LlmResponse(content="I did not submit it."),
    ])
    events, calls = [], []
    snapshot = {"url": "https://hrms.example.com", "elements": [{"ref": "danger", "role": "button", "label": "Delete record"}]}

    async def execute(name, args):
        calls.append(name)
        return ToolResult(name, snapshot)

    async def deny(action_id, summary):
        return False

    await make_loop(provider).run_task(
        make_session(), "delete it", {}, lambda e: collect_event(events, e), execute, deny,
        allowed_domains=["hrms.example.com"],
    )
    assert calls == ["read_page"]
    assert any("denied" in str(message).lower() for message in provider.seen_messages[-1])


@pytest.mark.asyncio
async def test_malformed_tool_json_is_returned_as_tool_error_and_model_retries():
    normalized = OpenRouterProvider._normalize({
        "choices": [{"message": {"tool_calls": [
            {"id": "bad", "function": {"name": "click", "arguments": "{not-json"}}
        ]}}],
    })
    assert normalized.tool_calls[0].parse_error
    provider = ScriptedProvider([normalized, LlmResponse(content="Recovered.")])
    events = []
    async def no_call(name, args):
        pytest.fail("Malformed calls must not execute")

    await make_loop(provider).run_task(make_session(), "click", {}, lambda e: collect_event(events, e), no_call, None)
    assert next(event for event in events if event["type"] == "assistant_text")["text"] == "Recovered."
    assert provider.seen_messages[1][-1].role == "tool"


@pytest.mark.asyncio
async def test_history_keeps_latest_snapshot_and_at_most_eight_non_system_messages():
    provider = ScriptedProvider([
        *[
            LlmResponse(tool_calls=[ToolCall(f"read-{index}", "read_page")])
            for index in range(5)
        ],
        LlmResponse(content="Finished."),
    ])
    events = []
    snapshot_number = 0

    async def execute(name, args):
        nonlocal snapshot_number
        snapshot = {"url": "https://hrms.example.com", "title": f"snapshot-{snapshot_number}"}
        snapshot_number += 1
        return ToolResult(name, snapshot)

    await make_loop(provider).run_task(
        make_session(),
        "read the page",
        {},
        lambda event: collect_event(events, event),
        execute,
        None,
    )

    assert all(len(messages) <= 9 for messages in provider.seen_messages)
    latest_history = str(provider.seen_messages[-1])
    assert "snapshot-4" in latest_history
    assert "snapshot-0" not in latest_history


@pytest.mark.asyncio
async def test_slow_provider_emits_exactly_one_notice_per_task():
    provider = ScriptedProvider([
        LlmResponse(tool_calls=[ToolCall("read", "read_page")]),
        LlmResponse(content="Ready."),
    ], delay=0.02)
    events = []
    async def execute(name, args):
        return ToolResult("read", {"url": "https://hrms.example.com"})

    await make_loop(provider, "openrouter/free", slow_notice_seconds=0.01).run_task(
        make_session(), "check page", {}, lambda e: collect_event(events, e), execute, None,
    )
    notices = [event for event in events if event["type"] == "notice"]
    assert len(notices) == 1
    assert "free AI model" in notices[0]["text"]


@pytest.mark.asyncio
async def test_duplicate_sensitive_action_is_blocked():
    provider = ScriptedProvider([
        LlmResponse(tool_calls=[ToolCall("read", "read_page")]),
        LlmResponse(tool_calls=[ToolCall("pay", "click", {"ref": "pay-ref"})]),
        LlmResponse(tool_calls=[ToolCall("pay-again", "click", {"ref": "pay-ref"})]),
        LlmResponse(content="Stopped safely."),
    ])
    calls, confirmations = [], []
    snapshot = {"url": "https://hrms.example.com", "elements": [{"ref": "pay-ref", "role": "button", "label": "Pay now"}]}
    async def execute(name, args):
        calls.append(name)
        return ToolResult(name, snapshot)
    async def confirm(action_id, summary):
        confirmations.append(action_id)
        return True
    await make_loop(provider, idempotency_guard=IdempotencyGuard()).run_task(
        make_session(), "pay", {}, lambda e: collect_event([], e), execute, confirm,
        allowed_domains=["hrms.example.com"],
    )
    assert calls.count("click") == 1
    assert len(confirmations) == 2


def test_tenant_cannot_read_other_tenants_playbooks(tmp_path):
    store = SQLitePlaybookStore(str(tmp_path / "playbooks.db"))
    playbook = Playbook(
        playbook_id="leave-approval",
        tenant_id="tenant-b",
        app_id="hrms",
        name="Approve leave",
        description="A test playbook",
        version="1",
        status="approved",
        steps=[],
        created_by="admin",
        approved_by="admin",
    )
    store.create(playbook)
    assert store.get("tenant-a", "leave-approval") is None
    assert store.list("tenant-a", approved_only=True) == []
    assert store.get("tenant-b", "leave-approval", approved_only=True).tenant_id == "tenant-b"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_type", [ScriptedProvider, SecondFakeProvider])
async def test_identical_scenario_works_with_independent_fake_providers(provider_type):
    provider = provider_type([
        LlmResponse(tool_calls=[ToolCall("read", "read_page")]),
        LlmResponse(content="Page checked."),
    ])
    events = []
    async def execute(name, args):
        return ToolResult("read", {"url": "https://hrms.example.com"})
    await make_loop(provider).run_task(
        make_session(), "check the page", {}, lambda e: collect_event(events, e), execute, None,
    )
    assert next(event for event in events if event["type"] == "assistant_text")["text"] == "Page checked."

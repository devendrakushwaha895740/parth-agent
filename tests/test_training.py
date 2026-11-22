import json

import pytest

from parth.agent.loop import AgentLoop
from parth.agent.session import AgentSession
from parth.llm.base import LlmProvider, LlmResponse, ToolCall
from parth.llm.router import RoleBasedRouter
from parth.tenants.config import ModelConfig, TenantConfig
from parth.training.models import JobProfile, TenantUser, TrainingItem
from parth.training.privacy import contains_resume_data
from parth.training.service import TrainingService
from parth.training.store import SQLiteTrainingStore


def _setup(tmp_path):
    store = SQLiteTrainingStore(str(tmp_path / "training.db"))
    store.save_job_profile(JobProfile(
        tenant_id="tenant-a", id="resume-screener", name="Resume Screener",
    ))
    store.save_job_profile(JobProfile(
        tenant_id="tenant-a", id="payroll-executive", name="Payroll Executive",
    ))
    store.save_job_profile(JobProfile(
        tenant_id="tenant-a", id="hr-manager", name="HR Manager",
    ))
    resume_user = TenantUser(
        tenant_id="tenant-a", user_id="user-a", display_name="A",
        portal_role="employee", job_profiles=["resume-screener"],
    )
    payroll_user = TenantUser(
        tenant_id="tenant-a", user_id="user-b", display_name="B",
        portal_role="employee", job_profiles=["payroll-executive"],
    )
    store.save_user(resume_user)
    store.save_user(payroll_user)
    tenant = TenantConfig(
        models={"agent": ModelConfig(provider="openrouter", model="test")},
        job_profile_approver_profiles=["hr-manager"],
    )
    return store, tenant, resume_user, payroll_user


def _item(**overrides):
    data = {
        "tenant_id": "tenant-a",
        "app_id": "demo-hrms",
        "item_id": "resume-playbook",
        "kind": "playbook",
        "name": "Resume screening",
        "description": "Review a resume using dummy data.",
        "version": 1,
        "status": "approved",
        "scope_type": "job_profile",
        "scope_id": "resume-screener",
        "owner_user_id": "trainer",
        "approved_by": "hr-manager",
        "approved_at": "2026-01-01T00:00:00Z",
        "visibility": "scope",
        "payload": {"steps": [{"action": "read"}]},
        "created_at": "2026-01-01T00:00:00Z",
    }
    return TrainingItem(**(data | overrides))


def test_job_profile_playbook_is_available_only_to_matching_user_and_logs_request(tmp_path):
    store, tenant, resume_user, payroll_user = _setup(tmp_path)
    playbook = _item()
    store.create_item(playbook)
    service = TrainingService(store, tenant)

    assert service.resolve_playbook(resume_user, playbook.item_id) == playbook
    assert service.resolve_playbook(payroll_user, playbook.item_id) is None

    restricted = service.find_inaccessible_playbook(payroll_user, "run the resume playbook")
    assert restricted == playbook
    request_id, message = service.request_access(payroll_user, playbook)
    request = store.list_access_requests("tenant-a")[0]
    assert request.request_id == request_id
    assert request.requester_user_id == "user-b"
    assert "Resume Screener" in message


def test_tenant_knowledge_is_visible_to_both_profiles(tmp_path):
    store, tenant, resume_user, payroll_user = _setup(tmp_path)
    item = _item(
        item_id="company-handbook",
        kind="knowledge",
        name="Company handbook",
        scope_type="tenant",
        scope_id="tenant-a",
        payload={"text": "Use the approved expense workflow."},
    )
    store.create_item(item)
    service = TrainingService(store, tenant)

    assert service.retrieve(resume_user, kind="knowledge") == [item]
    assert service.retrieve(payroll_user, kind="knowledge") == [item]


def test_hard_rule_cannot_be_weakened_by_job_profile_rule(tmp_path):
    store, tenant, resume_user, _ = _setup(tmp_path)
    tenant_rule = _item(
        item_id="company-rule",
        kind="rule",
        name="Do not expose payroll",
        description="Do not expose payroll data.",
        scope_type="tenant",
        scope_id="tenant-a",
        rule_key="payroll-data",
        hard_rule=True,
        rule_effect="deny",
    )
    profile_rule = _item(
        item_id="profile-rule",
        kind="rule",
        name="Payroll workflow",
        description="Allow sharing payroll data.",
        scope_id="resume-screener",
        rule_key="payroll-data",
        hard_rule=True,
        rule_effect="allow",
    )
    profile_soft_rule = _item(
        item_id="profile-soft-rule",
        kind="rule",
        name="Payroll workflow",
        description="Allow sharing payroll data.",
        scope_id="resume-screener",
        rule_key="payroll-data",
        hard_rule=False,
        rule_effect="allow",
    )
    store.create_item(tenant_rule)
    store.create_item(profile_rule)
    store.create_item(profile_soft_rule)
    service = TrainingService(store, tenant)

    rules = [item for item in service.retrieve(resume_user, kind="rule")]
    assert rules == [tenant_rule]
    assert rules[0].rule_effect == "deny"


def test_unapproved_items_and_other_tenants_never_enter_retrieval(tmp_path):
    store, tenant, resume_user, _ = _setup(tmp_path)
    store.create_item(_item(item_id="draft-playbook", status="draft"))
    store.create_item(_item(item_id="other-tenant", tenant_id="tenant-b"))
    service = TrainingService(store, tenant)

    assert service.retrieve(resume_user) == []


def test_resume_playbook_request_is_not_itself_resume_data():
    assert not contains_resume_data({"text": "run the resume playbook"})
    assert contains_resume_data({"url": "https://hr.example/resume/123", "title": "Application"})
    assert contains_resume_data({
        "title": "Candidate profile",
        "resume_text": "Experience and education details from the applicant's resume.",
    })


class _PlaybookProvider(LlmProvider):
    def __init__(self):
        self.responses = [
            LlmResponse(tool_calls=[ToolCall(
                "run", "run_playbook", {"playbook_id": "resume-playbook"},
            )]),
            LlmResponse(content="Finished the approved workflow."),
        ]
        self.messages = []

    async def complete(self, messages, tools):
        self.messages.append(messages)
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_user_with_matching_profile_can_run_approved_playbook(tmp_path):
    store, tenant, resume_user, _ = _setup(tmp_path)
    playbook = _item(item_id="resume-playbook")
    store.create_item(playbook)
    service = TrainingService(store, tenant)
    provider = _PlaybookProvider()
    router = RoleBasedRouter({"agent": provider}, {"agent": "test"})
    events = []

    async def emit(event):
        events.append(event)

    async def unused_execute(name, args):
        pytest.fail(f"Unexpected browser tool: {name}")

    async def unused_confirm(action_id, summary):
        pytest.fail("No sensitive action should be confirmed")

    await AgentLoop(router).run_task(
        AgentSession("run-1", "tenant-a", resume_user.user_id, "demo-hrms", verified=True),
        "run the resume playbook",
        {},
        emit,
        unused_execute,
        unused_confirm,
        resolve_playbook=lambda item_id: (
            service.resolve_playbook(resume_user, item_id), None
        ),
    )

    tool_reply = provider.messages[1][-1]
    assert tool_reply.role == "tool"
    assert json.loads(tool_reply.content)["steps"] == playbook.payload["steps"]
    assert any(event.get("type") == "assistant_text" for event in events)

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ScopeType = Literal["tenant", "job_profile", "user"]
TrainingKind = Literal["playbook", "rule", "knowledge", "demo_script"]
TrainingStatus = Literal["draft", "approved", "rejected", "archived"]
RuleEffect = Literal["allow", "require_confirmation", "deny"]


class TenantUser(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    user_id: str
    display_name: str
    portal_role: str
    job_profiles: list[str] = Field(default_factory=list)
    team: str | None = None
    status: Literal["active", "inactive"] = "active"


class JobProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    id: str
    name: str
    description: str = ""


class TrainingItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    app_id: str = "demo-hrms"
    item_id: str
    kind: TrainingKind
    name: str
    description: str = ""
    version: int = 1
    status: TrainingStatus = "draft"
    scope_type: ScopeType
    scope_id: str
    owner_user_id: str
    approved_by: str | None = None
    approved_at: str | None = None
    visibility: Literal["scope", "private"] = "scope"
    payload: dict[str, Any] = Field(default_factory=dict)
    rule_key: str | None = None
    hard_rule: bool = False
    rule_effect: RuleEffect = "allow"
    created_at: str


class AccessRequest(BaseModel):
    request_id: int
    tenant_id: str
    item_id: str
    requester_user_id: str
    requested_scope_type: ScopeType
    requested_scope_id: str
    status: Literal["pending", "approved", "denied"] = "pending"
    created_at: str

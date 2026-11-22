from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PlaybookParameter(BaseModel):
    name: str
    type: str
    description: str
    required: bool


class PlaybookTarget(BaseModel):
    selectors: list[str] = Field(default_factory=list)
    label_text: str | None = None
    aria_label: str | None = None
    placeholder: str | None = None
    text: str | None = None
    url_pattern: str | None = None


class PlaybookStep(BaseModel):
    action: Literal["navigate", "fill", "select", "click", "read", "wait"]
    target: PlaybookTarget
    value_template: str | None = None
    sensitive: bool = False
    expect: str | None = None


class Playbook(BaseModel):
    model_config = ConfigDict(extra="forbid")
    playbook_id: str
    tenant_id: str
    app_id: str
    name: str
    description: str
    version: str
    status: Literal["draft", "approved"]
    parameters: list[PlaybookParameter] = Field(default_factory=list)
    steps: list[PlaybookStep]
    created_by: str
    approved_by: str | None = None
    scope_type: Literal["tenant", "job_profile", "user"] = "tenant"
    scope_id: str | None = None
    owner_user_id: str | None = None
    approved_at: str | None = None
    visibility: Literal["scope", "private"] = "scope"

    @model_validator(mode="after")
    def apply_scope_defaults(self) -> "Playbook":
        if self.scope_id is None:
            self.scope_id = self.tenant_id if self.scope_type == "tenant" else self.created_by
        if self.owner_user_id is None:
            self.owner_user_id = self.created_by
        if self.scope_type == "user":
            self.visibility = "private"
        if self.status == "approved" and self.approved_by and self.approved_at is None:
            self.approved_at = datetime.now(timezone.utc).isoformat()
        return self


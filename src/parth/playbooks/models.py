from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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


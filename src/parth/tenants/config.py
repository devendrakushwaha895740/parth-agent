from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class ModelConfig(BaseModel):
    provider: str
    model: str


class VoiceConfig(BaseModel):
    mode: str = "browser"
    stt: str | None = None
    tts: str | None = None
    languages: list[str] = Field(default_factory=list)


class TenantConfig(BaseModel):
    models: dict[str, ModelConfig]
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    apps: dict[str, dict[str, Any]] = Field(default_factory=dict)
    teach_portal_roles: list[str] = Field(default_factory=lambda: ["trainer", "tenant_admin"])
    teach_job_profiles: list[str] = Field(default_factory=list)
    tenant_approver_roles: list[str] = Field(default_factory=lambda: ["tenant_admin"])
    job_profile_approver_roles: list[str] = Field(default_factory=lambda: ["tenant_admin"])
    job_profile_approver_profiles: list[str] = Field(default_factory=list)
    allow_resume_text_to_llm: bool = False


class TenantConfigLoader:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._tenants: dict[str, TenantConfig] = {}
        self.reload()

    def reload(self) -> None:
        if not self.path.exists():
            self._tenants = {}
            return
        content = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        self._tenants = {key: TenantConfig.model_validate(value) for key, value in content.get("tenants", {}).items()}

    def get(self, tenant_id: str) -> TenantConfig | None:
        return self._tenants.get(tenant_id)

    def ids(self) -> set[str]:
        return set(self._tenants)

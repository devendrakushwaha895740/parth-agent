from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
class Settings(BaseSettings):
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_max_tokens: str = ""
    llm_timeout: str = ""
    llm_fallbacks: str = ""
    openrouter_api_key: str = ""
    openrouter_model: str = ""
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    tenant_openrouter_api_keys_json: str = ""
    log_level: str = "INFO"
    host: str = "127.0.0.1"
    port: int = 8000
    allowed_origins: str = "http://localhost:5037,https://localhost:7177"
    unrestricted_mode: bool = False
    require_verified_identity: bool = False
    identity_jwt_secret: str = ""
    openrouter_fallback_model: str = ""
    request_timeout_seconds: float = 30.0
    slow_llm_notice_seconds: float = 8.0
    database_path: str = "parth-agent.db"
    
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def allowed_origin_list(self) -> list[str]:
        return [origin.strip().rstrip("/") for origin in self.allowed_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

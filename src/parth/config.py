from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    openrouter_api_key: str = ""
    openrouter_model: str = ""
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    log_level: str = "INFO"
    host: str = "127.0.0.1"
    port: int = 8000
    require_verified_identity: bool = False
    identity_jwt_secret: str = ""
    openrouter_fallback_model: str = ""
    request_timeout_seconds: float = 30.0
    slow_llm_notice_seconds: float = 8.0
    database_path: str = "parth-agent.db"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()

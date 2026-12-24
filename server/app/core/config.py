from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Krikbuzz Live API"
    environment: str = "development"
    log_level: str = "INFO"
    host: str = "0.0.0.0"
    port: int = 8000

    database_url: str = "postgresql://krikbuzz:local-only-change-me@localhost:5432/krikbuzz"
    redis_url: str = "redis://localhost:6379/0"
    use_in_memory_db: bool = False
    redis_pubsub_enabled: bool = True

    jwt_secret: SecretStr = SecretStr("development-only-change-me-32chars")
    jwt_algorithm: str = "HS256"
    jwt_access_token_minutes: int = 120
    cors_origins: list[str] = ["http://localhost:5173"]

    admin_email: str = "admin@krikbuzz.live"
    admin_password: str = "admin12345"
    admin_name: str = "Match Referee"

    simulator_enabled: bool = True
    simulator_mode: Literal["embedded", "daemon"] = "embedded"
    simulator_interval_seconds: float = 2.5
    demo_match_id: str = "demo"
    demo_max_overs: int = 5

    llm_provider: str = "auto"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.0-flash"
    groq_api_key: SecretStr | None = None
    groq_model: str = "llama-3.1-8b-instant"
    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = "google/gemini-2.0-flash-001"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()

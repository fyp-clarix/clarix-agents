"""Settings from the environment (.env in development). Secrets are never logged."""

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    backend_url: str = "http://localhost:3000/api/v1"
    agent_service_token: SecretStr = Field(min_length=32)
    agent_database_url: SecretStr | None = None
    redis_url: str | None = None
    anthropic_api_key: SecretStr | None = None
    model: str = "claude-haiku-5-5"
    port: int = 8000

    @field_validator("agent_database_url", "redis_url", "anthropic_api_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """An empty line in .env (KEY=) means "not set", not an empty secret."""
        return None if isinstance(value, str) and not value.strip() else value


@lru_cache
def settings() -> Settings:
    return Settings()  # type: ignore[call-arg]

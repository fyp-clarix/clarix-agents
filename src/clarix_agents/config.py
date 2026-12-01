"""Settings from the environment (.env in development). Secrets are never logged."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    backend_url: str = "http://localhost:3000/api/v1"
    agent_service_token: SecretStr = Field(min_length=32)
    agent_database_url: SecretStr | None = None
    redis_url: str | None = None
    port: int = 8000

    # Which model the agents use (2026-12-01): Gemini first, for its free tier; Claude when that runs out.
    # Unset picks whichever has a key, Gemini first.
    model_provider: Literal["gemini", "anthropic"] | None = None
    gemini_api_key: SecretStr | None = None
    # A higher free-tier allowance than gemini-2.5-flash (5 a minute, 20 a day), which runs out after a few chats.
    gemini_model: str = "gemini-3.5-flash-lite"
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-haiku-5-5"

    @field_validator(
        "agent_database_url", "redis_url", "gemini_api_key", "anthropic_api_key", "model_provider", mode="before"
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """An empty line in .env (KEY=) means "not set", not an empty secret."""
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def provider(self) -> Literal["gemini", "anthropic"] | None:
        """The provider in use: the chosen one if its key is set, else the first with a key."""
        keys = {"gemini": self.gemini_api_key, "anthropic": self.anthropic_api_key}
        if self.model_provider:
            return self.model_provider if keys[self.model_provider] else None
        return next((p for p in ("gemini", "anthropic") if keys[p]), None)


@lru_cache
def settings() -> Settings:
    return Settings()  # type: ignore[call-arg]

"""The language model behind every agent, by provider (2026-12-01: Gemini first for its free tier, Claude after).

Agents never import a provider directly; they ask for ``chat_model()`` and ``system_message()``. Scores and matches
never come from the model, so switching providers changes wording and tool choice, not decisions.
"""

from typing import Any

from langchain_core.messages import SystemMessage

from .config import settings

MAX_TOKENS = 1024


def chat_model() -> Any:
    s = settings()
    if s.provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=s.gemini_model,
            api_key=s.gemini_api_key.get_secret_value(),  # type: ignore[union-attr]
            max_output_tokens=MAX_TOKENS,
        )
    if s.provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(
            model=s.anthropic_model,
            api_key=s.anthropic_api_key.get_secret_value(),  # type: ignore[union-attr]
            max_tokens=MAX_TOKENS,
        )
    raise RuntimeError("No model key: set GEMINI_API_KEY or ANTHROPIC_API_KEY")


def system_message(text: str) -> SystemMessage:
    """A system prompt; on Claude it is cached, since the rules and briefs repeat on every call in a turn."""
    if settings().provider == "anthropic":
        return SystemMessage(content=[{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}])
    return SystemMessage(content=text)


BUSY_MESSAGE = (
    "I'm getting too many requests right now (the language model's usage limit). Please try again in a minute."
)


def is_rate_limited(error: BaseException) -> bool:
    """The provider refused for quota or rate (Gemini's free tier allows only a few requests a minute)."""
    seen: BaseException | None = error
    while seen is not None:
        text = f"{type(seen).__name__} {seen}"
        if "429" in text or "RESOURCE_EXHAUSTED" in text or "RateLimit" in text:
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def missing_key_message() -> str | None:
    if settings().provider is None:
        return "The copilot isn't connected to a language model yet (set GEMINI_API_KEY or ANTHROPIC_API_KEY)."
    return None

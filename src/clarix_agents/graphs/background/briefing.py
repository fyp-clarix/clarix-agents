"""Event briefings (FR-13, briefing-v1, 2026-12-01).

The facts come from code (most urgent requests, coverage by category, shortages, missions, pending suggestions). The
model only turns them into at most three short sentences, and its text is used only if every number in it appears in the
facts; otherwise, or when the model is unavailable or over quota, a template writes the briefing. Written only
when the facts changed since the last briefing.
"""

import hashlib
import json
import logging
import re
from typing import Any

from langchain_core.messages import HumanMessage

from ...backend import Backend
from ...data import queries
from ...models import chat_model, missing_key_message, system_message

log = logging.getLogger("clarix.briefing")
# v2 (2026-12-03): shorter, at most 3 sentences; the version is part of the facts hash so every event re-briefs once.
RULE_VERSION = "briefing-v2"
MAX_CHARS = 400

PROMPT = """Write a briefing for the coordinators running this relief event: at most 3 short plain sentences, under
50 words in all. Say only what needs attention: the most urgent request, the biggest shortfall, and anything waiting
on them. Skip whatever is fine. Use only the facts given: never add numbers, places, organizations or causes that are
not in them. Money is USDC. No headings, no lists, no greetings."""


def _plural(n: float, word: str) -> str:
    return f"{n:g} {word}{'s' if n != 1 else ''}"


def template(f: dict[str, Any]) -> str:
    parts = [f"{f['event']} has {_plural(f['openRequests'], 'open request')}."]
    if f["mostUrgent"]:
        top = f["mostUrgent"][0]
        parts.append(f"Most urgent: {top['title']} ({top['score']:g} of 100).")
    if f["shortages"]:
        parts.append(
            "Short: " + ", ".join(f"{s['item']} ({s['shortfall']:g} {s['unit']})" for s in f["shortages"][:2]) + "."
        )
    waiting = []
    if f["missions"].get("CREATED"):
        waiting.append(f"{_plural(f['missions']['CREATED'], 'open mission')}")
    if f["pendingSuggestions"]:
        waiting.append(f"{_plural(f['pendingSuggestions'], 'suggestion')} to decide")
    if waiting:
        parts.append("Waiting: " + " and ".join(waiting) + ".")
    return " ".join(parts)


def _numbers(text: str) -> set[str]:
    return {n.rstrip("0").rstrip(".") if "." in n else n for n in re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))}


def grounded(summary: str, facts: dict[str, Any]) -> bool:
    """Every number in the text appears in the facts (small counting words like "two" are fine)."""
    # 100 is the urgency scale ("71 of 100"), not a figure that could be invented.
    return _numbers(summary) <= _numbers(json.dumps(facts)) | {"100"}


async def write(facts: dict[str, Any]) -> tuple[str, str]:
    """(summary, writtenBy): the model's text if it stays within the facts, else the template's."""
    if missing_key_message() is None:
        try:
            reply = await chat_model().ainvoke(
                [system_message(PROMPT), HumanMessage(json.dumps(facts, ensure_ascii=False))]
            )
            text = (
                reply.content
                if isinstance(reply.content, str)
                else "".join(b.get("text", "") for b in reply.content if isinstance(b, dict))
            )
            text = " ".join(text.split())
            if text and len(text) <= MAX_CHARS and grounded(text, facts):
                return text, "MODEL"
            log.info("Briefing text too long or not grounded in its facts; using the template")
        except Exception as error:  # noqa: BLE001 - the template keeps briefings coming when the model can't
            log.warning("Briefing model failed (%s); using the template", type(error).__name__)
    return template(facts), "TEMPLATE"


async def brief(backend: Backend, event_id: str) -> str:
    facts = await queries.event_facts(event_id)
    facts_hash = hashlib.sha256(json.dumps({"rule": RULE_VERSION, "facts": facts}, sort_keys=True).encode()).hexdigest()
    if await queries.last_briefing_hash(event_id) == facts_hash:
        return "unchanged"
    summary, written_by = await write(facts)
    await backend.post(
        "/internal/agent/briefings",
        {
            "eventId": event_id,
            "ruleVersion": RULE_VERSION,
            "facts": facts,
            "factsHash": facts_hash,
            "summary": summary,
            "writtenBy": written_by,
        },
    )
    log.info("Briefed event %s (%s)", event_id, written_by)
    return written_by

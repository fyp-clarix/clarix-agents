"""Event briefings (FR-13, briefing-v1, 2026-12-01).

The facts come from code (most urgent requests, coverage by category, shortages, missions, pending suggestions). The
model only turns them into a few plain sentences, and its text is used only if every number in it appears in the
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
RULE_VERSION = "briefing-v1"

PROMPT = """Write a briefing for the coordinators running this relief event, in 3 to 5 short plain sentences.
Use only the facts given: never add numbers, places, organizations or causes that are not in them. Say what is most
urgent, where stock falls short, and how missions stand. Money is USDC. No headings, no lists, no greetings."""


def template(f: dict[str, Any]) -> str:
    parts = [f"{f['event']} has {f['openRequests']} open request{'s' if f['openRequests'] != 1 else ''}."]
    if f["mostUrgent"]:
        top = f["mostUrgent"][0]
        parts.append(f"Most urgent: {top['title']} ({top['score']:g} of 100).")
    if f["shortages"]:
        listed = ", ".join(f"{s['item']} ({s['shortfall']:g} {s['unit']})" for s in f["shortages"][:3])
        parts.append(f"No declared stock covers {listed}.")
    gaps = [c for c in f["coverage"] if c["needed"] > c["covered"]]
    if gaps:
        widest = max(gaps, key=lambda c: c["needed"] - c["covered"])
        parts.append(
            f"The widest gap is {widest['category'].lower()}: {widest['covered']:g} of {widest['needed']:g} {widest['unit']} covered."
        )
    if f["missions"]:
        parts.append(
            "Missions: "
            + ", ".join(f"{n} {s.lower().replace('_', ' ')}" for s, n in sorted(f["missions"].items()))
            + "."
        )
    if f["pendingSuggestions"]:
        parts.append(
            f"{f['pendingSuggestions']} suggestion{'s' if f['pendingSuggestions'] != 1 else ''} wait for a decision."
        )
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
            if text and len(text) <= 1200 and grounded(text, facts):
                return text, "MODEL"
            log.info("Briefing text not grounded in its facts; using the template")
        except Exception as error:  # noqa: BLE001 - the template keeps briefings coming when the model can't
            log.warning("Briefing model failed (%s); using the template", type(error).__name__)
    return template(facts), "TEMPLATE"


async def brief(backend: Backend, event_id: str) -> str:
    facts = await queries.event_facts(event_id)
    facts_hash = hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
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

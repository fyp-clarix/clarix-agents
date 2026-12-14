"""Review flags: likely duplicate requests and suspicious appeals (flags-v1, 2026-12-01). Deterministic code.

A flag is acknowledge-only: approving it records that a person looked. A pair already flagged (pending or decided)
with the same inputs is never raised again.
"""

import hashlib
import json
import logging
from datetime import UTC, datetime

from ...backend import Backend
from ...data import queries
from ...rules import flags as rules

log = logging.getLogger("clarix.flags")
_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


async def raise_flags(backend: Backend, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    found: list[dict] = []

    rows = await queries.open_requests_for_flags()
    # Duplicates only within one scope: the same event (its lead reviews) or among appeals (the admin reviews).
    scopes: dict[str | None, list[dict]] = {}
    for r in rows:
        scopes.setdefault(r["eventId"], []).append(r)
    leads = {}
    for event_id, group in scopes.items():
        facts = [
            rules.RequestFacts(
                r["id"],
                r["title"],
                r["submittedById"],
                r["locationId"],
                frozenset(r["categories"]),
                (r["createdAt"] - _EPOCH).total_seconds() / 3600,
                r.get("latitude"),
                r.get("longitude"),
            )
            for r in group
        ]
        for a, b, score, reason in rules.duplicates(facts):
            if event_id and event_id not in leads:
                leads[event_id] = (await queries.event_lead(event_id) or {}).get("organizationId")
            found.append(
                {
                    "subjectKey": f"dup:{a.id}:{b.id}",
                    "eventId": event_id,
                    "reviewerOrganizationId": leads.get(event_id) if event_id else None,
                    "proposedAction": {
                        "kind": "DUPLICATE",
                        "requestIds": [a.id, b.id],
                        "reason": reason,
                        "titleSimilarity": score,
                    },
                    "explanation": f"'{b.title}' may repeat '{a.title}': the same place and kind of need, posted within "
                    f"{rules.DUPLICATE_WINDOW_HOURS} hours, {reason} (title similarity {score:g}).",
                }
            )

    for a in await queries.open_appeals_for_flags():
        facts = rules.AppealFacts(
            a["id"],
            a["title"],
            a["target"] or 0,
            (now - a["accountCreatedAt"]).total_seconds() / 3600,
            a["usual"],
            a["lastDay"],
        )
        reasons = rules.suspicious(facts)
        if reasons:
            found.append(
                {
                    "subjectKey": f"appeal:{a['id']}",
                    "eventId": None,
                    "reviewerOrganizationId": None,
                    "proposedAction": {"kind": "SUSPICIOUS_APPEAL", "requestId": a["id"], "reasons": reasons},
                    "explanation": f"The appeal '{a['title']}' may need a look: " + "; ".join(reasons) + ".",
                }
            )

    # Skip what the event has no lead to review, and anything already raised with the same inputs.
    found = [f for f in found if f["eventId"] is None or f["reviewerOrganizationId"]]
    already = await queries.raised([f["subjectKey"] for f in found])
    written = 0
    for f in found:
        input_hash = _hash(f["proposedAction"])
        if input_hash in already.get(f["subjectKey"], set()):
            continue
        await backend.post(
            "/internal/agent/recommendations",
            {
                "type": "REVIEW_FLAG",
                "eventId": f["eventId"],
                "reviewerOrganizationId": f["reviewerOrganizationId"],
                "ruleVersion": rules.RULE_VERSION,
                "safeInputSnapshot": f["proposedAction"],
                "proposedAction": f["proposedAction"],
                "explanation": f["explanation"],
                "inputHash": input_hash,
                "subjectKey": f["subjectKey"],
            },
        )
        written += 1
    log.info("Review flags: %s", written)
    return written

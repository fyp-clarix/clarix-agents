"""The triage agent: scores a request's urgency (urgency-v1) and records it through the backend.

Deterministic code, no model: the explanation is built from the breakdown. It writes only when its inputs changed
since the last assessment (the hash is kept in the snapshot; waiting time is counted in whole hours), so a burst of
edits or the hourly sweep doesn't pile up identical rows.
"""

import hashlib
import json
import logging
from datetime import UTC, datetime

from ...backend import Backend
from ...data import queries
from ...rules import urgency

log = logging.getLogger("clarix.triage")

WAIT_STEP_HOURS = 3


async def triage(backend: Backend, request_id: str, now: datetime | None = None) -> str:
    """Returns what happened: "scored", "unchanged" or "skipped"."""
    request = await queries.request_for_triage(request_id)
    if not request or request["status"] != "OPEN":
        return "skipped"
    items = await queries.open_items_for_triage(request_id)
    now = now or datetime.now(UTC)
    hours = (now - request["createdAt"]).total_seconds() / 3600

    inputs = urgency.RequestInput(
        items=tuple(urgency.ItemInput(i["category"], i["target"], i["covered"], i["usual"]) for i in items),
        # In 3-hour steps, up to the 72 hours where waiting stops adding: at most 24 new scores a request, ever.
        hours_waiting=min(urgency.WAITING_FULL_HOURS, float(int(hours // WAIT_STEP_HOURS) * WAIT_STEP_HOURS)),
        for_organization=request["requestingOrganizationId"] is not None,
        open_requests_same_place=request["openSamePlace"],
        description_length=request["descriptionLength"],
    )
    assessed = urgency.assess(inputs)
    if assessed is None:
        return "skipped"

    snapshot = {
        "items": [
            {"category": i.category, "target": i.target, "covered": i.covered, "usualTarget": i.usual_target}
            for i in inputs.items
        ],
        "hoursWaiting": inputs.hours_waiting,
        "forOrganization": inputs.for_organization,
        "openRequestsSamePlace": inputs.open_requests_same_place,
        "flags": assessed.flags,
    }
    input_hash = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    if await queries.last_urgency_hash(request_id) == input_hash:
        return "unchanged"

    await backend.post(
        "/internal/agent/urgency",
        {
            "requestId": request_id,
            "ruleVersion": urgency.RULE_VERSION,
            "score": assessed.score,
            "scoreBreakdown": {**assessed.breakdown, "flags": assessed.flags},
            "safeInputSnapshot": {**snapshot, "inputHash": input_hash},
            "explanation": assessed.explanation,
        },
    )
    log.info("Scored request %s: %s", request_id, assessed.score)
    return "scored"

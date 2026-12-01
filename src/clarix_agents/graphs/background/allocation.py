"""The allocation agent: proposes declared stock for an event's open items (match-v1), or flags a shortage.

Deterministic code, no model. One suggestion per open goods or service item, reviewed by the event lead's lead
coordinators: a RESOURCE_MATCH becomes ordinary proposals when approved (owners still accept), a SHORTAGE_ALERT
names verified organizations outside the event that hold that kind of stock. An item whose pending suggestion was
built from the same inputs is left alone; a changed one replaces it (the backend marks the old one STALE).
"""

import hashlib
import json
import logging
from typing import Any

from ...backend import Backend
from ...data import queries
from ...rules import matching
from ...rules.matching import Need, Stock

log = logging.getLogger("clarix.allocation")


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


async def suggestions(event_id: str) -> list[dict[str, Any]]:
    """The suggestions match-v1 makes for an event now, as recommendation payloads (without posting them).

    Shared by the background agent and the copilot's "suggest allocations", so both always agree.
    """
    lead = await queries.event_lead(event_id)
    if not lead or lead["status"] != "ACTIVE" or not lead["organizationId"]:
        return []
    needs = []
    for row in await queries.open_needs(event_id):
        still = round(row["target"] - row["covered"] - row["proposed"], 3)
        if still > 0:
            needs.append(
                Need(
                    row["itemId"],
                    row["requestTitle"],
                    row["description"],
                    row["category"],
                    row["unit"],
                    still,
                    round(row["urgency"], 2),
                    row["lat"],
                    row["lon"],
                )
            )
    if not needs:
        return []
    stock = [
        Stock(
            s["id"],
            s["ownerId"],
            s["ownerName"],
            s["name"],
            s["category"],
            s["unit"],
            s["remaining"],
            s["lat"],
            s["lon"],
        )
        for s in await queries.event_stock(event_id)
    ]
    out = []
    for m in matching.match(needs, stock):
        kind = "RESOURCE_MATCH" if m.portions else "SHORTAGE_ALERT"
        holders = [] if m.portions else await queries.holders_outside_event(event_id, m.item.category, m.item.unit)
        snapshot = {
            "need": m.item.need,
            "unit": m.item.unit,
            "urgency": m.item.urgency,
            "candidates": [
                {"stockContributionId": c.stock_id, "left": c.quantity, "distanceKm": c.distance_km}
                for c in m.candidates
            ],
            "holders": [h["organizationId"] for h in holders],
        }
        if m.portions:
            action: dict[str, Any] = {
                "portions": [
                    {"stockContributionId": s.id, "itemId": m.item.item_id, "quantity": _qty(q)} for s, q in m.portions
                ]
            }
            explanation = matching.explain(m)
        else:
            action = {"organizations": holders, "shortfall": m.item.need, "unit": m.item.unit}
            names = ", ".join(h["name"] for h in holders) or "no verified organization outside the event"
            explanation = f"{matching.explain(m)} Holding this kind of stock: {names}."
        out.append(
            {
                "type": kind,
                "eventId": event_id,
                "itemId": m.item.item_id,
                "reviewerOrganizationId": lead["organizationId"],
                "ruleVersion": matching.RULE_VERSION,
                "safeInputSnapshot": snapshot,
                "proposedAction": action,
                "scoreBreakdown": {
                    "urgency": m.item.urgency,
                    "need": m.item.need,
                    "covered": m.covered,
                    "shortfall": m.shortfall,
                    "candidates": [c.__dict__ for c in m.candidates],
                },
                "explanation": explanation,
                "inputHash": _hash({"kind": kind, **snapshot}),
            }
        )
    return out


async def allocate(backend: Backend, event_id: str) -> dict[str, int]:
    """Posts the event's suggestions, skipping any whose pending one has the same inputs. Counts what it did."""
    done = {"matched": 0, "shortages": 0, "unchanged": 0}
    planned = await suggestions(event_id)
    if not planned:
        return done
    pending = await queries.pending_hashes(event_id)
    for payload in planned:
        if pending.get((payload["type"], payload["itemId"])) == payload["inputHash"]:
            done["unchanged"] += 1
            continue
        await backend.post("/internal/agent/recommendations", payload)
        done["matched" if payload["type"] == "RESOURCE_MATCH" else "shortages"] += 1
    log.info("Allocation for event %s: %s", event_id, done)
    return done


def _qty(value: float) -> str:
    """A quantity as the API wants it: at most 3 decimal places, no trailing zeros."""
    return f"{value:.3f}".rstrip("0").rstrip(".")

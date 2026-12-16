"""Volunteer suggestions and stalled-mission follow-up (2026-12-01). Deterministic code, no model.

Volunteer suggestions no longer run in the background (2026-12-16): they are worked out when asked for
(/v1/matches) or by a copilot watcher. The stalled-mission follow-up still runs, on an hourly timer."""

import hashlib
import json
import logging
from datetime import UTC, datetime
from typing import Any

from ...backend import Backend
from ...data import queries
from ...rules import missions as rules

log = logging.getLogger("clarix.missions")


def _cap(unit: str, quantity: float) -> int | None:
    """Mirrors the backend: a people-based portion takes at most its head count; anything else has no cap."""
    return int(quantity) if unit == "person" else None


def cap(unit: str, quantity: float) -> int | None:
    """Most volunteers a mission takes (see ``_cap``); public for the copilot's watchers."""
    return _cap(unit, quantity)


async def volunteer_matches(org_id: str | None = None, event_id: str | None = None) -> list[dict[str, Any]]:
    """One VOLUNTEER_MATCH payload per open mission with nobody offered (without posting them): one
    organization's, one event's, or (with neither) every such mission."""
    open_missions = await queries.open_missions_without_volunteer(org_id, event_id)
    pools: dict[str, list[rules.Volunteer]] = {}
    out = []
    for m in open_missions:
        if m["orgId"] not in pools:
            pools[m["orgId"]] = [
                rules.Volunteer(v["membershipId"], v["name"], v["active"])
                for v in await queries.org_volunteers(m["orgId"])
            ]
        mission = rules.OpenMission(m["id"], _cap(m["unit"], m["quantity"]), frozenset(m["declined"]))
        picked = rules.pick_volunteers(mission, pools[m["orgId"]])
        if not picked:
            continue
        snapshot = {
            "missionId": m["id"],
            "picked": [v.membership_id for v in picked],
            "load": [v.active_missions for v in picked],
            "declined": sorted(mission.declined),
        }
        out.append(
            {
                "type": "VOLUNTEER_MATCH",
                "eventId": m["eventId"],
                "itemId": m["itemId"],
                "reviewerOrganizationId": m["orgId"],
                "ruleVersion": rules.VOLUNTEER_RULE,
                "safeInputSnapshot": snapshot,
                "proposedAction": {"missionId": m["id"], "membershipIds": [v.membership_id for v in picked]},
                "scoreBreakdown": {
                    "candidates": [
                        {"membershipId": v.membership_id, "name": v.name, "activeMissions": v.active_missions}
                        for v in picked
                    ]
                },
                "explanation": rules.explain_volunteers(picked),
                "inputHash": hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest(),
                "subjectKey": f"mission:{m['id']}",
            }
        )
    return out


async def suggest_volunteers(
    backend: Backend, *, org_id: str | None = None, event_id: str | None = None, announce: bool = True
) -> int:
    """Records the volunteer matches not already raised with the same inputs; returns how many it wrote."""
    planned = await volunteer_matches(org_id, event_id)
    if not planned:
        return 0
    already = await queries.raised([p["subjectKey"] for p in planned])
    written = 0
    for payload in planned:
        if payload["inputHash"] in already.get(payload["subjectKey"], set()):
            continue
        await backend.post("/internal/agent/recommendations", payload if announce else {**payload, "announce": False})
        written += 1
    log.info("Volunteer suggestions: %s", written)
    return written


async def follow_up(backend: Backend, now: datetime | None = None) -> int:
    """Reminders for missions that aren't moving (the backend sends each at most once a day); returns how many."""
    now = now or datetime.now(UTC)

    def hours(since: datetime | None) -> float | None:
        return None if since is None else (now - since).total_seconds() / 3600

    sent = 0
    for m in await queries.moving_missions():
        state = rules.MissionState(
            m["id"],
            m["status"],
            hours(m["createdAt"]) or 0.0,
            hours(m["oldestOffer"]),
            hours(m["firstAccepted"]),
            m["hasVolunteer"],
        )
        stalled = rules.stall(state)
        if stalled:
            stage, how_long = stalled
            await backend.post("/internal/agent/reminders", {"missionId": m["id"], "stage": stage, "hours": how_long})
            sent += 1
    log.info("Stalled-mission reminders: %s", sent)
    return sent

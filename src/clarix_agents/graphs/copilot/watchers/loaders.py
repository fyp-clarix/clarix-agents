"""Thin loaders: fetch from the read-only ``agent`` views exactly what the watchers that could apply will read.

Which rows to fetch is decided from the signal and the user's roles alone, before any data is seen, so a signal
costs a handful of small queries (run together) and never a scan of everything.
"""

import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Any

from ....data import queries
from ....tools.base import Me
from ....tools.operations import admin, coordinator, in_org, invitation_answerer, lead_coordinator, volunteer
from .base import Data, Signal


async def load_event(data: Data, me: Me, event_id: str, *, holders: bool = False, inventory: bool = False) -> None:
    """An event as the workdesk watchers read it: its lead, its open needs and its declared stock."""
    jobs: dict[str, Awaitable[Any]] = {
        "event": queries.event_for(event_id, me.org_id or ""),
        "needs": queries.open_needs(event_id),
        "stock": queries.event_stock(event_id),
    }
    if holders:
        jobs["holders"] = queries.holders_outside(event_id)
    if inventory and me.org_id:
        jobs["inventory"] = queries.org_inventory(me.org_id)
    await _gather(data, jobs)


async def _gather(data: Data, jobs: dict[str, Awaitable[Any]]) -> None:
    for name, value in zip(jobs, await asyncio.gather(*jobs.values()), strict=True):
        setattr(data, name, value)


async def load(me: Me, signal: Signal, now: datetime | None = None) -> Data:
    data = Data(now=now or datetime.now(UTC))
    org = me.org_id
    desk = signal.workdesk
    mine = bool(org) and bool(desk) and desk[0] == org
    jobs: dict[str, Awaitable[Any]] = {}

    if mine and org and coordinator(me):
        jobs["_event"] = load_event(
            data,
            me,
            desk[1],
            holders=lead_coordinator(me),
            inventory=invitation_answerer(me) and signal.showing("declare-stock"),
        )
    if org and coordinator(me):
        live = signal.live_id("assignment")
        if mine and live:
            # The desk's waiting proposals, and the one that just changed even if it is another event's.
            jobs["proposals"] = queries.proposals_for_owner(org)
        elif mine:
            jobs["proposals"] = queries.proposals_for_owner(org, event_id=desk[1])
        elif live:
            jobs["proposals"] = queries.proposals_for_owner(org, assignment_id=live)
        # One mission (its page, or the one a live change named), or every open one of the event or organization.
        one = signal.mission_page or signal.live_id("mission")
        listed = mine or signal.org_missions == org
        if one or listed:
            jobs["missions"] = queries.org_created_missions(
                org, mission_id=None if listed else one, event_id=desk[1] if mine else None
            )
            jobs["volunteers"] = queries.org_volunteers(org)
    if volunteer(me) and (
        signal.path == "/volunteer"
        or signal.mission_page
        or signal.live_id("mission")
        or signal.live_id("volunteer-assignment")
    ):
        jobs["my_offers"] = queries.my_volunteer_offers(me.account_id)
    if org and invitation_answerer(me) and (signal.workspace_home == org or signal.live_id("participation")):
        jobs["invitations"] = queries.pending_invitations(org)
    if org and in_org(me) and signal.workspace_home == org:
        jobs["urgent"] = queries.most_urgent_uncovered(org)
    event = signal.new_request_event or (signal.entity("event") if signal.showing("new-request") else None)
    if event and not me.is_admin:
        jobs["own_requests"] = queries.own_open_requests(me.account_id, event)
    if admin(me) and signal.path.startswith("/admin"):
        jobs["applications"] = queries.pending_applications()

    results = await asyncio.gather(*jobs.values())
    for name, value in zip(jobs, results, strict=True):
        if not name.startswith("_"):
            setattr(data, name, value)
    return data

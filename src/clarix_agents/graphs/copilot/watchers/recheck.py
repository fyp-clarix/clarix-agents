"""Before an accepted nudge runs: do the inputs it was built from still hold? (2026-12-16)

The user may tap minutes after the nudge appeared. Each server nudge carries a small ``recheck`` note (ids and
quantities, written by the watcher, echoed back by the backend); this re-reads the views and answers with a plain
reason when something changed, so nothing is sent. The backend still applies every rule of its own on each call.
"""

from typing import Any

from ....data import queries
from ....rules import advice
from ....tools.base import Me
from ...background.allocation import needs_from
from ...background.missions import cap
from .base import is_id
from .proposals import proposal_facts

CHANGED = "This changed since I asked, so I didn't send anything."
_TOLERANCE = 0.0005


async def recheck(me: Me, note: dict[str, Any]) -> str | None:
    """None when everything still holds; otherwise why not, in plain words."""
    check = _CHECKS.get(str(note.get("check")))
    if not check:
        return "I couldn't check this again, so I didn't send anything."
    try:
        return await check(me, note)
    except (KeyError, TypeError, ValueError):
        return "I couldn't check this again, so I didn't send anything."


async def _allocation(me: Me, note: dict[str, Any]) -> str | None:
    event_id = note["eventId"]
    portions = note["portions"]
    if not is_id(event_id) or not portions or not me.org_id:
        return CHANGED
    event = await queries.event_for(event_id, me.org_id)
    if not event or event["status"] != "ACTIVE" or not event.get("myRole"):
        return "This event is no longer open for allocation."
    needs = {n.item_id: n for n in needs_from(await queries.open_needs(event_id))}
    stock = {s["id"]: s for s in await queries.event_stock(event_id)}
    asked: dict[str, float] = {}
    taken: dict[str, float] = {}
    for p in portions:
        quantity = float(p["quantity"])
        asked[p["itemId"]] = asked.get(p["itemId"], 0.0) + quantity
        taken[p["stockContributionId"]] = taken.get(p["stockContributionId"], 0.0) + quantity
    for item_id, quantity in asked.items():
        need = needs.get(item_id)
        if not need:
            return "That item is already covered or closed."
        if quantity > need.need + _TOLERANCE:
            return f"That item now needs only {need.need:g} {need.unit}."
    for stock_id, quantity in taken.items():
        row = stock.get(stock_id)
        if not row:
            return "That stock has run out."
        if quantity > row["remaining"] + _TOLERANCE:
            return f"Only {row['remaining']:g} {row['unit']} of {row['name']} is left."
    return None


async def _decision(me: Me, note: dict[str, Any]) -> str | None:
    if not me.org_id or not is_id(note["assignmentId"]):
        return CHANGED
    rows = await queries.proposals_for_owner(me.org_id, assignment_id=note["assignmentId"])
    if not rows:
        return "That proposal is no longer waiting for a decision."
    advised = advice.advise(proposal_facts(rows[0]))
    accept = bool(note["accept"])
    if advised and advised.accept == accept:
        return None
    if accept:
        return advised.reason if advised else "Your stock no longer covers every waiting proposal. Have a look first."
    return "This proposal can go through now, so I didn't reject it."


async def _offer(me: Me, note: dict[str, Any]) -> str | None:
    members = list(note["membershipIds"])
    if not me.org_id or not is_id(note["missionId"]) or not members:
        return CHANGED
    rows = await queries.org_created_missions(me.org_id, mission_id=note["missionId"])
    if not rows or rows[0]["accepted"]:
        return "That mission is no longer waiting for volunteers."
    mission = rows[0]
    if set(members) & (set(mission["offered"]) | set(mission["declined"])):
        return "One of them was already offered this mission."
    most = cap(mission["unit"], mission["quantity"])
    if most is not None and len(mission["offered"]) + len(members) > most:
        return "This mission has no places left for more volunteers."
    active = {v["membershipId"] for v in await queries.org_volunteers(me.org_id)}
    if not set(members) <= active:
        return "One of them is no longer an active volunteer."
    return None


async def _volunteer_offer(me: Me, note: dict[str, Any]) -> str | None:
    mine = await queries.my_volunteer_offers(me.account_id)
    if not any(o["id"] == note["offerId"] and o["status"] == "OFFERED" for o in mine):
        return "That offer is no longer open."
    return None


async def _invitation(me: Me, note: dict[str, Any]) -> str | None:
    if not me.org_id:
        return CHANGED
    if not any(i["id"] == note["participationId"] for i in await queries.pending_invitations(me.org_id)):
        return "That invitation is no longer waiting."
    return None


_CHECKS = {
    "allocation": _allocation,
    "decision": _decision,
    "offer": _offer,
    "volunteer-offer": _volunteer_offer,
    "invitation": _invitation,
}

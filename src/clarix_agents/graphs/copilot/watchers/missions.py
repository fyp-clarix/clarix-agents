"""Mission watchers: offer a mission to volunteers (volunteer-v1), offer it again after a decline or a stall
(follow-up-v1), accept the user's own waiting offer, and remind an accepted volunteer to record the delivery."""

from typing import Any

from ....rules import missions as rules
from ....tools.base import Me
from ....tools.operations import coordinator, volunteer
from ...background.missions import cap
from .base import DECIDE, SCREEN, Candidate, Data, Intent, Signal, fit, names, tier, units, urgency_field, worded

MAX_OFFERS = 3


def _in_scope(me: Me, signal: Signal, mission: dict[str, Any]) -> bool:
    """The mission is on screen (its page, the organization's missions, its event's workdesk) or just changed live."""
    desk = signal.workdesk
    return (
        signal.mission_page == mission["id"]
        or signal.live_id("mission") == mission["id"]
        or signal.org_missions == me.org_id
        or (bool(desk) and desk[0] == me.org_id and desk[1] == mission["eventId"])
    )


def _hours(data: Data, since: Any) -> float | None:
    return None if since is None else (data.now - since).total_seconds() / 3600


def offer_volunteers(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    """offer-volunteers for a mission nobody was offered; offer-more-volunteers after a decline or a stalled offer."""
    if not coordinator(me) or not me.org_id:
        return []
    pool = [rules.Volunteer(v["membershipId"], v["name"], v["active"]) for v in data.volunteers]
    out: list[Candidate] = []
    for m in data.missions:
        if not _in_scope(me, signal, m) or m["accepted"]:
            continue
        offered, declined = set(m["offered"]), set(m["declined"])
        most = cap(m["unit"], m["quantity"])
        places = None if most is None else most - len(offered)
        if places is not None and places <= 0:
            continue
        if not offered and not declined:
            kind = "offer-volunteers"
        elif not offered:
            kind = "offer-more-volunteers"
        else:
            state = rules.MissionState(
                m["id"], "CREATED", _hours(data, m["createdAt"]) or 0.0, _hours(data, m["oldestOffer"]), None, True
            )
            if (rules.stall(state) or ("", 0))[0] != "OFFER_UNANSWERED":
                continue
            kind = "offer-more-volunteers"
        # Never someone who declined it or already holds an offer for it.
        picked = rules.pick_volunteers(rules.OpenMission(m["id"], places, frozenset(offered | declined)), pool)
        picked = picked[:MAX_OFFERS]
        if not picked:
            continue
        # Names go in whole; ``worded`` shortens one only when the ask would run over.
        people = {f"v{n}": v.name for n, v in enumerate(picked)}
        who = names([f"{{v{n}}}" for n in range(len(picked))])
        here = signal.mission_page == m["id"]
        what = "this mission" if here else "the {item} mission"
        named = people if here else {**people, "item": m["item"]}
        if kind == "offer-volunteers":
            ask = fit(
                worded(f"Offer {what} to {who}?", named),
                worded(f"Offer this mission to {who}?", people),
                "Offer this mission to volunteers?",
            )
        elif offered:
            ask = fit(
                worded(f"No answer yet on {what}. Offer it to {who} too?", named),
                worded(f"No answer yet. Offer it to {who} too?", people),
                "No answer yet. Offer it to more volunteers?",
            )
        else:
            ask = fit(
                worded(f"T{what[1:]} was declined. Offer it to {who}?", named),
                worded(f"Declined. Offer it to {who}?", people),
                "Declined. Offer it to other volunteers?",
            )
        out.append(
            Candidate(
                kind,
                m["id"],
                ask,
                tier(m.get("urgency")),
                [
                    ("Mission", f"{units(m['quantity'], m['unit'])} of {m['item']}"),
                    ("For", m["requestTitle"]),
                    *(("Volunteer", f"{v.name} ({rules.load(v.active_missions)})") for v in picked),
                    *([("Declined so far", str(len(declined)))] if declined else []),
                    *urgency_field(m),
                    ("Why", "The least busy volunteers who haven't declined it."),
                ][:8],
                accept="Offer",
                urgency=m.get("urgency") or 0.0,
                intents=[
                    Intent("offer_mission", {"mission_id": m["id"], "membership_id": v.membership_id}) for v in picked
                ],
                recheck={"check": "offer", "missionId": m["id"], "membershipIds": [v.membership_id for v in picked]},
                names={v.membership_id: v.name for v in picked},
            )
        )
    return out


def answer_volunteer_offer(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    if not volunteer(me):
        return []
    page, live = signal.mission_page, signal.live_id("mission")
    offered = signal.live_id("volunteer-assignment")  # the offer itself just arrived
    out: list[Candidate] = []
    for o in data.my_offers:
        if o["status"] != "OFFERED":
            continue
        if not (signal.path == "/volunteer" or o["missionId"] in (page, live) or o["id"] == offered):
            continue
        some = units(o["quantity"], o["unit"])
        out.append(
            Candidate(
                "answer-volunteer-offer",
                o["id"],
                fit(
                    worded("Take the mission to deliver {some} of {item}?", {"item": o["item"]}, some=some),
                    worded("Take the mission for “{title}”?", {"title": o["requestTitle"]}),
                    "Take this mission?",
                ),
                DECIDE,
                [
                    ("Mission", f"{units(o['quantity'], o['unit'])} of {o['item']}"),
                    ("For", o["requestTitle"]),
                    ("Where", o["place"]),
                ],
                accept="Accept",
                intents=[Intent("answer_volunteer_offer", {"offer_id": o["id"], "accept": True})],
                recheck={"check": "volunteer-offer", "offerId": o["id"], "missionId": o["missionId"]},
            )
        )
    return out


def mark_delivered(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    page = signal.mission_page
    if not volunteer(me) or not page or signal.showing("complete-mission"):
        return []
    mine = next(
        (
            o
            for o in data.my_offers
            if o["missionId"] == page
            and o["status"] == "ACCEPTED"
            and o["missionStatus"] == "IN_PROGRESS"
            and not o["completed"]
        ),
        None,
    )
    if not mine:
        return []
    return [
        Candidate(
            "mark-delivered",
            page,
            "Delivered this one? Want to add your photos and mark it done?",
            SCREEN,
            [("Mission", f"{units(mine['quantity'], mine['unit'])} of {mine['item']}"), ("For", mine["requestTitle"])],
            accept="Mark delivered",
            screen={"do": "open-dialog", "dialog": "complete-mission", "params": {"missionId": page}},
        )
    ]

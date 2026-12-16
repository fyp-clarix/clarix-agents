"""Event watchers: join an event the organization was invited to, and draft what stock to declare (declare-v1)."""

from ....rules import fills
from ....tools.base import Me
from ....tools.operations import invitation_answerer
from ...background.allocation import needs_from
from .allocation import desk
from .base import DECIDE, FILL, Candidate, Data, Intent, Signal, clip, fit, units, worded


def join_event(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    if not invitation_answerer(me) or not me.org_id:
        return []
    live = signal.live_id("participation")
    out: list[Candidate] = []
    for inv in data.invitations:
        if not (signal.workspace_home == me.org_id or inv["id"] == live):
            continue
        lead = inv["role"] == "LEAD"
        title = {"title": inv["eventTitle"]}
        out.append(
            Candidate(
                "join-event",
                inv["id"],
                fit(
                    worded(
                        "Accept the invitation to lead “{title}”?" if lead else "Join “{title}” as a participant?",
                        title,
                    ),
                    "Accept the invitation to lead this event?" if lead else "Join this event as a participant?",
                ),
                DECIDE,
                [
                    ("Event", inv["eventTitle"]),
                    ("Role", "Lead organization" if lead else "Participant"),
                    ("Declares", "No stock yet"),
                ],
                accept="Accept" if lead else "Join",
                warning="You can declare stock for the event after joining.",
                intents=[
                    Intent("answer_invitation", {"participation_id": inv["id"], "accept": True, "contributions": []})
                ],
                recheck={"check": "invitation", "participationId": inv["id"], "eventId": inv["eventId"]},
            )
        )
    return out


def declare_lines(me: Me, data: Data) -> list[tuple[fills.Row, float]]:
    """declare-v1 for the user's organization in the event on screen. Shared by the nudge and the fill."""
    needs = [(n.category, n.unit, n.need) for n in needs_from(data.needs)]
    declared = [(s["category"], s["unit"], s["remaining"]) for s in data.stock]
    rows = [fills.Row(r["id"], r["name"], r["category"], r["unit"], r["available"]) for r in data.inventory]
    return fills.declare_lines(fills.gaps(needs, declared), rows)


def fill_declare_stock(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    event = desk(me, signal, data)
    if not event or not invitation_answerer(me) or not signal.showing("declare-stock"):
        return []
    if signal.filled("lines", "quantities"):
        return []
    lines = declare_lines(me, data)
    if not lines:
        return []
    row, quantity = lines[0]
    more = len(lines) - 1
    return [
        Candidate(
            "fill-declare-stock",
            event["id"],
            fit(
                worded(
                    "Fill in {some} of {name}"
                    + (f" and {more} more" if more else "")
                    + " that this event is short of?",
                    {"name": row.name},
                    some=units(quantity, row.unit),
                ),
                "Fill in the stock this event is short of?",
            ),
            FILL,
            [(clip(r.name, 40), f"{units(q, r.unit)} of {units(r.available, r.unit)} on hand") for r, q in lines],
            accept="Fill it in",
            fill="declare-stock",
        )
    ]

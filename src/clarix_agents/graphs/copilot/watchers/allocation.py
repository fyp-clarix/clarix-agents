"""Watchers on an event's workdesk: commit own stock, propose others' stock, fill the allocate dialog, and point
out a gap nobody in the event can fill. All matching is match-v1 (rules/matching.py); nothing here is a model's.
"""

from typing import Any

from ....rules import matching
from ....rules.matching import Need, Stock
from ....tools.base import Me
from ....tools.operations import coordinator, lead_coordinator
from ...background.allocation import needs_from, stock_from
from .base import FILL, SCREEN, Candidate, Data, Intent, Signal, amount, fit, names, tier, units, urgency_field, worded

MAX_CANDIDATES = 5
MAX_PROPOSALS = 4


def desk(me: Me, signal: Signal, data: Data) -> dict[str, Any] | None:
    """The active event whose workdesk the user is on, when it is their own organization's and it takes part."""
    where = signal.workdesk
    event = data.event
    if not where or not me.org_id or where[0] != me.org_id or not event or event["id"] != where[1]:
        return None
    return event if event["status"] == "ACTIVE" and event.get("myRole") else None


def targets(signal: Signal, data: Data) -> list[Need]:
    """Every open item to look at, in order: those of the request on screen first, then the other requests', most
    urgent request first (so the first one the user can act on is the one they are looking at, else the most
    urgent). The others stay in: when the request on screen has nothing to offer, another one's may be."""
    rows = {r["itemId"]: r for r in data.needs}
    on_screen = signal.entity("request")
    return sorted(
        needs_from(data.needs),
        key=lambda n: (rows[n.item_id]["requestId"] != on_screen, -n.urgency, rows[n.item_id]["requestId"], n.item_id),
    )


def in_view(signal: Signal, data: Data) -> list[Need]:
    """The open items a dialog on this screen can be about: the request on screen's; with none on screen, all."""
    rows = {r["itemId"]: r for r in data.needs}
    on_screen = signal.entity("request")
    return [n for n in targets(signal, data) if on_screen is None or rows[n.item_id]["requestId"] == on_screen]


def own_portion(me: Me, need: Need, stock: list[Stock]) -> tuple[Stock, float] | None:
    """The user's own declared stock for this item, and how much of it: match-v1 over their rows alone."""
    portions = matching.match([need], [s for s in stock if s.owner_id == me.org_id])[0].portions
    return portions[0] if portions else None


def _item_fields(need: Need) -> list[tuple[str, str]]:
    return [
        ("Request", need.request_title),
        ("Item", need.description),
        ("Still needed", units(need.need, need.unit)),
    ]


def _recheck(event_id: str, need: Need, portions: list[tuple[Stock, float]]) -> dict[str, Any]:
    return {
        "check": "allocation",
        "eventId": event_id,
        "portions": [{"stockContributionId": s.id, "itemId": need.item_id, "quantity": amount(q)} for s, q in portions],
    }


def _propose(event_id: str, need: Need, stock: Stock, quantity: float) -> Intent:
    return Intent(
        "propose_allocation",
        {
            "event_id": event_id,
            "stock_contribution_id": stock.id,
            "item_id": need.item_id,
            "quantity": amount(quantity),
        },
    )


def commit_own_stock(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    event = desk(me, signal, data)
    if not event or not coordinator(me):
        return []
    rows = {r["itemId"]: r for r in data.needs}
    places = {s["id"]: s.get("place") for s in data.stock}
    stock = stock_from(data.stock)
    out: list[Candidate] = []
    for need in targets(signal, data):
        portion = own_portion(me, need, stock)
        if not portion:
            continue
        row, (mine, quantity) = rows[need.item_id], portion
        place = places.get(mine.id)
        some = units(quantity, need.unit)
        out.append(
            Candidate(
                "commit-own-stock",
                need.item_id,
                fit(
                    *(
                        [worded("Cover {some} from your stock at {place}?", {"place": place}, some=some)]
                        if place
                        else []
                    ),
                    f"Cover {some} from your own stock?",
                ),
                tier(need.urgency if row.get("scored") else None),
                [
                    *_item_fields(need),
                    ("Your stock", f"{mine.name}: {units(mine.remaining, mine.unit)} left"),
                    ("Left after this", units(mine.remaining - quantity, mine.unit)),
                    *urgency_field(row),
                ],
                accept="Commit",
                warning="This creates the mission now.",
                urgency=need.urgency,
                intents=[_propose(event["id"], need, mine, quantity)],
                recheck=_recheck(event["id"], need, [portion]),
                request=row["requestId"],
            )
        )
        if len(out) >= MAX_CANDIDATES:
            break
    return out


def others_match(me: Me, data: Data) -> dict[str, matching.Match]:
    """match-v1 over the whole event with every organization's stock but the user's own, by item."""
    others = [s for s in stock_from(data.stock) if s.owner_id != me.org_id]
    return {m.item.item_id: m for m in matching.match(needs_from(data.needs), others)}


def propose_allocation(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    event = desk(me, signal, data)
    if not event or not coordinator(me) or event.get("leadId") != me.org_id:
        return []
    rows = {r["itemId"]: r for r in data.needs}
    matched = others_match(me, data)
    out: list[Candidate] = []
    for need in targets(signal, data):
        match = matched.get(need.item_id)
        if not match or not match.portions:
            continue
        row, portions = rows[need.item_id], match.portions[:MAX_PROPOSALS]
        by_id = {c.stock_id: c for c in match.candidates}
        # "Propose {first} from {o0} and {q1} from {o1}?": each owner's name whole unless the ask would run over.
        owners = {f"o{n}": s.owner_name for n, (s, _) in enumerate(portions)}
        later = {f"q{n}": amount(q) for n, (_, q) in enumerate(portions) if n}
        wording = (
            "Propose {first} from {o0}" + "".join(f" and {{q{n}}} from {{o{n}}}" for n in range(1, len(portions))) + "?"
        )
        short = need.need - sum(q for _, q in portions)
        out.append(
            Candidate(
                "propose-allocation",
                need.item_id,
                fit(
                    worded(wording, owners, first=units(portions[0][1], need.unit), **later),
                    worded(wording, owners, first=amount(portions[0][1]), **later),
                    f"Propose {units(need.need - short, need.unit)} from {len(portions)} organizations?",
                ),
                tier(need.urgency if row.get("scored") else None),
                [
                    *_item_fields(need),
                    *(
                        (
                            "From",
                            f"{units(q, need.unit)} · {s.owner_name}"
                            + (f" ({by_id[s.id].distance_km:g} km away)" if s.id in by_id else ""),
                        )
                        for s, q in portions
                    ),
                    *([("Still short", units(short, need.unit))] if short > 0.0005 else []),
                    *urgency_field(row),
                ][:8],
                accept="Propose",
                warning="Each owner still has to accept.",
                urgency=need.urgency,
                intents=[_propose(event["id"], need, s, q) for s, q in portions],
                recheck=_recheck(event["id"], need, portions),
                request=row["requestId"],
            )
        )
        if len(out) >= MAX_CANDIDATES:
            break
    return out


def allocation_rows(me: Me, event: dict[str, Any], data: Data, need: Need) -> list[tuple[Stock, float]]:
    """What the allocate dialog should hold for this item: the user's own stock when it fits, else (for the lead)
    the match over the other organizations' stock. Shared by the nudge and the fill, so they agree."""
    own = own_portion(me, need, stock_from(data.stock))
    if own:
        return [own]
    if event.get("leadId") != me.org_id:
        return []
    match = others_match(me, data).get(need.item_id)
    return match.portions[:MAX_PROPOSALS] if match else []


def allocation_target(signal: Signal, data: Data, item_id: str | None) -> Need | None:
    """The item the allocate dialog is for: the one named, else the only open item it could be."""
    if item_id:
        return next((n for n in needs_from(data.needs) if n.item_id == item_id), None)
    needs = in_view(signal, data)
    return needs[0] if len(needs) == 1 else None


def fill_allocation(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    event = desk(me, signal, data)
    if not event or not coordinator(me) or not signal.showing("allocate"):
        return []
    if signal.filled("stockContributionId", "quantity"):
        return []
    need = allocation_target(signal, data, signal.dialog_arg("allocate"))
    if not need:
        # The page didn't say which item the dialog is for: offer only when some item on screen has a fit, and
        # leave the numbers to the fill itself, which is told the item.
        fits = [n for n in in_view(signal, data) if allocation_rows(me, event, data, n)]
        if not fits:
            return []
        return [
            Candidate(
                "fill-allocation",
                signal.entity("request") or event["id"],
                "Want me to pick the stock and the quantity for this item?",
                FILL,
                [("Event", event["title"])],
                accept="Fill it in",
                urgency=fits[0].urgency,
                fill="allocate",
                request=signal.entity("request"),
            )
        ]
    rows = allocation_rows(me, event, data, need)
    if not rows:
        return []
    stock, quantity = rows[0]
    own = stock.owner_id == me.org_id
    return [
        Candidate(
            "fill-allocation",
            need.item_id,
            fit(
                f"Fill in {units(quantity, need.unit)} from your own stock?"
                if own
                else worded(
                    "Fill in {some} from {owner}?", {"owner": stock.owner_name}, some=units(quantity, need.unit)
                ),
                f"Fill in {units(quantity, need.unit)} from another organization?",
            ),
            FILL,
            [
                ("Item", need.description),
                ("Still needed", units(need.need, need.unit)),
                ("Stock", f"{stock.name} · {'your organization' if own else stock.owner_name}"),
                ("Quantity", units(quantity, need.unit)),
            ],
            accept="Fill it in",
            urgency=need.urgency,
            fill="allocate",
            request=next((r["requestId"] for r in data.needs if r["itemId"] == need.item_id), None),
        )
    ]


def invite_for_shortage(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    event = desk(me, signal, data)
    if not event or not lead_coordinator(me) or event.get("leadId") != me.org_id:
        return []
    if signal.showing("invite-organization"):
        return []
    in_event = {(s.category, s.unit) for s in stock_from(data.stock)}
    out: list[Candidate] = []
    for need in targets(signal, data):
        if (need.category, need.unit) in in_event:
            continue
        holders = [h for h in data.holders if h["category"] == need.category and h["unit"] == need.unit]
        if not holders:
            continue
        holders.sort(key=lambda h: (-h["available"], h["organizationId"]))
        first = holders[0]
        out.append(
            Candidate(
                "invite-for-shortage",
                need.item_id,
                fit(
                    worded(
                        "No stock here for {what}. Invite {who}, who holds some?",
                        {"what": need.description, "who": first["name"]},
                    ),
                    worded("Nobody here holds this. Invite {who}?", {"who": first["name"]}),
                ),
                SCREEN,
                [
                    ("Request", need.request_title),
                    ("Item", need.description),
                    ("Still needed", units(need.need, need.unit)),
                    ("Holding this kind", names([h["name"] for h in holders[:3]])),
                ],
                accept="Invite",
                urgency=need.urgency,
                screen={
                    "do": "open-dialog",
                    "dialog": "invite-organization",
                    "params": {
                        "eventId": event["id"],
                        "organizationId": first["organizationId"],
                        "organizationName": first["name"],
                    },
                },
                request=next((r["requestId"] for r in data.needs if r["itemId"] == need.item_id), None),
            )
        )
        if len(out) >= MAX_CANDIDATES:
            break
    return out

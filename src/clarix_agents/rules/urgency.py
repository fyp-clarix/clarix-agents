"""Urgency scoring, rule version urgency-v1 (FR-04, FR-15; 2026-12-01).

Pure: the same inputs always give the same score, and the breakdown's points add up to the score. Five parts,
each a 0–1 factor times its weight, shown as points out of 100:

- need type (35): what is asked for; water and medical first, then food, shelter, hygiene, clothing and services;
- still unmet (25): the share of the open items' targets not yet covered;
- waiting (15): hours since the request was posted, full at 72 hours, counted only while something is unmet;
- scale (15): the target against the usual target for that kind of item, full at twice the usual;
- who and where (10): an organization's request, and other open requests at the same place.

Problems with the request itself (a very short description) are flagged, never scored up or down.
"""

from dataclasses import dataclass, field

RULE_VERSION = "urgency-v1"

WEIGHTS = {"needType": 35.0, "unmet": 25.0, "waiting": 15.0, "scale": 15.0, "whoWhere": 10.0}

NEED_TYPE = {
    "WATER": 1.0,
    "MEDICAL_SUPPLIES": 1.0,
    "MEDICAL_ASSISTANCE": 1.0,
    "FOOD": 0.85,
    "SHELTER_SUPPLIES": 0.7,
    "HYGIENE": 0.6,
    "PHYSICAL_ASSISTANCE": 0.55,
    "TRANSPORT": 0.55,
    "MONETARY": 0.5,
    "CLOTHING": 0.45,
    "CLEANUP": 0.4,
}
NEED_LABEL = {
    "WATER": "drinking water",
    "MEDICAL_SUPPLIES": "medical supplies",
    "MEDICAL_ASSISTANCE": "medical help",
    "FOOD": "food",
    "SHELTER_SUPPLIES": "shelter",
    "HYGIENE": "hygiene items",
    "PHYSICAL_ASSISTANCE": "physical help",
    "TRANSPORT": "transport",
    "MONETARY": "money",
    "CLOTHING": "clothing",
    "CLEANUP": "cleanup",
}
WAITING_FULL_HOURS = 72.0
VAGUE_DESCRIPTION = 20


@dataclass(frozen=True)
class ItemInput:
    category: str
    target: float
    covered: float  # accepted, completed or donated so far
    #: the usual target for this category and unit across requests (median); None when there's nothing to compare
    usual_target: float | None


@dataclass(frozen=True)
class RequestInput:
    items: tuple[ItemInput, ...]
    hours_waiting: float
    for_organization: bool
    open_requests_same_place: int  # other open requests at the request's place
    description_length: int


@dataclass
class Assessment:
    score: float
    breakdown: dict[str, float]
    flags: list[str] = field(default_factory=list)
    explanation: str = ""


def assess(r: RequestInput) -> Assessment | None:
    """None when nothing is open to score."""
    if not r.items:
        return None
    need = max(NEED_TYPE.get(i.category, 0.5) for i in r.items)
    unmet_shares = [max(0.0, (i.target - i.covered) / i.target) if i.target > 0 else 0.0 for i in r.items]
    unmet = sum(unmet_shares) / len(unmet_shares)
    waiting = min(1.0, max(0.0, r.hours_waiting) / WAITING_FULL_HOURS) if unmet > 0 else 0.0
    ratios = [i.target / i.usual_target for i in r.items if i.usual_target]
    scale = min(1.0, max(ratios) / 2) if ratios else 0.5
    who_where = (0.5 if r.for_organization else 0.0) + 0.5 * min(r.open_requests_same_place, 4) / 4

    factors = {"needType": need, "unmet": unmet, "waiting": waiting, "scale": scale, "whoWhere": who_where}
    breakdown = {k: round(WEIGHTS[k] * f, 2) for k, f in factors.items()}
    score = round(sum(breakdown.values()), 2)
    flags = ["short description"] if r.description_length < VAGUE_DESCRIPTION else []
    return Assessment(score, breakdown, flags, _explain(score, breakdown, r, unmet))


def _explain(score: float, b: dict[str, float], r: RequestInput, unmet: float) -> str:
    top = max(r.items, key=lambda i: NEED_TYPE.get(i.category, 0.5))
    parts = [
        f"{NEED_LABEL.get(top.category, top.category.lower())} need ({b['needType']:g})",
        f"{round(unmet * 100)}% still unmet ({b['unmet']:g})",
        f"waiting {_hours(r.hours_waiting)} ({b['waiting']:g})",
        f"size against usual requests ({b['scale']:g})",
    ]
    who = []
    if r.for_organization:
        who.append("an organization's request")
    if r.open_requests_same_place:
        who.append(
            f"{r.open_requests_same_place} other open request{'s' if r.open_requests_same_place != 1 else ''} at this place"
        )
    parts.append(f"{' and '.join(who) or 'a member’s request'} ({b['whoWhere']:g})")
    return f"Urgency {score:g} of 100: " + "; ".join(parts) + "."


def _hours(h: float) -> str:
    if h < 1:
        return "under an hour"
    if h < 48:
        return f"{round(h)} hour{'s' if round(h) != 1 else ''}"
    return f"{round(h / 24)} days"

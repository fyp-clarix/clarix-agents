"""Review flags (flags-v1), 2026-12-01. Pure code; a flag asks a person to look, it never blocks or changes anything.

Duplicates: two open requests at the same place (the same location, or since 2026-12-14, when a request may sit at a
point picked on the map, within 1 km of each other) that share a category, posted within 72 hours of each other, whose
titles share at least 60% of their words (Jaccard), or that came from the same account.

Suspicious appeals: three signals, an account under 24 hours old, a target over five times the usual appeal target,
and three or more appeals by the same account within 24 hours. An unusually large target is enough on its own; the
weaker signals flag only together (a new account alone is common, and in a freshly seeded demo every account is new).
All the reasons found are listed.
"""

import math
import re
from dataclasses import dataclass

RULE_VERSION = "flags-v1"
DUPLICATE_WINDOW_HOURS = 72
TITLE_SIMILARITY = 0.6
SAME_PLACE_KM = 1.0
NEW_ACCOUNT_HOURS = 24
TARGET_FACTOR = 5
APPEALS_PER_DAY = 3

_STOP = {"a", "an", "the", "for", "of", "to", "and", "at", "in", "on", "our", "my", "from", "with"}


@dataclass(frozen=True)
class RequestFacts:
    id: str
    title: str
    submitted_by: str
    location_id: str
    categories: frozenset[str]
    created_hours: float  # hours since some fixed moment; only differences matter
    latitude: float | None = None
    longitude: float | None = None


def km_between(a: RequestFacts, b: RequestFacts) -> float | None:
    """Great-circle distance, or None when either point is unknown."""
    if None in (a.latitude, a.longitude, b.latitude, b.longitude):
        return None
    p1, p2 = math.radians(a.latitude), math.radians(b.latitude)  # type: ignore[arg-type]
    dp, dl = p2 - p1, math.radians(b.longitude - a.longitude)  # type: ignore[operator]
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def same_place(a: RequestFacts, b: RequestFacts) -> bool:
    if a.location_id == b.location_id:
        return True
    km = km_between(a, b)
    return km is not None and km <= SAME_PLACE_KM


def words(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if w not in _STOP}


def similarity(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def duplicates(requests: list[RequestFacts]) -> list[tuple[RequestFacts, RequestFacts, float, str]]:
    """Likely duplicate pairs (older first) with their title similarity and the reason."""
    found = []
    ordered = sorted(requests, key=lambda r: (r.created_hours, r.id))
    for i, a in enumerate(ordered):
        for b in ordered[i + 1 :]:
            if b.created_hours - a.created_hours > DUPLICATE_WINDOW_HOURS:
                break
            if not same_place(a, b) or not (a.categories & b.categories):
                continue
            score = round(similarity(a.title, b.title), 2)
            if score >= TITLE_SIMILARITY:
                found.append((a, b, score, "similar titles"))
            elif a.submitted_by == b.submitted_by:
                found.append((a, b, score, "same account"))
    return found


@dataclass(frozen=True)
class AppealFacts:
    id: str
    title: str
    target: float
    account_age_hours: float
    usual_target: float | None
    appeals_by_account_last_day: int


def suspicious(a: AppealFacts) -> list[str]:
    """The reasons to look at this appeal, or [] when it should not be flagged."""
    reasons = []
    large = False
    if a.account_age_hours < NEW_ACCOUNT_HOURS:
        reasons.append("posted by an account under a day old")
    if a.usual_target and a.target > TARGET_FACTOR * a.usual_target:
        large = True
        reasons.append(f"asks for {a.target:g} USDC, over {TARGET_FACTOR} times the usual {a.usual_target:g}")
    if a.appeals_by_account_last_day >= APPEALS_PER_DAY:
        reasons.append(f"{a.appeals_by_account_last_day} appeals from the same account in a day")
    return reasons if large or len(reasons) >= 2 else []

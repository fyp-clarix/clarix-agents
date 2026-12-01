"""Stock-to-item matching, rule version match-v1 (FR-06, FR-16; 2026-12-01).

Pure and deterministic. Items are served most urgent first. For each item, every declared stock row of the same
category and unit that has something left is a candidate, costed:

    cost = u · (distance / farthest candidate's distance) + (1 − u) · drain + split penalty

where u is the item's urgency (0–1) and drain is the share of that stock row this portion would use. So a critical
need leans on the nearest stock (speed), a routine need on the stock it would drain least (fairness). The cheapest
candidate is taken; if it can't cover the need, the next cheapest covers the rest (at most two owners per item).
Whatever is left is a shortage. Stock taken for one item is not offered again to the next in the same run.
"""

import math
from dataclasses import dataclass, field

RULE_VERSION = "match-v1"
MAX_OWNERS = 2
SPLIT_PENALTY = 0.1


@dataclass(frozen=True)
class Stock:
    id: str  # the stock declaration (EventStockContribution)
    owner_id: str
    owner_name: str
    name: str
    category: str
    unit: str
    remaining: float
    lat: float
    lon: float


@dataclass(frozen=True)
class Need:
    item_id: str
    request_title: str
    description: str
    category: str
    unit: str
    need: float  # still uncovered: target − active and completed portions − proposals waiting
    urgency: float  # 0–100
    lat: float
    lon: float


@dataclass
class Candidate:
    stock_id: str
    owner: str
    stock_name: str
    distance_km: float
    drain: float
    cost: float
    quantity: float
    chosen: bool = False


@dataclass
class Match:
    item: Need
    portions: list[tuple[Stock, float]] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    shortfall: float = 0.0

    @property
    def covered(self) -> float:
        return sum(q for _, q in self.portions)


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance (haversine)."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def match(needs: list[Need], stock: list[Stock]) -> list[Match]:
    left = {s.id: s.remaining for s in stock}
    results = []
    # Most urgent first; ties by item id so the order never depends on input order.
    for item in sorted(needs, key=lambda n: (-n.urgency, n.item_id)):
        results.append(_one(item, [s for s in stock if s.category == item.category and s.unit == item.unit], left))
    return results


def _one(item: Need, pool: list[Stock], left: dict[str, float]) -> Match:
    result = Match(item)
    u = max(0.0, min(1.0, item.urgency / 100))
    usable = [s for s in pool if left[s.id] > 0]
    if not usable:
        result.shortfall = item.need
        return result

    dist = {s.id: distance_km(s.lat, s.lon, item.lat, item.lon) for s in usable}
    farthest = max(dist.values()) or 1.0
    need = item.need
    taken: set[str] = set()
    for round_ in range(MAX_OWNERS):
        if need <= 0:
            break
        costed = []
        for s in usable:
            if s.id in taken:
                continue
            quantity = min(need, left[s.id])
            drain = quantity / left[s.id]
            cost = u * dist[s.id] / farthest + (1 - u) * drain + (SPLIT_PENALTY if round_ else 0.0)
            costed.append((round(cost, 6), s.id, s, quantity, drain))
        if not costed:
            break
        costed.sort(key=lambda c: (c[0], c[1]))
        if round_ == 0:
            result.candidates = [
                Candidate(s.id, s.owner_name, s.name, round(dist[s.id], 1), round(d, 3), round(c, 3), q)
                for c, _, s, q, d in costed
            ]
        _, _, best, quantity, _ = costed[0]
        taken.add(best.id)
        left[best.id] -= quantity
        need -= quantity
        result.portions.append((best, quantity))
        for c in result.candidates:
            if c.stock_id == best.id:
                c.chosen = True
    result.shortfall = max(0.0, round(need, 3))
    return result


def explain(m: Match) -> str:
    """A plain sentence for the reviewer, built from the numbers above."""
    if not m.portions:
        return f"No declared stock in this event matches {m.item.description} ({m.item.need:g} {m.item.unit} needed)."
    by_id = {c.stock_id: c for c in m.candidates}
    parts = []
    for stock, quantity in m.portions:
        c = by_id.get(stock.id)
        where = "at the same place" if c and c.distance_km < 1 else f"{c.distance_km:g} km away" if c else ""
        share = f", using {round(quantity / stock.remaining * 100)}% of that stock" if stock.remaining else ""
        parts.append(f"{quantity:g} {m.item.unit} from {stock.owner_name} ({where}{share})")
    lean = "nearby stock" if m.item.urgency >= 50 else "spreading the load"
    text = f"Proposes {' and '.join(parts)}. Urgency {m.item.urgency:g} favours {lean}."
    if m.shortfall:
        text += f" {m.shortfall:g} {m.item.unit} still has no stock."
    return text

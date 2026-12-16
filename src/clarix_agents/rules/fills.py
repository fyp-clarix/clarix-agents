"""Form drafts the copilot computes by rule, never by the model (2026-12-16). Pure and deterministic.

- **declare-v1**: which of an organization's stock rows to declare to an event, and how much. For each kind of
  goods (category and unit) the event's open items still need, less what is already declared and left in the
  event, take the organization's rows of that kind, fullest first, up to the gap.
- **stock-v1**: the category and unit of a new stock row from its name. First the organization's own row of the
  same name, then the commonest kind any organization gives that name, then rows sharing a word with it, then a
  word that names a category; the unit is that row's, or the category's first allowed unit.
"""

import re
from dataclasses import dataclass

DECLARE_RULE = "declare-v1"
STOCK_RULE = "stock-v1"
MAX_LINES = 8

_WORD = re.compile(r"[a-z]{3,}")
# Words too common in stock names to tell kinds apart.
_STOP = {"the", "and", "for", "with", "pack", "packs", "box", "boxes", "kit", "kits", "set", "sets", "family", "adult"}


@dataclass(frozen=True)
class Gap:
    category: str
    unit: str
    short: float  # still needed by open items, less what is already declared and left in the event


@dataclass(frozen=True)
class Row:
    id: str
    name: str
    category: str
    unit: str
    available: float


def gaps(needs: list[tuple[str, str, float]], declared: list[tuple[str, str, float]]) -> list[Gap]:
    """The event's gaps by kind, biggest first, from (category, unit, quantity) of open needs and declared stock."""
    short: dict[tuple[str, str], float] = {}
    for category, unit, quantity in needs:
        short[(category, unit)] = short.get((category, unit), 0.0) + quantity
    for category, unit, quantity in declared:
        if (category, unit) in short:
            short[(category, unit)] -= quantity
    found = [Gap(c, u, round(q, 3)) for (c, u), q in short.items() if q > 0]
    return sorted(found, key=lambda g: (-g.short, g.category, g.unit))


def declare_lines(event_gaps: list[Gap], inventory: list[Row]) -> list[tuple[Row, float]]:
    """(stock row, quantity to declare) for each gap this organization's stock can help close."""
    lines: list[tuple[Row, float]] = []
    for gap in event_gaps:
        left = gap.short
        rows = [r for r in inventory if r.category == gap.category and r.unit == gap.unit and r.available > 0]
        for row in sorted(rows, key=lambda r: (-r.available, r.id)):
            if left <= 0 or len(lines) >= MAX_LINES:
                break
            quantity = round(min(left, row.available), 3)
            lines.append((row, quantity))
            left -= quantity
    return lines


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in _WORD.findall(text.lower())} - _STOP


def stock_kind(
    name: str,
    own: list[Row],
    naming: list[tuple[str, str, str, int]],
    categories: list[dict],
) -> tuple[str, str] | None:
    """(category code, unit) for a stock row called ``name``, or None when nothing points to one.

    ``naming`` is (lowercase name, category, unit, rows using it) across organizations; ``categories`` is the
    lookup list (code, name, supportedType, allowedUnits), which also bounds the answer to real goods categories.
    """
    goods = {c["code"]: c for c in categories if c.get("supportedType") != "FUNDS"}
    key = " ".join(name.lower().split())
    words = _words(name)
    if not key or not goods:
        return None

    def valid(category: str, unit: str) -> bool:
        return category in goods and unit in goods[category].get("allowedUnits", [])

    for row in sorted(own, key=lambda r: r.id):
        if " ".join(row.name.lower().split()) == key and valid(row.category, row.unit):
            return row.category, row.unit
    exact = [n for n in naming if n[0] == key and valid(n[1], n[2])]
    if exact:
        _, category, unit, _ = sorted(exact, key=lambda n: (-n[3], n[1], n[2]))[0]
        return category, unit
    if words:
        # The kind most rows sharing a word with this name have; more shared words first.
        scored: dict[tuple[str, str], tuple[int, int]] = {}
        for other, category, unit, rows in naming:
            shared = len(words & _words(other))
            if shared and valid(category, unit):
                best, count = scored.get((category, unit), (0, 0))
                scored[(category, unit)] = (max(best, shared), count + rows)
        if scored:
            return sorted(scored, key=lambda k: (-scored[k][0], -scored[k][1], k))[0]
        for code in sorted(goods):
            c = goods[code]
            if words & (_words(c["name"]) | _words(code.replace("_", " "))) and c.get("allowedUnits"):
                return code, c["allowedUnits"][0]
    return None

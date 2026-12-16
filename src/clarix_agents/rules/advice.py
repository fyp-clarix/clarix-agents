"""What to advise the owner of stock about a waiting proposal, rule version advice-v1 (2026-12-16).

Pure and deterministic. The copilot only asks the question; the owner's coordinator still decides.

- **Reject** when the proposal can no longer go through: its item or request is no longer open, the item no longer
  needs that much, or the stock on hand no longer covers the quantity asked.
- **Accept** when the item is open and still needs the quantity, and the stock stays at or above zero after this
  proposal *and every other proposal waiting on the same stock*.
- **No advice** when the stock covers this proposal alone but not all the waiting ones together: which request
  comes first is the coordinator's call.
"""

from dataclasses import dataclass

RULE_VERSION = "advice-v1"


@dataclass(frozen=True)
class Proposal:
    quantity: float  # what the proposal asks of the stock
    stock_now: float  # what the declared stock has left now
    other_waiting: float  # what other waiting proposals ask of the same stock
    item_open: bool  # the item and its request are both open
    item_need: float  # what the item still needs: target − active and completed portions
    urgency: float | None = None  # the request's urgency, None when not scored yet


@dataclass(frozen=True)
class Advice:
    accept: bool
    reason: str  # one plain sentence, shown to the user
    stock_after: float  # stock left after this proposal and every other waiting one
    rule_version: str = RULE_VERSION


def advise(p: Proposal) -> Advice | None:
    after = round(p.stock_now - p.quantity - p.other_waiting, 3)
    if not p.item_open:
        return Advice(False, "The item is no longer open.", after)
    if p.item_need <= 0:
        return Advice(False, "The item is already covered.", after)
    if p.quantity > p.item_need:
        return Advice(False, f"The item now needs only {p.item_need:g}.", after)
    if p.quantity > p.stock_now:
        return Advice(False, f"Your stock has only {p.stock_now:g} left.", after)
    if after < 0:
        return None
    if p.other_waiting:
        return Advice(True, "Your stock covers this and the other waiting proposals.", after)
    return Advice(True, "Your stock covers it and the item still needs it.", after)

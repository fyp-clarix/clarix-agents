"""Picks the one nudge to offer (2026-12-16). Deterministic: the same candidates always give the same order.

Order, most pressing first:
1. something waiting on the user to decide (a proposal for their stock, their own volunteer offer, an invitation);
2. the user's own action that unblocks a high-urgency request (commit, propose, offer volunteers);
3. filling the form or dialog they have open;
4. the same own actions on requests that are not high-urgency;
5. things the browser does alone (open a page or a dialog).

With a request on screen (a ``request`` entity in the page context), a candidate about another request of the
event waits behind every candidate that is about the request on screen or about no request at all: another
request's is offered only when nothing else is. This comes before the tiers.

Within a tier: what a live change just named first, then the more urgent, then a fixed order of kinds, then id.
After the user accepts a nudge ("done"), more of the same kind waits behind other own actions, so the natural
next step (offer volunteers for the mission just made) comes before the next item of the same kind.
A key the user dismissed this session is never offered.
"""

from .base import OWN, Candidate, Signal

KINDS = (
    "decide-proposal",
    "answer-volunteer-offer",
    "join-event",
    "commit-own-stock",
    "propose-allocation",
    "offer-volunteers",
    "offer-more-volunteers",
    "fill-allocation",
    "fill-declare-stock",
    "fill-request-items",
    "fill-stock",
    "open-duplicate-request",
    "mark-delivered",
    "invite-for-shortage",
    "open-urgent-request",
    "review-application",
)
_ORDER = {kind: n for n, kind in enumerate(KINDS)}


def _tier(c: Candidate, signal: Signal) -> float:
    if signal.trigger == "done" and signal.done_kind == c.kind:
        return max(c.tier, OWN) + 0.5
    return float(c.tier)


def order(candidates: list[Candidate], signal: Signal) -> list[Candidate]:
    """Every candidate the user may be offered, best first; one per key."""
    live = signal.live[1] if signal.trigger == "live" and signal.live else None
    on_screen = signal.entity("request")
    seen: set[str] = set()
    ranked = []
    for c in sorted(
        (c for c in candidates if c.kind in _ORDER and c.key not in signal.muted),
        key=lambda c: (
            bool(on_screen and c.request and c.request != on_screen),
            _tier(c, signal),
            c.subject != live,
            -c.urgency,
            _ORDER[c.kind],
            c.subject,
        ),
    ):
        if c.key not in seen:
            seen.add(c.key)
            ranked.append(c)
    return ranked


def pick(candidates: list[Candidate], signal: Signal) -> Candidate | None:
    ranked = order(candidates, signal)
    return ranked[0] if ranked else None

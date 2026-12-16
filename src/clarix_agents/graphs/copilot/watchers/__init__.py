"""Sirius's watchers (2026-12-16): from a signal that the screen changed, at most one short nudge.

``nudge_for`` identifies nothing and decides nothing on its own: the pure watchers below each look at the same
loaded data and return candidates, ``rank`` picks one, and for a server nudge the chosen candidate's calls are
built by the copilot's own write tools (``prepare``), so a nudge can only do what a chat card could, validated
the same way. No model is involved anywhere in this package.
"""

import logging
from collections.abc import Callable
from typing import Any

from ....backend import Backend, BackendError
from ....tools.base import Ctx, Me, ToolInputError, WriteTool
from ..specialists import tool_named
from . import admin, allocation, events, forms, missions, proposals, rank
from .base import ACCEPT_MAX, ASK_MAX, FIELDS_MAX, LABEL_MAX, VALUE_MAX, Candidate, Data, Signal, clip
from .loaders import load

log = logging.getLogger("clarix.nudges")

Watcher = Callable[[Me, Signal, Data], list[Candidate]]

WATCHERS: tuple[Watcher, ...] = (
    allocation.commit_own_stock,
    allocation.propose_allocation,
    proposals.decide_proposal,
    missions.offer_volunteers,  # offer-volunteers and offer-more-volunteers
    missions.answer_volunteer_offer,
    events.join_event,
    forms.fill_request_items,
    allocation.fill_allocation,
    events.fill_declare_stock,
    forms.fill_stock,
    forms.open_duplicate_request,
    allocation.invite_for_shortage,
    missions.mark_delivered,
    admin.open_urgent_request,
    admin.review_application,
)

# How many ranked candidates to try when the best one's calls don't pass the tools' own checks.
MAX_TRIES = 3


class CachedReads:
    """The backend for one signal: a read asked for twice is fetched once. It can only read."""

    def __init__(self, backend: Backend):
        self._backend = backend
        self._seen: dict[tuple[str, tuple[tuple[str, Any], ...]], Any] = {}

    async def get(self, path: str, **params: Any) -> Any:
        key = (path, tuple(sorted(params.items())))
        if key not in self._seen:
            self._seen[key] = await self._backend.get(path, **params)
        return self._seen[key]


def candidates(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    found: list[Candidate] = []
    for watcher in WATCHERS:
        found.extend(watcher(me, signal, data))
    return found


async def nudge_for(me: Me, signal: Signal, backend: Backend, data: Data | None = None) -> dict[str, Any] | None:
    """The nudge to offer for this signal (an AgentNudge), or None to stay quiet."""
    data = data or await load(me, signal)
    ctx = Ctx(backend=CachedReads(backend), me=me, thread_id="")  # type: ignore[arg-type]
    for candidate in rank.order(candidates(me, signal, data), signal)[:MAX_TRIES]:
        nudge = await to_wire(candidate, ctx)
        if nudge:
            return nudge
    return None


async def to_wire(c: Candidate, ctx: Ctx) -> dict[str, Any] | None:
    """The candidate as the backend takes it; None when one of its calls would not pass the tool's checks."""
    if c.intents:
        actions = []
        for intent in c.intents:
            tool = tool_named(intent.tool)
            if not isinstance(tool, WriteTool) or not tool.allowed(ctx.me):
                return None
            try:
                prepared = await tool.prepare(ctx, tool.args.model_validate(intent.args))
            except (ToolInputError, BackendError, ValueError, LookupError, TypeError) as error:
                log.info("Nudge %s dropped: %s", c.kind, type(error).__name__)
                return None
            actions.append(
                {
                    "tool": tool.name,
                    "method": prepared.method,
                    "path": prepared.path,
                    "body": prepared.body,
                    "title": clip(prepared.title, VALUE_MAX),
                    "fields": _fields([(label, c.names.get(value, value)) for label, value in prepared.fields]),
                }
            )
        proposal: dict[str, Any] = {"type": "server", "actions": actions, "recheck": c.recheck}
    elif c.fill:
        proposal = {"type": "fill", "form": c.fill}
    elif c.screen:
        proposal = {"type": "screen", "action": c.screen}
    else:
        return None
    nudge: dict[str, Any] = {
        "kind": c.kind,
        "key": c.key,
        "ask": clip(c.ask, ASK_MAX),
        "accept": clip(c.accept, ACCEPT_MAX),
        "fields": _fields(c.fields),
        "proposal": proposal,
    }
    if c.warning:
        nudge["warning"] = clip(c.warning, VALUE_MAX)
    return nudge


def _fields(rows: list[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"label": clip(label, LABEL_MAX), "value": clip(value, VALUE_MAX)} for label, value in rows[:FIELDS_MAX]]

"""Which background agent runs on what (2026-12-01; trimmed 2026-12-16).

Nothing here scans everything on a timer any more, and allocation and volunteer matches are no longer worked out
in the background: they are computed when someone looks (the copilot's watchers) or asks (/v1/matches), so they
are never stale when shown. What still runs:

- ``request`` changed → triage it (priority 0), and re-check review flags (duplicates, suspicious appeals).
- ``mission`` changed (completed) → the delivery evidence review, which flags suspicious proof (2026-12-14).
- ``request``, ``participation``, ``assignment``, ``mission`` or ``event`` changed → brief that event again, last,
  so the briefing reads what the others just wrote. Unchanged facts write nothing and call no model.
- After any change at all → ask the backend to re-check its pending suggestions (its stale sweep), once per burst.
- On a plain hourly timer → the stalled-mission follow-up (reminders the backend sends at most daily).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from ..backend import Backend, as_service
from ..data import queries
from ..graphs.background.briefing import brief
from ..graphs.background.evidence import review_evidence
from ..graphs.background.flags import raise_flags
from ..graphs.background.missions import follow_up
from ..graphs.background.triage import triage
from .dispatcher import ANY, DEBOUNCE_SECONDS, FOLLOW_UP_SECONDS, Dispatcher, Job

log = logging.getLogger("clarix.orchestrator")

FIRST_FOLLOW_UP_SECONDS = 60.0
ALL = "all"
RECHECK_PATH = "/internal/agent/recommendations/sweep"


async def _same(event_id: str) -> str | None:
    return event_id


# What changed → the event to brief again.
_TO_EVENT: dict[str, Callable[[str], Awaitable[str | None]]] = {
    "request": queries.request_event,
    "participation": queries.participation_event,
    "assignment": queries.assignment_event,
    "mission": queries.mission_event,
    "event": _same,
}
# Agents that look at everything of their kind at once: any message of these kinds starts one (debounced) run.
_TO_GLOBAL = {"mission": ("evidence",), "request": ("flags",)}


def _with_backend(work: Callable[[Backend, Job], Awaitable[object]]) -> Callable[[Job], Awaitable[None]]:
    async def run(job: Job) -> None:
        backend = as_service()
        try:
            await work(backend, job)
        finally:
            await backend.aclose()

    return run


def register(dispatcher: Dispatcher) -> None:
    async def to_event(job: Job) -> None:
        event_id = await _TO_EVENT[job.subject](job.subject_id)
        if event_id:  # an appeal has no event and no briefing
            dispatcher.schedule(Job("briefing", "event", event_id), delay=DEBOUNCE_SECONDS + 5)

    async def to_global(job: Job) -> None:
        for agent in _TO_GLOBAL[job.subject]:
            dispatcher.schedule(Job(agent, ALL, ALL), delay=DEBOUNCE_SECONDS + 2)

    async def to_recheck(_job: Job) -> None:
        # One run however many things changed in the burst, after the agents above have written.
        dispatcher.schedule(Job("recheck", ALL, ALL), delay=DEBOUNCE_SECONDS + 4)

    dispatcher.register(
        "triage", _with_backend(lambda b, j: triage(b, j.subject_id)), resources=["request"], priority=0
    )
    dispatcher.register("to-event", to_event, resources=list(_TO_EVENT), priority=0)
    dispatcher.register("to-global", to_global, resources=list(_TO_GLOBAL), priority=0)
    dispatcher.register("to-recheck", to_recheck, resources=[ANY], priority=0)
    dispatcher.register("flags", _with_backend(lambda b, j: raise_flags(b)), resources=[], priority=2)
    dispatcher.register("evidence", _with_backend(lambda b, j: review_evidence(b)), resources=[], priority=2)
    dispatcher.register("briefing", _with_backend(lambda b, j: brief(b, j.subject_id)), resources=[], priority=3)
    dispatcher.register("recheck", _with_backend(lambda b, j: b.post(RECHECK_PATH)), resources=[], priority=4)


async def follow_up_timer() -> None:
    """Stalled-mission reminders: first shortly after start-up, then every hour. Nothing else runs on a timer."""
    await asyncio.sleep(FIRST_FOLLOW_UP_SECONDS)
    while True:
        backend = as_service()
        try:
            await follow_up(backend)
        except Exception as error:  # noqa: BLE001 - try again next hour rather than stop
            log.warning("Follow-up failed: %s", type(error).__name__)
        finally:
            await backend.aclose()
        await asyncio.sleep(FOLLOW_UP_SECONDS)

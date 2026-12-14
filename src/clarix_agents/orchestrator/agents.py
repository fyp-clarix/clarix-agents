"""Which background agent runs on what (2026-12-01, phases 3 and 4).

- ``request`` changed → triage it (priority 0), and re-check review flags (duplicates, suspicious appeals).
- ``request``, ``participation`` or ``assignment`` changed → allocation for its event (priority 1, so it runs after
  triage and sees fresh urgency). An ``event`` message (stock declared, status changed) goes straight to allocation.
- ``mission`` changed (created, offered, answered) → volunteer suggestions; and (completed) → the delivery evidence
  review, which flags suspicious proof to the requester and the lead (2026-12-14).
- A sweep shortly after start-up and then hourly re-scores open requests (waiting time grows), re-runs allocation,
  volunteer suggestions and flags, sends stalled-mission reminders, and briefs every active event last. Unchanged
  inputs write nothing, so a sweep is cheap; the only model call is a briefing whose facts changed.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from ..backend import Backend, as_service
from ..data import queries
from ..graphs.background.allocation import allocate
from ..graphs.background.briefing import brief
from ..graphs.background.evidence import review_evidence
from ..graphs.background.flags import raise_flags
from ..graphs.background.missions import follow_up, suggest_volunteers
from ..graphs.background.triage import triage
from .dispatcher import DEBOUNCE_SECONDS, SWEEP_SECONDS, Dispatcher, Job

log = logging.getLogger("clarix.orchestrator")

FIRST_SWEEP_SECONDS = 15.0
ALL = "all"

_TO_EVENT = {
    "request": queries.request_event,
    "participation": queries.participation_event,
    "assignment": queries.assignment_event,
}
# Agents that look at everything at once: any message of these kinds starts one (debounced) run.
_TO_GLOBAL = {"mission": ("volunteers", "evidence"), "request": ("flags",)}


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
        if event_id:  # an appeal has no event and no allocation
            dispatcher.schedule(Job("allocation", "event", event_id), delay=DEBOUNCE_SECONDS + 1)

    async def to_global(job: Job) -> None:
        for agent in _TO_GLOBAL[job.subject]:
            dispatcher.schedule(Job(agent, ALL, ALL), delay=DEBOUNCE_SECONDS + 2)

    dispatcher.register(
        "triage", _with_backend(lambda b, j: triage(b, j.subject_id)), resources=["request"], priority=0
    )
    dispatcher.register("to-event", to_event, resources=list(_TO_EVENT), priority=0)
    dispatcher.register("to-global", to_global, resources=list(_TO_GLOBAL), priority=0)
    dispatcher.register(
        "allocation", _with_backend(lambda b, j: allocate(b, j.subject_id)), resources=["event"], priority=1
    )
    dispatcher.register("volunteers", _with_backend(lambda b, j: suggest_volunteers(b)), resources=[], priority=2)
    dispatcher.register("flags", _with_backend(lambda b, j: raise_flags(b)), resources=[], priority=2)
    dispatcher.register("evidence", _with_backend(lambda b, j: review_evidence(b)), resources=[], priority=2)
    dispatcher.register("follow-up", _with_backend(lambda b, j: follow_up(b)), resources=[], priority=2)
    dispatcher.register("briefing", _with_backend(lambda b, j: brief(b, j.subject_id)), resources=[], priority=3)


async def sweep(dispatcher: Dispatcher) -> None:
    """Re-checks everything open: first shortly after start-up, then every hour."""
    await asyncio.sleep(FIRST_SWEEP_SECONDS)
    while True:
        try:
            for request_id in await queries.open_request_ids():
                dispatcher.schedule(Job("triage", "request", request_id), delay=0)
            events = await queries.active_event_ids()
            for event_id in events:
                dispatcher.schedule(Job("allocation", "event", event_id), delay=DEBOUNCE_SECONDS * 2)
            for agent in ("volunteers", "flags", "evidence", "follow-up"):
                dispatcher.schedule(Job(agent, ALL, ALL), delay=DEBOUNCE_SECONDS * 3)
            # Last: a briefing reads the urgency, suggestions and missions the others just wrote.
            for event_id in events:
                dispatcher.schedule(Job("briefing", "event", event_id), delay=DEBOUNCE_SECONDS * 6)
            log.info("Sweep scheduled")
        except Exception as error:  # noqa: BLE001 - try again next hour rather than stop sweeping
            log.warning("Sweep failed: %s", type(error).__name__)
        await asyncio.sleep(SWEEP_SECONDS)

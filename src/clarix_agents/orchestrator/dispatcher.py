"""The background orchestrator: deterministic code, not an LLM (2026-12-01).

It listens to the backend's ``clarix:live`` Redis channel, maps what changed to the agents that care, merges
bursts (ten requests filed at once become one briefing) and keeps the order (triage before the briefing, so it
reads fresh urgency). It runs nothing on a timer (2026-12-16); agents register handlers (see agents.py).
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from redis.asyncio import Redis

log = logging.getLogger("clarix.orchestrator")

CHANNEL = "clarix:live"
DEBOUNCE_SECONDS = 5.0
FOLLOW_UP_SECONDS = 3600.0
#: A route for every message, whatever changed.
ANY = "*"


@dataclass(frozen=True)
class Job:
    """One unit of agent work: which agent, on what (for example ("allocation", "event", <id>))."""

    agent: str
    subject: str
    subject_id: str


Handler = Callable[[Job], Awaitable[None]]


@dataclass
class Dispatcher:
    """Routes live messages to jobs, debounced and ordered by agent priority."""

    # resource name from the backend's LiveMessage → agents to run for it
    routes: dict[str, list[str]] = field(default_factory=dict)
    handlers: dict[str, Handler] = field(default_factory=dict)
    # lower runs first: triage (0) before flags and evidence (2) before the briefing (3) and the stale re-check (4)
    priority: dict[str, int] = field(default_factory=dict)
    _pending: dict[Job, asyncio.TimerHandle] = field(default_factory=dict)
    _running: set[Job] = field(default_factory=set)

    def register(self, agent: str, handler: Handler, *, resources: list[str], priority: int) -> None:
        self.handlers[agent] = handler
        self.priority[agent] = priority
        for resource in resources:
            self.routes.setdefault(resource, []).append(agent)

    def on_message(self, message: dict) -> None:
        resource, subject_id = message.get("resource"), message.get("id")
        if not resource or not subject_id:
            return
        for agent in sorted(self.routes.get(resource, []), key=lambda a: self.priority[a]):
            self.schedule(Job(agent, resource, subject_id), delay=DEBOUNCE_SECONDS + self.priority[agent])
        # Agents that care that something changed, not what: one job however many messages arrive.
        for agent in self.routes.get(ANY, []):
            self.schedule(Job(agent, ANY, ANY), delay=DEBOUNCE_SECONDS + self.priority[agent])

    def schedule(self, job: Job, delay: float) -> None:
        """Runs the job after `delay`; a second trigger before then restarts the wait instead of queueing twice."""
        loop = asyncio.get_running_loop()
        if job in self._pending:
            self._pending[job].cancel()
        self._pending[job] = loop.call_later(delay, lambda: asyncio.ensure_future(self._run(job)))

    async def _run(self, job: Job) -> None:
        self._pending.pop(job, None)
        if job in self._running:  # already running: try again once it finishes
            self.schedule(job, DEBOUNCE_SECONDS)
            return
        self._running.add(job)
        try:
            await self.handlers[job.agent](job)
        except Exception:
            log.exception("Agent %s failed on %s %s", job.agent, job.subject, job.subject_id)
        finally:
            self._running.discard(job)


dispatcher = Dispatcher()


async def listen(redis_url: str) -> None:
    """Subscribes to clarix:live until cancelled; reconnects after a dropped connection."""
    while True:
        redis = Redis.from_url(redis_url)
        try:
            async with redis.pubsub() as pubsub:
                await pubsub.subscribe(CHANNEL)
                log.info("Listening to %s", CHANNEL)
                async for raw in pubsub.listen():
                    if raw.get("type") != "message":
                        continue
                    try:
                        messages = json.loads(raw["data"])
                    except (ValueError, TypeError):
                        continue
                    for message in messages if isinstance(messages, list) else []:
                        dispatcher.on_message(message)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - keep listening through Redis outages
            log.warning("Redis listener stopped (%s); retrying in 5 s", type(error).__name__)
            await asyncio.sleep(5)
        finally:
            await redis.aclose()

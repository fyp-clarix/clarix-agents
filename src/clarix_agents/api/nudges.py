"""Sirius's proactive side (2026-12-16), called only by the backend like /v1/turns.

- ``POST /v1/nudges``: a signal that the user's screen changed → at most one nudge, decided by rules alone.
- ``POST /v1/nudges/execute``: the user approved a server nudge → re-check, then make exactly those calls.
- ``POST /v1/nudges/fill``: the user approved a fill nudge → the values for that form.
- ``POST /v1/matches``: the Suggestions page asked for fresh allocation and volunteer matches.

A nudge is never stored here and nothing changes without the user's tap: the backend keeps the nudge, turns its
actions into confirmed PendingActions when the user accepts, and sends them back to ``execute``.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, Header, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..backend import Backend, BackendError, as_service, as_user
from ..data import queries
from ..graphs.background.allocation import allocate
from ..graphs.background.missions import suggest_volunteers
from ..graphs.copilot import fills
from ..graphs.copilot.watchers import nudge_for
from ..graphs.copilot.watchers.base import Signal as ParsedSignal
from ..graphs.copilot.watchers.base import is_id
from ..graphs.copilot.watchers.recheck import recheck
from ..tools.base import Me, run_confirmed
from ..tools.suggestions import reviewer
from .turns import PageContext, _require_backend, _sse

log = logging.getLogger("clarix.nudges")
router = APIRouter()

#: A signal must never hold the page up: past this the browser simply hears "nothing to offer".
NUDGE_SECONDS = 3.0


class FormContext(BaseModel):
    name: str
    fields: list[str] = []
    filled: list[str] = []


class SignalPage(PageContext):
    dialog: str | None = None
    form: FormContext | None = None


class Live(BaseModel):
    resource: str
    id: str


class Signal(BaseModel):
    trigger: Literal["view", "dialog", "form", "live", "done"]
    pageContext: SignalPage | None = None
    live: Live | None = None
    doneKind: str | None = None
    muted: list[str] = []


class Caller(BaseModel):
    accountId: str
    platformRole: str
    delegatedToken: str


class NudgeRequest(Caller):
    signal: Signal


class Action(BaseModel):
    id: str
    method: str
    path: str
    body: dict[str, Any] | None = None


class ExecuteRequest(Caller):
    threadId: str
    kind: str
    actions: list[Action] = Field(min_length=1, max_length=20)  # the backend stores at most 20 steps a nudge
    recheck: dict[str, Any] = {}


class FillForm(BaseModel):
    name: str
    fields: list[str] = []
    values: dict[str, Any] = {}


class FillRequest(Caller):
    kind: str
    form: FillForm
    pageContext: SignalPage | None = None


class MatchesRequest(Caller):
    eventId: str | None = None


async def identify(backend: Backend) -> Me:
    """Who the delegated token acts for, read as the copilot reads it (never trusted from the request body)."""
    return Me.from_api(await backend.get("/auth/me"))


@router.post("/v1/nudges")
async def nudge(body: NudgeRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _require_backend(authorization)
    backend = as_user(body.delegatedToken)
    signal = ParsedSignal.from_wire(body.signal.model_dump())

    async def decide() -> dict[str, Any] | None:
        return await nudge_for(await identify(backend), signal, backend)

    try:
        found = await asyncio.wait_for(decide(), NUDGE_SECONDS)
    except TimeoutError:
        log.warning("No nudge: the watchers took over %s s on %s", NUDGE_SECONDS, signal.trigger)
        found = None
    except Exception as error:  # noqa: BLE001 - a nudge is optional; the page must never wait on a failure
        log.warning("No nudge: %s", type(error).__name__)
        found = None
    finally:
        await backend.aclose()
    # Belt and braces: whatever happened above, a dismissed key never goes out.
    if found and found["key"] in signal.muted:
        found = None
    return {"nudge": found}


def _progress(kind: str, count: int) -> str:
    many = count != 1
    return {
        "commit-own-stock": "Committing your stock…",
        "propose-allocation": f"Sending {count} proposals…" if many else "Sending the proposal…",
        "decide-proposal": "Recording your decision…",
        "offer-volunteers": f"Sending {count} offers…" if many else "Sending the offer…",
        "offer-more-volunteers": f"Sending {count} offers…" if many else "Sending the offer…",
        "answer-volunteer-offer": "Accepting the mission…",
        "join-event": "Accepting the invitation…",
    }.get(kind, "Working on it…")


def _done(kind: str, me: Me, note: dict[str, Any], results: list[Any]) -> dict[str, Any]:
    """What to tell the user, with where to go next. Mission ids come from the API's own answers."""
    made = next((r["missionId"] for r in results if isinstance(r, dict) and is_id(r.get("missionId"))), None)
    mission = [{"label": "Open mission", "href": f"/missions/{made}"}] if made else []
    count = len(results)
    links: list[dict[str, str]] = []
    if kind == "commit-own-stock":
        text, links = ("Committed. Mission ready." if made else "Committed."), mission
    elif kind == "propose-allocation":
        text = (
            f"Sent {count} proposals. Each owner decides next."
            if count != 1
            else "Proposal sent. The owner decides next."
        )
    elif kind == "decide-proposal":
        accepted = bool(note.get("accept"))
        text = ("Accepted. Mission ready." if made else "Accepted.") if accepted else "Rejected."
        links = mission if accepted else []
    elif kind in ("offer-volunteers", "offer-more-volunteers"):
        text = f"Offered to {count} volunteers." if count != 1 else "Offer sent."
        if is_id(note.get("missionId")):
            links = [{"label": "Open mission", "href": f"/missions/{note['missionId']}"}]
    elif kind == "answer-volunteer-offer":
        text = "You're on the mission."
        if is_id(note.get("missionId")):
            links = [{"label": "Open mission", "href": f"/missions/{note['missionId']}"}]
    elif kind == "join-event":
        text = "You've joined the event."
        if me.org_id and is_id(note.get("eventId")):
            links = [{"label": "Open event", "href": f"/organizations/{me.org_id}/workspace/events/{note['eventId']}"}]
    else:
        text = "Done."
    return {"text": text, "links": links, "kind": kind}


@router.post("/v1/nudges/execute")
async def execute(body: ExecuteRequest, authorization: str | None = Header(default=None)) -> StreamingResponse:
    _require_backend(authorization)

    async def stream() -> AsyncIterator[str]:
        backend = as_user(body.delegatedToken)
        try:
            yield _sse("progress", {"text": "Checking nothing changed…"})
            me = await identify(backend)
            problem = await recheck(me, body.recheck)
            if problem:
                yield _sse("error", {"message": problem})
                return
            yield _sse("progress", {"text": _progress(body.kind, len(body.actions))})
            results: list[Any] = []
            for action in body.actions:
                # Exactly as given: the backend bound the action to this method, path and body.
                ok, result = await run_confirmed(backend, action.id, action.method, action.path, action.body)
                if not ok:
                    sent = f"{len(results)} of {len(body.actions)} went through, then it stopped: " if results else ""
                    yield _sse("error", {"message": f"{sent}{result}"})
                    return
                results.append(result)
            yield _sse("done", _done(body.kind, me, body.recheck, results))
        except BackendError as error:
            log.warning("Backend refused a nudge: %s", error.status)
            yield _sse("error", {"message": "That didn't go through. Please try again."})
        except Exception:
            log.exception("Running a nudge failed")
            yield _sse("error", {"message": "Something went wrong on my side. Nothing more was sent."})
        finally:
            await backend.aclose()

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"cache-control": "no-store, no-transform"}
    )


@router.post("/v1/nudges/fill")
async def fill(body: FillRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _require_backend(authorization)
    backend = as_user(body.delegatedToken)
    try:
        me = await identify(backend)
        page = body.pageContext.model_dump() if body.pageContext else None
        return await fills.fill(me, body.kind, body.form.model_dump(), page, backend)
    except Exception as error:  # noqa: BLE001 - the form works without a draft
        log.warning("No fill: %s", type(error).__name__)
        return {"values": {}, "note": "I couldn't fill this in. Please fill it in yourself."}
    finally:
        await backend.aclose()


async def refresh_matches(me: Me, event_id: str | None, service: Backend) -> dict[str, int]:
    """Allocation matches for the active events the caller's organization leads and volunteer matches for its
    own open missions there (or just the one event), recorded quietly. Returns what was written."""
    done = {"allocation": 0, "volunteers": 0}
    if not me.org_id or not reviewer(me):
        return done
    events = [e for e in await queries.org_active_events(me.org_id) if event_id in (None, e["id"])]
    for event in events:
        if event["role"] == "LEAD":
            counts = await allocate(service, event["id"], announce=False)
            done["allocation"] += counts["matched"] + counts["shortages"]
        done["volunteers"] += await suggest_volunteers(service, org_id=me.org_id, event_id=event["id"], announce=False)
    return done


@router.post("/v1/matches", status_code=204)
async def matches(body: MatchesRequest, authorization: str | None = Header(default=None)) -> Response:
    _require_backend(authorization)
    user, service = as_user(body.delegatedToken), as_service()
    try:
        done = await refresh_matches(await identify(user), body.eventId, service)
        log.info("Matches refreshed: %s", done)
    finally:
        await user.aclose()
        await service.aclose()
    return Response(status_code=204)

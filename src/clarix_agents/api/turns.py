"""POST /v1/turns: one copilot turn, called only by the backend, answered as server-sent events."""

import hmac
import json
import logging
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..backend import BackendError, as_user
from ..config import settings
from ..graphs.copilot.graph import TurnContext, run_turn
from ..models import BUSY_MESSAGE, is_rate_limited

log = logging.getLogger("clarix.turns")
router = APIRouter()


class ActionAnswer(BaseModel):
    id: str
    decision: Literal["confirm", "cancel"]


class PageEntity(BaseModel):
    kind: Literal["event", "request", "mission", "organization", "appeal"]
    id: str
    label: str


class PageContext(BaseModel):
    """The page the user is on (2026-12-14), checked by the backend. A pointer only: tools still read as the user."""

    path: str
    view: str | None = None
    entities: list[PageEntity] = []


class Turn(BaseModel):
    threadId: str
    accountId: str
    platformRole: str
    message: str | None = None
    action: ActionAnswer | None = None
    pageContext: PageContext | None = None
    delegatedToken: str


def _require_backend(authorization: str | None) -> None:
    expected = f"Service {settings().agent_service_token.get_secret_value()}"
    if not authorization or not hmac.compare_digest(authorization.encode(), expected.encode()):
        raise HTTPException(status_code=401)


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/v1/turns")
async def turn(body: Turn, authorization: str | None = Header(default=None)) -> StreamingResponse:
    _require_backend(authorization)
    page = body.pageContext.model_dump() if body.pageContext else None
    context = TurnContext(body.threadId, body.accountId, body.platformRole, body.delegatedToken, page)

    async def stream() -> AsyncIterator[str]:
        backend = as_user(body.delegatedToken)
        try:
            # Progress notes stream alongside the reply; a turn is never cancelled (2026-12-01).
            yield _sse("progress", {"text": "Reading the conversation…"})
            # The backend already stored the user's side of this turn, so the history ends with it.
            history = (await backend.get(f"/copilot/threads/{body.threadId}/messages"))["items"]
            answer = body.action.model_dump() if body.action else None
            async for event, data in run_turn(history, context, backend, answer):
                yield _sse(event, data)
        except BackendError as error:
            log.warning("Backend refused the copilot: %s", error)
            yield _sse("error", {"message": "The copilot couldn't read this conversation."})
            yield _sse("final", {"content": "Sorry, something went wrong on my side. Please try again.", "parts": []})
        except Exception as error:
            if is_rate_limited(error):
                log.warning("The model provider is rate limiting the copilot")
                yield _sse("error", {"message": "The copilot is busy."})
                yield _sse("final", {"content": BUSY_MESSAGE, "parts": []})
            else:
                log.exception("Copilot turn failed")
                yield _sse("error", {"message": "The copilot hit an error."})
                yield _sse(
                    "final", {"content": "Sorry, something went wrong on my side. Please try again.", "parts": []}
                )
        finally:
            await backend.aclose()

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"cache-control": "no-store"})

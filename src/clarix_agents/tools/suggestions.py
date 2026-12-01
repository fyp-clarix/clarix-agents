"""Agent suggestions and urgency in the copilot (2026-12-01).

- Urgency: read an event's scores; a card to override one (the event lead's lead coordinators; the admin for appeals).
- Suggestions: "suggest allocations" runs match-v1 for the event now and records CHAT recommendations through the
  API, shown in chat as recommendation cards; pending suggestions can be listed; deciding one is a confirm card.
"""

from typing import Any

from pydantic import BaseModel, Field

from ..backend import BackendError
from ..graphs.background.allocation import suggestions as compute_suggestions
from .base import Ctx, Me, Prepared, ReadTool, ToolInputError, WriteTool

MAX_CARDS = 6


def lead_or_admin(me: Me) -> bool:
    return me.has("LEAD_COORDINATOR") or me.is_admin


def reviewer(me: Me) -> bool:
    return me.has("ORG_ADMIN", "LEAD_COORDINATOR", "COORDINATOR") or me.is_admin


class EventId(BaseModel):
    event_id: str


class Pending(BaseModel):
    event_id: str | None = Field(None, description="Only this event's suggestions; leave out for all")


class Override(BaseModel):
    request_id: str = Field(description="From list_event_urgency")
    score: float | None = Field(None, ge=0, le=100, description="The urgency to use instead of the agent's, 0–100")
    reason: str | None = Field(None, description="Why; kept with the score")
    clear: bool = Field(False, description="True to remove an override so the agent's score applies again")


class Decide(BaseModel):
    recommendation_id: str = Field(description="From list_suggestions or suggest_allocation")
    approve: bool
    reason: str = Field(description="Why; kept with the decision")


def card_part(r: dict[str, Any]) -> dict[str, Any]:
    """A suggestion as a chat card: what it proposes and why (FR-15), decided with decide_suggestion or the buttons."""
    return {
        "type": "recommendation",
        "recommendationId": r["id"],
        "recommendationType": r["type"],
        "status": r["status"],
        "explanation": r["explanation"],
        "proposedAction": r["proposedAction"],
        "scoreBreakdown": r.get("scoreBreakdown"),
        "eventId": r.get("eventId"),
        "itemId": r.get("itemId"),
    }


async def _urgency(ctx: Ctx, a: EventId) -> Any:
    return await ctx.backend.get(f"/events/{a.event_id}/urgency")


async def _override(ctx: Ctx, a: Override) -> Prepared:
    if a.clear:
        return Prepared(
            "DELETE",
            f"/requests/{a.request_id}/urgency/override",
            None,
            "Use the agent's urgency again",
            [("Request", a.request_id)],
            progress="Clearing the override…",
        )
    if a.score is None or not a.reason:
        raise ToolInputError("Give the urgency to use (0 to 100) and the reason")
    return Prepared(
        "POST",
        f"/requests/{a.request_id}/urgency/override",
        {"score": round(a.score, 2), "reason": a.reason},
        "Set a request's urgency",
        [("Request", a.request_id), ("Urgency", f"{a.score:g} of 100"), ("Reason", a.reason)],
        warning="This replaces the agent's score until you clear it; allocation follows it.",
        progress="Saving the urgency…",
    )


async def _suggest(ctx: Ctx, a: EventId) -> Any:
    # Reading the event as the user first: only someone taking part gets past this.
    detail = await ctx.backend.get(f"/events/{a.event_id}")
    planned = await compute_suggestions(a.event_id)
    if not planned:
        return {"event": detail["event"]["title"], "suggestions": [], "note": "Nothing open to allocate right now."}
    made = []
    for payload in planned:
        try:
            made.append(await ctx.backend.post("/recommendations", payload))
        except BackendError as error:
            raise ToolInputError(
                f"Only the event lead's lead coordinators can ask for these ({error.message})"
            ) from error
    for r in made[:MAX_CARDS]:
        ctx.parts.append(card_part(r))
    return {
        "event": detail["event"]["title"],
        "shownAsCards": min(len(made), MAX_CARDS),
        "suggestions": [{"id": r["id"], "type": r["type"], "explanation": r["explanation"]} for r in made],
    }


async def _pending(ctx: Ctx, a: Pending) -> Any:
    listed = await ctx.backend.get(
        "/recommendations", status="PENDING", limit=20, **({"eventId": a.event_id} if a.event_id else {})
    )
    for r in listed["items"][:MAX_CARDS]:
        ctx.parts.append(card_part(r))
    return {
        "total": listed["total"],
        "items": [{"id": r["id"], "type": r["type"], "explanation": r["explanation"]} for r in listed["items"]],
    }


async def _decide(ctx: Ctx, a: Decide) -> Prepared:
    r = await ctx.backend.get(f"/recommendations/{a.recommendation_id}")
    if r["status"] != "PENDING":
        raise ToolInputError(f"This suggestion is already {r['status'].lower()}")
    acknowledge = r["type"] in ("SHORTAGE_ALERT", "REVIEW_FLAG")
    verb = "approve" if a.approve else "reject"
    title = ("Acknowledge" if acknowledge else "Approve") + " a suggestion" if a.approve else "Reject a suggestion"
    warning = None
    if a.approve and r["type"] == "RESOURCE_MATCH":
        warning = "This sends the proposals; each owner still accepts or rejects."
    elif a.approve and r["type"] == "VOLUNTEER_MATCH":
        warning = "This sends the mission offers to the volunteers."
    return Prepared(
        "POST",
        f"/recommendations/{a.recommendation_id}/{verb}",
        {"reason": a.reason},
        title,
        [("Suggestion", r["explanation"]), ("Reason", a.reason)],
        warning=warning,
        progress="Recording your decision…",
    )


TOOLS = [
    ReadTool(
        "list_event_urgency",
        "An event's requests by urgency, most urgent first, with each score's breakdown and explanation.",
        EventId,
        _urgency,
        allowed=lambda me: bool(me.org_id) or me.is_admin,
    ),
    ReadTool(
        "suggest_allocation",
        "Work out now which declared stock could cover each open item of an event the user's organization leads, and show the suggestions as cards. Nothing changes until one is approved.",
        EventId,
        _suggest,
        allowed=lambda me: me.has("LEAD_COORDINATOR"),
        progress="Matching stock to open items…",
    ),
    ReadTool(
        "list_suggestions",
        "The agent suggestions waiting for the user's decision (shown as cards).",
        Pending,
        _pending,
        allowed=reviewer,
        progress="Looking up suggestions…",
    ),
    WriteTool(
        "override_urgency",
        "Set a request's urgency in place of the agent's (with a reason), or clear an override.",
        Override,
        _override,
        allowed=lead_or_admin,
    ),
    WriteTool(
        "decide_suggestion",
        "Approve (or acknowledge) or reject an agent suggestion, with a reason.",
        Decide,
        _decide,
        allowed=reviewer,
    ),
]

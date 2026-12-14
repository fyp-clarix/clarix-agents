"""Events, allocation, missions and administration."""

from pydantic import BaseModel, Field

from .base import Ctx, Me, Prepared, ReadTool, ToolInputError, WriteTool
from .lookups import quantity, require_org


def admin(me: Me) -> bool:
    return me.is_admin


def lead_coordinator(me: Me) -> bool:
    return me.has("LEAD_COORDINATOR")


def invitation_answerer(me: Me) -> bool:
    return me.has("ORG_ADMIN", "LEAD_COORDINATOR")


def coordinator(me: Me) -> bool:
    return me.has("LEAD_COORDINATOR", "COORDINATOR")


def volunteer(me: Me) -> bool:
    return me.volunteer


def in_org(me: Me) -> bool:
    return bool(me.org_id)


class NoArgs(BaseModel):
    pass


class Search(BaseModel):
    q: str | None = None


class EventId(BaseModel):
    event_id: str


class NewEvent(BaseModel):
    title: str
    description: str | None = Field(None, description="What happened and where; shown publicly")


class InviteOrg(BaseModel):
    event_id: str
    organization_id: str = Field(description="A verified organization (see list_organizations)")


class Feature(BaseModel):
    event_id: str
    featured: bool = True


class Contribution(BaseModel):
    inventory_id: str = Field(description="A stock row of the user's organization (list_my_org_inventory)")
    quantity: str


class Answer(BaseModel):
    participation_id: str = Field(description="From list_my_invitations")
    accept: bool
    contributions: list[Contribution] = Field(
        default_factory=list, description="Stock to declare to the event when accepting"
    )


class Propose(BaseModel):
    event_id: str
    stock_contribution_id: str = Field(
        description="Declared stock from get_event_detail (participations → contributions)"
    )
    item_id: str = Field(description="A goods or service item of a request in that event")
    quantity: str


class EventAssignment(BaseModel):
    event_id: str
    assignment_id: str


class Decide(BaseModel):
    assignment_id: str = Field(description="A proposal for the user's organization's stock (list_proposals_for_my_org)")
    accept: bool


class MissionId(BaseModel):
    mission_id: str


class Offer(BaseModel):
    mission_id: str
    membership_id: str = Field(description="A volunteer member of the contributing organization (list_my_org_members)")


class AnswerOffer(BaseModel):
    offer_id: str = Field(description="From list_my_volunteer_offers")
    accept: bool


class Cancel(BaseModel):
    mission_id: str
    reason: str


class Review(BaseModel):
    organization_id: str = Field(description="From list_org_applications")
    approve: bool
    reason: str = Field(description="Why; the applicant sees it")


class AccountStatus(BaseModel):
    account_id: str = Field(description="From find_accounts")
    suspend: bool = Field(description="True to suspend, false to reactivate")


async def _event_title(ctx: Ctx, event_id: str) -> str:
    try:
        return (await ctx.backend.get(f"/public/events/{event_id}"))["event"]["title"]
    except Exception:  # noqa: BLE001 - an event still awaiting its lead isn't public
        pass
    if ctx.me.is_admin:
        events = (await ctx.backend.get("/admin/events", limit=100))["items"]
        found = next((e for e in events if e["id"] == event_id), None)
        if found:
            return found["title"]
    return event_id


async def _org_name(ctx: Ctx, organization_id: str) -> str:
    try:
        return (await ctx.backend.get(f"/public/organizations/{organization_id}/profile"))["organization"]["name"]
    except Exception:  # noqa: BLE001
        return organization_id


async def _create_event(ctx: Ctx, a: NewEvent) -> Prepared:
    return Prepared(
        "POST",
        "/admin/events",
        {"title": a.title, **({"description": a.description} if a.description else {})},
        "Create an event",
        [("Title", a.title), *([("Description", a.description)] if a.description else [])],
        warning="The event waits for a lead organization to accept before it opens.",
        progress="Creating the event…",
    )


async def _invite_lead(ctx: Ctx, a: InviteOrg) -> Prepared:
    return Prepared(
        "POST",
        f"/admin/events/{a.event_id}/lead-invitation",
        {"organizationId": a.organization_id},
        "Invite an organization to lead",
        [("Event", await _event_title(ctx, a.event_id)), ("Organization", await _org_name(ctx, a.organization_id))],
        progress="Sending the invitation…",
    )


async def _feature(ctx: Ctx, a: Feature) -> Prepared:
    return Prepared(
        "PUT",
        f"/admin/events/{a.event_id}/featured",
        {"featured": a.featured},
        "Feature an event" if a.featured else "Stop featuring an event",
        [("Event", await _event_title(ctx, a.event_id))],
        progress="Saving…",
    )


async def _invite_participant(ctx: Ctx, a: InviteOrg) -> Prepared:
    return Prepared(
        "POST",
        f"/events/{a.event_id}/participants",
        {"organizationId": a.organization_id},
        "Invite an organization to take part",
        [("Event", await _event_title(ctx, a.event_id)), ("Organization", await _org_name(ctx, a.organization_id))],
        progress="Sending the invitation…",
    )


async def _answer(ctx: Ctx, a: Answer) -> Prepared:
    org = require_org(ctx)
    invitations = (await ctx.backend.get(f"/organizations/{org}/participations", status="PENDING", limit=50))["items"]
    invitation = next((i for i in invitations if i["id"] == a.participation_id), None)
    if not invitation:
        raise ToolInputError("No pending invitation with that id; use list_my_invitations")
    event = invitation.get("event", {}).get("title") or await _event_title(ctx, invitation["eventId"])
    if not a.accept:
        return Prepared(
            "POST",
            f"/organizations/{org}/participations/{a.participation_id}/decline",
            None,
            "Decline an invitation",
            [("Event", event), ("Role", invitation["role"])],
            progress="Declining…",
        )
    stock = {r["id"]: r for r in (await ctx.backend.get(f"/organizations/{org}/inventory"))["items"]}
    body, shown = [], []
    for c in a.contributions:
        row = stock.get(c.inventory_id)
        if not row:
            raise ToolInputError(f"No stock row {c.inventory_id}; use list_my_org_inventory")
        if float(c.quantity) > float(row["availableQuantity"]):
            raise ToolInputError(f"Only {row['availableQuantity']} {row['unit']} of {row['name']} is available")
        body.append({"inventoryId": c.inventory_id, "quantity": quantity(c.quantity)})
        shown.append(("Declares", f"{c.quantity} {row['unit']} of {row['name']}"))
    return Prepared(
        "POST",
        f"/organizations/{org}/participations/{a.participation_id}/accept",
        {"contributions": body},
        "Accept an invitation",
        [("Event", event), ("Role", invitation["role"]), *(shown or [("Declares", "no stock yet")])],
        warning="Declared stock is set aside for the event." if body else None,
        progress="Accepting…",
    )


async def _detail(ctx: Ctx, event_id: str) -> dict:
    return await ctx.backend.get(f"/events/{event_id}")


async def _propose(ctx: Ctx, a: Propose) -> Prepared:
    detail = await _detail(ctx, a.event_id)
    stock = next(
        ((p, c) for p in detail["participations"] for c in p["contributions"] if c["id"] == a.stock_contribution_id),
        None,
    )
    if not stock:
        raise ToolInputError("That stock isn't declared in this event; use get_event_detail")
    participation, contribution = stock
    if float(a.quantity) > float(contribution["remainingQuantity"]):
        raise ToolInputError(
            f"Only {contribution['remainingQuantity']} {contribution['inventory']['unit']} of that stock is left"
        )
    # Own stock is committed at once and becomes a mission (the lead's, or a participant's own, 2026-12-14); anyone
    # else's waits for its owner. The backend refuses a participant proposing another's stock.
    own = participation["organization"]["id"] == ctx.me.org_id
    needs = await ctx.backend.get(f"/public/events/{a.event_id}")
    target = next(
        ((r, i) for r in needs.get("requests", []) for i in r.get("items", []) if i["id"] == a.item_id),
        None,
    )
    if not target:
        raise ToolInputError("That item isn't in this event; use get_event_needs")
    request, item = target
    return Prepared(
        "POST",
        f"/organizations/{require_org(ctx)}/events/{a.event_id}/assignments",
        {"stockContributionId": a.stock_contribution_id, "itemId": a.item_id, "quantity": quantity(a.quantity)},
        "Commit your stock to a request item" if own else "Propose stock for a request item",
        [
            ("Event", detail["event"]["title"]),
            ("Request", request["title"]),
            ("Item", item["description"]),
            ("From", participation["organization"]["name"]),
            ("Stock", f"{a.quantity} {contribution['inventory']['unit']} of {contribution['inventory']['name']}"),
        ],
        warning="This creates the mission now." if own else "The owning organization still has to accept.",
        progress="Committing…" if own else "Proposing…",
    )


async def _withdraw(ctx: Ctx, a: EventAssignment) -> Prepared:
    return Prepared(
        "POST",
        f"/organizations/{require_org(ctx)}/events/{a.event_id}/assignments/{a.assignment_id}/withdraw",
        None,
        "Withdraw a proposal",
        [("Event", await _event_title(ctx, a.event_id)), ("Proposal", a.assignment_id)],
        progress="Withdrawing…",
    )


async def _decide(ctx: Ctx, a: Decide) -> Prepared:
    org = require_org(ctx)
    pending = (await ctx.backend.get(f"/organizations/{org}/event-assignments", status="PROPOSED", limit=50))["items"]
    p = next((x for x in pending if x["id"] == a.assignment_id), None)
    if not p:
        raise ToolInputError("No open proposal with that id; use list_proposals_for_my_org")
    verb = "accept" if a.accept else "reject"
    return Prepared(
        "POST",
        f"/organizations/{org}/event-assignments/{a.assignment_id}/{verb}",
        None,
        "Accept a proposal" if a.accept else "Reject a proposal",
        [
            ("Event", p["event"]["title"]),
            ("Item", p["item"]["description"]),
            ("Request", p["item"]["request"]["title"]),
            ("Your stock", f"{p['quantity']} {p['item']['unit']} of {p['stock']['inventory']['name']}"),
        ],
        warning="Accepting takes the stock and creates a mission." if a.accept else None,
        progress="Accepting…" if a.accept else "Rejecting…",
    )


async def _offer(ctx: Ctx, a: Offer) -> Prepared:
    mission = await ctx.backend.get(f"/missions/{a.mission_id}")
    return Prepared(
        "POST",
        f"/organizations/{require_org(ctx)}/missions/{a.mission_id}/volunteers",
        {"membershipId": a.membership_id},
        "Offer a mission to a volunteer",
        [
            ("Mission", f"{mission['item']['description']} for {mission['request']['title']}"),
            ("Volunteer", a.membership_id),
        ],
        progress="Sending the offer…",
    )


async def _answer_offer(ctx: Ctx, a: AnswerOffer) -> Prepared:
    offers = (await ctx.backend.get("/volunteer-assignments/mine", status="OFFERED", limit=50))["items"]
    o = next((x for x in offers if x["id"] == a.offer_id), None)
    if not o:
        raise ToolInputError("No open offer with that id; use list_my_volunteer_offers")
    m = o["mission"]
    return Prepared(
        "POST",
        f"/volunteer-assignments/{a.offer_id}/{'accept' if a.accept else 'decline'}",
        None,
        "Accept a mission" if a.accept else "Decline a mission",
        [
            ("Mission", f"{m['quantity']} {m['item']['unit']} of {m['item']['description']}"),
            ("For", m["request"]["title"]),
            ("Event", m["event"]["title"]),
        ],
        progress="Answering…",
    )


async def _cancel(ctx: Ctx, a: Cancel) -> Prepared:
    m = await ctx.backend.get(f"/missions/{a.mission_id}")
    return Prepared(
        "POST",
        f"/missions/{a.mission_id}/cancel",
        {"reason": a.reason},
        "Cancel a mission",
        [("Mission", f"{m['item']['description']} for {m['request']['title']}"), ("Reason", a.reason)],
        warning="The stock and the need go back as they were. This can't be undone.",
        progress="Cancelling…",
    )


async def _review(ctx: Ctx, a: Review) -> Prepared:
    apps = (await ctx.backend.get("/admin/organizations", status="PENDING", limit=50))["items"]
    app = next((x for x in apps if x["id"] == a.organization_id), None)
    if not app:
        raise ToolInputError("No pending application with that id; use list_org_applications")
    return Prepared(
        "POST",
        f"/admin/organizations/{a.organization_id}/{'approve' if a.approve else 'reject'}",
        {"reason": a.reason},
        "Approve an organization" if a.approve else "Reject an organization",
        [("Organization", app["name"]), ("Type", app["type"]), ("Reason", a.reason)],
        progress="Saving the review…",
    )


async def _account_status(ctx: Ctx, a: AccountStatus) -> Prepared:
    verb = "suspend" if a.suspend else "reactivate"
    return Prepared(
        "POST",
        f"/admin/accounts/{a.account_id}/{verb}",
        None,
        "Suspend an account" if a.suspend else "Reactivate an account",
        [("Account", a.account_id)],
        warning="A suspended account is signed out and can't sign in." if a.suspend else None,
        progress="Saving…",
    )


TOOLS = [
    ReadTool(
        "list_organizations",
        "Verified organizations (id, name, type).",
        Search,
        lambda c, a: c.backend.get("/organizations", limit=50, **({"q": a.q} if a.q else {})),
    ),
    ReadTool(
        "list_admin_events",
        "Every event with its status and any lead invitation waiting.",
        NoArgs,
        lambda c, a: c.backend.get("/admin/events", limit=50),
        allowed=admin,
    ),
    ReadTool(
        "list_my_invitations",
        "Event invitations waiting for the user's organization.",
        NoArgs,
        lambda c, a: c.backend.get(f"/organizations/{require_org(c)}/participations", status="PENDING", limit=50),
        allowed=invitation_answerer,
    ),
    ReadTool(
        "list_my_org_events",
        "Events the user's organization takes part in (event id, title, status, its role). Start here to find an event "
        "or a request by name.",
        NoArgs,
        lambda c, a: c.backend.get(f"/organizations/{require_org(c)}/participations", status="ACTIVE", limit=50),
        allowed=in_org,
    ),
    ReadTool(
        "get_event_detail",
        "An event the user's organization takes part in: participations and their declared stock (ids, remaining).",
        EventId,
        lambda c, a: _detail(c, a.event_id),
        allowed=in_org,
    ),
    ReadTool(
        "list_event_proposals",
        "Allocation proposals the lead made in an event.",
        EventId,
        lambda c, a: c.backend.get(f"/organizations/{require_org(c)}/events/{a.event_id}/assignments", limit=50),
        allowed=lead_coordinator,
    ),
    ReadTool(
        "list_proposals_for_my_org",
        "Proposals to use the user's organization's stock, waiting for its decision.",
        NoArgs,
        lambda c, a: c.backend.get(f"/organizations/{require_org(c)}/event-assignments", status="PROPOSED", limit=50),
        allowed=coordinator,
    ),
    ReadTool(
        "list_org_missions",
        "The user's organization's missions (status, volunteers).",
        NoArgs,
        lambda c, a: c.backend.get(f"/organizations/{require_org(c)}/missions", limit=50),
        allowed=in_org,
    ),
    ReadTool(
        "get_mission",
        "One mission with its volunteers and what it delivers.",
        MissionId,
        lambda c, a: c.backend.get(f"/missions/{a.mission_id}"),
        allowed=in_org,
    ),
    ReadTool(
        "list_my_volunteer_offers",
        "Missions offered to the user as a volunteer.",
        NoArgs,
        lambda c, a: c.backend.get("/volunteer-assignments/mine", limit=50),
        allowed=volunteer,
    ),
    ReadTool(
        "list_org_applications",
        "Organization applications waiting for review.",
        NoArgs,
        lambda c, a: c.backend.get("/admin/organizations", status="PENDING", limit=50),
        allowed=admin,
    ),
    ReadTool(
        "find_accounts",
        "Accounts by name (id, display name, status).",
        Search,
        lambda c, a: c.backend.get("/admin/accounts", limit=20, **({"q": a.q} if a.q else {})),
        allowed=admin,
    ),
    WriteTool(
        "create_event",
        "Create a relief event (it then needs a lead organization).",
        NewEvent,
        _create_event,
        allowed=admin,
    ),
    WriteTool(
        "invite_event_lead",
        "Invite a verified organization to lead an event awaiting its lead.",
        InviteOrg,
        _invite_lead,
        allowed=admin,
    ),
    WriteTool(
        "feature_event", "Feature an event on the home page, or stop featuring it.", Feature, _feature, allowed=admin
    ),
    WriteTool(
        "invite_participant",
        "Invite a verified organization to take part in the event the user's organization leads.",
        InviteOrg,
        _invite_participant,
        allowed=lead_coordinator,
    ),
    WriteTool(
        "answer_invitation",
        "Accept (declaring stock) or decline an event invitation for the user's organization.",
        Answer,
        _answer,
        allowed=invitation_answerer,
    ),
    WriteTool(
        "propose_allocation",
        "As the event lead, propose declared stock for a request item.",
        Propose,
        _propose,
        allowed=coordinator,
    ),
    WriteTool(
        "withdraw_proposal",
        "As the event lead, withdraw a proposal its owner hasn't decided yet.",
        EventAssignment,
        _withdraw,
        allowed=coordinator,
    ),
    WriteTool(
        "decide_proposal",
        "Accept or reject a proposal to use the user's organization's stock.",
        Decide,
        _decide,
        allowed=coordinator,
    ),
    WriteTool(
        "offer_mission",
        "Offer one of the organization's missions to one of its volunteers.",
        Offer,
        _offer,
        allowed=coordinator,
    ),
    WriteTool(
        "answer_volunteer_offer",
        "Accept or decline a mission offered to the user.",
        AnswerOffer,
        _answer_offer,
        allowed=volunteer,
    ),
    WriteTool(
        "cancel_mission",
        "Cancel a mission portion, with a reason.",
        Cancel,
        _cancel,
        allowed=lambda me: not me.is_admin,
    ),
    WriteTool(
        "review_organization",
        "Approve or reject an organization application, with a reason.",
        Review,
        _review,
        allowed=admin,
    ),
    WriteTool("set_account_status", "Suspend or reactivate an account.", AccountStatus, _account_status, allowed=admin),
]

"""Requests, appeals and donations."""

from pydantic import BaseModel, Field

from ..backend import BackendError
from .base import Ctx, Prepared, ReadTool, ToolInputError, WriteTool, everyone
from .lookups import categories, item_category, place, places, quantity


class NoArgs(BaseModel):
    pass


class Search(BaseModel):
    q: str | None = Field(None, description="Words to search for; leave out to list all")


class EventId(BaseModel):
    event_id: str = Field(description="The event id (from find_events)")


class RequestId(BaseModel):
    request_id: str


class ItemIn(BaseModel):
    category: str = Field(description="Category code or name, e.g. FOOD, WATER, MONETARY (see list_categories)")
    description: str = Field(description="What exactly is needed, e.g. 'Bottled drinking water'")
    target_quantity: str = Field(description="How many, as a number, e.g. '200'")
    unit: str = Field(description="One of the category's allowed units, e.g. 'bottle'; money is 'TRNSK'")


class NewRequest(BaseModel):
    event_id: str = Field(description="The active event this request belongs to")
    title: str = Field(description="A short title")
    description: str = Field(description="What is happening and why it is needed")
    place: str = Field(description="One of the public places (name, area or id, see list_places)")
    items: list[ItemIn] = Field(min_length=1, description="At least one item")
    for_organization: bool = Field(False, description="True to request for the user's organization")


class NewAppeal(BaseModel):
    title: str
    description: str
    place: str = Field(description="One of the public places (name, area or id)")
    items: list[ItemIn] = Field(min_length=1, description="Money only: category MONETARY, unit TRNSK")
    for_organization: bool = False


class AddItem(BaseModel):
    request_id: str
    item: ItemIn


class EditRequest(BaseModel):
    request_id: str
    title: str | None = None
    description: str | None = None
    place: str | None = None


class Donate(BaseModel):
    event_id: str | None = Field(None, description="The event, if the request is inside one; leave out for an appeal")
    request_id: str
    item_id: str = Field(description="A funds item (type FUNDS) of that request")
    amount: str = Field(description="How much to give, e.g. '2.5'")


async def _items(
    ctx: Ctx, items: list[ItemIn], *, funds_only: bool = False
) -> tuple[list[dict], list[tuple[str, str]]]:
    body, shown = [], []
    for n, item in enumerate(items, 1):
        # People say USDC; the API's unit code for money is TRNSK (the interface never shows it).
        unit = "TRNSK" if item.unit.strip().upper() in ("USDC", "TRNSK") else item.unit
        c = await item_category(ctx, item.category, unit, funds_only=funds_only)
        body.append(
            {
                "categoryId": c["id"],
                "description": item.description,
                "targetQuantity": quantity(item.target_quantity),
                "unit": unit,
            }
        )
        shown_unit = "USDC" if unit == "TRNSK" else unit
        shown.append((f"Item {n}", f"{item.description}: {item.target_quantity} {shown_unit} ({c['name']})"))
    return body, shown


async def _new_request(ctx: Ctx, a: NewRequest) -> Prepared:
    event = (await ctx.backend.get(f"/public/events/{a.event_id}"))["event"]
    if event["status"] != "ACTIVE":
        raise ToolInputError(f"'{event['title']}' is not taking requests (it is {event['status']})")
    p = await place(ctx, a.place)
    items, shown = await _items(ctx, a.items)
    body = {
        "title": a.title,
        "description": a.description,
        "locationId": p["id"],
        "asOrganization": a.for_organization,
        "items": items,
    }
    who = ctx.me.org_name if a.for_organization else "You"
    return Prepared(
        "POST",
        f"/events/{a.event_id}/requests",
        body,
        "Post a request",
        [("Event", event["title"]), ("Title", a.title), ("Place", p["name"]), ("Requested by", who or "You"), *shown],
        progress="Posting the request…",
    )


async def _new_appeal(ctx: Ctx, a: NewAppeal) -> Prepared:
    p = await place(ctx, a.place)
    items, shown = await _items(ctx, a.items, funds_only=True)
    body = {
        "title": a.title,
        "description": a.description,
        "locationId": p["id"],
        "asOrganization": a.for_organization,
        "items": items,
    }
    return Prepared(
        "POST",
        "/appeals",
        body,
        "Start an appeal",
        [("Title", a.title), ("Place", p["name"]), *shown],
        progress="Starting the appeal…",
    )


async def _add_item(ctx: Ctx, a: AddItem) -> Prepared:
    request = await ctx.backend.get(f"/requests/{a.request_id}")
    items, shown = await _items(ctx, [a.item], funds_only=request.get("event") is None)
    return Prepared(
        "POST",
        f"/requests/{a.request_id}/items",
        items[0],
        "Add an item",
        [("Request", request["title"]), *shown],
        progress="Adding the item…",
    )


async def _edit_request(ctx: Ctx, a: EditRequest) -> Prepared:
    request = await ctx.backend.get(f"/requests/{a.request_id}")
    body, shown = {}, [("Request", request["title"])]
    if a.title:
        body["title"] = a.title
        shown.append(("New title", a.title))
    if a.description:
        body["description"] = a.description
        shown.append(("New description", a.description))
    if a.place:
        p = await place(ctx, a.place)
        body["locationId"] = p["id"]
        shown.append(("New place", p["name"]))
    if not body:
        raise ToolInputError("Say what to change: the title, the description or the place")
    return Prepared("PATCH", f"/requests/{a.request_id}", body, "Edit a request", shown, progress="Saving the change…")


async def _public_request(ctx: Ctx, a: Donate) -> dict:
    """The request as the public sees it: inside its event, or an appeal."""
    if a.event_id:
        event = await ctx.backend.get(f"/public/events/{a.event_id}")
        found = next((r for r in event["requests"] if r["id"] == a.request_id), None)
        if found is None:
            raise ToolInputError("That request is not in this event")
        return found
    try:
        return await ctx.backend.get(f"/public/appeals/{a.request_id}")
    except BackendError as error:
        raise ToolInputError("Not an appeal: give the event id too (from get_event_needs)") from error


async def _donate(ctx: Ctx, a: Donate) -> Prepared:
    request = await _public_request(ctx, a)
    item = next((i for i in request["items"] if i["id"] == a.item_id), None)
    if not item or item["type"] != "FUNDS":
        raise ToolInputError("That is not a funds item of this request")
    if item["status"] != "OPEN":
        raise ToolInputError("This item no longer needs donations")
    amount = quantity(a.amount)
    balance = (await ctx.backend.get("/wallets/me"))["balances"]["trnsk"]
    if float(balance) < float(amount):
        raise ToolInputError(f"Your wallet holds {balance} USDC, less than {amount}. Add funds first, in your wallet.")
    return Prepared(
        "POST",
        f"/requests/{a.request_id}/items/{a.item_id}/donations",
        {"amount": amount},
        "Donate",
        [
            ("To", request["title"]),
            ("For", item["description"]),
            ("Amount", f"{amount} USDC"),
            ("Your balance", f"{balance} USDC"),
        ],
        warning="This sends USDC from your wallet now. It can't be undone.",
        progress="Sending your donation…",
    )


async def _find_events(ctx: Ctx, a: Search):
    return await ctx.backend.get("/public/events", limit=20, **({"q": a.q} if a.q else {}))


async def _event_needs(ctx: Ctx, a: EventId):
    return await ctx.backend.get(f"/public/events/{a.event_id}")


async def _briefing(ctx: Ctx, a: EventId):
    return await ctx.backend.get(f"/events/{a.event_id}/briefing")


async def _find_appeals(ctx: Ctx, a: Search):
    return await ctx.backend.get("/public/appeals", limit=20, status="OPEN", **({"q": a.q} if a.q else {}))


TOOLS = [
    ReadTool(
        "list_categories", "The categories of aid and the units each is counted in.", NoArgs, lambda c, a: categories(c)
    ),
    ReadTool("list_places", "The public places requests can be located at.", NoArgs, lambda c, a: places(c)),
    ReadTool(
        "find_events",
        "Relief events (title, status, id). Requests can only be posted in ACTIVE ones.",
        Search,
        _find_events,
    ),
    ReadTool(
        "get_event_needs",
        "An event's requests with their items, progress and item ids (funds items take donations).",
        EventId,
        _event_needs,
    ),
    ReadTool(
        "get_event_briefing",
        "The latest briefing of an event the user's organization takes part in: a short summary of what is most urgent, shortages and missions, with the facts it is based on.",
        EventId,
        _briefing,
        allowed=lambda me: bool(me.org_id) or me.is_admin,
    ),
    ReadTool(
        "find_appeals",
        "Open appeals: money-only requests outside any event, with their funds items.",
        Search,
        _find_appeals,
    ),
    ReadTool(
        "list_my_requests",
        "The user's own requests.",
        NoArgs,
        lambda c, a: c.backend.get("/requests/mine", limit=20),
        allowed=everyone,
    ),
    ReadTool(
        "get_request",
        "One request the user can manage, with items and ids.",
        RequestId,
        lambda c, a: c.backend.get(f"/requests/{a.request_id}"),
        allowed=everyone,
    ),
    WriteTool(
        "create_event_request",
        "Post a request for aid inside an active event. Ask the user for anything missing.",
        NewRequest,
        _new_request,
        allowed=everyone,
    ),
    WriteTool(
        "create_appeal",
        "Start an appeal: a request for money outside any event.",
        NewAppeal,
        _new_appeal,
        allowed=everyone,
    ),
    WriteTool(
        "add_request_item", "Add an item to one of the user's open requests.", AddItem, _add_item, allowed=everyone
    ),
    WriteTool(
        "edit_request", "Change a request's title, description or place.", EditRequest, _edit_request, allowed=everyone
    ),
    WriteTool(
        "donate",
        "Donate USDC to a funds item of an event request or an appeal (never your own request).",
        Donate,
        _donate,
        allowed=everyone,
    ),
]

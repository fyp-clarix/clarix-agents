"""Organizations: applying, members and stock."""

from typing import Literal

from pydantic import BaseModel, Field

from .base import Ctx, Me, Prepared, ReadTool, ToolInputError, WriteTool
from .lookups import item_category, place, quantity, require_org

Role = Literal["ORG_ADMIN", "LEAD_COORDINATOR", "COORDINATOR", "STAFF"]


def org_admin(me: Me) -> bool:
    return me.has("ORG_ADMIN")


def stock_editor(me: Me) -> bool:
    return me.has("ORG_ADMIN", "LEAD_COORDINATOR", "COORDINATOR")


def no_org(me: Me) -> bool:
    return not me.is_admin and not me.org_id


class NoArgs(BaseModel):
    pass


class Apply(BaseModel):
    name: str
    type: Literal["NGO", "GOVERNMENT_AGENCY"]
    evidence: str = Field(
        description="A reference to the registration document, e.g. 'ROS certificate PPM-001-10-2020'"
    )


class AddMember(BaseModel):
    email: str = Field(description="The email the person registered with")
    role: Role


class ChangeMember(BaseModel):
    membership_id: str = Field(description="From list_my_org_members")
    role: Role | None = None
    volunteer: bool | None = Field(None, description="Whether missions may be offered to them")


class MembershipId(BaseModel):
    membership_id: str


class NewStock(BaseModel):
    name: str = Field(description="What it is, e.g. 'Bottled water 1.5 L'")
    category: str = Field(description="Category code or name (see list_categories)")
    unit: str
    place: str = Field(description="Where it is kept: one of the public places")
    quantity: str
    low_stock_alert: str | None = Field(None, description="Warn when this many or fewer are left")


class AdjustStock(BaseModel):
    inventory_id: str = Field(description="From list_my_org_inventory")
    quantity: str | None = Field(None, description="The new available quantity")
    low_stock_alert: str | None = None


async def _apply(ctx: Ctx, a: Apply) -> Prepared:
    return Prepared(
        "POST",
        "/organizations",
        {"name": a.name, "type": a.type, "verificationEvidenceRef": a.evidence},
        "Apply to register an organization",
        [("Name", a.name), ("Type", a.type), ("Evidence", a.evidence)],
        warning="An administrator reviews the application before the organization can act.",
        progress="Sending the application…",
    )


async def _add_member(ctx: Ctx, a: AddMember) -> Prepared:
    org = require_org(ctx)
    return Prepared(
        "POST",
        f"/organizations/{org}/members",
        {"email": a.email.strip(), "role": a.role},
        "Add a member",
        [("Organization", ctx.me.org_name or ""), ("Person", a.email), ("Role", a.role)],
        progress="Adding the member…",
    )


async def _members(ctx: Ctx) -> list[dict]:
    return (await ctx.backend.get(f"/organizations/{require_org(ctx)}/members", status="ACTIVE", limit=100))["items"]


async def _member(ctx: Ctx, membership_id: str) -> dict:
    found = next((m for m in await _members(ctx) if m["id"] == membership_id), None)
    if not found:
        raise ToolInputError("No active member with that id; use list_my_org_members")
    return found


async def _change_member(ctx: Ctx, a: ChangeMember) -> Prepared:
    m = await _member(ctx, a.membership_id)
    body, shown = {}, [("Member", m["displayName"])]
    if a.role:
        body["role"] = a.role
        shown.append(("New role", a.role))
    if a.volunteer is not None:
        body["volunteerEnabled"] = a.volunteer
        shown.append(("Volunteer", "yes" if a.volunteer else "no"))
    if not body:
        raise ToolInputError("Say what to change: the role or whether they volunteer")
    return Prepared(
        "PATCH",
        f"/organizations/{require_org(ctx)}/members/{a.membership_id}",
        body,
        "Change a member",
        shown,
        progress="Saving the change…",
    )


async def _deactivate(ctx: Ctx, a: MembershipId) -> Prepared:
    m = await _member(ctx, a.membership_id)
    return Prepared(
        "POST",
        f"/organizations/{require_org(ctx)}/members/{a.membership_id}/deactivate",
        None,
        "Remove a member",
        [("Member", m["displayName"]), ("Role", m["role"])],
        warning="They lose access to the organization's workspace.",
        progress="Removing the member…",
    )


async def _new_stock(ctx: Ctx, a: NewStock) -> Prepared:
    c = await item_category(ctx, a.category, a.unit)
    if c["supportedType"] == "FUNDS":
        raise ToolInputError("Money is not stock; it lives in the organization's wallet")
    p = await place(ctx, a.place, stock=True)
    body = {
        "categoryId": c["id"],
        "locationId": p["id"],
        "name": a.name,
        "unit": a.unit,
        "availableQuantity": quantity(a.quantity),
    }
    if a.low_stock_alert:
        body["lowStockThreshold"] = quantity(a.low_stock_alert)
    return Prepared(
        "POST",
        f"/organizations/{require_org(ctx)}/inventory",
        body,
        "Add stock",
        [
            ("Item", a.name),
            ("Category", c["name"]),
            ("Quantity", f"{a.quantity} {a.unit}"),
            ("Kept at", p["name"]),
            *([("Alert at or below", a.low_stock_alert)] if a.low_stock_alert else []),
        ],
        progress="Adding the stock…",
    )


async def _adjust_stock(ctx: Ctx, a: AdjustStock) -> Prepared:
    rows = (await ctx.backend.get(f"/organizations/{require_org(ctx)}/inventory"))["items"]
    row = next((r for r in rows if r["id"] == a.inventory_id), None)
    if not row:
        raise ToolInputError("No stock row with that id; use list_my_org_inventory")
    body, shown = {}, [("Item", row["name"])]
    if a.quantity is not None:
        body["availableQuantity"] = quantity(a.quantity) if float(a.quantity) > 0 else "0"
        shown.append(("Quantity", f"{row['availableQuantity']} → {a.quantity} {row['unit']}"))
    if a.low_stock_alert is not None:
        body["lowStockThreshold"] = quantity(a.low_stock_alert)
        shown.append(("Alert at or below", a.low_stock_alert))
    if not body:
        raise ToolInputError("Say what to change: the quantity or the alert level")
    return Prepared(
        "PATCH",
        f"/organizations/{require_org(ctx)}/inventory/{a.inventory_id}",
        body,
        "Update stock",
        shown,
        progress="Updating the stock…",
    )


TOOLS = [
    ReadTool(
        "list_my_org_members",
        "The active members of the user's organization, with membership ids, roles and volunteer flags.",
        NoArgs,
        lambda c, a: _members(c),
        allowed=lambda me: bool(me.org_id),
    ),
    ReadTool(
        "list_my_org_inventory",
        "The user's organization's stock rows, with ids, quantities and alert levels.",
        NoArgs,
        lambda c, a: c.backend.get(f"/organizations/{require_org(c)}/inventory"),
        allowed=lambda me: bool(me.org_id),
    ),
    ReadTool(
        "my_application",
        "The user's organization application and its review status.",
        NoArgs,
        lambda c, a: c.backend.get("/organizations/applications/mine"),
        allowed=no_org,
    ),
    WriteTool(
        "apply_for_organization",
        "Apply to register an organization (the user becomes its admin once approved).",
        Apply,
        _apply,
        allowed=no_org,
    ),
    WriteTool(
        "add_member",
        "Add a registered person to the user's organization with a role.",
        AddMember,
        _add_member,
        allowed=org_admin,
    ),
    WriteTool(
        "change_member", "Change a member's role or volunteer flag.", ChangeMember, _change_member, allowed=org_admin
    ),
    WriteTool(
        "remove_member", "Deactivate a member of the user's organization.", MembershipId, _deactivate, allowed=org_admin
    ),
    WriteTool(
        "add_stock", "Add a stock row to the organization's inventory.", NewStock, _new_stock, allowed=stock_editor
    ),
    WriteTool(
        "update_stock",
        "Change a stock row's quantity or low-stock alert.",
        AdjustStock,
        _adjust_stock,
        allowed=stock_editor,
    ),
]

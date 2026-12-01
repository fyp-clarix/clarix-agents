"""Changes that use images the user attached in chat (2026-12-01): pictures, and mission completion with photos.

Each prepares a card naming the attachments; on confirm the backend builds the upload from the stored images and
makes it as the user (POST /copilot/actions/{id}/execute). The copilot never sees or sends the image bytes.
"""

from pydantic import BaseModel, Field

from .base import Ctx, Me, Prepared, ToolInputError, WriteTool, anyone
from .lookups import require_org


def org_admin(me: Me) -> bool:
    return me.has("ORG_ADMIN")


def stock_editor(me: Me) -> bool:
    return me.has("ORG_ADMIN", "LEAD_COORDINATOR", "COORDINATOR")


class Picture(BaseModel):
    attachment_id: str = Field(
        description="The attached image's id (from '[The user attached an image: attachment <id>]')"
    )


class Cover(Picture):
    event_id: str


class ItemPicture(Picture):
    inventory_id: str = Field(description="From list_my_org_inventory")


class Completion(BaseModel):
    mission_id: str
    attachment_ids: list[str] = Field(min_length=1, max_length=5, description="1 to 5 attached photos as proof")


def _picture(method: str, path: str, title: str, fields: list[tuple[str, str]], attachment_id: str) -> Prepared:
    return Prepared(
        method,
        path,
        None,
        title,
        [*fields, ("Image", "the picture you attached")],
        progress="Uploading the picture…",
        attachment_ids=[attachment_id],
        upload_field="file",
    )


async def _profile(ctx: Ctx, a: Picture) -> Prepared:
    return _picture(
        "PUT", "/auth/me/avatar", "Set your profile picture", [("Account", ctx.me.display_name)], a.attachment_id
    )


async def _logo(ctx: Ctx, a: Picture) -> Prepared:
    return _picture(
        "PUT",
        f"/organizations/{require_org(ctx)}/logo",
        "Set the organization's logo",
        [("Organization", ctx.me.org_name or "")],
        a.attachment_id,
    )


async def _cover(ctx: Ctx, a: Cover) -> Prepared:
    events = (await ctx.backend.get("/admin/events", limit=100))["items"]
    event = next((e for e in events if e["id"] == a.event_id), None)
    if not event:
        raise ToolInputError("No event with that id; use list_admin_events")
    return _picture(
        "PUT", f"/admin/events/{a.event_id}/cover", "Set an event's cover", [("Event", event["title"])], a.attachment_id
    )


async def _item(ctx: Ctx, a: ItemPicture) -> Prepared:
    org = require_org(ctx)
    rows = (await ctx.backend.get(f"/organizations/{org}/inventory"))["items"]
    row = next((r for r in rows if r["id"] == a.inventory_id), None)
    if not row:
        raise ToolInputError("No stock row with that id; use list_my_org_inventory")
    return _picture(
        "PUT",
        f"/organizations/{org}/inventory/{a.inventory_id}/image",
        "Set a stock item's picture",
        [("Item", row["name"])],
        a.attachment_id,
    )


async def _complete(ctx: Ctx, a: Completion) -> Prepared:
    mission = await ctx.backend.get(f"/missions/{a.mission_id}")
    if mission["status"] != "IN_PROGRESS":
        raise ToolInputError("Only a mission in progress can be completed")
    if not (mission.get("viewer") or {}).get("canComplete"):
        raise ToolInputError("Only one of the mission's accepted volunteers can complete it")
    count = len(a.attachment_ids)
    return Prepared(
        "POST",
        f"/missions/{a.mission_id}/completion",
        None,
        "Complete a mission",
        [
            ("Mission", f"{mission['item']['description']} for {mission['request']['title']}"),
            ("Proof", f"{count} photo{'s' if count != 1 else ''} you attached"),
        ],
        warning="This marks the portion delivered and shares the photos with the people who may see proof. It can't be undone.",
        progress="Submitting the completion…",
        attachment_ids=list(a.attachment_ids),
        upload_field="photos",
    )


TOOLS = [
    WriteTool(
        "set_profile_picture",
        "Use an image the user attached as their profile picture.",
        Picture,
        _profile,
        allowed=anyone,
    ),
    WriteTool(
        "set_org_logo", "Use an attached image as the user's organization's logo.", Picture, _logo, allowed=org_admin
    ),
    WriteTool(
        "set_event_cover", "Use an attached image as an event's cover.", Cover, _cover, allowed=lambda me: me.is_admin
    ),
    WriteTool(
        "set_item_picture", "Use an attached image as a stock item's picture.", ItemPicture, _item, allowed=stock_editor
    ),
    WriteTool(
        "complete_mission",
        "Complete a mission the user volunteers on, with 1 to 5 attached photos as proof.",
        Completion,
        _complete,
        allowed=lambda me: me.volunteer,
    ),
]

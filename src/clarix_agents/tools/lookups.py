"""Shared lookups and checks the write tools use to validate details and show names on cards."""

from typing import Any

from .base import Ctx, ToolInputError


async def categories(ctx: Ctx) -> list[dict[str, Any]]:
    return (await ctx.cached("/categories"))["items"]


async def category(ctx: Ctx, ref: str) -> dict[str, Any]:
    """A category by id, code or name."""
    key = ref.strip().lower()
    for c in await categories(ctx):
        if key in (c["id"].lower(), c["code"].lower(), c["name"].lower()):
            return c
    names = ", ".join(f"{c['name']} ({c['code']})" for c in await categories(ctx))
    raise ToolInputError(f"Unknown category '{ref}'. Categories: {names}")


async def item_category(ctx: Ctx, ref: str, unit: str, *, funds_only: bool = False) -> dict[str, Any]:
    """A category whose allowed units include `unit`; funds_only also requires the money category."""
    c = await category(ctx, ref)
    if funds_only and c["supportedType"] != "FUNDS":
        raise ToolInputError("An appeal can only ask for money (USDC)")
    if unit not in c["allowedUnits"]:
        raise ToolInputError(f"{c['name']} is counted in: {', '.join(c['allowedUnits'])} (not '{unit}')")
    return c


async def places(ctx: Ctx) -> list[dict[str, Any]]:
    return (await ctx.cached("/locations"))["items"]


async def stock_places(ctx: Ctx) -> list[dict[str, Any]]:
    """Where the organization may hold stock: its own sites, or the public places while it has declared none."""
    sites = (await ctx.backend.get(f"/organizations/{require_org(ctx)}/sites"))["items"]
    return sites or await places(ctx)


async def place(ctx: Ctx, ref: str, *, stock: bool = False) -> dict[str, Any]:
    """A public place (or, with stock, one of the organization's stock sites) by id, name or area; asks when more than one fits."""
    key = ref.strip().lower()
    all_places = await (stock_places(ctx) if stock else places(ctx))
    for p in all_places:
        if key in (p["id"].lower(), p["name"].lower()):
            return p
    in_area = [p for p in all_places if (p.get("area") or "").lower() == key]
    if len(in_area) == 1:
        return in_area[0]
    # "Kota Bharu stadium" names the area and a word of the name: narrow the area's places by the other words.
    fits = in_area or [
        p
        for p in all_places
        if (p.get("area") and p["area"].lower() in key) or (len(key) > 3 and key in p["name"].lower())
    ]
    if len(fits) > 1:
        words = [w for w in key.split() if len(w) > 2 and not any(w in (p.get("area") or "").lower() for p in fits)]
        narrowed = [p for p in fits if words and all(w in p["name"].lower() for w in words)]
        if len(narrowed) == 1:
            return narrowed[0]
    if len(fits) == 1:
        return fits[0]
    names = ", ".join(f"{p['name']} ({p.get('area')})" for p in (fits or all_places))
    used = "Stock is held at" if stock else "Requests use these public places:"
    raise ToolInputError(f"Which place is '{ref}'? {used} {names}")


def require_org(ctx: Ctx) -> str:
    if not ctx.me.org_id:
        raise ToolInputError("You are not an active member of an organization")
    return ctx.me.org_id


def quantity(value: str | float | int) -> str:
    """A positive quantity as the API wants it: a decimal string with at most 3 places."""
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError as error:
        raise ToolInputError(f"'{value}' is not a number") from error
    if number <= 0:
        raise ToolInputError("The quantity must be above 0")
    if "." in text and len(text.split(".")[1]) > 3:
        raise ToolInputError("Use at most 3 decimal places")
    return text

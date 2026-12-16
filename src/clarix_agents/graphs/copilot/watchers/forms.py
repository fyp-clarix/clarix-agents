"""Watchers on forms outside the workdesk: draft a request's items, name a stock row's kind, and point to a
request the user already has open in the event."""

from ....tools.base import Me, everyone
from ....tools.organization import stock_editor
from .base import FILL, SCREEN, Candidate, Data, Signal, fit, worded

REQUEST_FORMS = ("new-request", "new-appeal")
STOCK_KIND_FIELDS = ("category", "categoryId", "categoryCode", "unit")


def fill_request_items(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    form = signal.form
    if not everyone(me) or not form or form.name not in REQUEST_FORMS:
        return []
    # Something to draft from, and nothing drafted yet.
    if not signal.filled("title", "description") or signal.filled("items"):
        return []
    appeal = form.name == "new-appeal"
    return [
        Candidate(
            "fill-request-items",
            "appeal" if appeal else signal.new_request_event or signal.entity("event") or "request",
            "Want me to work out the amount from what you wrote?"
            if appeal
            else "Want me to draft the items from what you wrote?",
            FILL,
            [("From", "The title and description you typed"), ("You can", "Change or remove anything I fill in")],
            accept="Draft them" if not appeal else "Fill it in",
            fill=form.name,
        )
    ]


def fill_stock(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    form = signal.form
    if not stock_editor(me) or not me.org_id or not form or form.name != "stock":
        return []
    if signal.inventory not in (None, me.org_id):
        return []
    if not signal.filled("name") or signal.filled(*STOCK_KIND_FIELDS):
        return []
    return [
        Candidate(
            "fill-stock",
            me.org_id,
            "Want me to fill in the category and unit from the name?",
            FILL,
            [("From", "How this kind of stock is usually recorded")],
            accept="Fill it in",
            fill="stock",
        )
    ]


def open_duplicate_request(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    on_form = signal.new_request_event or (signal.showing("new-request") and signal.entity("event"))
    if not everyone(me) or not on_form:
        return []
    out = []
    for r in data.own_requests:
        out.append(
            Candidate(
                "open-duplicate-request",
                r["id"],
                fit(
                    worded("You already have “{title}” open here. Open it instead?", {"title": r["title"]}),
                    "You already have a request open here. Open it?",
                ),
                SCREEN,
                [("Your open request", r["title"]), ("Posted", f"{r['createdAt']:%d %b %Y}")],
                accept="Open it",
                screen={"do": "navigate", "href": f"/requests/{r['id']}"},
            )
        )
    return out

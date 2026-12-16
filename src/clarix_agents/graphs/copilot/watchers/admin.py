"""Watchers for people who oversee: the most urgent uncovered request of an event the organization leads, and
organization applications waiting for the system administrator."""

from ....tools.base import Me
from ....tools.operations import admin, in_org
from .base import HIGH_URGENCY, SCREEN, Candidate, Data, Signal, fit, worded


def open_urgent_request(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    urgent = data.urgent
    if not in_org(me) or signal.workspace_home != me.org_id or not urgent:
        return []
    if urgent.get("urgency") is None or urgent["urgency"] < HIGH_URGENCY:
        return []
    return [
        Candidate(
            "open-urgent-request",
            urgent["id"],
            fit(
                worded("“{title}” is urgent and not covered yet. Open it?", {"title": urgent["title"]}),
                "An urgent request is not covered yet. Open it?",
            ),
            SCREEN,
            [
                ("Request", urgent["title"]),
                ("Event", urgent["eventTitle"]),
                ("Urgency", f"{urgent['urgency']:g} of 100"),
            ],
            accept="Open it",
            urgency=urgent["urgency"],
            screen={
                "do": "navigate",
                "href": f"/organizations/{me.org_id}/workspace/events/{urgent['eventId']}?tab=allocation&request={urgent['id']}",
            },
        )
    ]


def review_application(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    waiting = data.applications
    if not admin(me) or not signal.path.startswith("/admin") or signal.path == "/admin/organizations":
        return []
    if not waiting or not waiting.get("count") or not waiting.get("oldestId"):
        return []
    count = waiting["count"]
    return [
        Candidate(
            "review-application",
            waiting["oldestId"],
            fit(
                worded("“{name}” is waiting for your review. Open it?", {"name": waiting["oldestName"]})
                if count == 1
                else f"{count} organizations are waiting for your review. Open them?",
                "An organization is waiting for your review. Open it?",
            ),
            SCREEN,
            [("Waiting", str(count)), ("Longest waiting", waiting["oldestName"])],
            accept="Open",
            screen={"do": "navigate", "href": "/admin/organizations"},
        )
    ]

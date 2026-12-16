"""decide-proposal: a proposal waits on the user's organization; advice-v1 says which way, the fields say why."""

from typing import Any

from ....rules import advice
from ....tools.base import Me
from ....tools.operations import coordinator
from .base import DECIDE, Candidate, Data, Intent, Signal, fit, units, urgency_field, worded


def proposal_facts(row: dict[str, Any]) -> advice.Proposal:
    """A waiting proposal (``queries.proposals_for_owner`` row) as advice-v1 takes it."""
    return advice.Proposal(
        quantity=row["quantity"],
        stock_now=row["stockNow"] if row["stockStatus"] == "ACTIVE" else 0.0,
        other_waiting=row["otherWaiting"],
        item_open=row["itemStatus"] == "OPEN" and row["requestStatus"] == "OPEN",
        item_need=round(row["target"] - row["covered"], 3),
        urgency=row.get("urgency"),
    )


def decide_proposal(me: Me, signal: Signal, data: Data) -> list[Candidate]:
    if not coordinator(me) or not me.org_id:
        return []
    desk = signal.workdesk
    live = signal.live_id("assignment")
    out: list[Candidate] = []
    for row in data.proposals:
        on_desk = bool(desk) and desk[0] == me.org_id and desk[1] == row["eventId"]
        if not (on_desk or row["id"] == live) or row["eventStatus"] != "ACTIVE":
            continue
        advised = advice.advise(proposal_facts(row))
        if not advised:
            continue
        asked = units(row["quantity"], row["unit"])
        stock = {"stock": row["stockName"]}
        if advised.accept:
            ask = fit(
                worded(
                    "Accept {asked} of your {stock} for “{title}”?",
                    {**stock, "title": row["requestTitle"]},
                    asked=asked,
                ),
                worded("Accept {asked} of your {stock}?", stock, asked=asked),
                f"Accept the proposal for {asked}?",
            )
        else:
            ask = fit(
                worded("Reject the proposal for {asked} of your {stock}?", stock, asked=asked),
                f"Reject the proposal for {asked}?",
            )
        waiting = (
            f"{row['otherCount']} asking for {units(row['otherWaiting'], row['unit'])}" if row["otherCount"] else "None"
        )
        out.append(
            Candidate(
                "decide-proposal",
                row["id"],
                ask,
                DECIDE,
                [
                    ("Request", row["requestTitle"]),
                    ("Item", row["item"]),
                    ("Asked of you", f"{asked} of {row['stockName']}"),
                    ("Stock now", units(row["stockNow"], row["unit"])),
                    ("Other waiting proposals", waiting),
                    *([("Stock after all of them", units(advised.stock_after, row["unit"]))] if advised.accept else []),
                    *urgency_field(row),
                    ("Why", advised.reason),
                ],
                accept="Accept" if advised.accept else "Reject",
                warning="Accepting takes the stock and creates a mission." if advised.accept else None,
                urgency=row.get("urgency") or 0.0,
                intents=[Intent("decide_proposal", {"assignment_id": row["id"], "accept": advised.accept})],
                recheck={
                    "check": "decision",
                    "assignmentId": row["id"],
                    "accept": advised.accept,
                    "reason": advised.reason,
                    "ruleVersion": advised.rule_version,
                },
            )
        )
    return out

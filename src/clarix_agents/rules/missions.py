"""Volunteer suggestions (volunteer-v1) and stalled-mission follow-up (follow-up-v1), 2026-12-01. Pure code.

Volunteers: for an open mission with nobody offered or accepted, up to two of the contributing organization's
volunteers, least busy first (fewest missions accepted and not completed), never one who declined this mission,
never more than the mission's cap (a ``person`` portion takes at most its head count). Ties go by name, then id, so
the same inputs always give the same pick.

Follow-up: an open mission with no volunteer for 24 hours, an offer unanswered for 24 hours, or a mission in
progress for 72 hours without completion, each becomes a reminder to whoever can move it.
"""

from dataclasses import dataclass

VOLUNTEER_RULE = "volunteer-v1"
FOLLOW_UP_RULE = "follow-up-v1"
MAX_SUGGESTED = 2
NO_VOLUNTEER_HOURS = 24
OFFER_UNANSWERED_HOURS = 24
NOT_COMPLETED_HOURS = 72


@dataclass(frozen=True)
class Volunteer:
    membership_id: str
    name: str
    active_missions: int


@dataclass(frozen=True)
class OpenMission:
    mission_id: str
    cap: int | None  # None: no cap
    declined: frozenset[str]  # membership ids that declined it


def pick_volunteers(mission: OpenMission, volunteers: list[Volunteer]) -> list[Volunteer]:
    eligible = [v for v in volunteers if v.membership_id not in mission.declined]
    eligible.sort(key=lambda v: (v.active_missions, v.name, v.membership_id))
    limit = MAX_SUGGESTED if mission.cap is None else min(MAX_SUGGESTED, mission.cap)
    return eligible[: max(0, limit)]


def explain_volunteers(picked: list[Volunteer]) -> str:
    parts = [f"{v.name} ({_load(v.active_missions)})" for v in picked]
    return f"Suggests offering it to {' and '.join(parts)}: the least busy volunteers who haven't declined it."


def load(n: int) -> str:
    """How busy a volunteer is, in words."""
    return "no other missions" if n == 0 else f"{n} other mission{'s' if n != 1 else ''}"


_load = load


@dataclass(frozen=True)
class MissionState:
    mission_id: str
    status: str  # CREATED or IN_PROGRESS
    hours_since_created: float
    hours_since_oldest_open_offer: float | None  # None: no offer waiting
    hours_in_progress: float | None  # since the first acceptance, for IN_PROGRESS
    has_volunteer: bool  # an offer waiting or accepted


def stall(m: MissionState) -> tuple[str, int] | None:
    """The reminder stage and how many hours, or None if the mission is moving."""
    if m.status == "IN_PROGRESS" and m.hours_in_progress is not None and m.hours_in_progress >= NOT_COMPLETED_HOURS:
        return "NOT_COMPLETED", int(m.hours_in_progress)
    if m.status == "CREATED":
        if m.hours_since_oldest_open_offer is not None and m.hours_since_oldest_open_offer >= OFFER_UNANSWERED_HOURS:
            return "OFFER_UNANSWERED", int(m.hours_since_oldest_open_offer)
        if not m.has_volunteer and m.hours_since_created >= NO_VOLUNTEER_HOURS:
            return "NO_VOLUNTEER", int(m.hours_since_created)
    return None

"""The copilot's specialists: each owns a set of tools and a short brief."""

from dataclasses import dataclass

from ...tools import operations, organization, pictures, requests, suggestions
from ...tools.base import Me, Tool

_ALL = {
    t.name: t for t in [*requests.TOOLS, *organization.TOOLS, *operations.TOOLS, *suggestions.TOOLS, *pictures.TOOLS]
}


@dataclass(frozen=True)
class Specialist:
    name: str
    description: str
    brief: str
    tool_names: tuple[str, ...]

    def tools(self, me: Me) -> list[Tool]:
        return [_ALL[n] for n in self.tool_names if _ALL[n].allowed(me)]


SPECIALISTS: tuple[Specialist, ...] = (
    Specialist(
        "requests",
        "Posting or changing requests for aid inside an event, and appeals for money outside events.",
        "Help the user post or change a request. A request needs an active event, a title, a description, one of the "
        "public places and at least one item (category, description, quantity and an allowed unit). An appeal is "
        "money only (category MONETARY, unit TRNSK) and has no event.",
        (
            "list_categories",
            "list_places",
            "find_events",
            "get_event_needs",
            "list_my_requests",
            "get_request",
            "create_event_request",
            "create_appeal",
            "add_request_item",
            "edit_request",
        ),
    ),
    Specialist(
        "donations",
        "Finding what needs money and donating USDC to it.",
        "Help the user find funds items (type FUNDS, status OPEN) in events or appeals and donate. Show what is still "
        "needed before asking how much to give. A user can't donate to their own request.",
        ("find_events", "get_event_needs", "find_appeals", "donate"),
    ),
    Specialist(
        "events",
        "Creating events, inviting a lead or participants, featuring, and answering an event invitation (with stock).",
        "Help with events. The admin creates an event, invites a verified organization to lead it and may feature it. "
        "The lead's coordinator invites participants. An invited organization's admin or lead coordinator accepts, "
        "declaring some of its stock, or declines.",
        (
            "find_events",
            "list_admin_events",
            "list_organizations",
            "list_my_invitations",
            "list_my_org_inventory",
            "create_event",
            "invite_event_lead",
            "feature_event",
            "invite_participant",
            "answer_invitation",
            "set_event_cover",
        ),
    ),
    Specialist(
        "allocation",
        "Matching declared stock to request items in an event, and deciding proposals for the user's own stock.",
        "Help allocate stock. The event lead's coordinator proposes declared stock (same category and unit) for a "
        "request item; the owning organization's coordinator accepts or rejects. Check what is left before proposing.",
        (
            "get_event_detail",
            "get_event_needs",
            "list_event_proposals",
            "list_proposals_for_my_org",
            "propose_allocation",
            "withdraw_proposal",
            "decide_proposal",
        ),
    ),
    Specialist(
        "organization",
        "Applying for an organization, managing members and volunteers, the organization's stock, and pictures (profile picture, logo, item pictures).",
        "Help run the organization: apply for one, add, change or remove members, mark volunteers, add or update stock. "
        "Pictures use an image the user attached in this conversation; if there is none, ask them to attach one.",
        (
            "my_application",
            "list_my_org_members",
            "list_my_org_inventory",
            "list_categories",
            "list_places",
            "apply_for_organization",
            "add_member",
            "change_member",
            "remove_member",
            "add_stock",
            "update_stock",
            "set_profile_picture",
            "set_org_logo",
            "set_item_picture",
        ),
    ),
    Specialist(
        "missions",
        "Missions: offering them to volunteers, answering an offer, completing one with attached photos, and cancelling a portion.",
        "Help with missions. A coordinator offers a mission to one of the organization's volunteers; a volunteer "
        "accepts or declines; a mission can be cancelled with a reason. An accepted volunteer completes a mission in "
        "progress with 1 to 5 photos the user attached in this conversation; if there are none, ask for them.",
        (
            "list_org_missions",
            "get_mission",
            "list_my_org_members",
            "list_my_volunteer_offers",
            "offer_mission",
            "answer_volunteer_offer",
            "cancel_mission",
            "complete_mission",
        ),
    ),
    Specialist(
        "admin",
        "Administration: organization applications and account suspension.",
        "Help the system administrator review organization applications (with a reason) and suspend or reactivate accounts.",
        ("list_org_applications", "find_accounts", "review_organization", "set_account_status"),
    ),
    Specialist(
        "suggestions",
        "Agent suggestions and urgency: urgency scores and overriding them, asking for allocation suggestions now, and seeing or deciding suggestions waiting for a decision.",
        "Help with what the agents propose. Show urgency with its breakdown; a lead coordinator may override a score "
        "with a reason. 'Suggest allocations' works out stock for an event's open items now and shows each as a card; "
        "nothing changes until a suggestion is approved, and approving stock only sends proposals the owners still "
        "accept. To approve or reject, use decide_suggestion with the user's reason.",
        (
            "find_events",
            "get_event_needs",
            "list_event_urgency",
            "suggest_allocation",
            "list_suggestions",
            "override_urgency",
            "decide_suggestion",
        ),
    ),
    Specialist(
        "help",
        "Questions about Clarix, events, appeals, or the user's own requests; anything that changes nothing.",
        "Answer questions using what you can look up. If the user wants to change something, say what you can do for them.",
        (
            "find_events",
            "get_event_needs",
            "get_event_briefing",
            "find_appeals",
            "list_my_requests",
            "list_organizations",
        ),
    ),
)

BY_NAME = {s.name: s for s in SPECIALISTS}


def available(me: Me) -> list[Specialist]:
    return [s for s in SPECIALISTS if s.tools(me)]

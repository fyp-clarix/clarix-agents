"""The copilot's specialists: each owns a set of tools and a short brief."""

from dataclasses import dataclass

from ...tools import operations, organization, pictures, requests, suggestions
from ...tools.base import Me, Tool

_ALL = {
    t.name: t for t in [*requests.TOOLS, *organization.TOOLS, *operations.TOOLS, *suggestions.TOOLS, *pictures.TOOLS]
}


def tool_named(name: str) -> Tool | None:
    """A copilot tool by name: how a nudge builds the same call a chat card would (see watchers/)."""
    return _ALL.get(name)


@dataclass(frozen=True)
class Specialist:
    name: str
    description: str
    brief: str
    tool_names: tuple[str, ...]
    # How a good coordinator handles this: what to ask about before a card, and what to offer after it.
    playbook: str = ""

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
        playbook="Before the card: a description of the situation, the place, and every item in full (quantity, unit and what exactly is needed); then ask once whether anything else is needed. After: offer to add another item or show the event's needs.",
    ),
    Specialist(
        "donations",
        "Finding what needs money and donating USDC to it.",
        "Help the user find funds items (type FUNDS, status OPEN) in events or appeals and donate. Show what is still "
        "needed before asking how much to give. A user can't donate to their own request.",
        ("find_events", "get_event_needs", "find_appeals", "donate"),
        playbook="Before the card: show what each item still needs, then ask which item and how much. After: offer another item or appeal that is still short.",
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
        playbook="Creating an event: before the card, also ask, a question or two at a time, for a description, a cover image (they can attach one), which verified organization should lead it (offer the names from list_organizations), and whether to feature it on the home page. Inviting participants: offer the verified organizations not yet in it. Answering an invitation: show the organization's stock and ask what to declare and how much. After: offer whatever was skipped (cover, lead invitation, featuring) or more invitations.",
    ),
    Specialist(
        "allocation",
        "Matching declared stock to request items in an event, and deciding proposals for the user's own stock.",
        "Help allocate stock. The event lead's coordinators allocate declared stock (same category and unit) to a "
        "request item. Any organization's own stock is committed at once and becomes a mission; another organization's "
        "stock is a proposal that organization's coordinator accepts or rejects. An organization never proposes to "
        "itself. A coordinator of a participating organization that is not the lead may only commit its own stock. "
        "Check what is left before allocating. The user names events and requests by title, never by id: find the "
        "event with list_my_org_events (or find_events), then the request and its items by title in get_event_needs. "
        "Never ask the user for an id.",
        (
            "list_my_org_events",
            "find_events",
            "get_event_detail",
            "get_event_needs",
            "list_event_proposals",
            "list_proposals_for_my_org",
            "propose_allocation",
            "withdraw_proposal",
            "decide_proposal",
        ),
        playbook="Before allocating: show what the item still needs and the matching stock (owner, how much is left), and say whether it commits now (the user's own stock) or waits for the owner. After: offer the next open item, or agent suggestions for the event.",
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
        playbook="Adding a member: ask their role and whether they volunteer. Adding stock: ask the quantity, a low-stock level, and whether to attach a picture. After: offer an item picture or more stock.",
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
        playbook="Offering a mission: suggest the organization's volunteers, least busy first. Completing one: ask for 1 to 5 photos as proof. After: offer the next open mission.",
    ),
    Specialist(
        "admin",
        "Administration: organization applications and account suspension.",
        "Help the system administrator review organization applications (with a reason) and suspend or reactivate accounts.",
        ("list_org_applications", "find_accounts", "review_organization", "set_account_status"),
        playbook="Reviewing an organization or suspending an account: ask for the reason. After: offer the next pending application.",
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
        playbook="Walk through each suggestion's reasoning before asking for a decision, and ask for the reason. After: offer the next pending suggestion.",
    ),
    Specialist(
        "help",
        "Questions about Clarix, events, appeals, or the user's own requests; anything that changes nothing.",
        "Answer questions using what you can look up. You can't make changes yourself, but the copilot can: if the user "
        "wants a change, never say it can't be done; say what will happen and ask them to confirm they want it.",
        (
            "find_events",
            "get_event_needs",
            "get_event_briefing",
            "find_appeals",
            "list_my_requests",
            "list_organizations",
        ),
        playbook="When the answer points to something the user could do, offer to do it for them.",
    ),
)

BY_NAME = {s.name: s for s in SPECIALISTS}


def available(me: Me) -> list[Specialist]:
    return [s for s in SPECIALISTS if s.tools(me)]

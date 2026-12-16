"""The background agents' reads, all from the read-only ``agent`` views (values always passed as parameters)."""

from typing import Any

from .db import fetch, fetch_one

# Portions that count toward an item: active or completed commitments, less anything cancelled from them.
_COVERED_GOODS = """
    COALESCE((SELECT SUM(c."acceptedQuantity" - COALESCE(c."cancelledQuantity", 0)) FROM agent.commitment c
              WHERE c."itemId" = i."id" AND c."status" IN ('ACTIVE', 'COMPLETED')), 0)"""
_COVERED_FUNDS = """COALESCE((SELECT f."confirmedAmount" FROM agent.item_funding f WHERE f."itemId" = i."id"), 0)"""


async def request_for_triage(request_id: str) -> dict[str, Any] | None:
    return await fetch_one(
        """SELECT r."id", r."eventId", r."requestingOrganizationId", r."locationId", r."status", r."createdAt",
                  length(r."description") AS "descriptionLength",
                  (SELECT count(*) FROM agent.request o WHERE o."locationId" = r."locationId" AND o."status" = 'OPEN'
                     AND o."id" <> r."id")::int AS "openSamePlace"
           FROM agent.request r WHERE r."id" = %s""",
        request_id,
    )


async def open_items_for_triage(request_id: str) -> list[dict[str, Any]]:
    return await fetch(
        f"""SELECT i."id", cat."code" AS "category", i."type", i."unit", i."targetQuantity"::float AS "target",
                   (CASE WHEN i."type" = 'FUNDS' THEN {_COVERED_FUNDS} ELSE {_COVERED_GOODS} END)::float AS "covered",
                   (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY o."targetQuantity")
                      FROM agent.item o WHERE o."categoryId" = i."categoryId" AND o."unit" = i."unit")::float AS "usual"
            FROM agent.item i JOIN agent.category cat ON cat."id" = i."categoryId"
            WHERE i."requestId" = %s AND i."status" = 'OPEN'
            ORDER BY i."id\"""",
        request_id,
    )


async def last_urgency_hash(request_id: str) -> str | None:
    row = await fetch_one(
        """SELECT u."safeInputSnapshot"->>'inputHash' AS "hash" FROM agent.urgency u
           WHERE u."requestId" = %s ORDER BY u."assessedAt" DESC LIMIT 1""",
        request_id,
    )
    return row["hash"] if row else None


async def open_request_ids() -> list[str]:
    rows = await fetch("""SELECT "id" FROM agent.request WHERE "status" = 'OPEN' ORDER BY "id\"""")
    return [r["id"] for r in rows]


async def request_event(request_id: str) -> str | None:
    row = await fetch_one("""SELECT "eventId" FROM agent.request WHERE "id" = %s""", request_id)
    return row["eventId"] if row else None


async def participation_event(participation_id: str) -> str | None:
    row = await fetch_one("""SELECT "eventId" FROM agent.participation WHERE "id" = %s""", participation_id)
    return row["eventId"] if row else None


async def assignment_event(assignment_id: str) -> str | None:
    row = await fetch_one(
        """SELECT p."eventId" FROM agent.assignment a JOIN agent.stock s ON s."id" = a."stockContributionId"
           JOIN agent.participation p ON p."id" = s."participationId" WHERE a."id" = %s""",
        assignment_id,
    )
    return row["eventId"] if row else None


async def active_event_ids() -> list[str]:
    rows = await fetch("""SELECT "id" FROM agent.event WHERE "status" = 'ACTIVE' ORDER BY "id\"""")
    return [r["id"] for r in rows]


async def event_lead(event_id: str) -> dict[str, Any] | None:
    return await fetch_one(
        """SELECT e."status", p."organizationId" FROM agent.event e
           LEFT JOIN agent.participation p ON p."eventId" = e."id" AND p."role" = 'LEAD' AND p."status" = 'ACTIVE'
           WHERE e."id" = %s""",
        event_id,
    )


async def open_needs(event_id: str) -> list[dict[str, Any]]:
    """Open goods and service items of the event's open requests, with what is still uncovered and their urgency."""
    return await fetch(
        f"""SELECT i."id" AS "itemId", r."id" AS "requestId", r."title" AS "requestTitle", i."description",
                   cat."code" AS "category", i."unit", i."targetQuantity"::float AS "target",
                   EXISTS (SELECT 1 FROM agent.urgency u WHERE u."requestId" = r."id") AS "scored",
                   {_COVERED_GOODS}::float AS "covered",
                   COALESCE((SELECT SUM(a."quantity") FROM agent.assignment a
                             WHERE a."itemId" = i."id" AND a."status" = 'PROPOSED'), 0)::float AS "proposed",
                   COALESCE((SELECT COALESCE(u."overrideScore", u."score") FROM agent.urgency u
                             WHERE u."requestId" = r."id" ORDER BY u."assessedAt" DESC LIMIT 1), 50)::float AS "urgency",
                   l."latitude"::float AS "lat", l."longitude"::float AS "lon"
            FROM agent.item i
            JOIN agent.request r ON r."id" = i."requestId"
            JOIN agent.category cat ON cat."id" = i."categoryId"
            JOIN agent.location l ON l."id" = r."locationId"
            WHERE r."eventId" = %s AND r."status" = 'OPEN' AND i."status" = 'OPEN' AND i."type" <> 'FUNDS'
            ORDER BY i."id\"""",
        event_id,
    )


async def event_stock(event_id: str) -> list[dict[str, Any]]:
    """Declared stock still available to the event, with its owner and where it is kept. What is left excludes
    proposals still waiting for their owner, so the same stock is never suggested twice."""
    rows = await fetch(
        """SELECT s."id", s."organizationId" AS "ownerId", o."name" AS "ownerName", s."name", cat."code" AS "category",
                  s."unit", l."name" AS "place",
                  (s."remainingQuantity" - COALESCE((SELECT SUM(a."quantity") FROM agent.assignment a
                     WHERE a."stockContributionId" = s."id" AND a."status" = 'PROPOSED'), 0))::float AS "remaining",
                  l."latitude"::float AS "lat", l."longitude"::float AS "lon"
           FROM agent.stock s
           JOIN agent.participation p ON p."id" = s."participationId"
           JOIN agent.organization o ON o."id" = s."organizationId"
           JOIN agent.category cat ON cat."id" = s."categoryId"
           JOIN agent.location l ON l."id" = s."locationId"
           WHERE s."eventId" = %s AND s."status" = 'ACTIVE' AND p."status" = 'ACTIVE' AND s."remainingQuantity" > 0
           ORDER BY s."id\"""",
        event_id,
    )
    return [r for r in rows if r["remaining"] > 0]


async def holders_outside_event(event_id: str, category: str, unit: str) -> list[dict[str, Any]]:
    """Verified organizations not taking part in the event that hold this kind of stock: who the lead could invite."""
    return await fetch(
        """SELECT o."id" AS "organizationId", o."name", SUM(inv."availableQuantity")::float AS "available"
           FROM agent.inventory inv
           JOIN agent.organization o ON o."id" = inv."organizationId" AND o."verificationStatus" = 'VERIFIED'
           JOIN agent.category cat ON cat."id" = inv."categoryId"
           WHERE cat."code" = %s AND inv."unit" = %s AND inv."availableQuantity" > 0
             AND NOT EXISTS (SELECT 1 FROM agent.participation p WHERE p."eventId" = %s
                             AND p."organizationId" = o."id" AND p."status" IN ('ACTIVE', 'PENDING'))
           GROUP BY o."id", o."name" ORDER BY "available" DESC, o."id" LIMIT 5""",
        category,
        unit,
        event_id,
    )


async def pending_hashes(event_id: str) -> dict[tuple[str, str], str | None]:
    """Each still-pending automated suggestion's input hash, by (type, item)."""
    rows = await fetch(
        """SELECT "type", "itemId", "inputHash" FROM agent.recommendation
           WHERE "eventId" = %s AND "status" = 'PENDING' AND "source" = 'AUTOMATED'""",
        event_id,
    )
    return {(r["type"], r["itemId"]): r["inputHash"] for r in rows}


# ── Phase 4: missions, volunteers, flags, briefings ──


async def open_missions_without_volunteer(
    org_id: str | None = None, event_id: str | None = None
) -> list[dict[str, Any]]:
    """Open missions with no offer waiting or accepted, with who already declined them: one organization's, one
    event's, or (with neither) all of them."""
    return await fetch(
        """SELECT m."id", m."contributorOrganizationId" AS "orgId", m."itemId", r."eventId", i."unit",
                  m."acceptedQuantity"::float AS "quantity",
                  COALESCE(ARRAY(SELECT v."membershipId"::text FROM agent.volunteer_offer v
                                 WHERE v."missionId" = m."id" AND v."status" = 'DECLINED'), '{}') AS "declined"
           FROM agent.mission m
           JOIN agent.item i ON i."id" = m."itemId"
           JOIN agent.request r ON r."id" = i."requestId"
           WHERE m."status" = 'CREATED'
             AND (%s::uuid IS NULL OR m."contributorOrganizationId" = %s::uuid)
             AND (%s::uuid IS NULL OR r."eventId" = %s::uuid)
             AND NOT EXISTS (SELECT 1 FROM agent.volunteer_offer v WHERE v."missionId" = m."id" AND v."status" IN ('OFFERED', 'ACCEPTED'))
           ORDER BY m."id\"""",
        org_id,
        org_id,
        event_id,
        event_id,
    )


async def org_volunteers(org_id: str) -> list[dict[str, Any]]:
    """An organization's active volunteer members with how many missions they're on (accepted, not finished)."""
    return await fetch(
        """SELECT ms."id" AS "membershipId", p."displayName" AS "name",
                  (SELECT count(*) FROM agent.volunteer_offer v JOIN agent.mission m ON m."id" = v."missionId"
                   WHERE v."membershipId" = ms."id" AND v."status" = 'ACCEPTED' AND m."status" IN ('CREATED', 'IN_PROGRESS'))::int AS "active"
           FROM agent.membership ms JOIN agent.person p ON p."id" = ms."accountId"
           WHERE ms."organizationId" = %s AND ms."status" = 'ACTIVE' AND ms."volunteerEnabled" AND p."status" = 'ACTIVE'
           ORDER BY ms."id\"""",
        org_id,
    )


async def moving_missions() -> list[dict[str, Any]]:
    """Missions still open or in progress, with when they started, the oldest offer waiting and the first acceptance."""
    return await fetch(
        """SELECT m."id", m."status", m."createdAt",
                  (SELECT min(v."offeredAt") FROM agent.volunteer_offer v WHERE v."missionId" = m."id" AND v."status" = 'OFFERED') AS "oldestOffer",
                  (SELECT min(v."acceptedAt") FROM agent.volunteer_offer v WHERE v."missionId" = m."id" AND v."status" = 'ACCEPTED') AS "firstAccepted",
                  EXISTS (SELECT 1 FROM agent.volunteer_offer v WHERE v."missionId" = m."id" AND v."status" IN ('OFFERED', 'ACCEPTED')) AS "hasVolunteer"
           FROM agent.mission m WHERE m."status" IN ('CREATED', 'IN_PROGRESS') ORDER BY m."id\""""
    )


async def open_requests_for_flags() -> list[dict[str, Any]]:
    return await fetch(
        """SELECT r."id", r."eventId", r."title", r."submittedById", r."locationId", r."createdAt",
                  l."latitude"::float AS "latitude", l."longitude"::float AS "longitude",
                  ARRAY(SELECT DISTINCT c."code" FROM agent.item i JOIN agent.category c ON c."id" = i."categoryId"
                        WHERE i."requestId" = r."id") AS "categories"
           FROM agent.request r JOIN agent.location l ON l."id" = r."locationId" WHERE r."status" = 'OPEN' ORDER BY r."id\""""
    )


async def open_appeals_for_flags() -> list[dict[str, Any]]:
    return await fetch(
        """WITH appeal AS (
             SELECT r."id", r."title", r."submittedById", r."createdAt",
                    (SELECT SUM(i."targetQuantity") FROM agent.item i WHERE i."requestId" = r."id")::float AS "target"
             FROM agent.request r WHERE r."eventId" IS NULL)
           SELECT a."id", a."title", a."target", p."createdAt" AS "accountCreatedAt",
                  (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY o."target") FROM appeal o)::float AS "usual",
                  (SELECT count(*) FROM appeal o WHERE o."submittedById" = a."submittedById"
                     AND o."createdAt" > now() - interval '24 hours')::int AS "lastDay"
           FROM appeal a JOIN agent.request r ON r."id" = a."id" JOIN agent.person p ON p."id" = a."submittedById"
           WHERE r."status" = 'OPEN' ORDER BY a."id\""""
    )


async def raised(subject_keys: list[str]) -> dict[str, set[str | None]]:
    """For each subject key, the input hashes of suggestions already raised (pending or decided)."""
    if not subject_keys:
        return {}
    rows = await fetch(
        """SELECT "subjectKey", "inputHash" FROM agent.recommendation WHERE "subjectKey" = ANY(%s) AND "status" <> 'STALE'""",
        subject_keys,
    )
    out: dict[str, set[str | None]] = {}
    for r in rows:
        out.setdefault(r["subjectKey"], set()).add(r["inputHash"])
    return out


async def last_briefing_hash(event_id: str) -> str | None:
    row = await fetch_one(
        """SELECT "factsHash" FROM agent.briefing WHERE "eventId" = %s ORDER BY "createdAt" DESC LIMIT 1""", event_id
    )
    return row["factsHash"] if row else None


async def event_facts(event_id: str) -> dict[str, Any]:
    """The figures an event briefing is written from: nothing personal, only titles, counts and quantities."""
    event = await fetch_one("""SELECT "title" FROM agent.event WHERE "id" = %s""", event_id)
    urgent = await fetch(
        """SELECT r."title", COALESCE(u."overrideScore", u."score")::float AS "score"
           FROM agent.request r
           JOIN LATERAL (SELECT * FROM agent.urgency x WHERE x."requestId" = r."id" ORDER BY x."assessedAt" DESC LIMIT 1) u ON true
           WHERE r."eventId" = %s AND r."status" = 'OPEN' ORDER BY "score" DESC, r."id" LIMIT 5""",
        event_id,
    )
    coverage = await fetch(
        f"""SELECT c."name" AS "category", i."unit", SUM(i."targetQuantity")::float AS "needed",
                   SUM({_COVERED_GOODS})::float AS "covered"
            FROM agent.item i JOIN agent.request r ON r."id" = i."requestId" JOIN agent.category c ON c."id" = i."categoryId"
            WHERE r."eventId" = %s AND i."type" <> 'FUNDS'
            GROUP BY c."name", i."unit" ORDER BY c."name", i."unit\"""",
        event_id,
    )
    shortages = await fetch(
        """SELECT i."description", (rec."proposedAction"->>'shortfall')::float AS "shortfall", i."unit"
           FROM agent.recommendation rec JOIN agent.item i ON i."id" = rec."itemId"
           WHERE rec."eventId" = %s AND rec."type" = 'SHORTAGE_ALERT' AND rec."status" = 'PENDING' ORDER BY i."description\"""",
        event_id,
    )
    missions = await fetch(
        """SELECT m."status", count(*)::int AS "count" FROM agent.mission m JOIN agent.item i ON i."id" = m."itemId"
           JOIN agent.request r ON r."id" = i."requestId" WHERE r."eventId" = %s GROUP BY m."status" ORDER BY m."status\"""",
        event_id,
    )
    counts = await fetch_one(
        """SELECT (SELECT count(*) FROM agent.request WHERE "eventId" = %s AND "status" = 'OPEN')::int AS "openRequests",
                  (SELECT count(*) FROM agent.recommendation WHERE "eventId" = %s AND "status" = 'PENDING')::int AS "pendingSuggestions\"""",
        event_id,
        event_id,
    )
    return {
        "event": event["title"] if event else "",
        "openRequests": counts["openRequests"] if counts else 0,
        "pendingSuggestions": counts["pendingSuggestions"] if counts else 0,
        "mostUrgent": [{"title": u["title"], "score": round(u["score"], 1)} for u in urgent],
        "coverage": [
            {"category": c["category"], "unit": c["unit"], "needed": c["needed"], "covered": c["covered"]}
            for c in coverage
        ],
        "shortages": [{"item": s["description"], "shortfall": s["shortfall"], "unit": s["unit"]} for s in shortages],
        "missions": {m["status"]: m["count"] for m in missions},
    }


async def recent_completions_for_evidence(days: int = 14) -> list[dict[str, Any]]:
    """Completions declared in the last ``days`` days, with their event, item, request and acceptance time."""
    return await fetch(
        """SELECT d."id", d."commitmentId", d."submittedAt", c."createdAt" AS "acceptedAt", m."id" AS "missionId",
                  i."id" AS "itemId", i."description" AS "itemDescription", r."id" AS "requestId", r."title" AS "requestTitle",
                  r."eventId", c."acceptedQuantity"::float AS "quantity", i."unit", cat."name" AS "category"
           FROM agent.completion d
           JOIN agent.commitment c ON c."id" = d."commitmentId"
           JOIN agent.mission m ON m."commitmentId" = c."id"
           JOIN agent.item i ON i."id" = c."itemId"
           JOIN agent.category cat ON cat."id" = i."categoryId"
           JOIN agent.request r ON r."id" = i."requestId"
           WHERE d."submittedAt" > now() - make_interval(days => %s)
           ORDER BY d."submittedAt", d."id\"""",
        days,
    )


async def proofs(declaration_ids: list[str]) -> list[dict[str, Any]]:
    """Proof photo fingerprints (hash and size, never the picture or where it is stored) of these completions."""
    if not declaration_ids:
        return []
    return await fetch(
        """SELECT p."id", p."declarationId", p."sha256", p."byteSize" FROM agent.proof p
           WHERE p."declarationId" = ANY(%s::uuid[]) ORDER BY p."declarationId", p."uploadedAt", p."id\"""",
        declaration_ids,
    )


async def hashes_used_elsewhere(declaration_id: str, hashes: list[str]) -> set[str]:
    """Which of these photo hashes are also attached to a different completion (any time, any event)."""
    if not hashes:
        return set()
    rows = await fetch(
        """SELECT DISTINCT p."sha256" FROM agent.proof p WHERE p."sha256" = ANY(%s) AND p."declarationId" <> %s::uuid""",
        hashes,
        declaration_id,
    )
    return {r["sha256"] for r in rows}


# ── The copilot's watchers and /v1/matches (2026-12-16): one event, one mission or one organization at a time ──

_URGENCY = """(SELECT COALESCE(u."overrideScore", u."score") FROM agent.urgency u
               WHERE u."requestId" = r."id" ORDER BY u."assessedAt" DESC LIMIT 1)::float"""


async def mission_event(mission_id: str) -> str | None:
    row = await fetch_one(
        """SELECT r."eventId" FROM agent.mission m JOIN agent.item i ON i."id" = m."itemId"
           JOIN agent.request r ON r."id" = i."requestId" WHERE m."id" = %s""",
        mission_id,
    )
    return row["eventId"] if row else None


async def event_for(event_id: str, org_id: str) -> dict[str, Any] | None:
    """An event with its lead and this organization's place in it (``myRole`` is None when it takes no part)."""
    return await fetch_one(
        """SELECT e."id", e."title", e."status", lead."organizationId" AS "leadId", lo."name" AS "leadName",
                  (SELECT p."role" FROM agent.participation p WHERE p."eventId" = e."id"
                     AND p."organizationId" = %s AND p."status" = 'ACTIVE' LIMIT 1) AS "myRole"
           FROM agent.event e
           LEFT JOIN agent.participation lead ON lead."eventId" = e."id" AND lead."role" = 'LEAD'
                AND lead."status" = 'ACTIVE'
           LEFT JOIN agent.organization lo ON lo."id" = lead."organizationId"
           WHERE e."id" = %s""",
        org_id,
        event_id,
    )


async def org_active_events(org_id: str) -> list[dict[str, Any]]:
    """Active events this organization takes part in, with its role in each."""
    return await fetch(
        """SELECT e."id", e."title", p."role" FROM agent.participation p JOIN agent.event e ON e."id" = p."eventId"
           WHERE p."organizationId" = %s AND p."status" = 'ACTIVE' AND e."status" = 'ACTIVE' ORDER BY e."id\"""",
        org_id,
    )


async def holders_outside(event_id: str) -> list[dict[str, Any]]:
    """Verified organizations outside the event with stock on hand, by kind: who the lead could invite for a gap."""
    return await fetch(
        """SELECT cat."code" AS "category", inv."unit", o."id" AS "organizationId", o."name",
                  SUM(inv."availableQuantity")::float AS "available"
           FROM agent.inventory inv
           JOIN agent.organization o ON o."id" = inv."organizationId" AND o."verificationStatus" = 'VERIFIED'
           JOIN agent.category cat ON cat."id" = inv."categoryId"
           WHERE inv."availableQuantity" > 0
             AND NOT EXISTS (SELECT 1 FROM agent.participation p WHERE p."eventId" = %s
                             AND p."organizationId" = o."id" AND p."status" IN ('ACTIVE', 'PENDING'))
           GROUP BY cat."code", inv."unit", o."id", o."name"
           ORDER BY cat."code", inv."unit", "available" DESC, o."id\"""",
        event_id,
    )


async def proposals_for_owner(
    org_id: str, event_id: str | None = None, assignment_id: str | None = None
) -> list[dict[str, Any]]:
    """Proposals waiting on this organization's decision (oldest first), each with what its stock has now, what
    other waiting proposals ask of the same stock, and whether its item still needs it."""
    return await fetch(
        f"""SELECT a."id", a."quantity"::float AS "quantity", a."itemId", a."stockContributionId" AS "stockId",
                   s."name" AS "stockName", s."unit", s."remainingQuantity"::float AS "stockNow",
                   s."status" AS "stockStatus",
                   COALESCE((SELECT SUM(o."quantity") FROM agent.assignment o WHERE o."stockContributionId" = s."id"
                             AND o."status" = 'PROPOSED' AND o."id" <> a."id"), 0)::float AS "otherWaiting",
                   (SELECT count(*) FROM agent.assignment o WHERE o."stockContributionId" = s."id"
                      AND o."status" = 'PROPOSED' AND o."id" <> a."id")::int AS "otherCount",
                   i."description" AS "item", i."status" AS "itemStatus", i."targetQuantity"::float AS "target",
                   {_COVERED_GOODS}::float AS "covered",
                   r."id" AS "requestId", r."title" AS "requestTitle", r."status" AS "requestStatus",
                   e."id" AS "eventId", e."title" AS "eventTitle", e."status" AS "eventStatus",
                   {_URGENCY} AS "urgency"
            FROM agent.assignment a
            JOIN agent.stock s ON s."id" = a."stockContributionId"
            JOIN agent.item i ON i."id" = a."itemId"
            JOIN agent.request r ON r."id" = i."requestId"
            JOIN agent.event e ON e."id" = s."eventId"
            WHERE a."status" = 'PROPOSED' AND s."organizationId" = %s
              AND (%s::uuid IS NULL OR s."eventId" = %s::uuid)
              AND (%s::uuid IS NULL OR a."id" = %s::uuid)
            ORDER BY a."createdAt", a."id" LIMIT 20""",
        org_id,
        event_id,
        event_id,
        assignment_id,
        assignment_id,
    )


async def org_created_missions(
    org_id: str, mission_id: str | None = None, event_id: str | None = None
) -> list[dict[str, Any]]:
    """An organization's missions nobody has started (oldest first), with who was offered, accepted or declined."""
    return await fetch(
        f"""SELECT m."id", m."itemId", r."eventId", i."unit", i."description" AS "item", r."title" AS "requestTitle",
                   m."acceptedQuantity"::float AS "quantity", m."createdAt", {_URGENCY} AS "urgency",
                   COALESCE(ARRAY(SELECT v."membershipId"::text FROM agent.volunteer_offer v
                                  WHERE v."missionId" = m."id" AND v."status" = 'DECLINED'), '{{}}') AS "declined",
                   COALESCE(ARRAY(SELECT v."membershipId"::text FROM agent.volunteer_offer v
                                  WHERE v."missionId" = m."id" AND v."status" = 'OFFERED'), '{{}}') AS "offered",
                   (SELECT count(*) FROM agent.volunteer_offer v
                      WHERE v."missionId" = m."id" AND v."status" = 'ACCEPTED')::int AS "accepted",
                   (SELECT min(v."offeredAt") FROM agent.volunteer_offer v
                      WHERE v."missionId" = m."id" AND v."status" = 'OFFERED') AS "oldestOffer"
            FROM agent.mission m
            JOIN agent.item i ON i."id" = m."itemId"
            JOIN agent.request r ON r."id" = i."requestId"
            WHERE m."status" = 'CREATED' AND m."contributorOrganizationId" = %s
              AND (%s::uuid IS NULL OR m."id" = %s::uuid)
              AND (%s::uuid IS NULL OR r."eventId" = %s::uuid)
            ORDER BY m."createdAt", m."id" LIMIT 20""",
        org_id,
        mission_id,
        mission_id,
        event_id,
        event_id,
    )


async def my_volunteer_offers(account_id: str) -> list[dict[str, Any]]:
    """This person's own offers still waiting or accepted, on missions not finished (oldest first)."""
    return await fetch(
        """SELECT v."id", v."status", v."missionId", m."status" AS "missionStatus",
                  m."acceptedQuantity"::float AS "quantity", i."unit", i."description" AS "item",
                  r."title" AS "requestTitle", l."name" AS "place",
                  EXISTS (SELECT 1 FROM agent.completion d WHERE d."commitmentId" = m."commitmentId") AS "completed"
           FROM agent.volunteer_offer v
           JOIN agent.membership ms ON ms."id" = v."membershipId" AND ms."status" = 'ACTIVE'
           JOIN agent.mission m ON m."id" = v."missionId"
           JOIN agent.item i ON i."id" = m."itemId"
           JOIN agent.request r ON r."id" = i."requestId"
           JOIN agent.location l ON l."id" = r."locationId"
           WHERE ms."accountId" = %s AND v."status" IN ('OFFERED', 'ACCEPTED')
             AND m."status" IN ('CREATED', 'IN_PROGRESS')
           ORDER BY v."offeredAt", v."id" LIMIT 20""",
        account_id,
    )


async def pending_invitations(org_id: str) -> list[dict[str, Any]]:
    """Event invitations this organization has not answered (oldest first)."""
    return await fetch(
        """SELECT p."id", p."eventId", p."role", e."title" AS "eventTitle", e."status" AS "eventStatus"
           FROM agent.participation p JOIN agent.event e ON e."id" = p."eventId"
           WHERE p."organizationId" = %s AND p."status" = 'PENDING' AND e."status" <> 'CLOSED'
           ORDER BY p."invitedAt", p."id" LIMIT 10""",
        org_id,
    )


async def own_open_requests(account_id: str, event_id: str) -> list[dict[str, Any]]:
    """Requests this person already has open in the event (newest first)."""
    return await fetch(
        """SELECT r."id", r."title", r."createdAt" FROM agent.request r
           WHERE r."submittedById" = %s AND r."eventId" = %s AND r."status" = 'OPEN'
           ORDER BY r."createdAt" DESC, r."id" LIMIT 5""",
        account_id,
        event_id,
    )


async def pending_applications() -> dict[str, Any]:
    """How many organizations wait for review, and the one waiting longest."""
    row = await fetch_one(
        """SELECT count(*)::int AS "count",
                  (SELECT o."id" FROM agent.organization o WHERE o."verificationStatus" = 'PENDING'
                     ORDER BY o."createdAt", o."id" LIMIT 1) AS "oldestId",
                  (SELECT o."name" FROM agent.organization o WHERE o."verificationStatus" = 'PENDING'
                     ORDER BY o."createdAt", o."id" LIMIT 1) AS "oldestName"
           FROM agent.organization WHERE "verificationStatus" = 'PENDING'"""
    )
    return row or {"count": 0, "oldestId": None, "oldestName": None}


async def org_inventory(org_id: str) -> list[dict[str, Any]]:
    """An organization's stock on hand, by row."""
    return await fetch(
        """SELECT inv."id", inv."name", cat."code" AS "category", inv."unit",
                  inv."availableQuantity"::float AS "available"
           FROM agent.inventory inv JOIN agent.category cat ON cat."id" = inv."categoryId"
           WHERE inv."organizationId" = %s ORDER BY inv."id\"""",
        org_id,
    )


async def stock_naming() -> list[dict[str, Any]]:
    """How stock rows are named across organizations, with their kind and unit and how many rows use each."""
    return await fetch(
        """SELECT lower(inv."name") AS "name", cat."code" AS "category", inv."unit", count(*)::int AS "rows"
           FROM agent.inventory inv JOIN agent.category cat ON cat."id" = inv."categoryId" AND cat."active"
           GROUP BY lower(inv."name"), cat."code", inv."unit"
           ORDER BY "rows" DESC, "name", cat."code", inv."unit" LIMIT 500"""
    )


async def most_urgent_uncovered(org_id: str) -> dict[str, Any] | None:
    """The most urgent open request, in an active event this organization leads, that still has an item with
    nothing committed or proposed for part of it."""
    return await fetch_one(
        f"""SELECT r."id", r."title", r."eventId", e."title" AS "eventTitle", {_URGENCY} AS "urgency"
            FROM agent.request r
            JOIN agent.event e ON e."id" = r."eventId" AND e."status" = 'ACTIVE'
            JOIN agent.participation p ON p."eventId" = e."id" AND p."organizationId" = %s
                 AND p."role" = 'LEAD' AND p."status" = 'ACTIVE'
            WHERE r."status" = 'OPEN'
              AND EXISTS (SELECT 1 FROM agent.item i WHERE i."requestId" = r."id" AND i."status" = 'OPEN'
                          AND i."type" <> 'FUNDS'
                          AND i."targetQuantity" > {_COVERED_GOODS}
                              + COALESCE((SELECT SUM(a."quantity") FROM agent.assignment a
                                          WHERE a."itemId" = i."id" AND a."status" = 'PROPOSED'), 0))
            ORDER BY "urgency" DESC NULLS LAST, r."id" LIMIT 1""",
        org_id,
    )

"""Delivery evidence review (evidence-v2): the rules, the photo reading, and the agent flagging without changing
anything."""

from datetime import UTC, datetime, timedelta

import pytest

from clarix_agents.graphs.background import evidence as graph
from clarix_agents.rules import evidence
from clarix_agents.rules.evidence import EvidenceFacts, Photo, PhotoReading

BIG = Photo("a" * 64, 900_000)
SMALL = Photo("b" * 64, 8_000)


def facts(
    minutes: float = 120,
    photos: tuple[Photo, ...] = (BIG,),
    elsewhere: frozenset[str] = frozenset(),
    reading: PhotoReading | None = None,
):
    return EvidenceFacts("d1", minutes, photos, elsewhere, reading)


def read(shows="YES", quantity="YES", fake=False, confidence=0.9) -> PhotoReading:
    return PhotoReading(shows, quantity, fake, confidence)


def test_a_sure_ai_reading_flags_on_its_own_and_a_doubtful_one_only_with_another_signal() -> None:
    assert evidence.reasons(facts(reading=read())) == []
    assert evidence.reasons(facts(reading=read(shows="NO"))) == [evidence.PHOTO_MISMATCH]
    assert evidence.reasons(facts(reading=read(fake=True))) == [evidence.NOT_A_PHOTO]
    # Not sure enough: only a doubt, which needs a second signal.
    assert evidence.reasons(facts(reading=read(shows="NO", confidence=0.5))) == []
    assert evidence.reasons(facts(minutes=3, reading=read(shows="UNSURE"))) == [evidence.PHOTO_DOUBT, evidence.TOO_FAST]


def test_the_quantity_check_is_off_for_the_test_photos() -> None:
    assert evidence.reasons(facts(reading=read(quantity="NO"))) == []


def test_ordinary_proof_is_not_flagged() -> None:
    assert evidence.reasons(facts()) == []
    # One weak signal alone is ordinary: a quick hand-over, or a small photo.
    assert evidence.reasons(facts(minutes=5)) == []
    assert evidence.reasons(facts(photos=(SMALL,))) == []


def test_a_photo_used_for_another_mission_is_enough_on_its_own() -> None:
    assert evidence.reasons(facts(elsewhere=frozenset({BIG.sha256}))) == [evidence.REUSED_PHOTO]


def test_weak_signals_flag_together_and_every_reason_is_listed() -> None:
    assert evidence.reasons(facts(minutes=3, photos=(SMALL,))) == [evidence.TOO_FAST, evidence.SMALL_PHOTOS]
    assert evidence.reasons(facts(photos=(BIG, BIG), minutes=4)) == [evidence.TOO_FAST, evidence.REPEATED_PHOTO]
    found = facts(minutes=2, photos=(SMALL, SMALL), elsewhere=frozenset({SMALL.sha256}))
    assert evidence.reasons(found) == [
        evidence.REUSED_PHOTO,
        evidence.TOO_FAST,
        evidence.SMALL_PHOTOS,
        evidence.REPEATED_PHOTO,
    ]
    assert (
        evidence.describe(evidence.REUSED_PHOTO, found) == "2 of 2 proof photos were already used for another mission"
    )


class Recorder:
    def __init__(self) -> None:
        self.posts: list[tuple[str, dict]] = []

    async def post(self, path: str, body: dict) -> dict:
        self.posts.append((path, body))
        return {}


@pytest.mark.asyncio
async def test_the_agent_raises_an_acknowledge_only_flag_for_the_lead_once(monkeypatch) -> None:
    now = datetime(2026, 12, 14, tzinfo=UTC)
    completion = {
        "id": "d1",
        "missionId": "m1",
        "itemId": "i1",
        "itemDescription": "Food packs",
        "requestId": "r1",
        "requestTitle": "Food",
        "eventId": "e1",
        "acceptedAt": now,
        "submittedAt": now + timedelta(minutes=4),
    }
    raised: dict[str, set] = {}

    async def completions(days: int = 14):
        return [completion, {**completion, "id": "d2", "missionId": "m2", "eventId": None}]

    async def proofs(_ids):
        return [{"id": "p1", "declarationId": "d1", "sha256": "c" * 64, "byteSize": 5_000}]

    async def elsewhere(_id, _hashes):
        return set()

    async def lead(_event_id):
        return {"organizationId": "lead-org"}

    async def already(_keys):
        return raised

    monkeypatch.setattr(graph.queries, "recent_completions_for_evidence", completions)
    monkeypatch.setattr(graph.queries, "proofs", proofs)
    monkeypatch.setattr(graph.queries, "hashes_used_elsewhere", elsewhere)
    monkeypatch.setattr(graph.queries, "event_lead", lead)
    monkeypatch.setattr(graph.queries, "raised", already)

    async def no_model(_backend, _c, _ids):
        return None

    monkeypatch.setattr(graph, "read_photos", no_model)

    backend = Recorder()
    assert await graph.review_evidence(backend) == 1
    # Only a recommendation: no mission, commitment or request route is called.
    assert [path for path, _ in backend.posts] == ["/internal/agent/recommendations"]
    body = backend.posts[0][1]
    assert body["type"] == "REVIEW_FLAG"
    assert body["reviewerOrganizationId"] == "lead-org"
    assert body["proposedAction"] == {
        "kind": "SUSPICIOUS_EVIDENCE",
        "missionId": "m1",
        "requestId": "r1",
        "reasons": ["TOO_FAST", "SMALL_PHOTOS"],
    }
    assert "itemId" not in body

    # The same inputs again: nothing new.
    raised["evidence:d1"] = {body["inputHash"]}
    assert await graph.review_evidence(Recorder()) == 0


class PhotoBackend:
    def __init__(self) -> None:
        self.fetched: list[str] = []

    async def get_bytes(self, path: str) -> tuple[bytes, str]:
        self.fetched.append(path)
        return b"webp", "image/webp"


@pytest.mark.asyncio
async def test_the_photos_are_read_once_and_the_reading_is_kept(monkeypatch) -> None:
    calls: list[str] = []

    async def model(item: str, photos):
        calls.append(item)
        assert photos == [(b"webp", "image/webp")]
        return graph.PhotoAnswer(
            shows_item="NO", quantity_plausible="UNSURE", not_a_real_photo=False, confidence=0.8, notes=["a cat"]
        )

    class Provider:
        provider = "gemini"
        redis_url = None

    monkeypatch.setattr(graph, "settings", lambda: Provider())
    monkeypatch.setattr(graph, "ask_model", model)
    monkeypatch.setattr(graph, "_memory", {})
    c = {
        "id": "d9",
        "missionId": "m9",
        "itemDescription": "Food packs",
        "category": "Food",
        "quantity": 40.0,
        "unit": "pack",
        "requestTitle": "Food",
    }
    backend = PhotoBackend()
    first = await graph.read_photos(backend, c, ["p1"])
    again = await graph.read_photos(backend, c, ["p1"])
    assert first == again == PhotoReading("NO", "UNSURE", False, 0.8, ("a cat",))
    assert backend.fetched == ["/internal/agent/missions/m9/proofs/p1"]
    assert len(calls) == 1 and "Food packs" in calls[0] and "40 pack" in calls[0]


@pytest.mark.asyncio
async def test_a_failing_model_leaves_only_the_code_checks(monkeypatch) -> None:
    async def broken(_item, _photos):
        raise RuntimeError("quota")

    class Provider:
        provider = "gemini"
        redis_url = None

    monkeypatch.setattr(graph, "settings", lambda: Provider())
    monkeypatch.setattr(graph, "ask_model", broken)
    monkeypatch.setattr(graph, "_memory", {})
    c = {
        "id": "d8",
        "missionId": "m8",
        "itemDescription": "x",
        "category": "y",
        "quantity": 1.0,
        "unit": "u",
        "requestTitle": "z",
    }
    assert await graph.read_photos(PhotoBackend(), c, ["p1"]) is None
    assert graph._memory == {}

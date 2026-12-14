"""Phase 4 rules: volunteer picks, stalled missions, duplicate and suspicious-appeal flags."""

from clarix_agents.rules import flags, missions
from clarix_agents.rules.flags import AppealFacts, RequestFacts
from clarix_agents.rules.missions import MissionState, OpenMission, Volunteer


def test_volunteers_are_the_least_busy_who_did_not_decline_within_the_cap() -> None:
    pool = [
        Volunteer("m1", "Aisyah", 2),
        Volunteer("m2", "Farid", 0),
        Volunteer("m3", "Hana", 0),
        Volunteer("m4", "Imran", 1),
    ]
    assert [v.name for v in missions.pick_volunteers(OpenMission("x", None, frozenset()), pool)] == ["Farid", "Hana"]
    assert [v.name for v in missions.pick_volunteers(OpenMission("x", None, frozenset({"m2"})), pool)] == [
        "Hana",
        "Imran",
    ]
    assert [v.name for v in missions.pick_volunteers(OpenMission("x", 1, frozenset()), pool)] == ["Farid"]
    assert missions.pick_volunteers(OpenMission("x", None, frozenset({"m1", "m2", "m3", "m4"})), pool) == []
    assert "Farid (no other missions)" in missions.explain_volunteers([pool[1]])


def state(status="CREATED", created=0.0, offer=None, progress=None, volunteer=False) -> MissionState:
    return MissionState("m", status, created, offer, progress, volunteer)


def test_a_mission_is_stalled_only_past_its_stage_threshold() -> None:
    assert missions.stall(state(created=10)) is None
    assert missions.stall(state(created=30)) == ("NO_VOLUNTEER", 30)
    assert missions.stall(state(created=30, volunteer=True)) is None  # someone is offered or accepted
    assert missions.stall(state(created=40, offer=25, volunteer=True)) == ("OFFER_UNANSWERED", 25)
    assert missions.stall(state("IN_PROGRESS", created=100, progress=50)) is None
    assert missions.stall(state("IN_PROGRESS", created=100, progress=80)) == ("NOT_COMPLETED", 80)


def req(id_: str, title: str, by: str = "u1", place: str = "p1", cats=("WATER",), hours: float = 0) -> RequestFacts:
    return RequestFacts(id_, title, by, place, frozenset(cats), hours)


def test_duplicates_need_the_same_place_and_category_close_in_time_and_similar_or_same_account() -> None:
    a = req("a", "Clean water for the fishing village", by="u1")
    b = req("b", "Clean water for fishing village families", by="u2", hours=5)
    other_place = req("c", "Clean water for the fishing village", by="u3", place="p2", hours=1)
    other_kind = req("d", "Clean water for the fishing village", by="u4", cats=("FOOD",), hours=2)
    too_late = req("e", "Clean water for the fishing village", by="u5", hours=100)
    same_account = req("f", "Tents for the beach houses", by="u1", hours=3)
    found = {
        (x.id, y.id): reason
        for x, y, _, reason in flags.duplicates([a, b, other_place, other_kind, too_late, same_account])
    }
    # c is at another place, d is another kind of need, e is too late; f shares only the account with a.
    assert found == {("a", "b"): "similar titles", ("a", "f"): "same account"}


def test_points_picked_within_a_kilometre_count_as_the_same_place() -> None:
    # 2026-12-14: picked points never share a location id, so nearness decides.
    near = RequestFacts("n1", "Clean water for the village", "u1", "x1", frozenset({"WATER"}), 0, 6.1254, 102.2381)
    close = RequestFacts("n2", "Clean water for village", "u2", "x2", frozenset({"WATER"}), 1, 6.1290, 102.2400)
    far = RequestFacts("n3", "Clean water for the village", "u3", "x3", frozenset({"WATER"}), 2, 6.2000, 102.2381)
    found = {(x.id, y.id) for x, y, _, _ in flags.duplicates([near, close, far])}
    assert found == {("n1", "n2")}


def test_a_suspicious_appeal_lists_every_reason_and_a_normal_one_none() -> None:
    normal = AppealFacts("x", "Water filters", 3, 500, 3, 1)
    assert flags.suspicious(normal) == []
    # A new account alone is not enough (in a freshly seeded demo every account is new); a huge target is.
    assert flags.suspicious(AppealFacts("n", "Water filters", 3, 2, 3, 1)) == []
    assert flags.suspicious(AppealFacts("h", "Big ask", 40, 500, 3, 1)) == [
        "asks for 40 USDC, over 5 times the usual 3"
    ]
    odd = AppealFacts("y", "Urgent cash", 40, 2, 3, 4)
    assert flags.suspicious(odd) == [
        "posted by an account under a day old",
        "asks for 40 USDC, over 5 times the usual 3",
        "4 appeals from the same account in a day",
    ]


FACTS = {
    "event": "Kelantan monsoon floods",
    "openRequests": 9,
    "pendingSuggestions": 4,
    "mostUrgent": [{"title": "Medicine for the clinic tent", "score": 71.1}],
    "coverage": [{"category": "Food", "unit": "pack", "needed": 160.0, "covered": 77.0}],
    "shortages": [{"item": "Nurses", "shortfall": 2.0, "unit": "person"}],
    "missions": {"COMPLETED": 4, "IN_PROGRESS": 5, "CREATED": 3},
}


def test_the_briefing_template_uses_only_its_facts() -> None:
    from clarix_agents.graphs.background import briefing

    text = briefing.template(FACTS)
    assert text.startswith("Kelantan monsoon floods has 9 open requests.")
    assert "Medicine for the clinic tent (71.1 of 100)" in text and "Nurses (2 person)" in text
    assert text.endswith("Waiting: 3 open missions and 4 suggestions to decide.")
    assert len(text) <= briefing.MAX_CHARS and briefing.grounded(text, FACTS)


async def test_a_long_model_briefing_falls_back_to_the_template(monkeypatch) -> None:
    from types import SimpleNamespace

    from clarix_agents.graphs.background import briefing

    class Model:
        async def ainvoke(self, _messages):
            return SimpleNamespace(content="Kelantan has 9 open requests. " * 20)

    monkeypatch.setattr(briefing, "missing_key_message", lambda: None)
    monkeypatch.setattr(briefing, "chat_model", Model)
    assert (await briefing.write(FACTS))[1] == "TEMPLATE"


async def test_a_model_briefing_with_an_invented_number_falls_back_to_the_template(monkeypatch) -> None:
    from types import SimpleNamespace

    from clarix_agents.graphs.background import briefing

    class Model:
        def __init__(self, text: str):
            self.text = text

        async def ainvoke(self, _messages):
            return SimpleNamespace(content=self.text)

    monkeypatch.setattr(briefing, "missing_key_message", lambda: None)
    good = "Kelantan has 9 open requests; medicine for the clinic tent is most urgent at 71.1. Nurses are short by 2."
    monkeypatch.setattr(briefing, "chat_model", lambda: Model(good))
    assert await briefing.write(FACTS) == (good, "MODEL")

    invented = "Kelantan has 9 open requests and 300 families are waiting."  # 300 is not in the facts
    monkeypatch.setattr(briefing, "chat_model", lambda: Model(invented))
    text, by = await briefing.write(FACTS)
    assert by == "TEMPLATE" and "300" not in text

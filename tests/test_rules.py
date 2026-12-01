"""The deterministic rules: same inputs, same outputs; breakdowns add up; the trade-off behaves as designed."""

import random

from clarix_agents.rules import matching, urgency
from clarix_agents.rules.matching import Need, Stock


def request(*items: urgency.ItemInput, hours: float = 10, org: bool = False, nearby: int = 0, description: int = 80):
    return urgency.RequestInput(tuple(items), hours, org, nearby, description)


def item(category: str = "FOOD", target: float = 100, covered: float = 0, usual: float | None = 100):
    return urgency.ItemInput(category, target, covered, usual)


def test_urgency_is_deterministic_and_its_breakdown_adds_up() -> None:
    r = request(item("WATER", 480, 100, 200), hours=30, org=True, nearby=2)
    first, second = urgency.assess(r), urgency.assess(r)
    assert first == second
    assert abs(sum(first.breakdown.values()) - first.score) < 0.011
    assert 0 <= first.score <= 100
    assert first.explanation.startswith(f"Urgency {first.score:g} of 100: drinking water need")


def test_urgency_ranks_needs_and_time_as_designed() -> None:
    water = urgency.assess(request(item("WATER")))
    clothing = urgency.assess(request(item("CLOTHING")))
    assert water.score > clothing.score

    fresh = urgency.assess(request(item(), hours=1))
    waiting = urgency.assess(request(item(), hours=72))
    assert waiting.score > fresh.score
    # Waiting stops counting once nothing is unmet.
    covered = urgency.assess(request(item(covered=100), hours=72))
    assert covered.breakdown["waiting"] == 0 and covered.breakdown["unmet"] == 0


def test_urgency_flags_a_vague_request_without_changing_its_score() -> None:
    clear = urgency.assess(request(item(), description=80))
    vague = urgency.assess(request(item(), description=5))
    assert vague.flags == ["short description"] and clear.flags == []
    assert vague.score == clear.score
    assert urgency.assess(request()) is None


# Kuantan (request place) and two stock places: one at the same place, one ~250 km away in Kota Bharu.
KUANTAN = (3.8147, 103.3239)
KOTA_BHARU = (6.1239, 102.2433)


def need(urg: float, qty: float = 40, item_id: str = "item-1") -> Need:
    return Need(item_id, "Food", "Food packs", "FOOD", "pack", qty, urg, *KUANTAN)


def stock(id_: str, owner: str, remaining: float, place: tuple[float, float]) -> Stock:
    return Stock(id_, f"org-{owner}", owner, "Food pack", "FOOD", "pack", remaining, *place)


def test_a_critical_need_takes_the_nearest_stock_even_if_it_drains_it() -> None:
    near_small = stock("near", "Near Org", 40, KUANTAN)  # would be drained completely
    far_big = stock("far", "Far Org", 1000, KOTA_BHARU)  # barely touched
    [m] = matching.match([need(95)], [near_small, far_big])
    assert [(s.id, q) for s, q in m.portions] == [("near", 40)]


def test_a_routine_need_spreads_the_load_even_if_the_stock_is_farther() -> None:
    near_small = stock("near", "Near Org", 40, KUANTAN)
    far_big = stock("far", "Far Org", 1000, KOTA_BHARU)
    [m] = matching.match([need(10)], [near_small, far_big])
    assert [(s.id, q) for s, q in m.portions] == [("far", 40)]
    chosen = [c for c in m.candidates if c.chosen]
    assert len(chosen) == 1 and chosen[0].stock_id == "far" and chosen[0].drain == 0.04


def test_a_need_bigger_than_any_stock_is_split_across_two_owners_and_the_rest_is_a_shortage() -> None:
    a, b, c = stock("a", "A", 30, KUANTAN), stock("b", "B", 20, KUANTAN), stock("c", "C", 10, KUANTAN)
    [m] = matching.match([need(80, qty=100)], [a, b, c])
    assert len(m.portions) == 2 and m.covered == 50 and m.shortfall == 50
    assert "50 pack still has no stock" in matching.explain(m)


def test_no_matching_stock_is_a_shortage_and_stock_is_never_promised_twice() -> None:
    water_only = Stock("w", "org-w", "W", "Water", "WATER", "bottle", 100, *KUANTAN)
    [m] = matching.match([need(50)], [water_only])
    assert m.portions == [] and m.shortfall == 40

    shared = stock("s", "S", 50, KUANTAN)
    urgent, routine = need(90, qty=40, item_id="urgent"), need(20, qty=40, item_id="routine")
    results = {r.item.item_id: r for r in matching.match([routine, urgent], [shared])}
    assert results["urgent"].covered == 40  # the more urgent item is served first
    assert results["routine"].covered == 10 and results["routine"].shortfall == 30


def test_matching_does_not_depend_on_input_order() -> None:
    needs = [need(70, 30, "i1"), need(70, 30, "i2"), need(40, 25, "i3")]
    pool = [stock("a", "A", 35, KUANTAN), stock("b", "B", 35, KOTA_BHARU), stock("c", "C", 20, KUANTAN)]
    baseline = [(r.item.item_id, [(s.id, q) for s, q in r.portions]) for r in matching.match(needs, pool)]
    for seed in range(5):
        random.Random(seed).shuffle(needs)
        random.Random(seed + 9).shuffle(pool)
        again = [(r.item.item_id, [(s.id, q) for s, q in r.portions]) for r in matching.match(needs, pool)]
        assert again == baseline

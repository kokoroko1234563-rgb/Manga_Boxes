import random

import pytest

from mangabox.models import Candidate, Listing, Stock
from mangabox.selector import build_track, select, without, worst_value_pick

SHIP, FREE = 49.0, 449.0


def ship(total: float) -> float:
    return 0.0 if total <= 0 or total >= FREE else SHIP


def cand(i: int, score: int = 80, volumes: int | None = 10) -> Candidate:
    return Candidate(anilist_id=i, title_romaji=f"Series {i}", average_score=score, volumes=volumes)


_isbn_counter = [0]


def lst(vol: int | None, price: float, omnibus: int = 0, box: bool = False) -> Listing:
    _isbn_counter[0] += 1
    return Listing(shop="t", title=f"x {vol}", isbn=f"{_isbn_counter[0]:013d}", price_sek=price, url="u",
                   stock=Stock.IN_STOCK, volume=vol, is_omnibus=bool(omnibus), volumes_covered=omnibus or 1,
                   is_box_set=box)


def series(i, n=5, price=129.0, score=80):
    return cand(i, score), [lst(v, price) for v in range(1, n + 1)]


def run(offers, budget, omni=False, maxv=10, seed=1):
    return select(offers, budget, ship, omni, maxv, random.Random(seed), iterations=150)


def test_never_exceeds_budget_including_shipping():
    offers = [series(i, price=100 + i * 7) for i in range(1, 9)]
    for budget in (90, 130, 300, 448, 449, 500, 777, 1500):
        for seed in range(5):
            p = run(offers, budget, seed=seed)
            assert p.grand_total <= budget
            assert p.shipping == ship(p.items_total)


def test_shipping_added_below_threshold():
    p = run([series(1, n=1, price=150)], budget=300)
    assert p.items_total == 150 and p.shipping == SHIP and p.grand_total == 199


def test_crosses_free_shipping_when_that_fits():
    # 3 x 129 = 387 (+49 = 436). A 4th (516) is free shipping but > 500, so with
    # budget 520 the plan should take 4 books and pay no shipping.
    p = run([series(i, n=1, price=129) for i in range(1, 5)], budget=520)
    assert len(p.picks) == 4 and p.shipping == 0 and p.grand_total == 516


def test_free_threshold_can_make_more_books_fit():
    # Items 440 => 489 with shipping > 480 budget ... but 3 books = 387+49 = 436 fits.
    # Adding a 62 SEK book => 449, free shipping => 449 <= 480. Greedy must find it.
    offers = [series(i, n=1, price=129) for i in range(1, 4)] + [series(9, n=1, price=62)]
    p = run(offers, budget=480)
    assert p.items_total == 449 and p.shipping == 0


def test_uses_most_of_budget():
    offers = [series(i, n=6, price=99 + (i % 4) * 15) for i in range(1, 12)]
    p = run(offers, budget=1000)
    assert p.grand_total >= 0.9 * 1000


def test_starters_first_and_prefers_variety():
    offers = [series(i, n=10, price=120) for i in range(1, 6)]
    p = run(offers, budget=700)  # 5 x 120 = 600 -> five different series, not vol 1-5 of one
    assert {pk.candidate.anilist_id for pk in p.picks} == {1, 2, 3, 4, 5}
    assert all(pk.position == 0 for pk in p.picks)


def test_continuations_are_consecutive_volumes():
    offers = [series(1, n=10, price=100), series(2, n=10, price=100)]
    p = run(offers, budget=1000)
    for sid in (1, 2):
        vols = sorted(pk.listing.volume for pk in p.picks if pk.candidate.anilist_id == sid)
        assert vols == list(range(1, len(vols) + 1))


def test_series_without_starter_is_skipped():
    c, ls = cand(1), [lst(2, 100), lst(3, 100)]
    assert build_track(c, ls, False, 10) is None
    p = run([(c, ls), series(2, n=1, price=100)], budget=500)
    assert {pk.candidate.anilist_id for pk in p.picks} == {2}


def test_prefer_omnibus():
    c = cand(1)
    ls = [lst(v, 99) for v in range(1, 7)] + [lst(1, 299, omnibus=3), lst(2, 299, omnibus=3)]
    assert build_track(c, ls, True, 10).kind == "omnibus"
    # without the preference, cheaper per volume wins: 99 < 299/3 (99.67)
    assert build_track(c, ls, False, 10).kind == "single"
    ls2 = [lst(v, 129) for v in range(1, 7)] + [lst(1, 249, omnibus=3)]
    assert build_track(c, ls2, False, 10).kind == "omnibus"


def test_max_volumes_per_series():
    p = run([series(1, n=10, price=50)], budget=2000, maxv=3)
    assert len(p.picks) == 3
    c = cand(1)
    t = build_track(c, [lst(1, 299, omnibus=3), lst(2, 299, omnibus=3)], True, 4)
    assert len(t.items) == 1  # second omnibus would make 6 volumes > 4


def test_one_shot_counts_as_starter():
    c = cand(1, volumes=1)
    l = lst(None, 150)
    t = build_track(c, [l], False, 10)
    assert t and t.items[0].volume == 1


def test_affordable_box_set_used_when_no_singles():
    c = cand(1, volumes=4)
    t = build_track(c, [lst(None, 400, box=True)], False, 10)
    assert t.kind == "box" and t.items[0].volumes_covered == 4


def test_seed_is_reproducible_and_seeds_differ():
    offers = [series(i, n=3, price=100 + i) for i in range(1, 30)]
    a = [pk.listing.isbn for pk in run(offers, 500, seed=42).picks]
    b = [pk.listing.isbn for pk in run(offers, 500, seed=42).picks]
    assert a == b
    results = {tuple(sorted(pk.listing.isbn for pk in run(offers, 500, seed=s).picks)) for s in range(8)}
    assert len(results) > 1


def test_empty_and_impossible_budgets():
    assert run([], 500).picks == []
    p = run([series(1, n=1, price=600)], budget=500)
    assert p.picks == [] and p.grand_total == 0


def test_worst_value_only_removes_last_volume_of_a_series():
    offers = [series(1, n=3, price=100), (cand(2), [lst(1, 180)])]
    p = run(offers, budget=1000)
    w = worst_value_pick(p)
    assert w.candidate.anilist_id == 2  # 180/vol is worst
    p2 = without(p, {w.listing.isbn}, ship)
    w2 = worst_value_pick(p2)
    assert w2.candidate.anilist_id == 1 and w2.position == 2  # vol 3, not vol 1


def test_without_drops_later_volumes_too():
    p = run([series(1, n=4, price=100)], budget=1000)
    vol2 = next(pk for pk in p.picks if pk.listing.volume == 2)
    p2 = without(p, {vol2.listing.isbn}, ship)
    assert [pk.listing.volume for pk in p2.picks] == [1]
    assert p2.shipping == SHIP

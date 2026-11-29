import random

import pytest

from mangabox.models import Candidate, Listing, Stock
from mangabox.selector import build_track, select, without, worst_value_pick

SHIP, FREE = 49.0, 449.0


def ship(listings) -> float:
    """Single-shop rule; marketplace sellers (seller set) use their own rule."""
    own = sum(l.price_sek for l in listings if l.seller is None)
    cost = 0.0 if own <= 0 or own >= FREE else SHIP
    sellers = {}
    for l in listings:
        if l.seller:
            sellers.setdefault(l.seller, []).append(l)
    for items in sellers.values():
        cost += items[0].seller_shipping.cost(sum(i.price_sek for i in items), len(items))
    return cost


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
            assert p.shipping == ship([pk.listing for pk in p.picks])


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
    assert len(t.slots) == 1  # second omnibus would make 6 volumes > 4


def test_one_shot_counts_as_starter():
    c = cand(1, volumes=1)
    l = lst(None, 150)
    t = build_track(c, [l], False, 10)
    assert t and t.slots[0][0].volume == 1


def test_affordable_box_set_used_when_no_singles():
    c = cand(1, volumes=4)
    t = build_track(c, [lst(None, 400, box=True)], False, 10)
    assert t.kind == "box" and t.slots[0][0].volumes_covered == 4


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
    p2 = without(p, {w.listing.key}, ship)
    w2 = worst_value_pick(p2)
    assert w2.candidate.anilist_id == 1 and w2.position == 2  # vol 3, not vol 1


def test_without_drops_later_volumes_too():
    p = run([series(1, n=4, price=100)], budget=1000)
    vol2 = next(pk for pk in p.picks if pk.listing.volume == 2)
    p2 = without(p, {vol2.listing.key}, ship)
    assert [pk.listing.volume for pk in p2.picks] == [1]
    assert p2.shipping == SHIP


# ---------- marketplaces (several sellers, each with own shipping) ----------
from mangabox.models import SellerShipping


def mlst(vol, price, seller, first=59.0, extra=10.0, free_from=None):
    l = lst(vol, price)
    return l.model_copy(update={"seller": seller,
                                "seller_shipping": SellerShipping(first_item=first, per_extra_item=extra,
                                                                  free_from=free_from)})


def test_marketplace_shipping_is_per_seller():
    a1, a2, b1 = mlst(1, 100, "A"), mlst(1, 100, "A"), mlst(1, 100, "B")
    assert ship([a1, a2]) == 59 + 10
    assert ship([a1, b1]) == 59 + 59


def test_prefers_one_seller_with_a_good_collection():
    # Seller A has vol 1 of five series at 100; seller B the same books at 90 each.
    # With 59 kr shipping per seller and 10 per extra item, mixing sellers is worse
    # than staying with one. The plan must come from a single seller.
    offers = []
    for i in range(1, 6):
        offers.append((cand(i), [mlst(1, 100, "A"), mlst(1, 90, "B")]))
    p = run(offers, budget=600)
    assert len({pk.listing.seller for pk in p.picks}) == 1
    assert len(p.picks) == 5 and p.picks[0].listing.seller == "B"
    assert p.grand_total == 5 * 90 + 59 + 4 * 10


def test_collection_seller_beats_cheaper_scattered_sellers():
    # Seller C stocks all five series at 105. Each series is also 85 at a different
    # one-off seller (5 sellers => 5 x 59 shipping). One seller is the better deal.
    offers = [(cand(i), [mlst(1, 105, "C"), mlst(1, 85, f"solo{i}")]) for i in range(1, 6)]
    p = run(offers, budget=700)
    assert {pk.listing.seller for pk in p.picks} == {"C"}
    assert len(p.picks) == 5


def test_multiple_sellers_when_budget_allows_and_it_pays_off():
    # Two sellers each have different series; a big budget should use both.
    offers = [(cand(i), [mlst(1, 100, "A")]) for i in range(1, 4)] + \
             [(cand(i), [mlst(1, 100, "B")]) for i in range(4, 7)]
    p = run(offers, budget=800)
    assert {pk.listing.seller for pk in p.picks} == {"A", "B"}
    assert len(p.picks) == 6 and p.grand_total <= 800


def test_seller_free_shipping_threshold_counts():
    offers = [(cand(i), [mlst(1, 100, "A", free_from=300)]) for i in range(1, 5)]
    p = run(offers, budget=400)
    assert len(p.picks) == 4 and p.shipping == 0

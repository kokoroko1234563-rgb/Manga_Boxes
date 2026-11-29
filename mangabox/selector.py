"""Stage 3: pick a set of listings that fits the budget (shipping included).

Approach
--------
1. For each series build a *track*: an ordered run of consecutive volume slots
   starting at a starter (vol 1 or omnibus 1, or a one-shot). Each slot can
   hold several alternative offers (e.g. the same volume from different
   marketplace sellers). Series without a starter in stock are skipped. With
   prefer_omnibus the omnibus track is used when it exists, otherwise the track
   with the cheaper price per volume. Tracks are capped at max_volumes_per_series.
2. A randomised greedy builds a plan. Shipping is computed for the whole basket
   (per seller on marketplaces). Every step looks at the *marginal* cost of an
   offer, its price plus how much it changes total shipping, so:
     * crossing a free-shipping threshold makes an item look cheap,
     * an offer from a seller already in the basket beats the same book from a
       new seller who would add a second shipping fee,
     * a seller with a good collection naturally attracts more of the box.
   Phase 1 adds starters in a random, score-weighted series order. Phase 2 keeps
   adding the offer with the best marginal cost per volume (new starters get a
   bonus) while the basket fits the budget.
3. Some iterations are *seller-anchored*: they first fill as much as possible
   from one seller (weighted by how many series it covers), then continue
   normally. The best plan over all iterations wins by:
   (number of series, number of volumes, cheaper total).
"""
from __future__ import annotations

import logging
import random
from collections.abc import Callable
from dataclasses import dataclass

from .models import Candidate, Listing, Pick, Plan

log = logging.getLogger(__name__)

#: shipping for a whole basket of listings
ShippingFn = Callable[[list[Listing]], float]


@dataclass
class Track:
    candidate: Candidate
    slots: list[list[Listing]]  # slot i = alternatives for the i-th volume step
    kind: str  # "single" | "omnibus" | "box"


def _slots_by_volume(listings: list[Listing]) -> dict[int, list[Listing]]:
    by_vol: dict[int, list[Listing]] = {}
    for lst in listings:
        by_vol.setdefault(lst.volume, []).append(lst)
    for alts in by_vol.values():
        alts.sort(key=lambda x: x.price_sek)
    return by_vol


def _consecutive(by_vol: dict[int, list[Listing]]) -> list[list[Listing]]:
    out, v = [], 1
    while v in by_vol:
        out.append(by_vol[v])
        v += 1
    return out


def _cap(slots: list[list[Listing]], max_volumes: int) -> list[list[Listing]]:
    out, covered = [], 0
    for alts in slots:
        alts = [a for a in alts if covered + a.volumes_covered <= max_volumes]
        if not alts:
            break
        out.append(alts)
        covered += min(a.volumes_covered for a in alts)
    return out


def build_track(candidate: Candidate, listings: list[Listing], prefer_omnibus: bool, max_volumes: int) -> Track | None:
    singles: list[Listing] = []
    omnis: list[Listing] = []
    boxes: list[Listing] = []
    for lst in listings:
        if lst.is_box_set:
            boxes.append(lst)
            continue
        if lst.volume is None:
            if candidate.volumes != 1:
                continue
            lst = lst.model_copy(update={"volume": 1})
        (omnis if lst.is_omnibus else singles).append(lst)
    single_t = _cap(_consecutive(_slots_by_volume(singles)), max_volumes)
    omni_t = _cap(_consecutive(_slots_by_volume(omnis)), max_volumes)
    if single_t and omni_t:
        if prefer_omnibus or omni_t[0][0].price_per_volume < single_t[0][0].price_per_volume:
            return Track(candidate, omni_t, "omnibus")
        return Track(candidate, single_t, "single")
    if omni_t:
        return Track(candidate, omni_t, "omnibus")
    if single_t:
        return Track(candidate, single_t, "single")
    for box in sorted(boxes, key=lambda b: b.price_sek):
        covered = box.volumes_covered if box.volumes_covered > 1 else (candidate.volumes or 0)
        if 0 < covered <= max_volumes:
            return Track(candidate, [[box.model_copy(update={"volumes_covered": covered, "volume": 1})]], "box")
    return None


def make_plan(picks: list[Pick], shipping: ShippingFn, budget: float) -> Plan:
    listings = [p.listing for p in picks]
    items_total = round(sum(l.price_sek for l in listings), 2)
    return Plan(picks=picks, items_total=items_total, shipping=shipping(listings), budget=budget)


class _Basket:
    def __init__(self, shipping: ShippingFn, budget: float):
        self.shipping, self.budget = shipping, budget
        self.picks: list[Pick] = []
        self.items_total = 0.0
        self.ship = 0.0
        self.taken: dict[int, int] = {}  # series id -> slots taken

    def marginal(self, lst: Listing) -> tuple[float, float] | None:
        """(marginal cost incl. shipping change, new grand total) or None if over budget."""
        new_items = self.items_total + lst.price_sek
        new_ship = self.shipping([p.listing for p in self.picks] + [lst])
        if new_items + new_ship > self.budget + 1e-9:
            return None
        return new_items + new_ship - (self.items_total + self.ship), new_items + new_ship

    def add(self, cand: Candidate, lst: Listing) -> None:
        pos = self.taken.get(cand.anilist_id, 0)
        self.picks.append(Pick(candidate=cand, listing=lst, position=pos))
        self.taken[cand.anilist_id] = pos + 1
        self.items_total += lst.price_sek
        self.ship = self.shipping([p.listing for p in self.picks])


def _best_alt(basket: _Basket, alts: list[Listing], rng: random.Random, seller: str | None = None,
              only_seller: bool = False) -> tuple[float, Listing] | None:
    best = None
    for a in alts:
        if only_seller and a.seller != seller:
            continue
        m = basket.marginal(a)
        if m is None:
            continue
        score = m[0] / max(1, a.volumes_covered) * rng.uniform(0.97, 1.03)
        if best is None or score < best[0]:
            best = (score, a)
    return best


def _greedy(tracks: dict[int, Track], budget: float, shipping: ShippingFn, rng: random.Random,
            anchor_seller: str | None = None) -> Plan:
    ids = list(tracks)
    weights = [1 + max(0, (tracks[i].candidate.average_score or 60) - 60) / 5 for i in ids]
    order: list[int] = []
    pool, w = ids[:], weights[:]
    while pool:
        k = rng.choices(range(len(pool)), weights=w, k=1)[0]
        order.append(pool.pop(k))
        w.pop(k)

    basket = _Basket(shipping, budget)

    def fill(only_seller: bool) -> None:
        # phase 1: starters
        for sid in order:
            if basket.taken.get(sid):
                continue
            best = _best_alt(basket, tracks[sid].slots[0], rng, anchor_seller, only_seller)
            if best:
                basket.add(tracks[sid].candidate, best[1])
        # phase 2: best marginal cost per volume
        while True:
            options = []
            for sid in order:
                n = basket.taken.get(sid, 0)
                if n >= len(tracks[sid].slots):
                    continue
                best = _best_alt(basket, tracks[sid].slots[n], rng, anchor_seller, only_seller)
                if best:
                    options.append((best[0] * (0.8 if n == 0 else 1.0), sid, best[1]))
            if not options:
                break
            _, sid, lst = min(options, key=lambda o: o[0])
            basket.add(tracks[sid].candidate, lst)

    if anchor_seller is not None:
        fill(only_seller=True)
    fill(only_seller=False)
    # keep series together in the output, in the random series order
    rank = {sid: i for i, sid in enumerate(order)}
    picks = sorted(basket.picks, key=lambda p: (rank[p.candidate.anilist_id], p.position))
    return make_plan(picks, shipping, budget)


def _score(plan: Plan) -> tuple:
    """Rank by what you get, then by what it costs: more series (discovery), then
    more volumes, then the cheaper total. Spending more for the same books is never
    better; budget is still used up because the greedy only stops when nothing fits."""
    series = len({p.candidate.anilist_id for p in plan.picks})
    volumes = sum(p.listing.volumes_covered for p in plan.picks)
    return (series, volumes, -plan.grand_total)


def _seller_weights(tracks: dict[int, Track]) -> dict[str, int]:
    """How many different series each marketplace seller can start (its 'collection')."""
    cover: dict[str, set[int]] = {}
    for sid, t in tracks.items():
        for slot in t.slots:
            for a in slot:
                if a.seller:
                    cover.setdefault(a.seller, set()).add(sid)
    return {s: len(v) for s, v in cover.items()}


def select(offers: list[tuple[Candidate, list[Listing]]], budget: float, shipping: ShippingFn,
           prefer_omnibus: bool, max_volumes: int, rng: random.Random, iterations: int = 300) -> Plan:
    tracks: dict[int, Track] = {}
    for cand, listings in offers:
        t = build_track(cand, listings, prefer_omnibus, max_volumes)
        if t:
            tracks[cand.anilist_id] = t
        else:
            log.info("No starter volume in stock for %s; skipping series", cand.display_title)
    if not tracks:
        return Plan(picks=[], items_total=0, shipping=0, budget=budget)
    sellers = _seller_weights(tracks)
    best: Plan | None = None
    for i in range(iterations):
        anchor = None
        if sellers and i % 3 == 0:  # a third of the rounds start from one seller's collection
            names = list(sellers)
            anchor = rng.choices(names, weights=[sellers[n] ** 2 for n in names], k=1)[0]
        plan = _greedy(tracks, budget, shipping, rng, anchor)
        if best is None or _score(plan) > _score(best):
            best = plan
    assert best is not None
    assert best.grand_total <= budget + 1e-6, "selector produced an over-budget plan"
    n_sellers = len({p.listing.seller for p in best.picks})
    log.info("Selected %d items from %d seller(s): %.2f + %.2f shipping = %.2f / %.2f SEK",
             len(best.picks), n_sellers, best.items_total, best.shipping, best.grand_total, budget)
    return best


def worst_value_pick(plan: Plan) -> Pick | None:
    """The item to drop first: only the last volume of a series is removable
    (so no gaps / no orphaned continuations); among those, highest price per volume,
    ties broken by lower AniList score."""
    last: dict[int, Pick] = {}
    for p in plan.picks:
        cur = last.get(p.candidate.anilist_id)
        if cur is None or p.position > cur.position:
            last[p.candidate.anilist_id] = p
    if not last:
        return None
    return max(last.values(), key=lambda p: (p.listing.price_per_volume, -(p.candidate.average_score or 0)))


def without(plan: Plan, keys: set[str], shipping: ShippingFn) -> Plan:
    """Remove the offers with these Listing.keys and any later volumes of the same series (no gaps)."""
    cut: dict[int, int] = {}
    for p in plan.picks:
        if p.listing.key in keys:
            cut[p.candidate.anilist_id] = min(cut.get(p.candidate.anilist_id, 10**6), p.position)
    picks = [p for p in plan.picks if p.position < cut.get(p.candidate.anilist_id, 10**6)]
    return make_plan(picks, shipping, plan.budget)

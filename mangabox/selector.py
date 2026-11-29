"""Stage 3: pick a set of listings that fits the budget (shipping included).

Approach
--------
1. For each series build a *track*: an ordered run of consecutive volumes that
   starts at a starter (vol 1 or omnibus 1, or a one-shot). Series without a
   starter in stock are skipped, so every series in the box can be started fresh.
   With prefer_omnibus the omnibus track is used when it exists; otherwise the
   track with the cheaper price per volume. Tracks are capped at
   max_volumes_per_series volumes.
2. A randomised greedy builds a plan: first add starters in a random order
   (weighted by AniList score), then keep extending series with the next volume
   that has the best price per volume (new starters get a bonus) while
   items + shipping(items) <= budget. Crossing the free-shipping threshold is
   handled naturally because shipping is recomputed for every candidate total.
3. Repeat the greedy many times and keep the best plan by:
   (budget use in 5% bands, number of series, number of volumes, cheaper total).
"""
from __future__ import annotations

import logging
import random
from collections.abc import Callable
from dataclasses import dataclass

from .models import Candidate, Listing, Pick, Plan

log = logging.getLogger(__name__)

ShippingFn = Callable[[float], float]


@dataclass
class Track:
    candidate: Candidate
    items: list[Listing]
    kind: str  # "single" | "omnibus" | "box"


def _consecutive(by_vol: dict[int, Listing]) -> list[Listing]:
    out, v = [], 1
    while v in by_vol:
        out.append(by_vol[v])
        v += 1
    return out


def _cap(items: list[Listing], max_volumes: int) -> list[Listing]:
    out, covered = [], 0
    for it in items:
        if covered + it.volumes_covered > max_volumes:
            break
        out.append(it)
        covered += it.volumes_covered
    return out


def build_track(candidate: Candidate, listings: list[Listing], prefer_omnibus: bool, max_volumes: int) -> Track | None:
    singles: dict[int, Listing] = {}
    omnis: dict[int, Listing] = {}
    boxes: list[Listing] = []
    for lst in listings:
        if lst.is_box_set:
            boxes.append(lst)
            continue
        vol = lst.volume if lst.volume is not None else (1 if candidate.volumes == 1 else None)
        if vol is None:
            continue
        target = omnis if lst.is_omnibus else singles
        if vol not in target or lst.price_sek < target[vol].price_sek:
            target[vol] = lst if lst.volume is not None else lst.model_copy(update={"volume": vol})
    single_t = _cap(_consecutive(singles), max_volumes)
    omni_t = _cap(_consecutive(omnis), max_volumes)
    if single_t and omni_t:
        if prefer_omnibus:
            return Track(candidate, omni_t, "omnibus")
        if omni_t[0].price_per_volume < single_t[0].price_per_volume:
            return Track(candidate, omni_t, "omnibus")
        return Track(candidate, single_t, "single")
    if omni_t:
        return Track(candidate, omni_t, "omnibus")
    if single_t:
        return Track(candidate, single_t, "single")
    for box in sorted(boxes, key=lambda b: b.price_sek):
        covered = box.volumes_covered if box.volumes_covered > 1 else (candidate.volumes or 0)
        if 0 < covered <= max_volumes:
            return Track(candidate, [box.model_copy(update={"volumes_covered": covered, "volume": 1})], "box")
    return None


def _plan_from(chosen: dict[int, int], tracks: dict[int, Track], order: list[int], shipping: ShippingFn,
               budget: float) -> Plan:
    picks = []
    for sid in order:
        for i in range(chosen.get(sid, 0)):
            picks.append(Pick(candidate=tracks[sid].candidate, listing=tracks[sid].items[i], position=i))
    items_total = round(sum(p.listing.price_sek for p in picks), 2)
    return Plan(picks=picks, items_total=items_total, shipping=shipping(items_total), budget=budget)


def _greedy(tracks: dict[int, Track], budget: float, shipping: ShippingFn, rng: random.Random) -> Plan:
    ids = list(tracks)
    weights = [1 + max(0, (tracks[i].candidate.average_score or 60) - 60) / 5 for i in ids]
    order: list[int] = []
    pool, w = ids[:], weights[:]
    while pool:
        k = rng.choices(range(len(pool)), weights=w, k=1)[0]
        order.append(pool.pop(k))
        w.pop(k)

    chosen: dict[int, int] = {}
    total = 0.0

    def fits(new_total: float) -> bool:
        return new_total + shipping(new_total) <= budget + 1e-9

    # phase 1: starters
    for sid in order:
        price = tracks[sid].items[0].price_sek
        if fits(total + price):
            chosen[sid] = 1
            total += price
    # phase 2: extend series (or add late starters) by best price per volume
    while True:
        options = []
        for sid in order:
            n = chosen.get(sid, 0)
            if n < len(tracks[sid].items):
                it = tracks[sid].items[n]
                if fits(total + it.price_sek):
                    bonus = 0.8 if n == 0 else 1.0
                    jitter = rng.uniform(0.97, 1.03)
                    options.append((it.price_per_volume * bonus * jitter, sid, it))
        if not options:
            break
        _, sid, it = min(options, key=lambda o: o[0])
        chosen[sid] = chosen.get(sid, 0) + 1
        total += it.price_sek
    used_order = [s for s in order if s in chosen]
    return _plan_from(chosen, tracks, used_order, shipping, budget)


def _score(plan: Plan) -> tuple:
    band = int(plan.items_total / plan.budget * 20) if plan.budget else 0  # 5% bands
    series = len({p.candidate.anilist_id for p in plan.picks})
    volumes = sum(p.listing.volumes_covered for p in plan.picks)
    return (band, series, volumes, -plan.grand_total)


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
    best: Plan | None = None
    for _ in range(iterations):
        plan = _greedy(tracks, budget, shipping, rng)
        if best is None or _score(plan) > _score(best):
            best = plan
    assert best is not None
    assert best.grand_total <= budget + 1e-6, "selector produced an over-budget plan"
    log.info("Selected %d items, %.2f + %.2f shipping = %.2f / %.2f SEK",
             len(best.picks), best.items_total, best.shipping, best.grand_total, budget)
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


def without(plan: Plan, isbns: set[str], shipping: ShippingFn) -> Plan:
    """Remove the given ISBNs and any later volumes of the same series (no gaps)."""
    cut: dict[int, int] = {}
    for p in plan.picks:
        if p.listing.isbn in isbns:
            cut[p.candidate.anilist_id] = min(cut.get(p.candidate.anilist_id, 10**6), p.position)
    picks = [p for p in plan.picks if p.position < cut.get(p.candidate.anilist_id, 10**6)]
    items_total = round(sum(p.listing.price_sek for p in picks), 2)
    return Plan(picks=picks, items_total=items_total, shipping=shipping(items_total), budget=plan.budget)

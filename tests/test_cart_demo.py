"""Playwright integration tests against the local fake demo shop (no real sites)."""
import random

import pytest

from mangabox.cache import DiskCache
from mangabox.cart import fill_cart
from mangabox.matching import accept_listings
from mangabox.models import Candidate
from mangabox.selector import select
from mangabox.shops import demo, demo_site
from mangabox.shops.base import looks_blocked

pytest.importorskip("playwright")


@pytest.fixture()
def shop(tmp_path):
    return demo.DemoShop(DiskCache(tmp_path, "demo"), max_requests=100)


def offers_for(shop, titles):
    out = []
    for i, t in enumerate(titles):
        c = Candidate(anilist_id=i + 1, title_romaji=t, average_score=80, volumes=10)
        acc = accept_listings(c, shop.search(c), 10_000)
        if acc:
            out.append((c, acc))
    return out


def plan_for(shop, offers, budget):
    return select(offers, budget, shop.shipping_for, False, 10, random.Random(1), iterations=50)


def run(shop, plan, budget, **kw):
    return fill_cart(shop, plan, shop.shipping_for, budget, headless=True, keep_open=False, delay_s=0, **kw)


TITLES = [f"Test Series {i}" for i in range(40)]


def test_happy_path_cart_matches_plan(shop):
    offers = offers_for(shop, TITLES[:6])
    plan = plan_for(shop, offers, 500)
    assert plan.picks
    res = run(shop, plan, 500)
    assert res.ok, res.messages
    assert res.cart.grand_total == plan.grand_total
    assert {l.key for l in res.cart.lines} == {p.listing.key for p in plan.picks}


def test_item_unavailable_in_cart_is_dropped_with_later_volumes(shop):
    # find a series whose volume 1 is purchasable but becomes unavailable in the cart
    offers = offers_for(shop, TITLES)
    victim = None
    for c, ls in offers:
        for l in ls:
            if l.volume == 1 and not l.is_omnibus and demo_site.CATALOG.products[l.isbn]["sold_out_at_cart"]:
                victim = (c, ls)
    if victim is None:  # force one
        c, ls = offers[0]
        v1 = next(l for l in ls if l.volume == 1)
        demo_site.CATALOG.products[v1.isbn]["sold_out_at_cart"] = True
        victim = (c, ls)
    plan = plan_for(shop, [victim] + [o for o in offers[:4] if o is not victim], 700)
    res = run(shop, plan, 700)
    assert res.ok, res.messages
    assert all(p.candidate.anilist_id != victim[0].anilist_id for p in res.plan.picks)
    assert any("Unavailable" in m for m in res.messages)
    assert res.cart.grand_total <= 700
    assert {l.key for l in res.cart.lines} == {p.listing.key for p in res.plan.picks}


def test_price_increase_over_budget_drops_worst_value(shop):
    offers = offers_for(shop, TITLES[6:14])
    plan = plan_for(shop, offers, 600)
    first = plan.picks[0].listing
    demo_site.CATALOG.products[first.isbn]["price"] += 200  # price rises after planning
    try:
        res = run(shop, plan, 600)
    finally:
        demo_site.CATALOG.products[first.isbn]["price"] -= 200
    assert res.ok, res.messages
    assert res.cart.grand_total <= 600
    assert any("Over budget" in m or "differs" in m for m in res.messages)


def test_payment_guard_blocks_pay_request(shop):
    class Sneaky(demo.DemoShop):
        def open_cart(self, page):
            page.goto(self.base_url + "/checkout")
            try:
                page.click("#pay", timeout=3000)
                page.wait_for_timeout(500)
            except Exception:
                pass
            super().open_cart(page)

    s = Sneaky(shop.cache)
    offers = offers_for(s, TITLES[14:16])
    before = len(demo_site.PAY_ATTEMPTS)
    res = run(s, plan_for(s, offers, 300), 300)
    assert res.blocked_requests and "/checkout/pay" in res.blocked_requests[0]
    assert len(demo_site.PAY_ATTEMPTS) == before


def test_selector_failure_is_reported_by_name(shop):
    class Broken(demo.DemoShop):
        def add_to_cart(self, page, listing):
            page.goto(listing.url)
            self.need(page, "#no-such-button", "product page: add-to-cart button", timeout_ms=500)

    b = Broken(shop.cache)
    res = run(b, plan_for(b, offers_for(b, TITLES[16:18]), 300), 300)
    assert not res.ok
    assert any("#no-such-button" in m and "add-to-cart" in m for m in res.messages)


def test_bot_wall_stops_automation(shop):
    class Walled(demo.DemoShop):
        def add_to_cart(self, page, listing):
            resp = page.goto(self.base_url + "/__checkpoint")
            self.check_page_blocked(page, resp)
            return True

    w = Walled(shop.cache)
    res = run(w, plan_for(w, offers_for(w, TITLES[18:20]), 300), 300)
    assert not res.ok
    assert any(m.startswith("STOPPED") and "429" in m for m in res.messages)


def test_looks_blocked_detects_vercel_checkpoint():
    html = "<title>Vercel Security Checkpoint</title><p>We're verifying your browser</p>"
    assert looks_blocked(429, html)
    assert looks_blocked(200, html)
    assert looks_blocked(200, "<html><body>Manga!</body></html>") is None


def test_unexpected_browser_error_stops_cleanly(shop):
    class Flaky(demo.DemoShop):
        def add_to_cart(self, page, listing):
            raise RuntimeError("Locator.click: Timeout 30000ms exceeded.\nCall log: ...")

    f = Flaky(shop.cache)
    res = run(f, plan_for(f, offers_for(f, TITLES[20:22]), 300), 300)
    assert not res.ok
    assert any(m.startswith("STOPPED: unexpected browser error: Locator.click: Timeout") for m in res.messages)

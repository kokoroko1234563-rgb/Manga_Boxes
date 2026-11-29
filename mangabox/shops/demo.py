"""Demo shop plug-in: drives the local fake site in demo_site.py.

This is also the reference implementation to copy when adding a real shop:
every selector lives in SEL, every page action goes through `need()` so a broken
selector is reported by name, and every page load is checked for bot walls.
"""
from __future__ import annotations

import logging
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from ..models import Candidate, Listing, Stock
from .base import CartLine, CartState, SelectorError, Shop, parse_sek
from .demo_site import FREE_FROM, SHIPPING, ensure_server

log = logging.getLogger(__name__)

SEL = {
    # search results page
    "result_card": "article.product-card",
    "result_title": "a.product-title",
    "result_price": ".price",
    "result_stock": ".stock",
    "result_lang": "dd.lang",
    "result_binding": "dd.binding",
    "result_publisher": "dd.publisher",
    "results_container": "#results",
    # product page
    "add_button": "#add-to-cart",
    "added_confirmation": "#added:not([hidden])",
    # cart page
    "cart_table": "table#cart",
    "cart_line": "tr.cart-line",
    "cart_line_title": ".line-title",
    "cart_line_price": ".line-price",
    "cart_line_qty": ".line-qty",
    "cart_line_unavailable": ".line-warning",
    "cart_remove": "button.remove",
    "items_total": "#items-total",
    "shipping": "#shipping",
    "grand_total": "#grand-total",
}

STOCK_MAP = {"i lager": Stock.IN_STOCK, "tillfälligt slut": Stock.OUT_OF_STOCK, "slut": Stock.OUT_OF_STOCK,
             "förboka": Stock.PREORDER, "kommande": Stock.PREORDER}


class DemoShop(Shop):
    name = "demo"
    display_name = "Demobokhandeln (FAKE local demo shop)"
    verified = True
    free_shipping_threshold_sek = FREE_FROM
    shipping_cost_sek = SHIPPING

    def __init__(self, cache, delay_s: float = 3.0, max_requests: int = 20, shipping_override=None):
        self.base_url = ensure_server()
        # local fake site: no need to wait seconds between requests
        super().__init__(cache, min(delay_s, 0.2), max_requests, shipping_override)

    # ---------- lookup ----------
    def search(self, candidate: Candidate) -> list[Listing]:
        url = f"{self.base_url}/search?q={quote_plus(candidate.display_title)}"
        soup = BeautifulSoup(self.fetcher.get_html(url), "lxml")
        if soup.select_one(SEL["results_container"]) is None:
            raise SelectorError("search results", SEL["results_container"], url)
        out = []
        for card in soup.select(SEL["result_card"]):
            def txt(key: str) -> str | None:
                el = card.select_one(SEL[key])
                return el.get_text(" ", strip=True) if el else None
            title_el = card.select_one(SEL["result_title"])
            price = parse_sek(txt("result_price") or "")
            if not title_el or price is None:
                log.warning("Unparseable result card skipped (selectors %s / %s)", SEL["result_title"], SEL["result_price"])
                continue
            out.append(Listing(
                shop=self.name, title=title_el.get_text(" ", strip=True), isbn=card.get("data-isbn", ""),
                price_sek=price, url=self.base_url + title_el["href"],
                stock=STOCK_MAP.get((txt("result_stock") or "").lower(), Stock.UNKNOWN),
                language=txt("result_lang"), binding=txt("result_binding"), publisher=txt("result_publisher"),
            ))
        return out

    # ---------- cart ----------
    def add_to_cart(self, page, listing: Listing) -> bool:
        resp = page.goto(listing.url, wait_until="domcontentloaded")
        self.check_page_blocked(page, resp)
        btn = self.need(page, SEL["add_button"], "product page: add-to-cart button").first
        if btn.is_disabled():
            log.warning("Not purchasable now: %s", listing.title)
            return False
        btn.click()
        self.need(page, SEL["added_confirmation"], "product page: added confirmation")
        return True

    def open_cart(self, page) -> None:
        resp = page.goto(f"{self.base_url}/cart", wait_until="domcontentloaded")
        self.check_page_blocked(page, resp)
        self.need(page, SEL["cart_table"], "cart page: cart table")

    def read_cart(self, page) -> CartState:
        state = CartState(url=page.url)
        for row in page.locator(SEL["cart_line"]).all():
            title = row.locator(SEL["cart_line_title"]).inner_text().strip()
            state.lines.append(CartLine(
                key=row.get_attribute("data-isbn"),  # demo sells everything itself: key == ISBN
                title=title,
                price_sek=parse_sek(row.locator(SEL["cart_line_price"]).inner_text()) or 0.0,
                quantity=int(row.locator(SEL["cart_line_qty"]).inner_text().strip() or 1),
                available=row.locator(SEL["cart_line_unavailable"]).count() == 0,
            ))
        for attr, key in (("items_total", "items_total"), ("shipping", "shipping"), ("grand_total", "grand_total")):
            loc = self.need(page, SEL[key], f"cart page: {key}")
            setattr(state, attr, parse_sek(loc.first.inner_text()))
        return state

    def remove_from_cart(self, page, listing: Listing) -> None:
        btn = self.need(page, f"{SEL['cart_line']}[data-isbn='{listing.isbn}'] {SEL['cart_remove']}",
                        f"cart page: remove button for {listing.isbn}").first
        with page.expect_navigation(wait_until="domcontentloaded"):
            btn.click()
        self.need(page, SEL["cart_table"], "cart page after removal")

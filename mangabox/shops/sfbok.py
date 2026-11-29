"""Science Fiction Bokhandeln (www.sfbok.se).

Everything here was taken from the live site on 2026-11-29 (robots.txt allows
all user agents except a few SEO crawlers; no anti-automation clause in
/sv/kopvillkor):

* Search: GET /sv/sok?Text=<query>, server-rendered. Results are listed in a
  schema.org ItemList (JSON-LD) and as <article> cards. A card shows title (h2),
  "Pris: 239 kr" (and "Ordinarie pris" when on sale) and an online stock text.
  "N st resultat" gives the total count.
* Product page: schema.org Product/Book JSON-LD (gtin13/isbn, publisher,
  bookFormat, price, per-channel availability, shipping 49 kr / free from
  600 kr) and a spec list whose rows have a stable `.spec-label`
  (Språk, Format, Förlag, ISBN, Serie, Artikelnummer).
* Add to cart: the "Lägg i varukorg" button in <main>; a drawer then says
  "Produkt tillagd i varukorgen" with buttons "Fortsätt handla" / "Gå till kassan".
* Cart review = checkout step 1 at /sv/betala ("Kontrollera din beställning"):
  one row per item with a link containing the article id, an "Antal" input and a
  "Ta bort <title> från varukorgen" button; total next to
  "Totalt inkl. moms (exkl. frakt):". Shipping is only shown in step 2, which
  mangabox never touches, so it is computed from the published rule.

The checkout page URL contains "betala", so the generic payment guard is
replaced: payment-provider hosts and any non-GET request that looks like order
placement are blocked instead.
"""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import quote, urljoin, urlparse

from bs4 import BeautifulSoup

from ..models import Candidate, Listing, Stock
from .base import CartLine, CartState, SelectorError, Shop, ShopError, parse_sek

log = logging.getLogger(__name__)

BASE = "https://www.sfbok.se"

SEL = {
    "search_count_text": r"(\d+)\s*st resultat",
    "card": "article",
    "card_title": "h2",
    "product_link_re": r"/(\d{4,8})/[^/?#]+$",
    "spec_row": "li:has(> .spec-label)",
    "spec_label": ".spec-label",
    "add_button": "main button:has-text('Lägg i varukorg')",
    "added_drawer_text": "Produkt tillagd i varukorgen",
    "continue_shopping": "Fortsätt handla",
    "cart_count": "[aria-label^='Varukorg,']",
    "checkout_heading": "Kontrollera din beställning",
    "cart_remove_buttons": "main button[aria-label^='Ta bort'][aria-label$='från varukorgen']",
    "cart_row_from_remove": "xpath=ancestor::div[.//a[contains(@href, '/sv/')] and .//input[@aria-label='Antal']][1]",
    "cart_qty": "input[aria-label='Antal']",
    "cart_total_label": "Totalt inkl. moms (exkl. frakt):",
}

# Online stock wording seen on search cards / product pages.
STOCK_TEXT = [
    ("fåtal i lager online", Stock.IN_STOCK),
    ("i lager online", Stock.IN_STOCK),
    ("längre leveranstid online", Stock.OUT_OF_STOCK),   # back-order, not in stock
    ("säljs endast i butik", Stock.OUT_OF_STOCK),        # physical shops only
    ("tillfälligt slut", Stock.OUT_OF_STOCK),            # temporarily out of stock
    ("utgått ur sortimentet", Stock.OUT_OF_STOCK),       # discontinued
    ("förboka", Stock.PREORDER),                         # pre-order
    ("släpps ", Stock.PREORDER),                         # "Släpps 2026-12-08" = not released yet
]
SCHEMA_STOCK = {
    "https://schema.org/InStock": Stock.IN_STOCK,
    "https://schema.org/LimitedAvailability": Stock.IN_STOCK,
    "https://schema.org/OutOfStock": Stock.OUT_OF_STOCK,
    "https://schema.org/BackOrder": Stock.OUT_OF_STOCK,
    "https://schema.org/PreOrder": Stock.PREORDER,
    "https://schema.org/InStoreOnly": Stock.OUT_OF_STOCK,
    "https://schema.org/SoldOut": Stock.OUT_OF_STOCK,
    "https://schema.org/Discontinued": Stock.OUT_OF_STOCK,
}
PAYMENT_HOSTS = re.compile(r"(^|\.)(qliro\.com|klarna\.com|klarnaservices\.com|swish\.nu|getswish\.se|adyen\.com|"
                           r"nets\.eu|dibspayment\.eu|svea\.com|stripe\.com|paypal\.com|walleypay\.com)$", re.I)
# Cookie-consent provider. Its overlay blocks clicks; mangabox does not answer the
# consent question for you, it just does not load the dialog while it drives the
# browser (the site works without it). After hand-over the page is reloaded and the
# dialog appears normally, for you to answer.
CONSENT_HOSTS = re.compile(r"(^|\.)(cookiebot\.com|cookiebot\.eu)$", re.I)
ORDERISH = re.compile(r"order|purchase|payment|pay\b|complete|place|submit|finali[sz]e|confirm", re.I)


def stock_from_text(text: str) -> Stock:
    t = text.lower()
    for phrase, stock in STOCK_TEXT:
        if phrase in t:
            return stock
    return Stock.UNKNOWN


def article_id(url: str) -> str | None:
    m = re.search(SEL["product_link_re"], urlparse(url).path)
    return m.group(1) if m else None


def _jsonld_nodes(soup: BeautifulSoup) -> list[dict]:
    nodes = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except json.JSONDecodeError:
            continue
        items = data.get("@graph", [data]) if isinstance(data, dict) else data
        nodes += [n for n in items if isinstance(n, dict)]
    return nodes


def _types(node: dict) -> set[str]:
    t = node.get("@type")
    return set(t) if isinstance(t, list) else {t}


def parse_search(html: str, page_url: str) -> tuple[list[Listing], int | None]:
    """Search page -> unverified listings (title, url, price, stock, id) and total result count."""
    soup = BeautifulSoup(html, "lxml")
    itemlist = next((n for n in _jsonld_nodes(soup) if "ItemList" in _types(n)), None)
    if itemlist is None:
        if soup.find(string=re.compile(r"0\s*st resultat|Inga (produkter|träffar)", re.I)):
            return [], 0
        raise SelectorError("search results", "JSON-LD ItemList", page_url)
    total = None
    m = soup.find(string=re.compile(SEL["search_count_text"]))
    if m:
        total = int(re.search(SEL["search_count_text"], m).group(1))
    cards: dict[str, BeautifulSoup] = {}
    for art in soup.select(SEL["card"]):
        a = art.find("a", href=re.compile(SEL["product_link_re"]))
        if a:
            cards.setdefault(article_id(a["href"]), art)
    out = []
    for el in itemlist.get("itemListElement", []):
        item = el.get("item") or {}
        url = urljoin(BASE, item.get("url", ""))
        aid = article_id(url)
        card = cards.get(aid)
        if not aid or card is None:
            log.warning("search result without card skipped: %s", url)
            continue
        text = card.get_text(" ", strip=True)
        pm = re.search(r"Pris\s*:\s*([\d\s\xa0]+(?:[,.]\d{1,2})?)\s*kr", text)
        price = parse_sek(pm.group(1) + " kr") if pm else None
        h2 = card.select_one(SEL["card_title"])
        title = h2.get_text(" ", strip=True) if h2 else el.get("name", "")
        if price is None or not title:
            log.warning("unparseable search card skipped (%s): %s", aid, text[:80])
            continue
        path = urlparse(url).path
        out.append(Listing(
            shop="sfbok", title=title, price_sek=price, url=url, shop_id=aid,
            stock=stock_from_text(text), verified=False,
            is_box_set="/manga-box-set/" in path,
            # Light novels live under /sv/manga/light-novels/; mark so matching rejects them.
            binding="Light novel" if "/light-novels/" in path else None,
        ))
    return out, total


def parse_product(html: str, page_url: str, base: Listing | None = None) -> Listing:
    """Product page -> fully verified Listing (from JSON-LD + spec list)."""
    soup = BeautifulSoup(html, "lxml")
    prod = next((n for n in _jsonld_nodes(soup) if "Product" in _types(n)), None)
    if prod is None:
        raise SelectorError("product page", "JSON-LD Product", page_url)
    specs: dict[str, str] = {}
    for li in soup.select(SEL["spec_row"]):
        lab = li.select_one(SEL["spec_label"])
        key = lab.get_text("", strip=True).rstrip(":").strip().lower()
        lab.extract()  # the value is whatever remains in the row
        specs[key] = li.get_text(" ", strip=True).strip(" :")
    if not specs:
        raise SelectorError("product page", SEL["spec_row"], page_url)
    offers = prod.get("offers") or []
    offers = offers if isinstance(offers, list) else [offers]
    online = next((o for o in offers if "availableAtOrFrom" not in o), None)
    if online is None:
        raise SelectorError("product page", "JSON-LD online Offer (no availableAtOrFrom)", page_url)
    price = float(online["price"])
    stock = SCHEMA_STOCK.get(online.get("availability", ""), Stock.UNKNOWN)
    publisher = (prod.get("publisher") or {}).get("name") or specs.get("förlag")
    isbn = prod.get("isbn") or prod.get("gtin13") or specs.get("isbn") or ""
    fmt = specs.get("format") or (prod.get("bookFormat") or "").rsplit("/", 1)[-1]
    lst = Listing(
        shop="sfbok", title=prod.get("name") or specs.get("titel", ""), isbn=isbn.replace("-", ""),
        price_sek=price, url=online.get("url") or page_url, shop_id=prod.get("sku") or article_id(page_url),
        stock=stock, language=specs.get("språk"), binding=fmt, publisher=publisher, verified=True,
        is_box_set=bool(base and base.is_box_set) or "/manga-box-set/" in urlparse(page_url).path,
    )
    if "/light-novels/" in urlparse(page_url).path:
        lst = lst.model_copy(update={"binding": "Light novel"})
    return lst


class SFBokShop(Shop):
    name = "sfbok"
    display_name = "Science Fiction Bokhandeln"
    base_url = BASE
    verified = True
    needs_details = True
    # From the product JSON-LD (OfferShippingDetails) and confirmed by the checkout
    # page ("361 kr kvar till fri frakt" at 239 kr), 2026-11-29.
    shipping_cost_sek = 49.0
    free_shipping_threshold_sek = 600.0

    # ---------- lookup ----------
    def search(self, candidate: Candidate) -> list[Listing]:
        title = candidate.display_title
        found = self._search(title)
        # Long AniList titles ("Umineko ... Episode 5: End of the Golden Witch") often
        # find nothing; retry once with the part before the colon.
        short = title.split(":", 1)[0].strip()
        if not found and short != title and len(short) >= 4:
            found = self._search(short)
        return found

    def _search(self, query: str) -> list[Listing]:
        url = f"{BASE}/sv/sok?Text={quote(query)}"
        listings, total = parse_search(self.fetcher.get_html(url), url)
        if total is not None and total > len(listings):
            log.info("  %d results in total, only the first page (%d) is used", total, len(listings))
        # Keep only manga: product URLs under /sv/manga/
        return [l for l in listings if "/sv/manga/" in l.url]

    def details(self, listing: Listing) -> Listing:
        html = self.fetcher.get_html(listing.url)
        return parse_product(html, listing.url, listing)

    # ---------- safety ----------
    def is_forbidden(self, url: str, method: str = "GET") -> bool:
        host = urlparse(url).hostname or ""
        if PAYMENT_HOSTS.search(host):
            return True
        return method.upper() != "GET" and bool(ORDERISH.search(urlparse(url).path))

    def skip_during_automation(self, request) -> bool:
        # Next.js link prefetches (?_rsc=) and images are not needed to fill the cart;
        # the cookie-consent dialog is left for you to answer after hand-over.
        if CONSENT_HOSTS.search(urlparse(request.url).hostname or ""):
            return True
        return "_rsc=" in request.url or request.resource_type in ("image", "media", "font")

    def handover(self, page) -> None:
        # Images were skipped during automation; reload so you see the full checkout page.
        page.reload(wait_until="load")
        page.get_by_text(SEL["cart_total_label"]).first.wait_for(timeout=15000)
        page.locator(SEL["cart_remove_buttons"]).first.wait_for(timeout=15000)
        page.wait_for_timeout(1500)  # let product images finish

    # ---------- cart ----------
    def add_to_cart(self, page, listing: Listing) -> bool:
        resp = page.goto(listing.url, wait_until="domcontentloaded")
        self.check_page_blocked(page, resp)
        btn = self.need(page, SEL["add_button"], "product page: 'Lägg i varukorg' button").first
        if btn.is_disabled():
            return False
        # The button only works once the page's JavaScript has hydrated; a click on the
        # bare server HTML does nothing. Wait for 'load', then verify via the drawer or
        # the header counter before ever clicking again (never risk adding two copies).
        try:
            page.wait_for_load_state("load", timeout=15000)
        except Exception:  # noqa: BLE001
            pass
        before = self._cart_count(page)
        drawer = page.get_by_text(SEL["added_drawer_text"])
        for attempt in range(2):
            btn.click()
            try:
                drawer.wait_for(timeout=6000)
                break
            except Exception:  # noqa: BLE001
                now = self._cart_count(page)
                if before is not None and now is not None and now > before:
                    break  # added, the drawer just did not show
                if attempt == 1:
                    raise SelectorError("add to cart: confirmation drawer", SEL["added_drawer_text"],
                                        page.url) from None
                log.info("Add-to-cart click had no effect yet; retrying once")
                page.wait_for_timeout(2000)
        # Close the drawer if possible; not required, the next step navigates anyway.
        cont = page.get_by_role("button", name=SEL["continue_shopping"])
        try:
            if cont.count():
                cont.first.click(timeout=3000)
        except Exception:  # noqa: BLE001
            page.keyboard.press("Escape")
        return True

    @staticmethod
    def _cart_count(page) -> int | None:
        """Number from the header button's aria-label 'Varukorg, N varor'."""
        loc = page.locator(SEL["cart_count"])
        if not loc.count():
            return None
        m = re.search(r"(\d+)", loc.first.get_attribute("aria-label") or "")
        return int(m.group(1)) if m else None

    def open_cart(self, page) -> None:
        resp = page.goto(f"{BASE}/sv/betala", wait_until="domcontentloaded")
        self.check_page_blocked(page, resp)
        try:
            page.get_by_text(SEL["checkout_heading"]).first.wait_for(timeout=10000)
            page.get_by_text(SEL["cart_total_label"]).first.wait_for(timeout=10000)
        except Exception as e:  # noqa: BLE001
            raise SelectorError("cart page", f"text {SEL['checkout_heading']!r} / {SEL['cart_total_label']!r}",
                                page.url) from e
        page.wait_for_timeout(1500)  # cart rows are filled by a cartCalculate call

    def read_cart(self, page) -> CartState:
        state = CartState(url=page.url)
        removes = page.locator(SEL["cart_remove_buttons"])
        for i in range(removes.count()):
            btn = removes.nth(i)
            row = btn.locator(SEL["cart_row_from_remove"])
            link = row.locator("a[href]").first
            href = link.get_attribute("href") or ""
            aid = article_id(href)
            text = row.inner_text()
            pm = re.search(r"Pris\s*:\s*([\d\s\xa0]+(?:[,.]\d{1,2})?)\s*kr", text) or \
                re.search(r"([\d\s\xa0]+(?:[,.]\d{1,2})?)\s*kr", text)
            qty_el = row.locator(SEL["cart_qty"])
            qty = int((qty_el.first.input_value() if qty_el.count() else "1") or 1)
            if not aid or not pm:
                raise SelectorError("cart page: item row", f"{SEL['cart_remove_buttons']} -> link/price", page.url)
            label = btn.get_attribute("aria-label") or ""
            title = re.sub(r"^Ta bort\s+|\s+från varukorgen$", "", label)
            unit = parse_sek(pm.group(1) + " kr") or 0.0
            # The row shows the unit price; total for the line = unit * qty.
            state.lines.append(CartLine(key=aid, title=title, price_sek=unit * qty, quantity=qty, available=True))
        label = page.get_by_text(SEL["cart_total_label"]).first
        block = label.locator("xpath=..").inner_text()
        tm = re.search(r"([\d\s\xa0]+(?:[,.]\d{1,2})?)\s*kr", block.split(":", 1)[-1])
        if not tm:
            raise SelectorError("cart page: total", SEL["cart_total_label"], page.url)
        state.items_total = parse_sek(tm.group(1) + " kr")
        # Shipping is not shown before the delivery step; use the published rule.
        state.shipping = 0.0 if state.items_total >= self.free_shipping_threshold_sek else self.shipping_cost_sek
        if not state.lines:
            state.shipping = 0.0
        state.grand_total = round(state.items_total + state.shipping, 2)
        return state

    def remove_from_cart(self, page, listing: Listing) -> None:
        removes = page.locator(SEL["cart_remove_buttons"])
        for i in range(removes.count()):
            btn = removes.nth(i)
            href = btn.locator(SEL["cart_row_from_remove"]).locator("a[href]").first.get_attribute("href") or ""
            if article_id(href) == listing.shop_id:
                before = removes.count()
                btn.click()
                for _ in range(20):
                    page.wait_for_timeout(300)
                    if page.locator(SEL["cart_remove_buttons"]).count() < before:
                        return
                raise ShopError(f"Removing {listing.title} did not change the cart")
        raise SelectorError("cart page: remove button", f"{SEL['cart_remove_buttons']} for id {listing.shop_id}",
                            page.url)

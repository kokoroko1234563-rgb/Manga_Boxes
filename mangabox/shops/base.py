"""The shop plug-in interface.

A shop plug-in does three things:
  1. search(candidate)          -> raw Listing objects (extraction only; matching.py decides)
  2. shipping_for(listings)     -> shipping for a whole basket in SEK (per seller on marketplaces)
  3. cart operations on a Playwright Page: add_to_cart, open_cart, read_cart, remove_from_cart

Safety rules enforced here for every shop:
  * robots.txt is checked before every HTTP fetch; disallowed URLs are never fetched.
  * a minimum delay between requests, and a hard cap on requests per run.
  * bot checks / CAPTCHAs raise BlockedError: the run stops, nothing tries to bypass them.
  * PAYMENT_GUARD: while automation is in control, requests matching the shop's
    `forbidden_url_patterns` (payment / order confirmation) are aborted.
  * nothing is ever typed into login or payment forms.
"""
from __future__ import annotations

import logging
import re
import time
import urllib.robotparser
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx

from ..cache import DiskCache
from ..models import Candidate, Listing

log = logging.getLogger(__name__)

USER_AGENT = "mangabox/0.1 (personal shopping helper; low-volume)"


class ShopError(RuntimeError):
    pass


class BlockedError(ShopError):
    """The site showed a bot check / CAPTCHA / rate limit. Stop; do not work around it."""


class SelectorError(ShopError):
    def __init__(self, step: str, selector: str, url: str):
        self.step, self.selector, self.url = step, selector, url
        super().__init__(f"Selector failed during '{step}': {selector!r} (page: {url})")


class RobotsDisallowed(ShopError):
    pass


class BudgetCapReached(ShopError):
    pass


class NotVerifiedError(ShopError):
    """The shop plug-in has not been checked against the live site yet."""


BLOCK_MARKERS = [
    "security checkpoint", "verifying your browser", "verify you are human", "are you a robot",
    "captcha", "cf-challenge", "challenge-platform", "access denied", "unusual traffic",
    "too many requests", "just a moment...",
]


def looks_blocked(status: int | None, html: str, title: str = "") -> str | None:
    if status in (403, 429, 503):
        lowered = (title + " " + html[:20000]).lower()
        hit = next((m for m in BLOCK_MARKERS if m in lowered), None)
        return f"HTTP {status}" + (f" ({hit})" if hit else "")
    lowered = (title + " " + html[:20000]).lower()
    for m in ("security checkpoint", "verifying your browser", "verify you are human", "g-recaptcha",
              "h-captcha", "hcaptcha.com", "cf-challenge", "challenges.cloudflare.com"):
        if m in lowered:
            return f"bot check detected ({m})"
    return None


@dataclass
class CartLine:
    key: str | None  # must equal Listing.key of the planned offer
    title: str
    price_sek: float
    quantity: int = 1
    available: bool = True


@dataclass
class CartState:
    lines: list[CartLine] = field(default_factory=list)
    items_total: float | None = None
    shipping: float | None = None
    grand_total: float | None = None
    url: str = ""


class PoliteFetcher:
    """httpx GETs with robots.txt, min delay, request cap and on-disk caching."""

    def __init__(self, base_url: str, cache: DiskCache, delay_s: float, max_requests: int,
                 client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.cache = cache
        self.delay_s = delay_s
        self.max_requests = max_requests
        self.requests_made = 0
        self._last = 0.0
        self.client = client or httpx.Client(timeout=25, follow_redirects=True,
                                              headers={"User-Agent": USER_AGENT, "Accept-Language": "sv-SE,sv;q=0.9,en;q=0.8"})
        self._robots: urllib.robotparser.RobotFileParser | None = None

    def _throttle(self) -> None:
        wait = self.delay_s - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def robots(self) -> urllib.robotparser.RobotFileParser:
        if self._robots is not None:
            return self._robots
        url = self.base_url + "/robots.txt"
        cached = self.cache.get({"robots": url})
        if cached is None:
            self._throttle()
            self.requests_made += 1
            r = self.client.get(url)
            reason = looks_blocked(r.status_code, r.text)
            if reason:
                raise BlockedError(f"{url}: {reason}. Stopping instead of working around it.")
            cached = r.text if r.status_code == 200 else ""
            self.cache.set({"robots": url}, cached)
        rp = urllib.robotparser.RobotFileParser()
        rp.parse(cached.splitlines())
        self._robots = rp
        return rp

    def allowed(self, url: str) -> bool:
        return self.robots().can_fetch(USER_AGENT, url)

    def get_html(self, url: str) -> str:
        cached = self.cache.get({"get": url})
        if cached is not None:
            log.debug("shop cache hit %s", url)
            return cached
        if not self.allowed(url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")
        if self.requests_made >= self.max_requests:
            raise BudgetCapReached(f"request cap of {self.max_requests} reached")
        self._throttle()
        self.requests_made += 1
        log.info("GET %s", url)
        r = self.client.get(url)
        reason = looks_blocked(r.status_code, r.text)
        if reason:
            raise BlockedError(f"{url}: {reason}. Stopping instead of working around it.")
        r.raise_for_status()
        self.cache.set({"get": url}, r.text)
        return r.text


class Shop(ABC):
    #: registry key, e.g. "adlibris"
    name: str = ""
    display_name: str = ""
    base_url: str = ""
    #: set True only after selectors were checked against the live site
    verified: bool = False
    #: True when independent sellers each set their own shipping (e.g. Bokbörsen)
    marketplace: bool = False
    #: True when mangabox must not automate the shop: it only prepares instructions
    #: for a browser assistant you run yourself (see assist.py)
    assist_only: bool = False
    #: free shipping threshold and flat shipping cost (SEK); None = unknown -> refuse to plan
    free_shipping_threshold_sek: float | None = None
    shipping_cost_sek: float | None = None
    #: URL regexes that must never be requested while automation drives the browser
    forbidden_url_patterns: list[str] = [
        r"/payment", r"/pay\b", r"/betal", r"/place-?order", r"/confirm", r"/bekrafta", r"klarna", r"/order/complete",
        r"adyen", r"stripe\.com", r"/checkout/submit",
    ]

    def __init__(self, cache: DiskCache, delay_s: float = 3.0, max_requests: int = 20,
                 shipping_override: dict | None = None):
        self.cache = cache
        self.delay_s = delay_s
        self.fetcher = PoliteFetcher(self.base_url, cache, delay_s, max_requests) if self.base_url else None
        if shipping_override:
            if shipping_override.get("cost_sek") is not None:
                self.shipping_cost_sek = float(shipping_override["cost_sek"])
            if shipping_override.get("free_threshold_sek") is not None:
                self.free_shipping_threshold_sek = float(shipping_override["free_threshold_sek"])

    # ---------- checks ----------
    def ensure_usable(self) -> None:
        if not self.verified:
            raise NotVerifiedError(
                f"The {self.display_name} plug-in has not been verified against the live site yet, "
                "so it has no selectors. See README: 'Adding or finishing a shop'.")
        if not self.marketplace and (self.shipping_cost_sek is None or self.free_shipping_threshold_sek is None):
            raise ShopError(f"Shipping for {self.display_name} is unknown; set shipping in config.yaml.")

    def shipping_for(self, listings: list[Listing]) -> float:
        """Shipping for a whole basket.

        Items sold by the shop itself (seller None) use the shop's flat rate and
        free-shipping threshold. Marketplace items are grouped per seller and each
        seller's own SellerShipping rule is applied, so every extra seller adds its
        own shipping.
        """
        groups: dict[str | None, list[Listing]] = {}
        for lst in listings:
            groups.setdefault(lst.seller, []).append(lst)
        total = 0.0
        for seller, items in groups.items():
            items_total = sum(i.price_sek for i in items)
            if seller is None:
                if self.shipping_cost_sek is None or self.free_shipping_threshold_sek is None:
                    raise ShopError("shipping unknown")
                if items_total > 0 and items_total < self.free_shipping_threshold_sek:
                    total += self.shipping_cost_sek
            else:
                rule = items[0].seller_shipping
                if rule is None:
                    raise ShopError(f"shipping for seller {seller!r} unknown")
                total += rule.cost(items_total, len(items))
        return round(total, 2)

    def seller_label(self, seller: str | None) -> str:
        return seller or self.display_name

    # ---------- lookup ----------
    @abstractmethod
    def search(self, candidate: Candidate) -> list[Listing]:
        """Return raw listings that might belong to this series (extraction only)."""

    # ---------- cart (Playwright sync Page) ----------
    @abstractmethod
    def add_to_cart(self, page, listing: Listing) -> bool:
        """Open the product page and add one copy. Return False if not purchasable."""

    @abstractmethod
    def open_cart(self, page) -> None: ...

    @abstractmethod
    def read_cart(self, page) -> CartState: ...

    @abstractmethod
    def remove_from_cart(self, page, listing: Listing) -> None: ...

    # ---------- helpers for subclasses ----------
    def check_page_blocked(self, page, response=None) -> None:
        try:
            html = page.content()
            title = page.title()
        except Exception:  # noqa: BLE001
            return
        reason = looks_blocked(response.status if response else None, html, title)
        if reason:
            raise BlockedError(f"{page.url}: {reason}. Stopping; please continue manually if you wish.")

    @staticmethod
    def need(page, selector: str, step: str, timeout_ms: int = 8000):
        """Wait for a selector and return the locator, or raise SelectorError naming it."""
        loc = page.locator(selector)
        try:
            loc.first.wait_for(state="attached", timeout=timeout_ms)
        except Exception as e:  # noqa: BLE001
            raise SelectorError(step, selector, page.url) from e
        return loc

    def is_forbidden(self, url: str, method: str = "GET") -> bool:
        """True for requests that could pay for / place an order. Shops may override
        (e.g. when the checkout *page* itself has 'betala' in its URL)."""
        return any(re.search(p, url, re.I) for p in self.forbidden_url_patterns)

    def skip_during_automation(self, request) -> bool:
        """Requests that may be dropped while mangabox drives the browser, to keep
        traffic light (e.g. link prefetching, images). Never affects you after hand-over."""
        return False

    def handover(self, page) -> None:
        """Called once automation has finished and the payment guard is lifted."""

    # ---------- two-phase lookup ----------
    #: True when search results lack ISBN/publisher/language and product pages must be read
    needs_details: bool = False

    def details(self, listing: Listing) -> Listing:
        """Return the listing completed from its product page (verified=True)."""
        return listing.model_copy(update={"verified": True})

    def same_site(self, url: str) -> bool:
        return urlparse(url).netloc.endswith(urlparse(self.base_url).netloc.removeprefix("www."))


def parse_sek(text: str) -> float | None:
    """'1 234,50 kr' / '129 kr' / 'SEK 99.00' -> float."""
    if not text:
        return None
    t = text.replace("\xa0", " ").replace(" ", " ")
    m = re.search(r"(\d{1,3}(?:[ .]\d{3})*|\d+)(?:[,.](\d{1,2}))?\s*(?:kr|sek|:-)?", t, re.I)
    if not m:
        return None
    whole = re.sub(r"[ .]", "", m.group(1))
    return float(f"{whole}.{m.group(2) or '0'}")

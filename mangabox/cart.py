"""Stage 4: fill the shop's cart with Playwright, verify it, and hand over.

Safety:
  * A fresh, temporary browser context is used: no profile on disk, so no saved
    logins or cards. Whatever you type in after hand-over is not stored by mangabox.
  * While mangabox drives the browser, any request whose URL matches the shop's
    payment / order-confirmation patterns is aborted (PAYMENT GUARD). The guard is
    lifted only when control is handed to you.
  * mangabox never clicks checkout/pay buttons and never fills any form.
  * A bot check / CAPTCHA stops automation immediately (BlockedError).
"""
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .models import Plan
from .selector import ShippingFn, without, worst_value_pick
from .shops.base import BlockedError, CartState, SelectorError, Shop

log = logging.getLogger(__name__)


@dataclass
class CartResult:
    ok: bool
    plan: Plan
    cart: CartState | None = None
    messages: list[str] = field(default_factory=list)
    blocked_requests: list[str] = field(default_factory=list)


def _launch(p, headless: bool):
    exe = os.environ.get("MANGABOX_CHROMIUM")
    try:
        return p.chromium.launch(headless=headless, executable_path=exe or None)
    except Exception as e:  # noqa: BLE001
        if exe is None and os.path.exists("/opt/pw-browsers/chromium"):
            return p.chromium.launch(headless=headless, executable_path="/opt/pw-browsers/chromium")
        raise RuntimeError(f"Could not start Chromium ({e}). Run `playwright install chromium`.") from e


def fill_cart(shop: Shop, plan: Plan, shipping: ShippingFn, budget: float, *, headless: bool = False,
              keep_open: bool = True, max_retries: int = 4, delay_s: float = 2.0,
              on_ready: Callable[[CartResult], None] | None = None) -> CartResult:
    from playwright.sync_api import sync_playwright

    result = CartResult(ok=False, plan=plan)
    with sync_playwright() as p:
        browser = _launch(p, headless)
        context = browser.new_context(locale="sv-SE")

        def guard(route):
            url = route.request.url
            if shop.is_forbidden(url):
                log.error("PAYMENT GUARD blocked %s %s", route.request.method, url)
                result.blocked_requests.append(url)
                return route.abort()
            return route.continue_()

        context.route("**/*", guard)
        page = context.new_page()
        current = plan
        try:
            # ---- add everything ----
            unavailable: set[str] = set()
            for i, pick in enumerate(plan.picks):
                if i:
                    time.sleep(delay_s)
                log.info("Adding %s (%s)", pick.listing.title, pick.listing.isbn)
                if not shop.add_to_cart(page, pick.listing):
                    unavailable.add(pick.listing.isbn)
                    result.messages.append(f"Not purchasable: {pick.listing.title}")
            if unavailable:
                current = without(current, unavailable, shipping)

            # ---- verify / repair loop ----
            for attempt in range(max_retries + 1):
                time.sleep(delay_s if attempt else 0)
                shop.open_cart(page)
                state = shop.read_cart(page)
                result.cart = state
                desired = {pk.listing.isbn for pk in current.picks}
                in_cart = {ln.isbn: ln for ln in state.lines if ln.isbn}
                bad = {isbn for isbn, ln in in_cart.items() if not ln.available and isbn in desired}
                bad |= {isbn for isbn in desired if isbn not in in_cart}
                if bad:
                    for isbn in bad:
                        t = next(pk.listing.title for pk in current.picks if pk.listing.isbn == isbn)
                        result.messages.append(f"Unavailable in cart, dropped: {t}")
                    current = without(current, bad, shipping)
                # remove anything in the cart that is no longer planned (dropped items + their later volumes)
                keep = {pk.listing.isbn for pk in current.picks}
                stray = [ln for isbn, ln in in_cart.items() if isbn not in keep]
                for ln in stray:
                    lst = next((pk.listing for pk in plan.picks if pk.listing.isbn == ln.isbn), None)
                    if lst:
                        log.info("Removing from cart: %s", ln.title)
                        shop.remove_from_cart(page, lst)
                        time.sleep(delay_s)
                if stray:
                    continue  # re-read the cart after edits
                # update planned prices with what the cart says
                prices = {isbn: ln.price_sek / max(1, ln.quantity) for isbn, ln in in_cart.items()}
                picks = [pk.model_copy(update={"listing": pk.listing.model_copy(
                    update={"price_sek": prices.get(pk.listing.isbn, pk.listing.price_sek)})}) for pk in current.picks]
                items_total = round(sum(pk.listing.price_sek for pk in picks), 2)
                current = Plan(picks=picks, items_total=items_total, shipping=shipping(items_total), budget=budget)
                page_total = state.grand_total
                if page_total is None and state.items_total is not None:
                    page_total = state.items_total + (state.shipping or 0)
                if page_total is None:
                    raise SelectorError("cart total", "grand_total / items_total", page.url)
                if abs(page_total - current.grand_total) > 1:
                    result.messages.append(
                        f"Cart total {page_total:.2f} differs from planned {current.grand_total:.2f} SEK")
                if page_total > budget:
                    worst = worst_value_pick(current)
                    if worst is None:
                        break
                    result.messages.append(f"Over budget ({page_total:.0f} > {budget:.0f}); dropping {worst.listing.title}")
                    shop.remove_from_cart(page, worst.listing)
                    current = without(current, {worst.listing.isbn}, shipping)
                    continue
                if any(ln.quantity != 1 for ln in in_cart.values()):
                    result.messages.append("Some cart lines have quantity != 1; please check the cart.")
                result.ok = True
                break
            else:
                result.messages.append(f"Gave up after {max_retries} cart repair attempts.")
            result.plan = current
        except BlockedError as e:
            result.messages.append(f"STOPPED: {e}")
        except SelectorError as e:
            result.messages.append(f"STOPPED: {e}")
        finally:
            context.unroute("**/*")  # hand-over: the payment guard is lifted for YOU, not for mangabox
        if on_ready:
            on_ready(result)
        if keep_open:
            print("\n>>> The browser is open at the cart. Review it and check out yourself.")
            print(">>> mangabox will not touch the browser again. Close the browser window when you're done.\n")
            try:
                context.wait_for_event("close", timeout=0)  # fires when the browser window is closed
            except KeyboardInterrupt:
                pass
            except Exception:  # noqa: BLE001  (browser already gone)
                pass
        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass
    return result

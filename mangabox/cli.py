"""mangabox command-line entry point."""
from __future__ import annotations

import argparse
import logging
import random
import sys
from pathlib import Path

from .anilist import AniListClient, filter_candidates, sample_candidates
from .cache import DiskCache
from .config import Config, load_config
from .matching import accept_listings, enrich, reject_reason
from .models import Candidate, Listing, Plan
from .output import full_summary, hidden_summary, write_reveal
from .selector import build_track, select
from .shops import get_shop_class
from .shops.base import (BlockedError, BudgetCapReached, NotVerifiedError, RobotsDisallowed, SelectorError,
                         Shop, ShopError)
from .taste import parse_taste

log = logging.getLogger("mangabox")

#: page loads kept back for reading product pages of the picked books
VERIFY_RESERVE = 10


def setup_logging(log_file: Path, verbose: bool) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    sh = logging.StreamHandler(sys.stderr)
    sh.setLevel(logging.INFO if verbose else logging.WARNING)
    sh.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    root.handlers[:] = [fh, sh]
    logging.getLogger("httpx").setLevel(logging.WARNING)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mangabox", description="Mystery manga box builder (stops at checkout).")
    p.add_argument("-c", "--config", type=Path, default=Path("config.yaml"))
    p.add_argument("--seed", type=int, help="Random seed for a reproducible box")
    p.add_argument("--budget", dest="budget_sek", type=float)
    p.add_argument("--taste")
    p.add_argument("--exclude", dest="exclude_series", action="append", help="Series you own (repeatable)")
    p.add_argument("--min-rating", dest="min_rating", type=int)
    p.add_argument("--max-volumes", dest="max_volumes_per_series", type=int)
    p.add_argument("--min-condition", dest="min_condition",
                   choices=["new", "minimal_wear", "very_good", "good", "acceptable", "poor"])
    p.add_argument("--omnibus", dest="prefer_omnibus", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--hide", dest="hide_contents", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--shop", choices=["adlibris", "bokus", "sfbok", "bokborsen", "demo"])
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command")
    sub.add_parser("candidates", help="Stage 1 only: show AniList candidates")
    run = sub.add_parser("run", help="Full pipeline (default)")
    run.add_argument("--dry-run", action="store_true", help="Do everything except touching the cart")
    run.add_argument("--headless", action="store_true", help="Run the browser hidden (testing only)")
    run.add_argument("--open", dest="open_shop", action="store_true",
                     help="Assistant mode: also open the shop's home page in your normal browser")
    run.add_argument("--close-browser", action="store_true",
                     help="Close the browser at the end instead of leaving it open (testing only)")
    return p


def get_candidates(cfg: Config, rng: random.Random):
    taste = parse_taste(cfg.taste)
    log.info("Parsed taste: %s", taste.model_dump())
    if taste.unknown_terms:
        log.warning("Did not understand these taste terms (ignored): %s", taste.unknown_terms)
    client = AniListClient(DiskCache(cfg.cache_dir, "anilist", cfg.cache_ttl_hours))
    pool = client.fetch_pool(taste, cfg.min_rating)
    qualified = filter_candidates(pool, taste, cfg.min_rating, cfg.exclude_series, cfg.mainstream_popularity)
    sample = sample_candidates(qualified, cfg.candidate_pool_size, rng)
    log.info("Candidates: pool=%d qualified=%d sampled=%d (AniList network requests: %d)",
             len(pool), len(qualified), len(sample), client.network_requests)
    return taste, pool, qualified, sample, client.network_requests


def cmd_candidates(cfg: Config, rng: random.Random) -> int:
    taste, pool, qualified, sample, reqs = get_candidates(cfg, rng)
    print(f"Taste -> genres {taste.include_genres}, tags {taste.include_tags}")
    print(f"         exclude {taste.exclude_genres + taste.exclude_tags}, exclude-if-mainstream {taste.exclude_if_mainstream}")
    print(f"AniList: {len(pool)} series fetched ({reqs} network requests, rest cached), "
          f"{len(qualified)} pass filters, {len(sample)} sampled\n")
    for c in sample:
        vols = c.volumes if c.volumes else "?"
        labels = ", ".join([*c.genres[:3], *[t for t in c.tags if t in ("Seinen", "Josei", "Shounen", "Shoujo")]])
        print(f"  {c.average_score:>3}  {c.display_title[:48]:<48} vols:{vols!s:<4} pop:{c.popularity:<7} {labels}")
    return 0


def lookup_offers(shop: Shop, cfg: Config, sample: list[Candidate]
                  ) -> tuple[list[tuple[Candidate, list[Listing]]], int, bool]:
    """Stage 2: search the shop for each sampled series until there is enough to fill the budget.

    Only series that can actually start the box (vol 1 / omnibus 1 / one-shot in stock)
    count toward "enough"; a series with only later volumes in stock cannot be used.
    Returns (offers, number of usable series, whether the page-load limit stopped the search).
    """
    offers: list[tuple[Candidate, list[Listing]]] = []
    usable = 0
    stock_value = 0.0
    want_series = max(3, int(cfg.budget_sek // 150) + 1)  # enough variety to pick from
    for cand in sample:
        if usable >= want_series and stock_value >= cfg.budget_sek * 1.5:
            log.info("Enough usable series found; stopping shop lookups early")
            return offers, usable, False
        if shop.needs_details and shop.fetcher and \
                shop.fetcher.requests_made >= cfg.max_shop_lookups - VERIFY_RESERVE:
            log.info("Keeping %d page loads for checking product pages; stopping searches", VERIFY_RESERVE)
            return offers, usable, True
        log.info("Shop lookup: %s", cand.display_title)
        try:
            raw = shop.search(cand)
        except BudgetCapReached:
            log.warning("Reached max_shop_lookups (%d); continuing with what was found", cfg.max_shop_lookups)
            return offers, usable, True
        accepted = accept_listings(cand, raw, cfg.budget_sek, cfg.min_condition)
        track = build_track(cand, accepted, cfg.prefer_omnibus, cfg.max_volumes_per_series) if accepted else None
        log.info("  %d raw listings, %d accepted%s", len(raw), len(accepted),
                 "" if track or not accepted else " (no starter volume in stock: not usable)")
        if accepted:
            offers.append((cand, accepted))
        if track:
            usable += 1
            stock_value += sum(alts[0].price_sek for alts in track.slots)
    return offers, usable, False


def plan_and_verify(shop: Shop, cfg: Config, offers: list[tuple[Candidate, list[Listing]]],
                    rng: random.Random, max_rounds: int = 6) -> Plan:
    """Stage 3 (+ 2b for shops whose search pages lack ISBN/publisher/language):
    plan, read product pages only for the picked books, drop any that fail the
    full rules, and re-plan until every pick is verified."""
    def plan_now() -> Plan:
        return select(offers, cfg.budget_sek, shop.shipping_for, cfg.prefer_omnibus,
                      cfg.max_volumes_per_series, rng)

    plan = plan_now()
    if not shop.needs_details:
        return plan
    for _ in range(max_rounds):
        pending = [p for p in plan.picks if not p.listing.verified]
        if not pending:
            return plan
        for pick in pending:
            try:
                detailed = enrich(shop.details(pick.listing))
            except BudgetCapReached:
                raise ShopError("Ran out of page loads while verifying picks; raise max_shop_lookups "
                                "or run again (results are cached).") from None
            why = reject_reason(pick.candidate, detailed, cfg.budget_sek, cfg.min_condition)
            if why:
                log.info("Verification rejected %s: %s", detailed.title, why)
            for i, (cand, listings) in enumerate(offers):
                if cand.anilist_id == pick.candidate.anilist_id:
                    if why:
                        new = [l for l in listings if l.key != pick.listing.key]
                    else:
                        new = [detailed if l.key == pick.listing.key else l for l in listings]
                    offers[i] = (cand, new)
        plan = plan_now()
    if any(not p.listing.verified for p in plan.picks):
        raise ShopError("Could not verify all picks within the allowed rounds")
    return plan


def explain_leftover(plan: Plan, offers: list[tuple[Candidate, list[Listing]]], shop: Shop, cfg: Config) -> None:
    """When much of the budget is unused, say what the cheapest possible addition would cost."""
    if plan.grand_total >= cfg.budget_sek * 0.75:
        return
    chosen = {p.listing.key for p in plan.picks}
    taken = {}
    for p in plan.picks:
        taken[p.candidate.anilist_id] = max(taken.get(p.candidate.anilist_id, 0), p.listing.volume or 1)
    best = None
    for cand, listings in offers:
        nxt = taken.get(cand.anilist_id, 0) + 1   # next volume of a chosen series, or vol 1 of a new one
        for l in listings:
            if l.key in chosen or (l.volume or 1) != nxt:
                continue
            basket = [p.listing for p in plan.picks] + [l]
            total = sum(x.price_sek for x in basket) + shop.shipping_for(basket)
            if best is None or total < best[0]:
                best = (total, l)
    if best and best[0] > cfg.budget_sek:
        print(f"      Why not more: the cheapest possible addition ({best[1].title}, {best[1].price_sek:.0f} kr) "
              f"would make the total {best[0]:.0f} kr incl. shipping, over the {cfg.budget_sek:.0f} kr budget.")


def cmd_assist(cfg: Config, rng: random.Random, seed: int, shop_cls, open_shop: bool) -> int:
    """Assistant mode: pick series, write the browser-assistant instruction, never touch the shop."""
    from .assist import SHOP_URLS, priority_groups, render_instruction
    url = SHOP_URLS.get(shop_cls.name, shop_cls.base_url)
    print(f"Assistant mode for {shop_cls.display_name}: mangabox will NOT contact {url}.")
    taste, pool, qualified, sample, _ = get_candidates(cfg, rng)
    print(f"[1/2] AniList: {len(qualified)} qualifying series")
    picks = priority_groups(qualified, rng, cfg.assist_series)
    if not picks:
        print("No AniList series match your taste/min_rating/exclusions. Loosen the config.")
        return 1
    text = render_instruction(cfg, picks, shop_cls.display_name, url, seed)
    cfg.assist_file.write_text(text, encoding="utf-8")
    n_ln = sum(1 for g in picks if all(c.is_light_novel for c in g))
    print(f"[2/2] Wrote the instruction for {len(picks)} series ({n_ln} light novel; favouring older, "
          f"finished series that turn up second-hand) to {cfg.assist_file}")
    if cfg.hide_contents:
        print("      Note: surprise mode can't hide titles here - the assistant and you will see them while shopping.")
    print(f"""
Next:
  1. Open {url} in Chrome (with the Claude in Chrome extension).
  2. Open Claude in Chrome and paste the whole content of {cfg.assist_file}.
  3. Watch it work. It stops at the cart (or gives you a list of links); you review and pay yourself.
  Seed {seed} (use --seed {seed} to get the same list again).""")
    if open_shop:
        import webbrowser
        webbrowser.open(url)
    return 0


def cmd_run(cfg: Config, rng: random.Random, seed: int, dry_run: bool, headless: bool, keep_open: bool,
            open_shop: bool = False) -> int:
    shop_cls = get_shop_class(cfg.shop)
    if shop_cls.assist_only:
        return cmd_assist(cfg, rng, seed, shop_cls, open_shop)
    shop = shop_cls(DiskCache(cfg.cache_dir, f"shop_{cfg.shop}", cfg.cache_ttl_hours),
                    delay_s=cfg.request_delay_s, max_requests=cfg.max_shop_lookups + 1,
                    shipping_override=cfg.shipping)
    shop.ensure_usable()  # refuses unverified shops / unknown shipping before any traffic
    if cfg.shop == "demo":
        print("NOTE: using the FAKE local demo shop. Titles come from AniList; prices and stock are made up.\n")

    taste, pool, qualified, sample, _ = get_candidates(cfg, rng)
    print(f"[1/5] AniList: {len(qualified)} qualifying series, sampled {len(sample)}")
    if not sample:
        print("No AniList series match your taste/min_rating/exclusions. Loosen the config.")
        return 1

    offers, usable, capped = lookup_offers(shop, cfg, sample)
    reqs = shop.fetcher.requests_made if shop.fetcher else 0
    print(f"[2/5] {shop.display_name}: {usable} series with a first volume in stock "
          f"({len(offers)} with any acceptable edition; {reqs} page loads, rest cached)")
    want = max(3, int(cfg.budget_sek // 150) + 1)
    if capped and usable < want:
        print(f"      Note: the page-load limit (max_shop_lookups={cfg.max_shop_lookups}) was reached after "
              f"finding {usable} usable series (aiming for {want}). Run again - searches are cached, so the "
              f"next run looks at new series - or raise max_shop_lookups in config.yaml.")
    if not offers:
        print("Nothing acceptable found in stock. Try another seed, a bigger pool or a different shop.")
        return 1

    plan = plan_and_verify(shop, cfg, offers, rng)
    reqs = shop.fetcher.requests_made if shop.fetcher else 0
    n = len(plan.picks)
    print(f"[3/5] Selected {n} book{'s' if n != 1 else ''}, planned total {plan.grand_total:.2f} kr "
          f"(incl. {plan.shipping:.2f} kr shipping) of {cfg.budget_sek:.2f} kr"
          + (f"; product pages checked, {reqs} page loads so far" if shop.needs_details else ""))
    if not plan.picks:
        print("Nothing fits the budget (remember shipping is included).")
        return 1
    explain_leftover(plan, offers, shop, cfg)

    if dry_run:
        print("[4/5] DRY RUN: cart not touched.")
        report(plan, cfg, shop, seed, header="DRY RUN - mangabox would buy:")
        return 0

    from .cart import fill_cart
    print("[4/5] Filling the cart in the browser...")

    def on_ready(res) -> None:
        for m in res.messages:
            print("   - " + m)
        report(res.plan, cfg, shop, seed, header="Cart filled and verified:" if res.ok else "Cart NOT verified:",
               cart=res)

    res = fill_cart(shop, plan, shop.shipping_for, cfg.budget_sek, headless=headless or cfg.headless,
                    keep_open=keep_open, max_retries=cfg.max_cart_retries, delay_s=max(1.0, shop.delay_s),
                    on_ready=on_ready)
    return 0 if res.ok else 1


def report(plan: Plan, cfg: Config, shop: Shop, seed: int, header: str, cart=None) -> None:
    print("[5/5] Summary")
    if cart is not None and cart.cart is not None and cart.cart.grand_total is not None:
        header += f" (cart page says {cart.cart.grand_total:.2f} kr)"
    if cart is not None and cart.blocked_requests:
        header += f"  [payment guard blocked {len(cart.blocked_requests)} request(s)]"
    if cfg.hide_contents:
        write_reveal(plan, shop.display_name, cfg.reveal_file, seed)
        print(hidden_summary(plan, shop.display_name, header, cfg.reveal_file))
    else:
        print(full_summary(plan, shop.display_name, header))
    print(f"  seed {seed} (use --seed {seed} to reproduce)   log: {cfg.log_file}")
    if cart is not None and cart.screenshot and not cfg.hide_contents:
        print(f"  screenshot of the cart page: {cart.screenshot}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    overrides = {k: getattr(args, k) for k in (
        "budget_sek", "taste", "exclude_series", "min_rating", "max_volumes_per_series", "min_condition",
        "prefer_omnibus", "hide_contents", "shop")}
    try:
        cfg = load_config(args.config, overrides)
    except Exception as e:  # noqa: BLE001
        print(f"Config error: {e}", file=sys.stderr)
        return 2
    setup_logging(cfg.log_file, args.verbose)
    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(1_000_000)
    log.info("Run seed: %d", seed)
    rng = random.Random(seed)
    command = args.command or "run"
    try:
        if command == "candidates":
            return cmd_candidates(cfg, rng)
        return cmd_run(cfg, rng, seed, dry_run=getattr(args, "dry_run", False),
                       headless=getattr(args, "headless", False),
                       keep_open=not getattr(args, "close_browser", False),
                       open_shop=getattr(args, "open_shop", False))
    except NotVerifiedError as e:
        print(f"\n{e}", file=sys.stderr)
        return 3
    except BlockedError as e:
        log.error("Blocked: %s", e)
        print(f"\nSTOPPED: the shop is blocking automated access.\n  {e}\n"
              "mangabox does not try to get around bot checks or CAPTCHAs.", file=sys.stderr)
        return 4
    except SelectorError as e:
        log.error("Selector failure: %s", e)
        print(f"\nSTOPPED: a page selector failed - the shop's HTML probably changed.\n  step: {e.step}\n"
              f"  selector: {e.selector}\n  page: {e.url}", file=sys.stderr)
        return 5
    except RobotsDisallowed as e:
        print(f"\nSTOPPED: {e}", file=sys.stderr)
        return 6
    except ShopError as e:
        print(f"\nShop error: {e}", file=sys.stderr)
        return 7
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # noqa: BLE001
        log.exception("Fatal error")
        print(f"Error: {e}  (details in {cfg.log_file})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

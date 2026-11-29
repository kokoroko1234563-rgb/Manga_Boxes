"""Stage 5: summaries (normal and surprise mode) and reveal.txt."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .models import Plan


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _lines(plan: Plan) -> list[str]:
    out = []
    for p in plan.picks:
        l, c = p.listing, p.candidate
        kind = f"omnibus ({l.volumes_covered} vols)" if l.is_omnibus else ("box set" if l.is_box_set else "single")
        if c.is_light_novel:
            kind = "light novel" if kind == "single" else f"light novel {kind}"
        vol = f"vol {l.volume}" if l.volume else "one-shot"
        extra = ""
        if l.seller:
            extra += f"  seller {l.seller}"
        if l.condition.name != "NEW":
            extra += f"  used: {l.condition.name.lower().replace('_', ' ')}"
        out.append(f"  {l.price_sek:>7.2f} kr  {l.title[:58]:<58} [{vol}, {kind}]  AniList {c.average_score}"
                   f"  ISBN {l.isbn or 'n/a'}{extra}")
    return out


def full_summary(plan: Plan, shop_name: str, header: str) -> str:
    n_series = len({p.candidate.anilist_id for p in plan.picks})
    n_sellers = len({p.listing.seller for p in plan.picks})
    vols = sum(p.listing.volumes_covered for p in plan.picks)
    n_ln = sum(1 for p in plan.picks if p.candidate.is_light_novel)
    mix = f", {n_ln} light novel{'s' if n_ln != 1 else ''}" if n_ln else ""
    rows = [header, f"Shop: {shop_name}", *_lines(plan), "  " + "-" * 70,
            f"  {plan.items_total:>7.2f} kr  items ({_n(len(plan.picks), 'book')}, {_n(vols, 'volume')}, {n_series} series{mix})",
            f"  {plan.shipping:>7.2f} kr  shipping" + (f" ({n_sellers} sellers)" if n_sellers > 1 else ""),
            f"  {plan.grand_total:>7.2f} kr  TOTAL   (budget {plan.budget:.2f} kr, left {plan.budget - plan.grand_total:.2f} kr)",
            f"  Average AniList score: {plan.average_rating}"]
    return "\n".join(rows)


def hidden_summary(plan: Plan, shop_name: str, header: str, reveal_path: Path) -> str:
    n_series = len({p.candidate.anilist_id for p in plan.picks})
    vols = sum(p.listing.volumes_covered for p in plan.picks)
    return "\n".join([
        header, f"Shop: {shop_name}",
        f"  {_n(len(plan.picks), 'book')} from {n_series} series ({_n(vols, 'volume')})",
        f"  Total {plan.grand_total:.2f} kr incl. {plan.shipping:.2f} kr shipping (budget {plan.budget:.2f} kr)",
        f"  Average AniList score: {plan.average_rating}",
        f"  The contents are hidden. Open {reveal_path} when you want the surprise spoiled.",
        "  (Note: the shop's cart page itself will show the titles.)",
    ])


def write_reveal(plan: Plan, shop_name: str, path: Path, seed: int) -> None:
    text = full_summary(plan, shop_name, f"mangabox reveal - {datetime.now():%Y-%m-%d %H:%M} - seed {seed}")
    links = "\n".join(f"  {p.listing.title}: {p.listing.url}  (AniList: {p.candidate.site_url})" for p in plan.picks)
    path.write_text(text + "\n\nLinks:\n" + links + "\n", encoding="utf-8")

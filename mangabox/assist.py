"""Assistant mode: for shops mangabox must not automate (e.g. Bokbörsen).

mangabox never contacts the shop. It picks the series from AniList as usual and
writes an instruction for a browser assistant (Claude in Chrome) that you run
yourself, in your own browser, while you watch. The assistant does the
shopping at human pace and stops at the cart; you review and pay.
"""
from __future__ import annotations

import random
import re
from datetime import date

from .config import Config
from .models import Candidate, Condition

# What each minimum condition means, in words a person (or assistant) can apply
# to a seller's free-text description. Used for marketplaces without a fixed scale.
CONDITION_GUIDE = {
    Condition.NEW: "new / unread only (e.g. \"ny\", \"oläst\", \"obegagnad\")",
    Condition.MINIMAL_WEAR: ("new or like new, at most minimal wear: e.g. \"nyskick\", \"nära nyskick\", \"som ny\", "
                             "\"oläst\", "
                             "or a description that clearly says there is no visible wear. "
                             "Skip anything that mentions wear, reading marks, stains, damage, writing or a "
                             "worn cover (e.g. \"slitage\", \"läst\", \"varsamt läst\", \"bruksspår\", \"fläck\", "
                             "\"skadad\")"),
    Condition.VERY_GOOD: ("very good or better: light reading wear at most (e.g. \"mycket gott skick\", "
                          "\"lätt slitage\"); skip anything with stains, damage or writing"),
    Condition.GOOD: "good or better: normal reading wear is fine; skip damaged, stained or written-in copies",
    Condition.ACCEPTABLE: "acceptable or better: clear wear is fine as long as the book is complete and readable",
    Condition.POOR: "any condition, as long as the book is complete",
}

SHOP_URLS = {"bokborsen": "https://www.bokborsen.se"}


THIS_YEAR = date.today().year


def franchise_key(c: Candidate) -> str:
    """Arcs/episodes/parts of one story share a key: 'Higurashi WHEN THEY CRY: Atonement Arc'
    and 'Umineko When They Cry Episode 6: ...' both reduce to their series name."""
    from .anilist import normalize_title
    name = c.title_english or c.title_romaji
    head = re.split(r"\s*[:\u2013\u2014]\s*|\s+-\s+", name, maxsplit=1)[0]
    head = re.sub(r"\s+(episode|part|season|vol(ume)?|arc|chapter)\s*\d+.*$", "", head, flags=re.I)
    return normalize_title(head)


def secondhand_weight(c: Candidate) -> float:
    """How likely English copies are to turn up second-hand: older, finished,
    widely read series circulate most; brand-new series rarely do."""
    if c.start_year:
        age = THIS_YEAR - c.start_year
        age_f = min(1.0, max(0.15, (age - 3) / 12))   # 15+ years old: 1.0, 3 years: 0.15
    else:
        age_f = 0.4
    finished_f = 1.3 if c.status == "FINISHED" else 1.0
    pop_f = (max(c.popularity, 0) + 500) ** 0.5
    score_f = 1 + max(0, (c.average_score or 60) - 60) / 20
    return age_f * finished_f * pop_f * score_f


def priority_groups(qualified: list[Candidate], rng: random.Random, n: int = 40) -> list[list[Candidate]]:
    """Group arcs of one franchise, then pick up to n franchises, weighted toward
    series that are likely to be found second-hand (with randomness per seed),
    most likely first."""
    groups: dict[str, list[Candidate]] = {}
    for c in qualified:
        groups.setdefault(franchise_key(c), []).append(c)
    pool = []
    for members in groups.values():
        members.sort(key=lambda c: (c.start_year or 9999, c.anilist_id))
        w = max(secondhand_weight(c) for c in members) * (1 + 0.1 * (len(members) - 1))
        pool.append((w, members))
    chosen: list[tuple[float, list[Candidate]]] = []
    while pool and len(chosen) < n:
        i = rng.choices(range(len(pool)), weights=[w for w, _ in pool], k=1)[0]
        chosen.append(pool.pop(i))
    chosen.sort(key=lambda x: -x[0])
    return [members for _, members in chosen]


def _latin(t: str) -> bool:
    """Only titles a Swedish/English shop search can use (Latin script)."""
    letters = [ch for ch in t if ch.isalpha()]
    return bool(letters) and all(ord(ch) < 0x250 for ch in letters)


def _titles(c: Candidate) -> str:
    """English and Japanese (romaji) titles; one alternative name only when there is no
    English title (AniList synonyms are often other-language titles that don't help here)."""
    names = [c.title_english, c.title_romaji]
    if not c.title_english:
        names += [s for s in c.synonyms if _latin(s)][:1]
    seen, out = set(), []
    for t in names:
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return " / ".join(f"\"{t}\"" for t in out)


def _medium(c: Candidate) -> str:
    if c.is_light_novel and c.source in (None, "ORIGINAL", "LIGHT_NOVEL", "NOVEL", "WEB_NOVEL"):
        return "LIGHT NOVEL (originally a light novel: buy the novel, NOT the manga adaptation)"
    if c.is_light_novel:
        return "NOVEL (the English novel edition of this story)"
    if c.source in ("MANGA", "ORIGINAL", None):
        return "MANGA (originally a manga: buy the manga, NOT a novel or novelization)"
    return "MANGA (the English manga edition of this story)"


def _group_line(members: list[Candidate]) -> str:
    c = members[0]
    year = f"started {c.start_year}; " if c.start_year else ""
    if len(members) == 1:
        vols = (f"{c.volumes} volume{'s' if c.volumes != 1 else ''} in total" if c.volumes
                else "volume count unknown")
        return f"   - {_titles(c)} - {_medium(c)}; {year}{vols}; AniList score {c.average_score}"
    arcs = "; ".join(f"\"{m.title_english or m.title_romaji}\" ({m.medium_label})" for m in members[:8])
    best = max(m.average_score or 0 for m in members)
    return (f"   - ANY arc/part of this story counts (volume 1 of any one of them): {arcs}; "
            f"{year}AniList score up to {best}")


def render_instruction(cfg: Config, picks: list[list[Candidate]], shop_name: str, shop_url: str,
                       seed: int) -> str:
    cond = CONDITION_GUIDE[cfg.min_condition]
    lines = [_group_line(g) for g in picks]
    series_block = "\n".join(lines)
    omnibus = ("Prefer omnibus editions (e.g. \"3-in-1\", \"Omnibus\", \"Deluxe\") when they exist; "
               "otherwise single volumes." if cfg.prefer_omnibus
               else "Choose single volumes or omnibus editions, whichever is cheaper per volume.")
    return f"""You are helping me put together a mystery manga box on {shop_name} ({shop_url}).
I am watching. Work at a normal human pace, one page at a time.

HARD RULES (never break these):
- Never log in, never create an account, never enter any name, address, e-mail, phone or payment details.
- Never click a final "place order" / "betala" / "slutför köp" button. Stop at the cart (varukorg) and leave it for me.
- If you see a CAPTCHA, a "verify you are human" page, a security checkpoint or an access-denied message: STOP immediately and tell me. Do not try to get past it.
- If adding to the cart requires logging in or an account, do NOT log in: stop and give me the table below with a link to each chosen listing instead.
- Do not open more pages than you need. No bulk browsing.

WHAT TO BUY
Budget: {cfg.budget_sek:.0f} kr in total, INCLUDING shipping. Each seller charges its own shipping, so check each seller's shipping cost before adding their items, and count it once per seller.
Only English-language, printed editions (no Swedish or other translations, no e-books or audiobooks).
Only official editions from known English publishers (e.g. Viz, Kodansha, Yen Press, Yen On, Seven Seas, Dark Horse, Vertical, J-Novel Club, Square Enix, Tokyopop). Distributor names are fine too: "Penguin Random House" / "Penguin USA" distribute Kodansha's English books, "Simon & Schuster" distributes Viz, "Hachette" distributes Yen Press. Skip anything that looks like a bootleg or unofficial print. If the language is not stated but the ISBN belongs to the English edition (e.g. ISBN 978-1-63236..., 978-1-9753..., 978-0-7595... from Kodansha USA/Yen Press, 978-1-4215... from Viz), it counts as English. If the ISBN is missing, only buy it if the title, volume number, English language and publisher are all clearly stated.
Condition: {cond}. "Förlagsny" (new from the publisher) is new. If you are unsure about the condition, skip that copy.
{omnibus}
Each series at most {cfg.max_volumes_per_series} volumes.

WHERE TO LOOK
- English manga on Bokbörsen is listed under "Böcker" (books), not under "Serier".
- Searching for a title is fine, but most of these will not be available. It is usually faster to first search for the English publishers ("Yen Press", "Viz", "Tokyopop", "Kodansha", "Seven Seas", "Dark Horse", "Vertical") to see which English manga are actually for sale, and then pick from those that are on the list below.

HOW TO CHOOSE
1. The list below is ordered by how likely the series is to be found second-hand (most likely first). Look for VOLUME 1 (or omnibus 1) of each series:
{series_block}
2. First get volume 1 of as many different series as the budget allows (variety matters more than many volumes of one series). Skip series that are not available in English in acceptable condition.
3. Then, if budget is left, add the NEXT volumes (2, 3, ... in order, no gaps) of series already in the cart, cheapest per volume first.
4. Strongly prefer sellers who have several of the books: buying 3 books from one seller with one shipping fee is usually better than 3 sellers with 3 shipping fees. With a larger budget, a second or third seller is fine if the total is lower or the selection better.
5. Aim to use most of the budget, but never go over {cfg.budget_sek:.0f} kr including all shipping.

WHEN YOU ARE DONE
Stop at the cart and give me a table: series, volume, edition, seller, condition as described by the seller, price, and each seller's shipping, plus the grand total. Then tell me which series from the list you skipped and why.

(Generated by mangabox on {date.today().isoformat()}, seed {seed}.)
"""

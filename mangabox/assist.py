"""Assistant mode: for shops mangabox must not automate (e.g. Bokbörsen).

mangabox never contacts the shop. It picks the series from AniList as usual and
writes an instruction for a browser assistant (Claude in Chrome) that you run
yourself, in your own browser, while you watch. The assistant does the
shopping at human pace and stops at the cart; you review and pay.
"""
from __future__ import annotations

from datetime import date

from .config import Config
from .models import Candidate, Condition

# What each minimum condition means, in words a person (or assistant) can apply
# to a seller's free-text description. Used for marketplaces without a fixed scale.
CONDITION_GUIDE = {
    Condition.NEW: "new / unread only (e.g. \"ny\", \"oläst\", \"obegagnad\")",
    Condition.MINIMAL_WEAR: ("new or like new, at most minimal wear: e.g. \"nyskick\", \"som ny\", \"oläst\", "
                             "or a description that clearly says there is no visible wear. "
                             "Skip anything that mentions wear, reading marks, stains, damage, writing or a "
                             "worn cover (e.g. \"slitage\", \"läst\", \"bruksspår\", \"fläck\", \"skadad\")"),
    Condition.VERY_GOOD: ("very good or better: light reading wear at most (e.g. \"mycket gott skick\", "
                          "\"lätt slitage\"); skip anything with stains, damage or writing"),
    Condition.GOOD: "good or better: normal reading wear is fine; skip damaged, stained or written-in copies",
    Condition.ACCEPTABLE: "acceptable or better: clear wear is fine as long as the book is complete and readable",
    Condition.POOR: "any condition, as long as the book is complete",
}

SHOP_URLS = {"bokborsen": "https://www.bokborsen.se"}


def priority_list(sample: list[Candidate], budget: float, max_series: int = 15) -> list[Candidate]:
    """How many series to hand over: enough for the assistant to fill the budget even
    when many are not available second-hand (roughly 2-3x what the budget can hold)."""
    n = max(6, min(max_series, int(budget // 60)))
    return sample[:n]


def _latin(t: str) -> bool:
    """Only titles a Swedish/English shop search can use (Latin script)."""
    letters = [ch for ch in t if ch.isalpha()]
    return bool(letters) and all(ord(ch) < 0x250 for ch in letters)


def _titles(c: Candidate) -> str:
    synonyms = [s for s in c.synonyms if _latin(s)][:2]
    names = [t for t in dict.fromkeys([c.title_english, c.title_romaji, *synonyms]) if t]
    return " / ".join(f"\"{t}\"" for t in names)


def _medium(c: Candidate) -> str:
    if c.is_light_novel and c.source in (None, "ORIGINAL", "LIGHT_NOVEL", "NOVEL", "WEB_NOVEL"):
        return "LIGHT NOVEL (originally a light novel: buy the novel, NOT the manga adaptation)"
    if c.is_light_novel:
        return "NOVEL (the English novel edition of this story)"
    if c.source in ("MANGA", "ORIGINAL", None):
        return "MANGA (originally a manga: buy the manga, NOT a novel or novelization)"
    return "MANGA (the English manga edition of this story)"


def render_instruction(cfg: Config, picks: list[Candidate], shop_name: str, shop_url: str, seed: int) -> str:
    cond = CONDITION_GUIDE[cfg.min_condition]
    lines = []
    for c in picks:
        vols = (f"{c.volumes} volume{'s' if c.volumes != 1 else ''} in total" if c.volumes
                else "volume count unknown")
        lines.append(f"   - {_titles(c)} - {_medium(c)}; {vols}; AniList score {c.average_score}")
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
Only official editions from known English publishers (e.g. Viz, Kodansha, Yen Press, Yen On, Seven Seas, Dark Horse, Vertical, J-Novel Club, Square Enix, Tokyopop). Skip anything that looks like a bootleg or unofficial print. If the ISBN is missing, only buy it if the title, volume number, English language and publisher are all clearly stated.
Condition: {cond}. If you are unsure about the condition, skip that copy.
{omnibus}
Each series at most {cfg.max_volumes_per_series} volumes.

HOW TO CHOOSE
1. Go down this priority list (most wanted first) and look for VOLUME 1 (or omnibus 1) of each series:
{series_block}
2. First get volume 1 of as many different series as the budget allows (variety matters more than many volumes of one series). Skip series that are not available in English in acceptable condition.
3. Then, if budget is left, add the NEXT volumes (2, 3, ... in order, no gaps) of series already in the cart, cheapest per volume first.
4. Strongly prefer sellers who have several of the books: buying 3 books from one seller with one shipping fee is usually better than 3 sellers with 3 shipping fees. With a larger budget, a second or third seller is fine if the total is lower or the selection better.
5. Aim to use most of the budget, but never go over {cfg.budget_sek:.0f} kr including all shipping.

WHEN YOU ARE DONE
Stop at the cart and give me a table: series, volume, edition, seller, condition as described by the seller, price, and each seller's shipping, plus the grand total. Then tell me which series from the list you skipped and why.

(Generated by mangabox on {date.today().isoformat()}, seed {seed}.)
"""

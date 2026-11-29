"""Shop-independent rules for deciding whether a shop listing is an acceptable
English print edition of a given AniList series.

Shops only *extract* data into Listing objects; every acceptance decision lives
here so all shops behave the same and the rules are unit-tested.
"""
from __future__ import annotations

import logging
import re

from .anilist import normalize_title
from .models import Candidate, Condition, Listing, Stock

log = logging.getLogger(__name__)

# Licensed English manga publishers (normalized). A listing whose publisher is
# known but not on this list is treated as a possible bootleg and skipped.
KNOWN_PUBLISHERS = {
    "viz", "viz media", "viz media llc", "kodansha", "kodansha america", "kodansha usa", "kodansha comics",
    "kodansha international", "yen press", "seven seas", "seven seas entertainment", "dark horse",
    "dark horse comics", "dark horse manga", "vertical", "vertical inc", "vertical comics", "tokyopop",
    "square enix", "square enix manga", "square enix manga books", "ghost ship", "udon entertainment",
    "denpa", "denpa books", "one peace books", "titan", "titan books", "titan manga", "fantagraphics",
    "fantagraphics books", "drawn and quarterly", "drawn quarterly", "last gasp", "digital manga",
    "digital manga publishing", "abrams", "abrams comicarts", "glacier bay books", "j novel club",
    "kaiten books", "irodori comics", "star fruit books", "yen", "yen on", "sublime", "airship", "tokyopop gmbh",
    "cross infinite world", "j novel",
    "penguin random house", "random house", "simon schuster", "hachette", "comikey",
}

LIGHT_NOVEL_MARKERS = ("light novel", "(novel)", " novel ", "yen on", "j-novel", "airship")
# Imprints that only publish prose novels (normalized publisher names)
LIGHT_NOVEL_PUBLISHERS = ("yen on", "j novel club", "j novel", "airship", "cross infinite world")


def is_light_novel_listing(listing: Listing) -> bool:
    """True when the listing is a (light) novel rather than a manga volume."""
    title_l = f" {listing.title.lower()} "
    if any(m in title_l for m in LIGHT_NOVEL_MARKERS):
        return True
    if "light novel" in (listing.binding or "").lower():
        return True
    pub = normalize_title(listing.publisher or "")
    return any(pub == p or pub.startswith(p + " ") for p in LIGHT_NOVEL_PUBLISHERS)
BOX_SET_MARKERS = ("box set", "boxed set", "box-set", "complete box", "collection set")
NON_PRINT_BINDINGS = ("e-bok", "ebok", "e-book", "ebook", "ljudbok", "audiobook", "audio", "digital", "mp3", "cd")
NON_ENGLISH_MARKERS = ("svenska", "swedish", "deutsch", "german", "francais", "french", "japanese", "japansk")

_VOLUME_PATTERNS = [
    r"\b(?:vol(?:ume)?|v|tome|bd|band|book|del)\.?\s*(\d{1,3})\b",
    r"\b(?:omnibus|deluxe(?: edition)?|collector'?s edition|edition|perfect edition)\s*(?:vol\.?\s*)?(\d{1,3})\b",
    r",\s*(\d{1,3})\s*$",
    r"\s(\d{1,3})\s*$",
    r"\s(\d{1,3})\s*[:\-(]",
]
_OMNIBUS_PATTERNS = [
    r"\b(\d)\s*-?\s*in\s*-?\s*1\b",
    r"\bomnibus\b", r"\b(?:2|3|4)\s*in\s*1\b", r"\bdeluxe\b", r"\bperfect edition\b", r"\bcollector'?s edition\b",
    r"\bcomplete\s+(?:edition|collection)\b", r"\bbig edition\b", r"\bmaster edition\b",
]


def parse_volume(title: str) -> int | None:
    t = title.lower()
    t = re.sub(r"\b\d\s*-?\s*in\s*-?\s*1\b", " ", t)  # "3-in-1" is not a volume number
    for pat in _VOLUME_PATTERNS:
        m = re.search(pat, t)
        if m:
            n = int(m.group(1))
            if 0 < n < 200:
                return n
    return None


def parse_omnibus(title: str) -> tuple[bool, int]:
    """Return (is_omnibus, volumes_covered). Unknown omnibus size => 2 (conservative)."""
    t = title.lower()
    m = re.search(_OMNIBUS_PATTERNS[0], t)
    if m:
        return True, max(2, int(m.group(1)))
    if any(re.search(p, t) for p in _OMNIBUS_PATTERNS[1:]):
        return True, 2
    return False, 1


def isbn13_valid(isbn: str) -> bool:
    d = re.sub(r"[^0-9X]", "", isbn.upper())
    if len(d) == 13 and d.isdigit():
        total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(d[:12]))
        return (10 - total % 10) % 10 == int(d[12])
    if len(d) == 10:
        total = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(d) if c.isdigit() or c == "X")
        return total % 11 == 0
    return False


def title_matches(candidate: Candidate, listing_title: str) -> bool:
    """The listing title must *start with* one of the series' titles as whole words.

    Starting-with (not contains) avoids "Monster" matching "Monster Musume" only
    partially: we additionally reject if the remaining text begins with another
    word that is not a volume/edition marker.
    """
    lt = normalize_title(listing_title)
    for name in candidate.all_titles:
        n = normalize_title(name)
        if len(n) < 3 or not lt.startswith(n):
            continue
        rest = lt[len(n):].strip()
        if not rest:
            return True
        first = rest.split()[0]
        if first.isdigit() or first in {
            "vol", "volume", "v", "omnibus", "deluxe", "edition", "the", "manga", "graphic", "collector",
            "collectors", "perfect", "complete", "book", "part", "vols", "2", "3", "4", "in", "official",
            "box", "season", "chapter", "new", "master", "big", "hardcover", "paperback",
        }:
            return True
    return False


def enrich(listing: Listing) -> Listing:
    """Fill volume / omnibus info from the title when the shop did not provide it."""
    upd = {}
    if listing.volume is None:
        upd["volume"] = parse_volume(listing.title)
    if not listing.is_omnibus:
        is_omni, covered = parse_omnibus(listing.title)
        if is_omni:
            upd["is_omnibus"] = True
            upd["volumes_covered"] = max(listing.volumes_covered, covered)
    if not listing.is_box_set and any(m in listing.title.lower() for m in BOX_SET_MARKERS):
        upd["is_box_set"] = True
    return listing.model_copy(update=upd) if upd else listing


def reject_reason(candidate: Candidate, listing: Listing, budget_sek: float,
                  min_condition: Condition = Condition.MINIMAL_WEAR, preliminary: bool = False) -> str | None:
    """Return why a listing is rejected, or None if it is acceptable.

    A missing ISBN is accepted only "beyond reasonable doubt": the title must match
    the series, the volume must be explicit (or the series is a one-shot), language
    and print binding must be stated, and a licensed publisher must be named
    (an ISBN-less, publisher-less copy could be a bootleg). A present but invalid
    ISBN is always rejected.

    preliminary=True is used for search-card data before the product page has been
    read: fields that are simply not known yet (ISBN, publisher, language, binding)
    are not held against an unverified listing. The full check runs after details().
    """
    if preliminary and not listing.verified:
        return _preliminary_reason(candidate, listing, budget_sek, min_condition)
    title_l = f" {listing.title.lower()} "
    if listing.stock != Stock.IN_STOCK:
        return f"not in stock ({listing.stock.value})"
    if listing.condition < min_condition:
        return f"condition {listing.condition.name.lower()} below minimum {min_condition.name.lower()}"
    if listing.isbn and not isbn13_valid(listing.isbn):
        return f"invalid ISBN {listing.isbn!r}"
    if not listing.isbn and not listing.publisher:
        return "no ISBN and no publisher (can't rule out bootleg)"
    lang = (listing.language or "").lower()
    if not lang:
        return "language unknown"
    if "engelsk" not in lang and "english" not in lang:
        return f"not English ({listing.language})"
    if any(m in title_l for m in NON_ENGLISH_MARKERS):
        return "title suggests non-English edition"
    binding = (listing.binding or "").lower()
    if not binding:
        return "binding unknown"
    if any(m in binding for m in NON_PRINT_BINDINGS):
        return f"not print ({listing.binding})"
    pub = normalize_title(listing.publisher or "")
    if not pub:
        return "publisher unknown (can't rule out bootleg)"
    if not any(pub == p or pub.startswith(p + " ") for p in KNOWN_PUBLISHERS):
        return f"publisher {listing.publisher!r} not a known licensed English publisher"
    if not title_matches(candidate, listing.title):
        return "title does not match series"
    # Buy each series in its original medium (decided from AniList, see anilist.py)
    if candidate.is_light_novel and not is_light_novel_listing(listing):
        return "manga edition, but this series is originally a light novel"
    if not candidate.is_light_novel and is_light_novel_listing(listing):
        return "light novel, but this series is originally a manga"
    if listing.is_box_set and listing.price_sek > budget_sek * 0.6:
        return f"box set too expensive ({listing.price_sek:.0f} SEK)"
    if listing.volume is None and not listing.is_box_set and candidate.volumes != 1:
        # One-shots (1 volume) need no number; for longer series an unnumbered listing is unclear.
        return "volume number unclear"
    if listing.price_sek <= 0:
        return "no price"
    return None


def _preliminary_reason(candidate: Candidate, listing: Listing, budget_sek: float,
                        min_condition: Condition) -> str | None:
    full = listing.model_copy(update={
        "isbn": listing.isbn or "9780306406157",        # placeholder: valid; real one checked later
        "publisher": listing.publisher or "Viz Media",  # placeholder: real one checked later
        "language": listing.language or "English",
        "binding": listing.binding or "Paperback",
        "verified": True,
    })
    return reject_reason(candidate, full, budget_sek, min_condition)


def accept_listings(candidate: Candidate, listings: list[Listing], budget_sek: float,
                    min_condition: Condition = Condition.MINIMAL_WEAR) -> list[Listing]:
    accepted: dict[str, Listing] = {}
    for raw in listings:
        lst = enrich(raw)
        why = reject_reason(candidate, lst, budget_sek, min_condition, preliminary=True)
        if why:
            log.info("  skip %-60s %s", lst.title[:60], why)
            continue
        accepted.setdefault(lst.key, lst)
    # per (edition type, volume, seller) keep the cheapest; different sellers stay as alternatives
    by_slot: dict[tuple, Listing] = {}
    for lst in accepted.values():
        slot = (lst.is_omnibus, lst.is_box_set, lst.volume, lst.seller)
        if slot not in by_slot or lst.price_sek < by_slot[slot].price_sek:
            by_slot[slot] = lst
    return sorted(by_slot.values(), key=lambda x: (x.is_box_set, x.is_omnibus, x.volume or 0, x.price_sek))


# Common Swedish/English condition wording -> Condition. Shops must still check
# which words they actually use; unknown wording on a used copy is rejected.
CONDITION_WORDS = [
    (("förlagsny",), Condition.NEW),  # "new from the publisher", seen on Bokbörsen
    (("ny", "new", "oläst", "unread", "nyskick", "nära nyskick", "as new", "like new", "som ny", "obegagnad"),
     Condition.MINIMAL_WEAR),
    (("mycket gott", "very good", "mycket fint", "mycket bra", "fint skick", "lätt läst", "light wear", "lätt slitage", "varsamt läst",
      "lätta bruksspår"), Condition.VERY_GOOD),
    (("gott", "good", "bra skick", "välbehållen", "läst"), Condition.GOOD),
    (("acceptabel", "acceptable", "slitage", "slitet", "nött", "fair", "worn"), Condition.ACCEPTABLE),
    (("dåligt", "poor", "skadad", "damaged", "trasig"), Condition.POOR),
]


def parse_condition(text: str | None) -> Condition | None:
    """Map a used copy's condition text to a Condition; None if unclear.

    Longer phrases are matched first and consumed ("mycket gott" is not also read
    as "gott"). If the text mentions several conditions ("gott skick, lätt slitage"),
    the WORST one wins - the conservative reading.
    """
    if not text:
        return None
    t = f" {text.lower()} "
    found: list[Condition] = []
    phrases = sorted(((w, c) for words, c in CONDITION_WORDS for w in words), key=lambda x: -len(x[0]))
    for w, cond in phrases:
        pat = rf"(?<![\w]){re.escape(w)}(?![\w])"
        if re.search(pat, t):
            found.append(cond)
            t = re.sub(pat, " ", t)
    return min(found) if found else None

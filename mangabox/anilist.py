"""Stage 1: candidate series from the AniList GraphQL API (no key needed)."""
from __future__ import annotations

import logging
import random
import re
import time
import unicodedata

import httpx

from .cache import DiskCache
from .models import Candidate
from .taste import Taste

log = logging.getLogger(__name__)

API = "https://graphql.anilist.co"
MAINSTREAM_POPULARITY = 30_000  # default; AniList "popularity" = users with it on their list

# AniList stores manga AND (light) novels as type MANGA; `format` tells them apart
# (MANGA / ONE_SHOT vs NOVEL) and `source` says what an entry was adapted from.
MEDIA_FIELDS = """
      id
      format
      source
      title { romaji english }
      synonyms
      averageScore
      popularity
      genres
      tags { name rank isMediaSpoiler }
      volumes
      status
      siteUrl
      startDate { year }
      relations { edges { relationType node { id type format } } }
"""

QUERY = """
query ($page: Int, $perPage: Int, $genre: [String], $tag: [String], $genreNot: [String],
       $tagNot: [String], $minScore: Int) {
  Page(page: $page, perPage: $perPage) {
    pageInfo { hasNextPage }
    media(type: MANGA, format_in: [MANGA, ONE_SHOT, NOVEL], countryOfOrigin: "JP", isAdult: false,
          genre_in: $genre, tag_in: $tag, genre_not_in: $genreNot, tag_not_in: $tagNot,
          averageScore_greater: $minScore, sort: [SCORE_DESC, POPULARITY_DESC]) {""" + MEDIA_FIELDS + """    }
  }
}
"""

BY_ID_QUERY = """
query ($ids: [Int], $perPage: Int) {
  Page(page: 1, perPage: $perPage) {
    pageInfo { hasNextPage }
    media(id_in: $ids, type: MANGA) {""" + MEDIA_FIELDS + """    }
  }
}
"""

NOVEL_SOURCES = {"LIGHT_NOVEL", "NOVEL", "WEB_NOVEL"}
MANGA_SOURCES = {"MANGA"}


def normalize_title(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


class AniListClient:
    def __init__(self, cache: DiskCache, delay_s: float = 1.0, client: httpx.Client | None = None):
        self.cache = cache
        self.delay_s = delay_s
        self.client = client or httpx.Client(timeout=20, headers={"User-Agent": "mangabox/0.1 (personal use)"})
        self._last = 0.0
        self.network_requests = 0

    def _post(self, variables: dict, query: str = QUERY) -> dict:
        key = {"q": query, "v": variables}
        cached = self.cache.get(key)
        if cached is not None:
            log.debug("AniList cache hit %s", variables)
            return cached
        wait = self.delay_s - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(3):
            self._last = time.monotonic()
            self.network_requests += 1
            log.info("AniList request %s", variables)
            r = self.client.post(API, json={"query": query, "variables": variables})
            if r.status_code == 429:
                retry = int(r.headers.get("Retry-After", "60"))
                log.warning("AniList rate-limited, sleeping %ss", retry)
                time.sleep(min(retry, 90))
                continue
            r.raise_for_status()
            body = r.json()
            if body.get("errors"):
                raise RuntimeError(f"AniList error: {body['errors']}")
            self.cache.set(key, body["data"])
            return body["data"]
        raise RuntimeError("AniList rate limit persisted after retries")

    def fetch_pool(self, taste: Taste, min_rating: int, pages_per_term: int = 2, per_page: int = 50) -> list[Candidate]:
        """One query per positive genre/tag (AniList's *_in filters are AND-ed), unioned."""
        terms: list[tuple[str, str]] = [("genre", g) for g in taste.include_genres] + [
            ("tag", t) for t in taste.include_tags
        ]
        if not terms:
            terms = [("genre", None)]  # no taste given -> just top-rated manga
        by_id: dict[int, tuple[Candidate, int]] = {}
        for kind, value in terms:
            for page in range(1, pages_per_term + 1):
                variables = {
                    "page": page, "perPage": per_page, "minScore": max(0, min_rating - 1),
                    "genreNot": taste.exclude_genres or None, "tagNot": taste.exclude_tags or None,
                    "genre": [value] if kind == "genre" and value else None,
                    "tag": [value] if kind == "tag" else None,
                }
                data = self._post({k: v for k, v in variables.items() if v is not None})
                page_data = data["Page"]
                for m in page_data["media"]:
                    c = _to_candidate(m)
                    prev = by_id.get(c.anilist_id)
                    by_id[c.anilist_id] = (c, (prev[1] if prev else 0) + 1)
                if not page_data["pageInfo"]["hasNextPage"]:
                    break
        log.info("AniList pool: %d unique series from %d terms", len(by_id), len(terms))
        pool = [c.model_copy(update={"term_hits": hits}) for c, hits in by_id.values()]
        return self.resolve_originals(pool)

    def resolve_originals(self, pool: list[Candidate]) -> list[Candidate]:
        """Always buy a series in its ORIGINAL medium.

        A manga adapted from a light novel is replaced by that light novel; a novel
        adapted from a manga is replaced by the manga. Originals not already in the
        pool are fetched in one cached by-id query. If AniList knows no original
        entry, the adaptation is kept (it is then the only printed form we know of).
        """
        by_id = {c.anilist_id: c for c in pool}
        wanted: dict[int, int] = {}  # adaptation id -> original id
        for c in pool:
            if c.original_id and c.original_id != c.anilist_id:
                wanted[c.anilist_id] = c.original_id
        missing = sorted({o for o in wanted.values() if o not in by_id})
        fetched: dict[int, Candidate] = {}
        for i in range(0, len(missing), 50):
            ids = missing[i:i + 50]
            data = self._post({"ids": ids, "perPage": 50}, BY_ID_QUERY)
            for m in data["Page"]["media"]:
                fetched[m["id"]] = _to_candidate(m)
        out: dict[int, Candidate] = {}
        for c in pool:
            target = c
            oid = wanted.get(c.anilist_id)
            if oid:
                orig = by_id.get(oid) or fetched.get(oid)
                if orig:
                    log.info("Original medium: %s (%s) -> %s (%s)", c.display_title, c.medium_label,
                             orig.display_title, orig.medium_label)
                    target = orig.model_copy(update={"term_hits": max(orig.term_hits, c.term_hits)})
                else:
                    log.info("No original entry on AniList for %s; keeping the %s", c.display_title, c.medium_label)
            prev = out.get(target.anilist_id)
            if prev is None or target.term_hits > prev.term_hits:
                out[target.anilist_id] = target
        return list(out.values())


# AniList is not consistent about which relation links an adaptation to its source:
# manga adaptations of light novels often list the novel as ADAPTATION (not SOURCE),
# and novel spin-offs of manga list the manga as PARENT. Checked in this order.
_ORIGIN_RELATIONS = ("SOURCE", "ADAPTATION", "PARENT")


def _original_id(m: dict) -> int | None:
    """Id of the entry in the OTHER medium this one was adapted from (or spun off), if any."""
    fmt, source = m.get("format"), m.get("source")
    if fmt in ("MANGA", "ONE_SHOT") and source in NOVEL_SOURCES:
        want = {"NOVEL"}
    elif fmt == "NOVEL" and source in MANGA_SOURCES:
        want = {"MANGA", "ONE_SHOT"}
    else:
        return None
    edges = ((m.get("relations") or {}).get("edges") or [])
    for rel in _ORIGIN_RELATIONS:
        ids = [e["node"]["id"] for e in edges
               if e.get("relationType") == rel and (e.get("node") or {}).get("type") == "MANGA"
               and e["node"].get("format") in want]
        if ids:
            return min(ids)  # several (e.g. one entry per novel arc): the oldest entry is the original
    return None


def _to_candidate(m: dict) -> Candidate:
    return Candidate(
        format=m.get("format"),
        source=m.get("source"),
        original_id=_original_id(m),
        anilist_id=m["id"],
        title_romaji=m["title"]["romaji"],
        title_english=m["title"].get("english"),
        synonyms=m.get("synonyms") or [],
        average_score=m.get("averageScore"),
        popularity=m.get("popularity") or 0,
        genres=m.get("genres") or [],
        tags=[t["name"] for t in (m.get("tags") or []) if (t.get("rank") or 0) >= 50 and not t.get("isMediaSpoiler")],
        volumes=m.get("volumes"),
        status=m.get("status"),
        site_url=m.get("siteUrl"),
        start_year=(m.get("startDate") or {}).get("year"),
    )


def is_excluded(c: Candidate, exclude_series: list[str]) -> bool:
    """Exact (normalized) match on any title/synonym, or 'Name: subtitle' / 'Name - subtitle'.

    "Uzumaki" excludes "Uzumaki: Spiral into Horror" but "Monster" does not exclude "Monster Musume".
    """
    for ex in exclude_series:
        n = normalize_title(ex)
        if not n:
            continue
        for title in c.all_titles:
            if normalize_title(title) == n:
                return True
            head = re.split(r"\s*[:\u2013\u2014]\s*|\s+-\s+", title, maxsplit=1)[0]
            if head != title and normalize_title(head) == n:
                return True
    return False


def filter_candidates(pool: list[Candidate], taste: Taste, min_rating: int, exclude_series: list[str],
                      mainstream_popularity: int = MAINSTREAM_POPULARITY) -> list[Candidate]:
    out = []
    for c in pool:
        if c.average_score is None or c.average_score < min_rating:
            continue
        if is_excluded(c, exclude_series):
            log.info("Excluded (already owned): %s", c.display_title)
            continue
        labels = set(c.genres) | set(c.tags)
        if taste.exclude_if_mainstream and labels & set(taste.exclude_if_mainstream) and c.popularity >= mainstream_popularity:
            log.info("Excluded (mainstream %s, popularity %d): %s", labels & set(taste.exclude_if_mainstream), c.popularity, c.display_title)
            continue
        out.append(c)
    return out


def sample_candidates(cands: list[Candidate], n: int, rng: random.Random) -> list[Candidate]:
    """Weighted random sample without replacement.

    Weight favours series matching several taste terms and higher scores, but every
    qualifying series has a chance, so each run differs.
    """
    pool = list(cands)
    picked: list[Candidate] = []
    while pool and len(picked) < n:
        weights = [(c.term_hits ** 1.5) * (1 + max(0, (c.average_score or 0) - 60) / 10) for c in pool]
        i = rng.choices(range(len(pool)), weights=weights, k=1)[0]
        picked.append(pool.pop(i))
    return picked

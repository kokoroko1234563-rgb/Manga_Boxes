"""Turn a free-text taste description into AniList genres/tags.

Example: "seinen, horror, mystery; no mainstream shonen"
  -> include genres [Horror, Mystery], include tags [Seinen],
     exclude tags [Shounen] (only when popular, because of "mainstream").

Clauses are split on ';' ',' and ' and '. A clause starting with no/not/without/
avoid/except/"nothing" is negative. The word "mainstream" in a negative clause
turns the exclusion into "exclude only if popularity >= mainstream_popularity".
"""
from __future__ import annotations

import re

from pydantic import BaseModel, Field

# Official AniList genres.
GENRES = {
    "action": "Action", "adventure": "Adventure", "comedy": "Comedy", "funny": "Comedy",
    "drama": "Drama", "ecchi": "Ecchi", "fantasy": "Fantasy", "horror": "Horror", "scary": "Horror",
    "mahou shoujo": "Mahou Shoujo", "magical girl": "Mahou Shoujo", "mecha": "Mecha", "robots": "Mecha",
    "music": "Music", "mystery": "Mystery", "detective": "Mystery", "psychological": "Psychological",
    "romance": "Romance", "sci-fi": "Sci-Fi", "scifi": "Sci-Fi", "science fiction": "Sci-Fi",
    "slice of life": "Slice of Life", "sports": "Sports", "supernatural": "Supernatural",
    "thriller": "Thriller", "suspense": "Thriller",
}

# A useful subset of AniList tags (names must match AniList exactly).
TAGS = {
    "seinen": "Seinen", "shonen": "Shounen", "shounen": "Shounen", "shojo": "Shoujo",
    "shoujo": "Shoujo", "josei": "Josei", "isekai": "Isekai", "cyberpunk": "Cyberpunk",
    "post-apocalyptic": "Post-Apocalyptic", "dystopian": "Dystopian", "gore": "Gore",
    "body horror": "Body Horror", "crime": "Crime", "historical": "Historical",
    "samurai": "Samurai", "cosmic horror": "Cosmic Horror", "time travel": "Time Manipulation",
    "survival": "Survival", "tragedy": "Tragedy", "noir": "Noir", "philosophy": "Philosophy",
    "iyashikei": "Iyashikei", "cooking": "Food", "food": "Food", "yuri": "Yuri",
    "boys' love": "Boys' Love", "bl": "Boys' Love", "anthology": "Anthology", "urban fantasy": "Urban Fantasy",
    "detective": "Detective", "military": "Military", "politics": "Politics",
}

NEGATORS = ("no ", "not ", "without ", "avoid ", "except ", "nothing ", "never ", "skip ")


class Taste(BaseModel):
    include_genres: list[str] = Field(default_factory=list)
    include_tags: list[str] = Field(default_factory=list)
    exclude_genres: list[str] = Field(default_factory=list)
    exclude_tags: list[str] = Field(default_factory=list)
    # tags/genres to exclude only when the title is "mainstream" (very popular)
    exclude_if_mainstream: list[str] = Field(default_factory=list)
    unknown_terms: list[str] = Field(default_factory=list)


def _match_terms(clause: str) -> tuple[list[str], list[str], list[str]]:
    genres, tags, unknown = [], [], []
    text = f" {clause.lower()} "
    hit = False
    # longest keys first so "body horror" wins over "horror"
    for key in sorted({**GENRES, **TAGS}, key=len, reverse=True):
        pattern = rf"(?<![\w-]){re.escape(key)}(?![\w-])"
        if re.search(pattern, text):
            hit = True
            if key in GENRES:
                genres.append(GENRES[key])
            if key in TAGS:
                tags.append(TAGS[key])
            text = re.sub(pattern, " ", text)
    leftover = re.sub(r"\b(mainstream|manga|stuff|please|and|or|the|a|with|some|lots of|more)\b", " ", text).strip()
    if leftover and not hit:
        unknown.append(clause.strip())
    elif leftover and len(leftover) > 2:
        unknown.append(leftover)
    return genres, tags, unknown


def parse_taste(text: str) -> Taste:
    t = Taste()
    clauses = [c.strip() for c in re.split(r"[;,\n]|\band\b", text or "") if c.strip()]
    for clause in clauses:
        low = clause.lower() + " "
        negative = low.startswith(NEGATORS)
        genres, tags, unknown = _match_terms(clause)
        t.unknown_terms += unknown
        if negative:
            if "mainstream" in low or "popular" in low:
                t.exclude_if_mainstream += genres + tags
            else:
                t.exclude_genres += genres
                t.exclude_tags += tags
        else:
            t.include_genres += genres
            t.include_tags += tags
    # dedupe, keep order
    for f in ("include_genres", "include_tags", "exclude_genres", "exclude_tags", "exclude_if_mainstream"):
        setattr(t, f, list(dict.fromkeys(getattr(t, f))))
    return t

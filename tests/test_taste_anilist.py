import random

from mangabox.anilist import filter_candidates, is_excluded, sample_candidates
from mangabox.models import Candidate
from mangabox.taste import parse_taste


def test_parse_example_taste():
    t = parse_taste("seinen, horror, mystery; no mainstream shonen")
    assert t.include_genres == ["Horror", "Mystery"]
    assert t.include_tags == ["Seinen"]
    assert t.exclude_if_mainstream == ["Shounen"]
    assert t.exclude_tags == [] and t.unknown_terms == []


def test_parse_negations_and_multiword():
    t = parse_taste("psychological thriller and body horror; without romance; avoid isekai; quirky vibes")
    assert "Psychological" in t.include_genres and "Thriller" in t.include_genres
    assert "Body Horror" in t.include_tags and "Horror" not in t.include_genres
    assert t.exclude_genres == ["Romance"] and t.exclude_tags == ["Isekai"]
    assert "quirky vibes" in t.unknown_terms


def c(i, title, score=80, pop=1000, tags=(), syn=()):
    return Candidate(anilist_id=i, title_romaji=title, average_score=score, popularity=pop, tags=list(tags),
                     synonyms=list(syn))


def test_exclusions():
    assert is_excluded(c(1, "Berserk"), ["berserk"])
    assert is_excluded(c(1, "Uzumaki: Spiral into Horror"), ["Uzumaki"])
    assert is_excluded(c(1, "Berserk - Deluxe"), ["Berserk"])
    assert is_excluded(c(1, "Shingeki no Kyojin", syn=["Attack on Titan"]), ["attack on titan"])
    assert not is_excluded(c(1, "Monster Musume"), ["Monster"])
    assert not is_excluded(c(1, "Pluto"), ["Berserk"])


def test_filter_rating_and_mainstream():
    t = parse_taste("seinen; no mainstream shonen")
    pool = [c(1, "A", score=69), c(2, "B", score=85, pop=200_000, tags=["Shounen"]),
            c(3, "C", score=85, pop=4_000, tags=["Shounen"]), c(4, "D", score=75, tags=["Seinen"])]
    out = filter_candidates(pool, t, 70, [], mainstream_popularity=30_000)
    assert [x.anilist_id for x in out] == [3, 4]


def test_sample_reproducible():
    pool = [c(i, f"T{i}") for i in range(50)]
    a = [x.anilist_id for x in sample_candidates(pool, 10, random.Random(5))]
    b = [x.anilist_id for x in sample_candidates(pool, 10, random.Random(5))]
    assert a == b and len(set(a)) == 10

from mangabox.matching import (accept_listings, enrich, isbn13_valid, parse_omnibus, parse_volume,
                               reject_reason, title_matches)
from mangabox.models import Candidate, Listing, Stock
from mangabox.shops.base import parse_sek

ERASED = Candidate(anilist_id=1, title_romaji="Boku dake ga Inai Machi", title_english="Erased", volumes=9)
MONSTER = Candidate(anilist_id=2, title_romaji="MONSTER", volumes=18)
ONESHOT = Candidate(anilist_id=3, title_romaji="Hikaru to Hikari", title_english="Shadow Play", volumes=1)


def mk(title, **kw):
    base = dict(shop="t", title=title, isbn="9781421599519", price_sek=129, url="u", stock=Stock.IN_STOCK,
                language="Engelska", binding="Häftad", publisher="Yen Press")
    base.update(kw)
    return enrich(Listing(**base))


def test_parse_volume():
    assert parse_volume("Erased, Vol. 3") == 3
    assert parse_volume("Erased Volume 12") == 12
    assert parse_volume("Monster: The Perfect Edition, Vol. 2") == 2
    assert parse_volume("Uzumaki (3-in-1 Deluxe Edition)") is None
    assert parse_volume("Gantz Omnibus 4") == 4
    assert parse_volume("Pluto 1") == 1
    assert parse_volume("Shadow Play") is None


def test_parse_omnibus():
    assert parse_omnibus("Erased, 3-in-1 Edition Vol 1") == (True, 3)
    assert parse_omnibus("Monster: The Perfect Edition, Vol. 1") == (True, 2)
    assert parse_omnibus("Erased, Vol. 1") == (False, 1)


def test_isbn():
    assert isbn13_valid("978-0-306-40615-7")
    assert not isbn13_valid("978-0-306-40615-8")
    assert isbn13_valid("0306406152")
    assert not isbn13_valid("")


def test_title_matching_requires_series_prefix():
    assert title_matches(ERASED, "Erased, Vol. 1")
    assert title_matches(ERASED, "ERASED 3-in-1 Edition Vol 2".replace("3-in-1", "3 in 1"))
    assert title_matches(MONSTER, "Monster: The Perfect Edition, Vol. 1")
    assert not title_matches(MONSTER, "Monster Musume, Vol. 1")
    assert not title_matches(ERASED, "The Art of Erased")
    assert not title_matches(MONSTER, "Monsters Inc. Junior Novel")


def test_rejections():
    ok = "978-0-306-40615-7"
    good = mk("Erased, Vol. 1", isbn=ok)
    assert reject_reason(ERASED, good, 600) is None
    assert "stock" in reject_reason(ERASED, mk("Erased, Vol. 1", isbn=ok, stock=Stock.OUT_OF_STOCK), 600)
    assert "English" in reject_reason(ERASED, mk("Erased, Vol. 1", isbn=ok, language="Svenska"), 600)
    assert "print" in reject_reason(ERASED, mk("Erased, Vol. 1", isbn=ok, binding="E-bok"), 600)
    assert "bootleg" in reject_reason(ERASED, mk("Erased, Vol. 1", isbn=ok, publisher=None), 600)
    assert "licensed" in reject_reason(ERASED, mk("Erased, Vol. 1", isbn=ok, publisher="Golden Dragon Prints"), 600)
    assert "light novel" in reject_reason(ERASED, mk("Erased, Vol. 1 (light novel)", isbn=ok), 600)
    assert "ISBN" in reject_reason(ERASED, mk("Erased, Vol. 1", isbn="123"), 600)
    assert "unclear" in reject_reason(ERASED, mk("Erased", isbn=ok), 600)
    assert "too expensive" in reject_reason(ERASED, mk("Erased Complete Box Set", isbn=ok, price_sek=1899), 600)
    assert "match" in reject_reason(ERASED, mk("Erasure Tales, Vol. 1", isbn=ok), 600)


def test_one_shot_needs_no_volume_number():
    assert reject_reason(ONESHOT, mk("Shadow Play", isbn="978-0-306-40615-7"), 600) is None


def test_accept_dedupes_and_keeps_cheapest_per_slot():
    a = mk("Erased, Vol. 1", isbn="978-0-306-40615-7", price_sek=139)
    b = mk("Erased, Vol. 1", isbn="9780140449136", price_sek=119)
    c = mk("Erased, Vol. 2", isbn="9780141036144", price_sek=129)
    out = accept_listings(ERASED, [a, b, c, b], 600)
    assert [(x.volume, x.price_sek) for x in out] == [(1, 119), (2, 129)]


def test_parse_sek():
    assert parse_sek("129 kr") == 129
    assert parse_sek("1 234,50 kr") == 1234.5
    assert parse_sek("1\xa0234 kr") == 1234
    assert parse_sek("SEK 99.00") == 99
    assert parse_sek("Frakt: 49:-") == 49
    assert parse_sek("") is None

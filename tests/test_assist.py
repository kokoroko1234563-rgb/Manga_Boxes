"""Assistant mode (Bokbörsen): mangabox never contacts the shop, it writes an instruction."""
import random

from mangabox.assist import _latin, franchise_key, priority_groups, render_instruction, secondhand_weight
from mangabox.cli import main
from mangabox.config import Config
from mangabox.models import Candidate, Condition
from mangabox.shops import get_shop_class


def cand(i, title, fmt="MANGA", source="ORIGINAL", vols=10, syn=(), year=2005, pop=20000, status="FINISHED"):
    return Candidate(anilist_id=i, title_romaji=title, title_english=title, format=fmt, source=source,
                     volumes=vols, average_score=85, synonyms=list(syn), start_year=year, popularity=pop,
                     status=status)


def test_instruction_contains_rules_budget_condition_and_mediums():
    cfg = Config(budget_sek=700, min_condition="minimal_wear", prefer_omnibus=True)
    picks = [cand(1, "Spice & Wolf", "NOVEL", "ORIGINAL", syn=["Ookami to Koushinryou", "Волчица и пряности"]),
             cand(2, "Pluto", vols=8), cand(3, "Higurashi: Atonement Arc", "NOVEL", "VISUAL_NOVEL", vols=1)]
    text = render_instruction(cfg, [[c] for c in picks], "Bokbörsen", "https://www.bokborsen.se", seed=7)
    assert "700 kr in total, INCLUDING shipping" in text
    assert "Never log in" in text and "STOP immediately" in text and "Never click a final" in text
    assert "nyskick" in text and "slitage" in text                     # minimal-wear guidance
    assert "originally a light novel: buy the novel, NOT the manga" in text
    assert "originally a manga: buy the manga, NOT a novel" in text
    assert "NOVEL (the English novel edition" in text                  # game-origin story
    assert "Волчица" not in text and "Ookami to Koushinryou" not in text  # English title known: no synonyms
    no_en = Candidate(anilist_id=9, title_romaji="Kubishime Romanticist", synonyms=["Strangulation", "Удушение"],
                      format="NOVEL", source="ORIGINAL", average_score=80)
    t2 = render_instruction(cfg, [[no_en]], "B", "u", 1)
    assert '"Kubishime Romanticist" / "Strangulation"' in t2 and "Удушение" not in t2
    assert "1 volume in total" in text and "8 volumes in total" in text
    assert "Prefer omnibus" in text and "seed 7" in text
    assert "Penguin Random House" in text and "Förlagsny" in text


def test_condition_levels_change_the_guidance():
    picks = [cand(1, "Pluto")]
    good = render_instruction(Config(budget_sek=500, min_condition="good"), [picks], "B", "u", 1)
    assert "normal reading wear is fine" in good and "nyskick" not in good


def test_arcs_of_one_story_are_grouped():
    assert franchise_key(cand(1, "Higurashi WHEN THEY CRY: Atonement Arc")) == "higurashi when they cry"
    assert franchise_key(cand(2, "Higurashi WHEN THEY CRY: Massacre Arc")) == "higurashi when they cry"
    assert franchise_key(cand(3, "Umineko When They Cry Episode 6: Dawn of the Golden Witch")) == "umineko when they cry"
    assert franchise_key(cand(4, "Pluto")) != franchise_key(cand(5, "Plutona"))
    pool = [cand(1, "Higurashi WHEN THEY CRY: Atonement Arc", year=2008),
            cand(2, "Higurashi WHEN THEY CRY: Abducted by Demons Arc", year=2006),
            cand(3, "Pluto")]
    groups = priority_groups(pool, random.Random(1), n=10)
    assert len(groups) == 2
    hig = next(g for g in groups if len(g) == 2)
    assert hig[0].start_year == 2006                     # earliest arc first
    text = render_instruction(Config(budget_sek=700), groups, "B", "u", 1)
    assert "ANY arc/part of this story counts" in text and "Abducted by Demons Arc" in text


def test_older_finished_series_are_preferred():
    old = cand(1, "Old Classic", year=2004, status="FINISHED")
    new = cand(2, "Brand New", year=2024, status="RELEASING")
    assert secondhand_weight(old) > 5 * secondhand_weight(new)
    # over many seeds the old series is listed first far more often
    firsts = [priority_groups([old, new], random.Random(s), n=2)[0][0].anilist_id for s in range(50)]
    assert all(f == 1 for f in firsts)                    # list is ordered most-likely first
    picks_one = [priority_groups([old, new], random.Random(s), n=1)[0][0].anilist_id for s in range(200)]
    assert picks_one.count(1) > 150


def test_list_length_and_browsing_tips():
    pool = [cand(i, f"Series {i}") for i in range(100)]
    groups = priority_groups(pool, random.Random(3), n=40)
    assert len(groups) == 40
    text = render_instruction(Config(budget_sek=700), groups, "Bokbörsen", "https://www.bokborsen.se", 3)
    assert '"Böcker"' in text and "Yen Press" in text and "nära nyskick" in text


def test_latin_filter():
    assert _latin("Made in Abyss") and _latin("Kusuriya no Hitorigoto") and _latin("Pokémon")
    assert not _latin("Созданный в Бездне") and not _latin("도로헤도로")


def test_bokborsen_is_assist_only_and_never_fetches(tmp_path, monkeypatch):
    cls = get_shop_class("bokborsen")
    assert cls.assist_only and cls.marketplace
    import mangabox.cli as cli
    pool = [cand(i, f"Series {i}") for i in range(1, 30)]
    monkeypatch.setattr(cli, "get_candidates", lambda cfg, rng: (None, pool, pool, pool, 0))
    out = tmp_path / "assist.txt"
    cfgfile = tmp_path / "c.yaml"
    cfgfile.write_text(f"budget_sek: 700\nshop: bokborsen\nassist_file: {out.as_posix()}\n"
                       f"log_file: {(tmp_path / 'l.log').as_posix()}\ncache_dir: {(tmp_path / 'c').as_posix()}\n",
                       encoding="utf-8")
    import httpx
    monkeypatch.setattr(httpx.Client, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no fetch")))
    assert main(["-c", str(cfgfile), "--seed", "3", "run"]) == 0
    assert "Series" in out.read_text(encoding="utf-8")

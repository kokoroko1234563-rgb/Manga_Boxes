"""Assistant mode (Bokbörsen): mangabox never contacts the shop, it writes an instruction."""
import random

from mangabox.assist import _latin, priority_list, render_instruction
from mangabox.cli import main
from mangabox.config import Config
from mangabox.models import Candidate, Condition
from mangabox.shops import get_shop_class


def cand(i, title, fmt="MANGA", source="ORIGINAL", vols=10, syn=()):
    return Candidate(anilist_id=i, title_romaji=title, title_english=title, format=fmt, source=source,
                     volumes=vols, average_score=85, synonyms=list(syn))


def test_instruction_contains_rules_budget_condition_and_mediums():
    cfg = Config(budget_sek=700, min_condition="minimal_wear", prefer_omnibus=True)
    picks = [cand(1, "Spice & Wolf", "NOVEL", "ORIGINAL", syn=["Ookami to Koushinryou", "Волчица и пряности"]),
             cand(2, "Pluto", vols=8), cand(3, "Higurashi: Atonement Arc", "NOVEL", "VISUAL_NOVEL", vols=1)]
    text = render_instruction(cfg, picks, "Bokbörsen", "https://www.bokborsen.se", seed=7)
    assert "700 kr in total, INCLUDING shipping" in text
    assert "Never log in" in text and "STOP immediately" in text and "Never click a final" in text
    assert "nyskick" in text and "slitage" in text                     # minimal-wear guidance
    assert "originally a light novel: buy the novel, NOT the manga" in text
    assert "originally a manga: buy the manga, NOT a novel" in text
    assert "NOVEL (the English novel edition" in text                  # game-origin story
    assert "Волчица" not in text and "Ookami to Koushinryou" in text    # Latin-script titles only
    assert "1 volume in total" in text and "8 volumes in total" in text
    assert "Prefer omnibus" in text and "seed 7" in text


def test_condition_levels_change_the_guidance():
    picks = [cand(1, "Pluto")]
    good = render_instruction(Config(budget_sek=500, min_condition="good"), picks, "B", "u", 1)
    assert "normal reading wear is fine" in good and "nyskick" not in good


def test_priority_list_size_scales_with_budget():
    sample = [cand(i, f"S{i}") for i in range(40)]
    assert len(priority_list(sample, 300)) == 6
    assert len(priority_list(sample, 700)) == 11
    assert len(priority_list(sample, 5000)) == 15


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

"""Series are bought in their original medium: light novel or manga."""
from mangabox.anilist import AniListClient, _original_id, _to_candidate
from mangabox.matching import enrich, is_light_novel_listing, reject_reason
from mangabox.models import Candidate, Listing, Stock


def media(i, fmt, source, title, relations=(), score=85):
    return {"id": i, "format": fmt, "source": source, "title": {"romaji": title, "english": title},
            "synonyms": [], "averageScore": score, "popularity": 1000, "genres": ["Mystery"], "tags": [],
            "volumes": None, "status": "RELEASING", "siteUrl": f"https://anilist.co/manga/{i}",
            "relations": {"edges": [{"relationType": rt, "node": {"id": nid, "type": "MANGA", "format": nf}}
                                    for rt, nid, nf in relations]}}


LN = media(1, "NOVEL", "WEB_NOVEL", "The Apothecary Diaries", [("ADAPTATION", 2, "MANGA")])
MANGA_OF_LN = media(2, "MANGA", "LIGHT_NOVEL", "The Apothecary Diaries", [("SOURCE", 1, "NOVEL")])
ORIGINAL_MANGA = media(3, "MANGA", "ORIGINAL", "Pluto", [("ADAPTATION", 4, "NOVEL")])
NOVELIZATION = media(4, "NOVEL", "MANGA", "Pluto: The Novel", [("SOURCE", 3, "MANGA")])
LN_WITHOUT_ENTRY = media(5, "MANGA", "LIGHT_NOVEL", "Obscure Adaptation", [])


def test_original_id_real_anilist_shapes():
    # Shapes seen on AniList 2026-11-29: manga lists its source novels as ADAPTATION
    # (one per arc; the lowest id is the first novel); a novel spin-off lists the manga as PARENT.
    bake = media(101311, "MANGA", "LIGHT_NOVEL", "Bakemonogatari",
                 [("ADAPTATION", 44893, "NOVEL"), ("ALTERNATIVE", 5081, "TV"), ("ADAPTATION", 143701, "NOVEL"),
                  ("ADAPTATION", 53751, "NOVEL")])
    buddy = media(138829, "NOVEL", "MANGA", "Chainsaw Man: Buddy Stories", [("PARENT", 105778, "MANGA")])
    assert _original_id(bake) == 44893
    assert _original_id(buddy) == 105778


def test_original_id_points_across_media_only():
    assert _original_id(MANGA_OF_LN) == 1
    assert _original_id(NOVELIZATION) == 3
    assert _original_id(LN) is None and _original_id(ORIGINAL_MANGA) is None
    assert _original_id(LN_WITHOUT_ENTRY) is None


class FakeClient(AniListClient):
    def __init__(self, by_id):
        self.by_id, self.calls = by_id, []

    def _post(self, variables, query=None):
        self.calls.append(variables)
        return {"Page": {"pageInfo": {"hasNextPage": False},
                         "media": [self.by_id[i] for i in variables["ids"] if i in self.by_id]}}


def test_resolve_swaps_adaptations_for_originals():
    client = FakeClient({1: LN, 3: ORIGINAL_MANGA})
    pool = [_to_candidate(MANGA_OF_LN), _to_candidate(NOVELIZATION), _to_candidate(LN_WITHOUT_ENTRY)]
    out = {c.anilist_id: c for c in client.resolve_originals(pool)}
    assert set(out) == {1, 3, 5}                 # LN instead of its manga, manga instead of novelization
    assert out[1].is_light_novel and not out[3].is_light_novel
    assert not out[5].is_light_novel             # no LN entry known: keep the manga
    assert client.calls == [{"ids": [1, 3], "perPage": 50}]  # one by-id request


def test_resolve_dedupes_when_original_already_in_pool():
    client = FakeClient({})
    out = client.resolve_originals([_to_candidate(LN), _to_candidate(MANGA_OF_LN)])
    assert [c.anilist_id for c in out] == [1] and client.calls == []


def mk(title, **kw):
    base = dict(shop="t", title=title, isbn="9780306406157", price_sek=159, url="u", stock=Stock.IN_STOCK,
                language="Engelska", binding="Pocket", publisher="Yen Press")
    base.update(kw)
    return enrich(Listing(**base))


APO_LN = Candidate(anilist_id=1, title_romaji="Kusuriya no Hitorigoto", title_english="The Apothecary Diaries",
                   format="NOVEL")
APO_MANGA = APO_LN.model_copy(update={"anilist_id": 2, "format": "MANGA"})


def test_light_novel_series_only_takes_light_novels():
    ln = mk("The Apothecary Diaries 01 (Light Novel)")
    manga = mk("The Apothecary Diaries 1", publisher="Square Enix Manga")
    assert reject_reason(APO_LN, ln, 1000) is None
    assert "originally a light novel" in reject_reason(APO_LN, manga, 1000)


def test_manga_series_never_takes_light_novels():
    assert "originally a manga" in reject_reason(APO_MANGA, mk("The Apothecary Diaries 01 (Light Novel)"), 1000)
    assert reject_reason(APO_MANGA, mk("The Apothecary Diaries 1", publisher="Square Enix Manga"), 1000) is None


def test_light_novel_detection():
    assert is_light_novel_listing(mk("Some Title 3", binding="Light novel"))       # shop category
    assert is_light_novel_listing(mk("Some Title 3", publisher="Yen On"))          # LN imprint
    assert is_light_novel_listing(mk("Some Title 3", publisher="J-Novel Club"))
    assert not is_light_novel_listing(mk("Some Title 3"))

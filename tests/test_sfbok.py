"""Science Fiction Bokhandeln parsers and cart selectors, tested offline against
trimmed copies of real pages captured on 2026-11-29 (tests/fixtures/sfbok)."""
from pathlib import Path

import pytest

from mangabox.matching import accept_listings, enrich, reject_reason
from mangabox.models import Candidate, Listing, Stock
from mangabox.shops.sfbok import SFBokShop, article_id, parse_product, parse_search, stock_from_text

FIX = Path(__file__).parent / "fixtures" / "sfbok"
PUNPUN = Candidate(anilist_id=1, title_romaji="Oyasumi Punpun", title_english="Goodnight Punpun", volumes=13)
SEARCH_URL = "https://www.sfbok.se/sv/sok?Text=Goodnight%20Punpun"
PRODUCT_URL = "https://www.sfbok.se/sv/manga/skrack-thriller/thriller-mystery/155190/goodnight-punpun-vol-1"


def test_parse_search_cards():
    listings, total = parse_search((FIX / "search_goodnight_punpun.html").read_text(encoding="utf-8"), SEARCH_URL)
    assert total == 9 and len(listings) == 9
    by_id = {l.shop_id: l for l in listings}
    v1 = by_id["155190"]
    assert v1.title == "Goodnight Punpun Vol 1"
    assert v1.price_sek == 239  # sale price, not the 279 "Ordinarie pris"
    assert v1.stock == Stock.IN_STOCK and not v1.verified
    assert by_id["170193"].stock == Stock.IN_STOCK      # "Fåtal i lager online"
    assert by_id["166721"].stock == Stock.OUT_OF_STOCK  # "Längre leveranstid online"
    assert by_id["725553"].stock == Stock.OUT_OF_STOCK  # "Säljs endast i butik"
    assert all("/sv/manga/" in l.url for l in listings)


def test_preliminary_acceptance_and_store_only_editions_dropped():
    listings, _ = parse_search((FIX / "search_goodnight_punpun.html").read_text(encoding="utf-8"), SEARCH_URL)
    acc = accept_listings(PUNPUN, listings, 600)
    vols = sorted(l.volume for l in acc)
    assert vols == [1, 2, 3, 4, 6, 7]      # vol 5 back-ordered; "vol. 2/3" store-only skipped
    assert {l.shop_id for l in acc if l.volume in (2, 3)} == {"157962", "160927"}


def test_parse_product_page():
    l = enrich(parse_product((FIX / "product_goodnight_punpun_1.html").read_text(encoding="utf-8"), PRODUCT_URL))
    assert l.verified and l.shop_id == "155190" and l.key == "155190"
    assert l.isbn == "9781421586205"
    assert l.publisher == "Viz Comics UK (GB)"
    assert l.language == "Engelska" and l.binding == "Pocket"
    assert l.price_sek == 239 and l.stock == Stock.IN_STOCK
    assert l.volume == 1
    assert reject_reason(PUNPUN, l, 600) is None


def test_unverified_listing_fails_full_check_until_details():
    listings, _ = parse_search((FIX / "search_goodnight_punpun.html").read_text(encoding="utf-8"), SEARCH_URL)
    v1 = enrich(next(l for l in listings if l.shop_id == "155190"))
    assert reject_reason(PUNPUN, v1, 600, preliminary=True) is None
    assert reject_reason(PUNPUN, v1, 600) is not None  # language/publisher unknown until product page


def test_stock_text_and_ids():
    assert stock_from_text("Lägg i varukorg I lager online") == Stock.IN_STOCK
    assert stock_from_text("Något nytt") == Stock.UNKNOWN
    assert stock_from_text("139 kr Hämta Utgått ur sortimentet Välj butik") == Stock.OUT_OF_STOCK
    assert stock_from_text("199 kr Hämta Tillfälligt slut Välj butik") == Stock.OUT_OF_STOCK
    assert stock_from_text("179 kr Förboka Släpps 2026-12-08") == Stock.PREORDER
    assert stock_from_text("219 kr Meddela Släpps 2027-02-02") == Stock.PREORDER
    assert article_id(PRODUCT_URL) == "155190"


def test_light_novel_category_rejected():
    l = Listing(shop="sfbok", title="The Apothecary Diaries 11", price_sek=149, stock=Stock.IN_STOCK,
                url="https://www.sfbok.se/sv/manga/light-novels/749579/the-apothecary-diaries-11-light-novel",
                isbn="9780306406157", language="Engelska", binding="Light novel", publisher="Square Enix")
    c = Candidate(anilist_id=2, title_romaji="Kusuriya no Hitorigoto", title_english="The Apothecary Diaries")
    assert "light novel" in reject_reason(c, enrich(l), 600)


def test_payment_guard_rules():
    s = SFBokShop.__new__(SFBokShop)
    assert not s.is_forbidden("https://www.sfbok.se/sv/betala", "GET")            # checkout page may load
    assert not s.is_forbidden("https://www.sfbok.se/api/backend/cartCalculate", "POST")
    assert s.is_forbidden("https://checkout.qliro.com/anything", "GET")
    assert s.is_forbidden("https://www.sfbok.se/api/backend/orderCreate", "POST")
    assert s.is_forbidden("https://www.sfbok.se/api/backend/checkoutCompletePayment", "POST")


def test_consent_dialog_and_prefetch_skipped_only_during_automation():
    s = SFBokShop.__new__(SFBokShop)

    class Req:
        def __init__(self, url, rtype="script"):
            self.url, self.resource_type = url, rtype

    assert s.skip_during_automation(Req("https://consent.cookiebot.com/uc.js"))
    assert s.skip_during_automation(Req("https://consentcdn.cookiebot.com/consentconfig/x/settings.json"))
    assert s.skip_during_automation(Req("https://www.sfbok.se/sv/x?_rsc=abc", "fetch"))
    assert not s.skip_during_automation(Req("https://www.sfbok.se/sv/betala", "document"))
    assert not s.skip_during_automation(Req("https://www.sfbok.se/api/backend/cartCalculate", "fetch"))


def test_shipping_rule():
    s = SFBokShop.__new__(SFBokShop)
    mk = lambda p: Listing(shop="sfbok", title="x", price_sek=p, url="u")
    assert s.shipping_for([mk(239)]) == 49
    assert s.shipping_for([mk(300), mk(300)]) == 0
    assert s.shipping_for([]) == 0


def test_read_cart_from_real_checkout_markup():
    pytest.importorskip("playwright")
    from mangabox.cart import _launch
    from playwright.sync_api import sync_playwright
    s = SFBokShop.__new__(SFBokShop)
    with sync_playwright() as p:
        b = _launch(p, headless=True)
        page = b.new_page()
        page.set_content((FIX / "betala_one_item.html").read_text(encoding="utf-8"))
        state = s.read_cart(page)
        b.close()
    assert len(state.lines) == 1
    line = state.lines[0]
    assert line.key == "155190" and line.price_sek == 239 and line.quantity == 1
    assert line.title == "Goodnight Punpun Vol 1"
    assert state.items_total == 239 and state.shipping == 49 and state.grand_total == 288

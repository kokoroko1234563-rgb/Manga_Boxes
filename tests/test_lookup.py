"""Stage 2: searching stops only when enough *usable* series (first volume in stock) are found."""
from mangabox.cache import DiskCache
from mangabox.cli import lookup_offers
from mangabox.config import Config
from mangabox.models import Candidate, Listing, Stock
from mangabox.shops.base import BudgetCapReached, Shop


def lst(title, vol, i):
    return Listing(shop="t", title=f"{title}, Vol. {vol}", isbn="", shop_id=str(i), price_sek=150, url=f"u{i}",
                   stock=Stock.IN_STOCK, language="English", binding="Paperback", publisher="Viz Media")


class StubShop(Shop):
    name, display_name, verified = "stub", "Stub", True
    shipping_cost_sek, free_shipping_threshold_sek = 49.0, 600.0

    def __init__(self, tmp, first_volume_in_stock):
        super().__init__(DiskCache(tmp, "stub"))
        self.first, self.searched = first_volume_in_stock, []

    limit = 10**6

    def search(self, c):
        if len(self.searched) >= self.limit:
            raise BudgetCapReached("request cap reached")
        self.searched.append(c.anilist_id)
        vols = [1, 2, 3] if c.anilist_id in self.first else [4, 5]   # others: only later volumes
        return [lst(c.display_title, v, c.anilist_id * 10 + v) for v in vols]

    def add_to_cart(self, page, listing): ...
    def open_cart(self, page): ...
    def read_cart(self, page): ...
    def remove_from_cart(self, page, listing): ...


def cands(n):
    return [Candidate(anilist_id=i, title_romaji=f"Series {i}", average_score=80, volumes=10) for i in range(1, n + 1)]


def test_series_without_first_volume_do_not_stop_the_search(tmp_path):
    cfg = Config(budget_sek=600)           # wants max(3, 600//150 + 1) = 5 usable series
    shop = StubShop(tmp_path, first_volume_in_stock={2, 4, 6, 8, 10})
    offers, usable, capped = lookup_offers(shop, cfg, cands(20))
    assert usable == 5 and not capped
    assert shop.searched == list(range(1, 11))   # kept going past series 1, 3, 5... (only later volumes)
    assert len(offers) == 10


def test_reports_when_the_page_limit_stops_the_search(tmp_path):
    cfg = Config(budget_sek=600)
    shop = StubShop(tmp_path, first_volume_in_stock={1})
    shop.limit = 3
    offers, usable, capped = lookup_offers(shop, cfg, cands(20))
    assert capped and usable == 1 and shop.searched == [1, 2, 3]

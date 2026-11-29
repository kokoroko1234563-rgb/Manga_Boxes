"""Shared data models."""
from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Candidate(BaseModel):
    """A manga series from AniList."""
    anilist_id: int
    title_romaji: str
    title_english: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    average_score: int | None = None
    popularity: int = 0
    genres: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    volumes: int | None = None
    status: str | None = None
    site_url: str | None = None
    term_hits: int = 1  # how many taste terms matched this series
    format: str | None = None  # AniList format: MANGA, ONE_SHOT or NOVEL
    source: str | None = None  # AniList source: ORIGINAL, LIGHT_NOVEL, MANGA, ...
    original_id: int | None = None  # entry in the other medium this was adapted from
    start_year: int | None = None  # year the original Japanese release started

    @property
    def is_light_novel(self) -> bool:
        return self.format == "NOVEL"

    @property
    def medium_label(self) -> str:
        return "light novel" if self.is_light_novel else "manga"

    @property
    def display_title(self) -> str:
        return self.title_english or self.title_romaji

    @property
    def all_titles(self) -> list[str]:
        return [t for t in [self.title_english, self.title_romaji, *self.synonyms] if t]


class Stock(str, Enum):
    IN_STOCK = "in_stock"
    OUT_OF_STOCK = "out_of_stock"
    PREORDER = "preorder"
    UNKNOWN = "unknown"


class Condition(int, Enum):
    """Physical condition, best first. Higher value = better."""
    POOR = 1
    ACCEPTABLE = 2      # clear wear, still complete
    GOOD = 3            # normal reading wear
    VERY_GOOD = 4       # light wear
    MINIMAL_WEAR = 5    # "like new": barely handled
    NEW = 6

    @classmethod
    def parse(cls, value: str | int | Condition) -> Condition:
        if isinstance(value, Condition):
            return value
        if isinstance(value, int):
            return cls(value)
        key = str(value).strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {"like_new": "minimal_wear", "as_new": "minimal_wear", "light_wear": "very_good"}
        return cls[aliases.get(key, key).upper()]


class SellerShipping(BaseModel):
    """Shipping rule of one marketplace seller (all SEK)."""
    first_item: float
    per_extra_item: float = 0.0
    free_from: float | None = None  # seller's free-shipping threshold, if any

    def cost(self, items_total: float, n_items: int) -> float:
        if n_items <= 0:
            return 0.0
        if self.free_from is not None and items_total >= self.free_from:
            return 0.0
        return round(self.first_item + self.per_extra_item * (n_items - 1), 2)


class Listing(BaseModel):
    """A purchasable product found at a shop."""
    shop: str
    title: str
    isbn: str = ""  # may be empty on marketplaces; see matching.py for when that is acceptable
    #: the shop's own article number, when it identifies products by that in the cart
    shop_id: str | None = None
    #: False while only search-card data is known; True once the product page was checked
    verified: bool = True
    price_sek: float
    url: str
    stock: Stock = Stock.UNKNOWN
    language: str | None = None
    binding: str | None = None  # e.g. "Häftad", "Inbunden"
    volume: int | None = None
    is_omnibus: bool = False
    volumes_covered: int = 1  # omnibus 3-in-1 => 3
    is_box_set: bool = False
    publisher: str | None = None
    condition: Condition = Condition.NEW
    #: marketplace seller id; None = the shop itself sells it
    seller: str | None = None
    #: the seller's shipping rule (required when seller is set)
    seller_shipping: SellerShipping | None = None

    @property
    def key(self) -> str:
        """Stable identity of this offer: the shop's article id, else ISBN, else URL (plus seller)."""
        base = self.shop_id or self.isbn or self.url
        return f"{base}@{self.seller}" if self.seller else base

    @property
    def price_per_volume(self) -> float:
        return self.price_sek / max(1, self.volumes_covered)


class Pick(BaseModel):
    """A selected listing tied to its series."""
    candidate: Candidate
    listing: Listing
    position: int = 0  # 0 = starter, 1 = next volume in the series track, ...


class Plan(BaseModel):
    picks: list[Pick]
    items_total: float
    shipping: float
    budget: float

    @property
    def grand_total(self) -> float:
        return round(self.items_total + self.shipping, 2)

    @property
    def average_rating(self) -> float:
        scores = [p.candidate.average_score for p in self.picks if p.candidate.average_score]
        return round(sum(scores) / len(scores), 1) if scores else 0.0

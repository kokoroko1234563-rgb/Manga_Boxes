"""Configuration loading: config.yaml + CLI overrides, validated with pydantic."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator

from .models import Condition


class Config(BaseModel):
    budget_sek: float = Field(gt=0, description="Total budget including shipping, SEK")
    taste: str = ""
    exclude_series: list[str] = Field(default_factory=list)
    language: Literal["English", "english", "en"] = "English"
    min_rating: int = Field(default=70, ge=0, le=100)
    max_volumes_per_series: int = Field(default=10, ge=1)
    prefer_omnibus: bool = False
    # worst acceptable condition for second-hand copies (marketplaces such as Bokbörsen):
    # new | minimal_wear | very_good | good | acceptable | poor
    min_condition: Condition = Condition.MINIMAL_WEAR
    hide_contents: bool = False
    shop: Literal["adlibris", "bokus", "sfbok", "bokborsen", "demo"] = "adlibris"

    # Advanced knobs (optional in config.yaml)
    mainstream_popularity: int = Field(default=30_000, description="AniList popularity at/above which a title counts as mainstream")
    candidate_pool_size: int = Field(default=40, ge=1, description="How many AniList candidates to sample per run")
    max_shop_lookups: int = Field(default=25, ge=1, description="Cap on shop page loads per run (searches + product pages); cached pages are free")
    request_delay_s: float = Field(default=3.0, ge=1.0, description="Minimum delay between requests to a shop")
    cache_dir: Path = Path(".mangabox_cache")
    cache_ttl_hours: float = 24.0
    log_file: Path = Path("mangabox.log")
    reveal_file: Path = Path("reveal.txt")
    assist_file: Path = Path("bokborsen_assistant.txt")
    assist_series: int = Field(default=40, ge=5, description="Assistant mode: series on the priority list")
    headless: bool = False  # cart stage: visible browser so you can take over
    max_cart_retries: int = Field(default=4, ge=0)
    # Override/declare shop shipping: {cost_sek: 49, free_threshold_sek: 449}
    shipping: dict[str, float] | None = None

    @field_validator("min_condition", mode="before")
    @classmethod
    def _parse_condition(cls, v):
        try:
            return Condition.parse(v)
        except (KeyError, ValueError):
            raise ValueError(f"min_condition must be one of: {', '.join(c.name.lower() for c in Condition)}") from None

    @field_validator("language")
    @classmethod
    def _english_only(cls, v: str) -> str:
        return "English"


def load_config(path: Path | None, overrides: dict) -> Config:
    data: dict = {}
    if path and path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    elif path:
        raise FileNotFoundError(f"Config file not found: {path}")
    data.update({k: v for k, v in overrides.items() if v is not None})
    return Config(**data)

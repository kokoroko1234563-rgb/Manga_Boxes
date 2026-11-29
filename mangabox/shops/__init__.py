"""Shop registry. To add a shop: write a Shop subclass and add it here."""
from __future__ import annotations

from .adlibris import AdlibrisShop
from .base import Shop
from .bokborsen import BokborsenShop
from .bokus import BokusShop
from .demo import DemoShop
from .sfbok import SFBokShop

SHOPS: dict[str, type[Shop]] = {cls.name: cls for cls in (AdlibrisShop, BokusShop, SFBokShop, BokborsenShop, DemoShop)}


def get_shop_class(name: str) -> type[Shop]:
    try:
        return SHOPS[name]
    except KeyError:
        raise ValueError(f"Unknown shop {name!r}. Available: {', '.join(SHOPS)}") from None

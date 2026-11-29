"""Bokus (bokus.com) - NOT YET IMPLEMENTED (pages not inspected yet)."""
from ._unverified import UnverifiedShop


class BokusShop(UnverifiedShop):
    name = "bokus"
    display_name = "Bokus"
    base_url = "https://www.bokus.com"

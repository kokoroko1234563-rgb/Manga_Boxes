"""Base for shop plug-ins whose live HTML has not been inspected yet.

They are registered so the CLI and config know about them, but every
operation raises NotVerifiedError. Selectors must be written from real pages
(see README, 'Adding or finishing a shop') - never guessed.
"""
from __future__ import annotations

from ..models import Candidate, Listing
from .base import CartState, NotVerifiedError, Shop


class UnverifiedShop(Shop):
    verified = False
    blocker_note = ""

    def _fail(self):
        msg = f"{self.display_name} plug-in is not implemented yet: its pages have not been inspected."
        if self.blocker_note:
            msg += f" {self.blocker_note}"
        raise NotVerifiedError(msg)

    def search(self, candidate: Candidate) -> list[Listing]:
        self._fail()

    def add_to_cart(self, page, listing: Listing) -> bool:
        self._fail()

    def open_cart(self, page) -> None:
        self._fail()

    def read_cart(self, page) -> CartState:
        self._fail()

    def remove_from_cart(self, page, listing: Listing) -> None:
        self._fail()

"""Bokbörsen (bokborsen.se) - NOT YET IMPLEMENTED.

Status (2026-11-29): from a cloud container, robots.txt, the homepage and a
plain Chromium page load all got CloudFront "403 Request blocked". Per the
project rules we stopped there. Inspect the real pages from a home connection.

Bokbörsen is a marketplace of independent (mostly second-hand/antiquarian)
sellers, so unlike the other shops it will likely need: per-seller shipping
(the budget check must sum shipping per seller), a condition field on listings,
and possibly a per-seller cart/checkout. Verify all of this on the real site.
"""
from ._unverified import UnverifiedShop


class BokborsenShop(UnverifiedShop):
    name = "bokborsen"
    display_name = "Bokbörsen"
    base_url = "https://www.bokborsen.se"
    marketplace = True
    blocker_note = ("Last attempt got CloudFront '403 Request blocked'; mangabox will stop rather than "
                    "work around it.")

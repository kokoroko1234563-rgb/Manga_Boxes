"""Adlibris (adlibris.com/se) - NOT YET IMPLEMENTED.

Status (2026-11-29): from a cloud container, every request (including
robots.txt) got a Vercel Security Checkpoint (HTTP 429, "Failed to verify your
browser - Code 21"), also in plain headless Chromium. Per the project rules we
stopped there. Inspect the real search/product/cart pages from a home
connection, then implement the methods below with selectors from that HTML.
"""
from ._unverified import UnverifiedShop


class AdlibrisShop(UnverifiedShop):
    name = "adlibris"
    display_name = "Adlibris"
    base_url = "https://www.adlibris.com/se"
    blocker_note = ("Last attempt hit a Vercel bot checkpoint; mangabox will stop rather than "
                    "work around it.")

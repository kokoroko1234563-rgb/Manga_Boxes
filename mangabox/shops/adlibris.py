"""Adlibris (adlibris.com/se) - NOT YET IMPLEMENTED.

Status (2026-11-29): every request, including robots.txt, gets a Vercel
Security Checkpoint (HTTP 429): from a cloud container (also in plain headless
Chromium, "Failed to verify your browser - Code 21") AND from a home connection
(a single robots.txt request with mangabox's own User-Agent). The shop keeps
automated clients out, so per the project rules it stays unimplemented by design.
"""
from ._unverified import UnverifiedShop


class AdlibrisShop(UnverifiedShop):
    name = "adlibris"
    display_name = "Adlibris"
    base_url = "https://www.adlibris.com/se"
    blocker_note = ("Adlibris shows a Vercel bot checkpoint to automated clients, also from a home "
                    "connection; mangabox will not work around it.")

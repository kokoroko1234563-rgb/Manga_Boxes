"""Bokus (bokus.com) - NOT IMPLEMENTED (blocked).

Status (2026-11-29): a single robots.txt request, from a cloud container and
from a home connection, got a Vercel Security Checkpoint (HTTP 429). The shop
keeps automated clients out, so per the project rules it stays unimplemented.
"""
from ._unverified import UnverifiedShop


class BokusShop(UnverifiedShop):
    name = "bokus"
    display_name = "Bokus"
    base_url = "https://www.bokus.com"
    blocker_note = ("Bokus shows a Vercel bot checkpoint to automated clients, also from a home "
                    "connection; mangabox will not work around it.")

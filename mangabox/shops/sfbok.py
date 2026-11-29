"""Science Fiction Bokhandeln (sfbok.se) - NOT YET IMPLEMENTED (pages not inspected yet)."""
from ._unverified import UnverifiedShop


class SFBokShop(UnverifiedShop):
    name = "sfbok"
    display_name = "Science Fiction Bokhandeln"
    base_url = "https://www.sfbok.se"

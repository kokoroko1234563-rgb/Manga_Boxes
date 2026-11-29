# mangabox

A mystery manga (and light novel) box builder. It picks a random but well-rated selection of
**English** manga that fits your **budget (SEK, shipping included)** and taste,
puts it in a Swedish online bookstore's cart, and **stops at the cart** so you
can review and pay yourself.

> **Status:** **Science Fiction Bokhandeln (`sfbok`) works end to end.** On
> 2026-11-29 live dry runs and cart runs filled a real guest cart and read the
> checkout total back exactly as planned. The other shops are registered but
> refuse to run, because they block automated access from a cloud server:
>
> | shop | status |
> |---|---|
> | `sfbok` (sfbok.se) | ✅ implemented and tested live |
> | `adlibris` | ⛔ Vercel bot checkpoint (HTTP 429), also from a home connection on 2026-11-29 (robots.txt); not implemented by design |
> | `bokus` | ⛔ Vercel bot checkpoint (HTTP 429), also from a home connection on 2026-11-29 (robots.txt); not implemented by design |
> | `bokborsen` | 🧭 **assistant mode**: mangabox picks the series and writes instructions for Claude in Chrome, which you run in your own browser ([see below](#assistant-mode-bokbörsen)); mangabox never contacts the site |
> | `demo` | fake local shop for tests and trying the flow |
>
> The blocked shops may work from a home connection; see
> [Adding or finishing a shop](#adding-or-finishing-a-shop).

## Hard safety rules (built in)

- Never enters payment or login details, never clicks "place order"/"pay", and
  never stores card or login data. The browser uses a fresh temporary profile.
- **Payment guard:** while mangabox drives the browser, any request to the
  shop's payment or order-confirmation URLs is aborted. The guard is lifted only
  when the browser is handed over to you.
- Light traffic: robots.txt is checked before every fetch, there's a minimum
  delay between requests (`request_delay_s`, default 3 s), a hard cap on page
  loads per run (`max_shop_lookups`, default 25), and results are cached on disk.
- If a site shows a bot check, CAPTCHA or rate limit, mangabox **stops and tells
  you**. It never tries to get around it.

## Setup

```bash
python -m venv .venv
```

```bash
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```

```bash
pip install -e ".[test]"
```

```bash
playwright install chromium
```

```bash
cp config.example.yaml config.yaml
```

To use an existing Chrome/Chromium binary instead, set `MANGABOX_CHROMIUM=/path/to/chrome`.

## Usage

```bash
mangabox candidates                       # stage 1 only: show AniList picks
```

```bash
mangabox run --dry-run                    # everything except the cart; prints what it would buy
```

```bash
mangabox --shop demo run                  # try the whole flow on the fake local demo shop
```

```bash
mangabox run                              # fill the cart, then leave the browser open at the cart
```

```bash
mangabox --seed 1234 --budget 800 --hide run --dry-run   # CLI overrides config.yaml
```

```bash
mangabox --shop sfbok run                 # Science Fiction Bokhandeln: fills the real cart, stops at checkout
```

Global options (they go **before** the command): `-c/--config`, `--seed`,
`--budget`, `--taste`, `--exclude` (repeatable), `--min-rating`,
`--max-volumes`, `--min-condition`, `--omnibus/--no-omnibus`, `--hide/--no-hide`, `--shop`, `-v`.
`run` options: `--dry-run`, `--headless` and `--close-browser` (the last two
are for testing).

Exit codes: 0 ok · 1 nothing suitable/cart not verified · 2 config error ·
3 shop not implemented · 4 blocked by bot check · 5 selector failed ·
6 robots.txt disallows · 7 other shop error.

Every step is logged to `mangabox.log`.

## Configuration (`config.yaml`)

| key | meaning |
|---|---|
| `budget_sek` | total budget **including shipping** |
| `taste` | free text, e.g. `"seinen, horror, mystery; no mainstream shonen"` |
| `exclude_series` | series you already own (exact title, or "Title: subtitle") |
| `language` | English only |
| `min_rating` | minimum AniList average score (default 70) |
| `max_volumes_per_series` | max volumes bought from any one series (default 10) |
| `prefer_omnibus` | use omnibus editions when a series has them |
| `min_condition` | worst acceptable condition for second-hand copies: `new`, `minimal_wear` (default), `very_good`, `good`, `acceptable`, `poor` |
| `hide_contents` | surprise mode: print only counts/total/average score; full list goes to `reveal.txt` |
| `shop` | `sfbok` (automatic), `bokborsen` (assistant mode), `demo`; `adlibris`, `bokus` blocked |
| `shipping` | optional `{cost_sek: 49, free_threshold_sek: 449}` to set or override a shop's shipping |
| `mainstream_popularity` | AniList popularity at which a title counts as "mainstream" (default 30000) |
| `candidate_pool_size`, `max_shop_lookups`, `request_delay_s`, `cache_ttl_hours`, `max_cart_retries` | tuning |

### How taste text is read

Clauses are split on `;`, `,`, newlines and "and". Known words map to AniList
genres (Horror, Mystery, Psychological, ...) and tags (Seinen, Josei, Shounen,
Body Horror, Cyberpunk, ...; see `mangabox/taste.py`). A clause starting with
*no / not / without / avoid / except* excludes. With the word *mainstream*,
only popular titles are excluded, so "no mainstream shonen" drops JoJo but keeps
Higurashi. Words it doesn't understand are logged as a warning and ignored.

## Assistant mode (Bokbörsen)

Bokbörsen blocked automated access from a cloud server, and it's a marketplace
with many sellers. So mangabox doesn't automate it. Instead it does the
planning and hands the shopping to a browser assistant that **you** run and
watch:

```bash
mangabox --shop bokborsen --budget 700 run          # add --open to also open bokborsen.se
```

1. mangabox picks a priority list of about 40 series (`assist_series`) from
   AniList: your taste, `min_rating`, exclusions and original medium (light
   novel or manga). It sends no requests to Bokbörsen. Because it's a
   second-hand market, the list favours series that are likely to turn up
   there: older, finished and widely read ones. Recent series rarely do. Arcs
   of one story (*Higurashi*, *Umineko*) are grouped into one entry, where
   volume 1 of any arc counts.
2. It writes `bokborsen_assistant.txt`, an instruction containing:
   - the series list, with titles to search for and which medium to buy;
   - your budget, with each seller's shipping counted once per seller;
   - English official editions only, and no bootlegs;
   - your `min_condition`, described in words (the default `minimal_wear`
     means like new, skipping anything that mentions wear);
   - a preference for sellers who have several of the books;
   - where to look: English manga is under *Böcker*, not *Serier*, and
     searching publisher names (Yen Press, Viz, Tokyopop…) shows what's for sale;
   - hard rules: never log in or enter details, never click pay or order,
     stop at the cart, and stop immediately at any CAPTCHA or bot check.
3. Open Bokbörsen in Chrome, open **Claude in Chrome** and paste the file's
   contents. Watch it work. It stops at the cart, or gives you a table of
   links if the cart needs an account, and you review and pay yourself.

First real trial (2026-11-29, 700 kr): Claude in Chrome filled the cart with
3 first volumes (*Witch Hat Atelier* 1, *Mushishi* Collector's Edition 1,
*Higurashi* Cotton Drifting Arc 1) from 2 sellers, 643 kr including shipping.
It needed no login and met no bot check.

Surprise mode can't hide titles here, because you'll see them while the
assistant shops. Check Bokbörsen's terms yourself if you're unsure whether
assisted browsing is fine with them.

## Pipeline

1. **Candidates** (`anilist.py`): one AniList GraphQL query per taste genre/tag
   (2 pages each, cached), covering manga **and light novels**. Every series is
   then switched to its **original medium**: a manga adapted from a light novel
   is replaced by the light novel (*The Apothecary Diaries*, *Spice & Wolf*,
   *Bakemonogatari*), and a novel based on a manga is replaced by the manga
   (*Chainsaw Man: Buddy Stories* becomes *Chainsaw Man*). This uses AniList's
   format, source and its SOURCE / ADAPTATION / PARENT links, with one extra
   cached request. If AniList has no entry for the original, the adaptation is
   kept. Then the list is filtered by `min_rating`, your owned series and the
   mainstream rule, and a weighted random sample is drawn (`--seed` makes it repeatable).
2. **Shop lookup** (`shops/*`, `matching.py`): each sampled series is searched
   at the shop until there's enough variety. If a shop's search pages lack ISBN,
   publisher or language (sfbok), listings are first judged on what the
   search card shows. Only the product pages of the books actually picked are
   read afterwards, and the plan is redone if one of them fails the full rules.
   That keeps page loads low (about 15–20 for a fresh run, near 0 when cached). The shop only *extracts* listings;
   `matching.py` accepts a listing only if it is in stock, English, a print
   edition, is at least `min_condition`, comes from a known licensed English
   publisher (otherwise it's a possible bootleg), is in the series' original
   medium (a light novel for light-novel series, detected from the title, the
   shop's category or a novel-only imprint such as Yen On or J-Novel Club, and
   manga otherwise), has a title that
   starts with the series title, and has a clear volume number. Box sets need to
   be affordable. An ISBN that's present must be valid. A missing ISBN is
   accepted only beyond reasonable doubt: the title, volume, English language,
   print binding and a licensed publisher must all be stated.
3. **Selection** (`selector.py`): each series gets a track of consecutive
   volumes starting at vol 1 / omnibus 1. Each volume can have alternative
   offers, for example from different marketplace sellers. Series without a
   starter in stock are skipped. Shipping is calculated for the whole basket:
   the shop's flat rate and free-shipping threshold, or each marketplace
   seller's own rule. A randomised greedy (repeated 300×) adds starters, then
   keeps adding the offer with the best *marginal* cost per volume, meaning
   price plus the change in shipping. So a seller you already buy from beats
   a new seller who would add another shipping fee. A third of the rounds
   start by filling from one seller with a large collection. The kept plan is
   the best by number of series, then number of volumes, then cheapest total.
4. **Cart** (`cart.py`): Playwright adds each item, opens the cart, and reads
   the lines and total back from the page. Unavailable items are dropped
   (together with any later volumes of that series). If the page total is over
   budget, the worst-value removable item is dropped. This repeats up to
   `max_cart_retries` times.
5. **Output** (`output.py`): full list, or the hidden summary plus `reveal.txt`.
   A screenshot of the cart page is saved as `mangabox_cart.png`. The browser
   stays open at the cart until you close it.

## Tests

```bash
pytest -q
```

72 tests: taste parsing, assistant-mode instructions, original-medium resolution, exclusions, listing matching rules, selection
(budget never exceeded, shipping and threshold handling, omnibus preference,
starter-first, volume caps, seeding, per-seller shipping and choosing one
seller's collection over scattered cheaper copies, condition and missing-ISBN rules), and Playwright integration tests against
the demo shop (sold-out-in-cart repair, price-rise repair, payment guard,
selector-failure reporting, bot-wall stop), and Science Fiction Bokhandeln
parsers and cart selectors against trimmed real pages in `tests/fixtures/sfbok`.

## Adding or finishing a shop

1. **Inspect the real pages first.** With Playwright, open the shop's search
   results for a known manga, a product page and the cart, from a normal home
   connection. Save the HTML. Don't guess selectors. If you get a bot check or
   CAPTCHA, stop: that shop can't be automated.
2. Read the shop's `robots.txt` and terms, and confirm search/product/cart
   paths are allowed.
3. Copy `mangabox/shops/demo.py` (simple reference) or `mangabox/shops/sfbok.py`
   (real-world reference: JSON-LD parsing, two-phase lookup, hydration-safe
   add-to-cart, per-shop payment guard) over the placeholder, e.g. `shops/adlibris.py`:
   - put every selector in a `SEL` dict, and wrap each page step in
     `self.need(page, selector, "human-readable step")` so a broken selector is
     reported by name;
   - `search(candidate)` returns raw `Listing`s with title, ISBN, price, URL,
     stock, language, binding and publisher. Don't filter; `matching.py` does that;
   - `add_to_cart`, `open_cart`, `read_cart`, `remove_from_cart` work on a
     Playwright `page`, and call `self.check_page_blocked(page, resp)` after
     every `goto`;
   - set `free_shipping_threshold_sek`, `shipping_cost_sek` and extend
     `forbidden_url_patterns` with the shop's real payment/confirm URLs;
   - set `verified = True` only after it has worked against the live site;
   - **marketplaces** (Bokbörsen): set `marketplace = True`, fill each
     `Listing.seller`, `seller_shipping` (`SellerShipping(first_item,
     per_extra_item, free_from)`) and `condition` (`matching.parse_condition`
     helps, but check the site's real wording), and make `CartLine.key` equal
     `Listing.key`.
4. Register the class in `mangabox/shops/__init__.py` and add its name to the
   `shop` choices in `config.py` and `cli.py`.
5. Run `mangabox --shop <name> run --dry-run -v` and check `mangabox.log` to see
   why each listing was accepted or skipped.

If a shop only renders search results with JavaScript, `search()` can use
Playwright instead of `self.fetcher`. Keep the same delays, request cap and
blocked-page checks.

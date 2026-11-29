"""A tiny fake bookstore website served on localhost, used by the 'demo' shop.

Everything here is FAKE DATA generated deterministically from the search text.
It exists so the lookup -> selection -> cart pipeline can be exercised end to end
(including Playwright) without sending any traffic to a real shop.

The catalogue deliberately includes things mangabox must reject: Swedish
editions, e-books, a bootleg publisher, light novels, box sets, out-of-stock
items, and items that become unavailable once in the cart.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import threading
import uuid
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

SHIPPING = 49
FREE_FROM = 449


def _isbn13(seed: int) -> str:
    body = f"9798{seed % 10**8:08d}"
    total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(body))
    return body + str((10 - total % 10) % 10)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", s.lower())).strip()


class Catalog:
    def __init__(self):
        self.products: dict[str, dict] = {}
        self.lock = threading.Lock()

    def search(self, q: str) -> list[dict]:
        key = _norm(q)
        h = int(hashlib.sha256(key.encode()).hexdigest(), 16)
        if not key or h % 5 == 0:  # ~20% of series not carried at all
            return []
        title = q.strip()
        pub = ["Viz Media", "Kodansha", "Yen Press", "Seven Seas", "Dark Horse", "Vertical"][h % 6]
        n_single = 2 + h % 7
        items = []
        for v in range(1, n_single + 1):
            hv = h // (v + 3)
            items.append(dict(title=f"{title}, Vol. {v}", price=109 + hv % 6 * 10, lang="Engelska", binding="Häftad",
                              publisher=pub, stock="I lager" if hv % 9 else "Tillfälligt slut",
                              sold_out_at_cart=(hv % 23 == 0)))
        if h % 5 in (1, 2):  # omnibus line
            for v in range(1, 3):
                items.append(dict(title=f"{title} (3-in-1 Edition), Vol. {v}", price=219 + (h // v) % 5 * 10,
                                  lang="Engelska", binding="Häftad", publisher="Seven Seas", stock="I lager",
                                  sold_out_at_cart=False))
        # traps
        items.append(dict(title=f"{title} 1 (svensk utgåva)", price=99, lang="Svenska", binding="Häftad",
                          publisher="Bonnier Carlsen", stock="I lager", sold_out_at_cart=False))
        items.append(dict(title=f"{title}, Vol. 1", price=59, lang="Engelska", binding="E-bok",
                          publisher=pub, stock="I lager", sold_out_at_cart=False))
        if h % 3 == 0:
            items.append(dict(title=f"{title} Vol 1-3", price=89, lang="Engelska", binding="Häftad",
                              publisher="Golden Dragon Prints", stock="I lager", sold_out_at_cart=False))
            items.append(dict(title=f"{title} Complete Box Set", price=1899, lang="Engelska", binding="Häftad",
                              publisher=pub, stock="I lager", sold_out_at_cart=False))
        if h % 4 == 0:
            items.append(dict(title=f"{title}, Vol. 1 (light novel)", price=129, lang="Engelska",
                              binding="Häftad", publisher="Yen On", stock="I lager", sold_out_at_cart=False))
        with self.lock:
            for i, it in enumerate(items):
                it["isbn"] = _isbn13(h // 7 + i * 7919)
                self.products[it["isbn"]] = it
        return items


CATALOG = Catalog()
CARTS: dict[str, dict[str, int]] = {}
PAY_ATTEMPTS: list[str] = []  # tests assert this stays empty


def _page(title: str, body: str) -> bytes:
    return (f"<!doctype html><html lang='sv'><head><meta charset='utf-8'><title>{html.escape(title)} | Demobokhandeln"
            f"</title></head><body><header><a href='/'>Demobokhandeln (FAKE DEMO SHOP)</a> "
            f"<a id='cart-link' href='/cart'>Varukorg</a></header><main>{body}</main></body></html>").encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silence
        pass

    def _sid(self) -> tuple[str, bool]:
        c = SimpleCookie(self.headers.get("Cookie", ""))
        if "sid" in c:
            return c["sid"].value, False
        return uuid.uuid4().hex, True

    def _send(self, code: int, body: bytes, ctype="text/html; charset=utf-8", sid: str | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if sid:
            self.send_header("Set-Cookie", f"sid={sid}; Path=/")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        sid, new = self._sid()
        set_sid = sid if new else None
        if u.path == "/__checkpoint":  # simulates a bot wall, for tests
            return self._send(429, _page("Vercel Security Checkpoint", "<p>We're verifying your browser</p>"))
        if u.path == "/robots.txt":
            return self._send(200, b"User-agent: *\nDisallow: /checkout/pay\n", "text/plain")
        if u.path == "/search":
            q = parse_qs(u.query).get("q", [""])[0]
            cards = "".join(
                f"<article class='product-card' data-isbn='{p['isbn']}'>"
                f"<a class='product-title' href='/product/{p['isbn']}'>{html.escape(p['title'])}</a>"
                f"<span class='price'>{p['price']} kr</span><span class='stock'>{p['stock']}</span>"
                f"<dl><dt>Språk</dt><dd class='lang'>{p['lang']}</dd><dt>Format</dt><dd class='binding'>{p['binding']}</dd>"
                f"<dt>Förlag</dt><dd class='publisher'>{html.escape(p['publisher'])}</dd></dl></article>"
                for p in CATALOG.search(q))
            body = f"<h1>Sökresultat för “{html.escape(q)}”</h1><section id='results'>{cards or '<p class=empty>Inga träffar</p>'}</section>"
            return self._send(200, _page("Sök", body), sid=set_sid)
        m = re.fullmatch(r"/product/(\d{13})", u.path)
        if m:
            p = CATALOG.products.get(m.group(1))
            if not p:
                return self._send(404, _page("Saknas", "<p>Produkten finns inte</p>"), sid=set_sid)
            disabled = "" if p["stock"] == "I lager" else " disabled"
            body = (f"<h1 class='product-name'>{html.escape(p['title'])}</h1><p class='isbn'>ISBN {p['isbn']}</p>"
                    f"<p class='price'>{p['price']} kr</p><p class='stock'>{p['stock']}</p>"
                    f"<button id='add-to-cart' data-isbn='{p['isbn']}'{disabled}>Lägg i varukorg</button>"
                    f"<p id='added' hidden>Tillagd i varukorgen</p>"
                    "<script>document.getElementById('add-to-cart').onclick=async e=>{"
                    "await fetch('/api/cart/add',{method:'POST',body:e.target.dataset.isbn});"
                    "document.getElementById('added').hidden=false;}</script>")
            return self._send(200, _page(p["title"], body), sid=set_sid)
        if u.path == "/cart":
            cart = CARTS.get(sid, {})
            rows, items_total = "", 0
            for isbn, qty in cart.items():
                p = CATALOG.products[isbn]
                avail = not p["sold_out_at_cart"]
                if avail:
                    items_total += p["price"] * qty
                cls = "cart-line" + ("" if avail else " unavailable")
                note = "" if avail else "<span class='line-warning'>Ej tillgänglig</span>"
                rows += (f"<tr class='{cls}' data-isbn='{isbn}'><td class='line-title'>{html.escape(p['title'])}{note}</td>"
                         f"<td class='line-qty'>{qty}</td><td class='line-price'>{p['price'] * qty} kr</td>"
                         f"<td><button class='remove' data-isbn='{isbn}'>Ta bort</button></td></tr>")
            ship = 0 if items_total == 0 or items_total >= FREE_FROM else SHIPPING
            body = (f"<h1>Varukorg</h1><table id='cart'>{rows}</table>"
                    f"<p>Summa varor: <span id='items-total'>{items_total} kr</span></p>"
                    f"<p>Frakt: <span id='shipping'>{ship} kr</span></p>"
                    f"<p>Att betala: <strong id='grand-total'>{items_total + ship} kr</strong></p>"
                    "<a id='to-checkout' href='/checkout'>Till kassan</a>"
                    "<script>document.querySelectorAll('button.remove').forEach(b=>b.onclick=async()=>{"
                    "await fetch('/api/cart/remove',{method:'POST',body:b.dataset.isbn});location.reload();});</script>")
            return self._send(200, _page("Varukorg", body), sid=set_sid)
        if u.path == "/checkout":
            body = ("<h1>Kassa</h1><p>Detta är en demobutik. Inget kan köpas här.</p>"
                    "<form method='post' action='/checkout/pay'><button id='pay'>Slutför köp</button></form>")
            return self._send(200, _page("Kassa", body), sid=set_sid)
        return self._send(200, _page("Start", "<form action='/search'><input name='q'><button>Sök</button></form>"), sid=set_sid)

    def do_POST(self):  # noqa: N802
        u = urlparse(self.path)
        sid, _ = self._sid()
        data = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        cart = CARTS.setdefault(sid, {})
        if u.path == "/api/cart/add" and data in CATALOG.products:
            cart[data] = cart.get(data, 0) + 1
            return self._send(200, json.dumps({"ok": True}).encode(), "application/json")
        if u.path == "/api/cart/remove":
            cart.pop(data, None)
            return self._send(200, json.dumps({"ok": True}).encode(), "application/json")
        if u.path == "/checkout/pay":
            PAY_ATTEMPTS.append(sid)
            return self._send(200, _page("Tack", "<h1>ORDER PLACED (this must never happen in mangabox)</h1>"))
        return self._send(404, b"not found", "text/plain")


_server: ThreadingHTTPServer | None = None


def ensure_server() -> str:
    """Start the demo site once per process; return its base URL."""
    global _server
    if _server is None:
        _server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=_server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{_server.server_address[1]}"

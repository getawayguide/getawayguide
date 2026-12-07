"""The photo server an editor test reads from, when there is none (2026-12-06, the cloud push checks).

Some editor tests open the editor from the photo server (http://127.0.0.1:5003/browser) and read its /site/ files, and
one lists an album through it. A fresh clone in a Claude cloud session has no photo server and no photo library, so
those suites used to fail before their first check. `photo_api()` answers the question every such test asks first:

    from editor_stub_server import photo_api
    API = photo_api()            # .base: the server to read from; .stub: True when it is the stand-in below
    ...
    route.continue_(url=API.url(u))     # a request the editor sent to :5003 goes to API.base instead
    API.close()

Which server:
  PHOTO_EDITOR_PORT=<port>     that server (a spare one a test or a person started), as before
  EDITOR_STUB_API=0            the live photo server on :5003 (its real album and APIs), when it answers
  otherwise                    the stand-in (the default since 2026-12-06, on the laptop too: the checks run 2026-12-06
                               timed out on a busy :5003 in three suites, and a fresh clone must test ITS OWN editor.html,
                               never the laptop's live server; the push checks' cloud mode also sets EDITOR_STUB_API=1)

The stand-in is a small threaded HTTP server on a free port that serves this checkout read only:
  /browser, /editor.html       editor.html
  /site/<path>, /<path>        files of the checkout (no path outside it; no dot-folder but .tmp/, no .env, no key files)
  /api/proof_rules             the real table from tools/americanize.py
  /api/browse                  a made-up album: PHOTOS (JPEG names)
  /api/photo_meta              a portrait photo with an original
  an image request             a small JPEG drawn here (/thumb, /bthumb, /preview, /erased, /full, /photo, /orig; any
                               /api/ path with thumb, full, preview, photo, image, crop or stage in it; any
                               .jpg/.jpeg/.webp/.png that is not a file of the checkout)
  any other /api/ GET          {"ok": true};  any POST: {"ok": true}
Every response carries Access-Control-Allow-Origin: * (the editor runs from file:// or another port). Nothing is written.
"""
import io
import json
import os
import re
import socket
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIVE = "http://127.0.0.1:5003"
PHOTOS = ["IMG_%04d.jpg" % n for n in range(4101, 4109)]
SECRET_NAMES = {"credentials.json", "token.json", "client_secret.json"}
IMAGE_HINTS = ("thumb", "full", "preview", "photo", "image", "crop", "stage")
TYPES = {".html": "text/html; charset=utf-8", ".js": "application/javascript", ".mjs": "application/javascript", ".css": "text/css",
         ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".webp": "image/webp", ".ico": "image/x-icon", ".woff2": "font/woff2", ".woff": "font/woff", ".txt": "text/plain"}


def _jpeg(w=1200, h=1800):
    try:
        from PIL import Image
        im = Image.new("RGB", (w, h), (150, 170, 190))
        for y in range(0, h, max(1, h // 12)):             # a few bands so it is not one flat color
            im.paste((120 + y * 80 // h, 150, 180 - y * 60 // h), (0, y, w, min(h, y + h // 24)))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=70)
        return b.getvalue()
    except Exception:                                       # no Pillow: a 1x1 baseline JPEG
        return bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100000000000000000102030405060708090a0bffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffda0008010100003f00fbd3ffd9")


class _Handler(BaseHTTPRequestHandler):
    jpeg = None
    protocol_version = "HTTP/1.1"                           # keep-alive, as the photo server: a page's 40 requests reuse a few sockets

    def setup(self):
        super().setup()
        # no Nagle: headers and body go out at once (without this every response waited ~0.3 s for a delayed ACK)
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def log_message(self, *a):                              # quiet: the tests print their own lines
        pass

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

    def _file(self, rel):
        rel = urllib.parse.unquote(rel).lstrip("/")
        p = (ROOT / rel).resolve()
        if not rel or ROOT.resolve() not in p.parents or not p.is_file():
            return False
        parts = p.relative_to(ROOT.resolve()).parts
        if any(x.startswith(".") and x != ".tmp" for x in parts) or p.name in SECRET_NAMES or p.suffix.lower() in (".pem", ".key"):
            return False                                    # .env, .git/, credentials: never served, even on loopback
        self._send(200, p.read_bytes(), TYPES.get(p.suffix.lower(), "application/octet-stream"))
        return True

    def _image(self):
        if _Handler.jpeg is None:
            _Handler.jpeg = _jpeg()
        self._send(200, _Handler.jpeg, "image/jpeg")

    def do_OPTIONS(self):
        self._send(204, b"", "text/plain")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        path = u.path
        if path in ("/", "/browser", "/editor.html"):
            return self._file("editor.html")
        if path.startswith("/site/"):
            if self._file(path[len("/site/"):]):
                return
            if path.lower().endswith((".jpg", ".jpeg", ".webp", ".png")):
                return self._image()
            return self._send(404, b"not found", "text/plain")
        if path == "/api/proof_rules":
            try:
                import sys
                sys.path.insert(0, str(ROOT / "tools"))
                import americanize
                return self._json({"amer": dict(americanize.AMER), "keep": list(americanize.KEEP), "our": americanize.OUR_RX.pattern})
            except Exception:
                return self._json({"amer": {}, "keep": []})
        if path == "/api/browse":
            return self._json({"ok": True, "photos": PHOTOS, "folders": [], "dirs": []})
        if path == "/api/photo_meta":
            return self._json({"ok": True, "orient": "portrait", "w": 1200, "h": 1800, "width": 1200, "height": 1800, "hasOriginal": True})
        if path.startswith("/api/"):
            if any(h in path.lower() for h in IMAGE_HINTS) and "meta" not in path.lower():
                return self._image()
            return self._json({"ok": True})
        if path.split("/")[1] in ("thumb", "bthumb", "preview", "erased", "full", "photo", "orig"):
            return self._image()                            # the photo server's own image routes (/thumb?root=&path=, ...)
        if self._file(path):
            return
        if path.lower().endswith((".jpg", ".jpeg", ".webp", ".png")):
            return self._image()
        return self._send(404, b"not found", "text/plain")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        self._json({"ok": True})

    do_PUT = do_POST
    do_DELETE = do_POST


def _answers(base, timeout=2.0):
    try:
        with urllib.request.urlopen(base + "/browser", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


class PhotoApi:
    """the server a test reads from: .base, .stub, .url(u) (a :5003 URL moved to .base), .close()"""

    def __init__(self, base, server=None):
        self.base, self._server = base.rstrip("/"), server
        self.stub = server is not None
        self.port = int(self.base.rsplit(":", 1)[1])

    def url(self, u):
        """a URL the editor sent to the photo server, sent to this one instead (unchanged when this one is :5003)"""
        return self.base + u[len(LIVE):] if u.startswith(LIVE + "/") or u == LIVE else u

    def close(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


class _Server(ThreadingHTTPServer):
    request_queue_size = 128                                # a page opens many connections at once (the default 5 dropped some)
    daemon_threads = True

    def handle_error(self, request, client_address):
        import sys
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return                                          # the browser closed a socket it no longer needed: not news
        super().handle_error(request, client_address)


def start_stub():
    srv = _Server(("127.0.0.1", 0), _Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return PhotoApi("http://127.0.0.1:%d" % srv.server_address[1], srv)


def photo_api():
    """PHOTO_EDITOR_PORT's server; :5003 when EDITOR_STUB_API=0 and it answers; else the stand-in"""
    port = os.environ.get("PHOTO_EDITOR_PORT", "").strip()
    if port and port != "5003":
        return PhotoApi("http://127.0.0.1:" + port)
    if (port == "5003" or os.environ.get("EDITOR_STUB_API") == "0") and _answers(LIVE):
        return PhotoApi(LIVE)
    return start_stub()


# ------------------------------------------------------------------------------------- the laptop's servers, sealed off
# 2026-12-06 (launch test 2, M3): the editor's API base falls back to http://127.0.0.1:5003 (editor.html), so the suites that
# open editor.html from file:// or a test port sent 437 requests (POSTs too) to Kevin's LIVE photo server while the push
# checks ran. A suite calls laptop_guard() once, before its browser: every browser context made after that refuses each
# request to the laptop's servers (:5002 maps, :5003 photo server, :5004 Covers, :5009 keeper, :5017 picker) that none of
# the suite's own routes answered or moved to its stand-in, as if the server were not there (the cloud's case), and counts
# it. check() is the suite's last check: no response came from one of those servers.
LAPTOP_PORTS = (5002, 5003, 5004, 5009, 5017)
LAPTOP_RE = re.compile(r"^https?://(?:127\.0\.0\.1|localhost|\[::1\]):(?:%s)(?=[/?#]|$)" % "|".join(map(str, LAPTOP_PORTS)), re.I)


class LaptopGuard:
    def __init__(self, allow=None):
        """allow: the one laptop server a person chose on purpose (photo_api() with EDITOR_STUB_API=0 or PHOTO_EDITOR_PORT=5003:
        its PhotoApi or base URL); requests to it pass. Nothing else on those ports ever does."""
        base = getattr(allow, "base", allow) or ""
        self.allow = base.rstrip("/") if base and LAPTOP_RE.match(base) else None
        self.refused, self.leaks, self.contexts = [], [], 0

    def _allowed(self, u):
        return bool(self.allow) and (u == self.allow or u.startswith(self.allow + "/"))

    def _route(self, route):
        u = route.request.url
        if self._allowed(u):
            return route.fallback()
        self.refused.append(route.request.method + " " + u[:160])
        return route.abort("connectionrefused")

    def _response(self, r):
        try:
            if not LAPTOP_RE.match(r.url) or self._allowed(r.url):
                return
            srv = (r.headers or {}).get("server", "")
            if srv and "basehttp" not in srv.lower():       # a real server answered (the photo server is Werkzeug), not a route
                self.leaks.append("%s %s (%s)" % (r.request.method, r.url[:160], srv[:40]))
        except Exception:                                   # noqa: BLE001 - a closing page: nothing to learn
            pass

    def watch(self, ctx):
        """seal one browser context (laptop_guard() does it for every context by itself)"""
        ctx.route(LAPTOP_RE, self._route)
        ctx.on("response", self._response)
        self.contexts += 1
        return ctx

    async def watch_async(self, ctx):
        """watch() for Playwright's async API (tools/editor_qa/qa_common.py): the same route and response handlers, the route
        awaited (an async handler's route.fallback()/abort() coroutine is awaited by Playwright)"""
        await ctx.route(LAPTOP_RE, self._route)
        ctx.on("response", self._response)
        self.contexts += 1
        return ctx

    def check(self):
        """-> (name, ok, info) for the suite's ok()/check()"""
        return ("no request reached the laptop's servers (:%s; %d refused here as if they were off, in %d browser contexts)"
                % ("/".join(map(str, LAPTOP_PORTS)), len(self.refused), self.contexts),
                not self.leaks and self.contexts > 0, self.leaks[:5] or "no browser context was watched")


_GUARD = None


def laptop_guard(allow=None):
    """the process's LaptopGuard, watching every browser context (Browser.new_context, Browser.new_page) made from now on"""
    global _GUARD
    if _GUARD is not None:
        return _GUARD
    _GUARD = g = LaptopGuard(allow)
    from playwright.sync_api import Browser
    real_ctx, real_page = Browser.new_context, Browser.new_page

    def new_context(self, *a, **k):
        return g.watch(real_ctx(self, *a, **k))

    def new_page(self, *a, **k):
        pg = real_page(self, *a, **k)
        g.watch(pg.context)
        return pg
    Browser.new_context, Browser.new_page = new_context, new_page
    return g


if __name__ == "__main__":                                   # python tools/editor_stub_server.py: serve the stand-in until Ctrl+C
    a = start_stub()
    print("stand-in photo server: " + a.base + "/browser")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        a.close()

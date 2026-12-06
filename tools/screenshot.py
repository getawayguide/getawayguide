#!/usr/bin/env python3
"""
Screenshot tool — captures desktop, tablet, and mobile views of any page.

Usage:
    python tools/screenshot.py                           # index.html only
    python tools/screenshot.py el-salvador.html          # single page
    python tools/screenshot.py index.html posts.html     # multiple pages
    python tools/screenshot.py --all                     # every .html file

Output: .tmp/screenshots/{page}-{desktop|tablet|mobile}.png

Pages are served by a private server on http://127.0.0.1:<free port>. Analytics requests
(GA4, Cloudflare) are blocked. A page that does not load prints [FAILED] with its URL,
and the run exits 1.

Requirements:
    pip install playwright pillow
    playwright install chromium
"""

import asyncio
import argparse
import functools
import http.server
import mimetypes
import re
import threading
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

# 0 = let Windows pick a free port. A fixed port (it was 8765) let two runs at once (two
# agents screenshotting) both bind it, because socketserver sets SO_REUSEADDR and on
# Windows that allows a second bind to a port in use; requests then landed on whichever
# server Windows chose, including one that was shutting down.
PORT = 0
PROJECT_DIR = Path(__file__).resolve().parent.parent
SCREENSHOTS_DIR = PROJECT_DIR / ".tmp" / "screenshots"

# Writes larger than this are split. On this machine a single large send over loopback
# stalls intermittently (Norton's network filter is the suspect; see the 2026-10-09 suite
# stress test, where the editor server needed the same fix). SimpleHTTPRequestHandler
# copies a file in 1 MiB reads on Windows, so any page or photo under 1 MiB went out as
# ONE sendall, and roughly one in three of those hung. When the page's own HTML hung,
# Chromium never got a <body>, page.goto timed out, the old fallbacks swallowed that,
# and the capture died in page.evaluate with "Cannot read properties of null (reading
# 'style')" (2026-11-13). Measured with 10 parallel fetches of real pages: 1 MiB pieces
# failed 31 of 84, 64 KiB failed 3 of 84 (styles.css, 79 KB), 32 KiB and 16 KiB failed
# 0 of 630 each, 8 KiB and smaller got slow. 16 KiB it is.
SEND_PIECE = 16 * 1024

# Never let a capture send analytics hits to Kevin's reports (GA4 since 2026-11-11, plus
# the Cloudflare Web Analytics beacon). The page's inline gtag() stub still works.
ANALYTICS_RE = re.compile(
    r"^https?://([^/]*\.)?(google-analytics\.com|analytics\.google\.com|googletagmanager\.com"
    r"|doubleclick\.net|cloudflareinsights\.com)(/|$)"
)


class PageLoadError(Exception):
    pass


# Photos, CSS, fonts and scripts come straight from disk through Playwright, not over
# loopback. Even with 16 KiB sends, this box still answers some loopback requests with
# ERR_CONNECTION_RESET, and the private server never even sees them. The first
# background images of the burst that the reveal step sets off are the usual casualties,
# so the home page's El Salvador cards (first in the destination grid on phones, first
# card of Recent Dispatches on desktop) kept coming out as empty boxes while the files
# and the CSS were fine (2026-12-01: 16 of 23 home captures lost at least one file;
# 0 of 8 after this). The page document itself still goes through the server, so load_page's
# truncation check keeps working, and so do videos (they want Range requests).
_MIME = {".webp": "image/webp", ".avif": "image/avif", ".woff2": "font/woff2", ".woff": "font/woff",
         ".svg": "image/svg+xml", ".js": "text/javascript", ".mjs": "text/javascript",
         ".css": "text/css", ".json": "application/json"}
_STREAMED = {".mp4", ".webm", ".mov", ".m4v", ".mp3", ".m4a"}


async def serve_from_disk(route):
    req = route.request
    if req.method != "GET" or req.resource_type == "document":
        return await route.continue_()
    rel = unquote(urlsplit(req.url).path).lstrip("/")
    try:
        full = (PROJECT_DIR / rel).resolve()
    except (OSError, ValueError):
        return await route.continue_()
    if (not full.is_file() or PROJECT_DIR not in full.parents
            or full.suffix.lower() in _STREAMED):
        return await route.continue_()  # the server answers (a 404, a directory, a video)
    ctype = (_MIME.get(full.suffix.lower()) or mimetypes.guess_type(full.name)[0]
             or "application/octet-stream")
    await route.fulfill(status=200, body=full.read_bytes(), headers={"Content-Type": ctype})


class _Handler(http.server.SimpleHTTPRequestHandler):
    timeout = 15  # a stalled connection frees its thread instead of hanging forever

    def log_message(self, *args):
        pass

    def copyfile(self, source, outputfile):
        while True:
            buf = source.read(SEND_PIECE)
            if not buf:
                break
            outputfile.write(buf)


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Chromium cancels requests all the time (navigation, lazy images it no longer
        # needs); the stdlib prints a full traceback for each. Keep real errors.
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def start_server():
    """Serve the project directory over HTTP on 127.0.0.1 (never localhost: that costs a
    2 s IPv6 timeout per request on this box). Returns (server, port)."""
    handler = functools.partial(_Handler, directory=str(PROJECT_DIR))
    # Threading, not plain HTTPServer: destinations.html pulls ~36 dest-card photos at once
    # and a single-threaded server answers them one at a time while Chromium holds six
    # connections open waiting. Pages captured mid-load, and the stalls looked like broken
    # CSS rather than a slow server. (Same fix the map screenshots needed.)
    server = _Server(("127.0.0.1", PORT), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


async def load_page(page, url, page_file):
    """Navigate and make sure the page really loaded. Raises PageLoadError with the URL
    instead of letting a blank page reach page.evaluate."""
    last = None
    for attempt in range(2):
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            last = f"navigation failed: {str(e).splitlines()[0]}"
            continue
        if resp is None:
            last = "no response"
            continue
        if resp.status != 200:
            raise PageLoadError(f"HTTP {resp.status} for {url}")
        if not await page.evaluate("() => !!document.body"):
            last = "document has no <body>"
            continue
        # A cut-off response renders as a page that just ends (the 2026-10-12 Blue Cruise
        # shot stopped at the route map). Compare what arrived with the file on disk.
        src = PROJECT_DIR / page_file
        if src.is_file():
            try:
                got = len(await resp.body())
            except Exception:
                got = None
            want = src.stat().st_size
            # Chromium hands back the body without a UTF-8 byte-order mark, and many
            # pages start with one (belgrade.html, destinations.html).
            with open(src, "rb") as fh:
                if fh.read(3) == b"\xef\xbb\xbf":
                    want -= 3
            if got is not None and got != want:
                last = f"page truncated: received {got} of {want} bytes"
                continue
        # Images, fonts and scripts: wait for the network to settle, but a slow external
        # asset is not a reason to fail the capture.
        try:
            await page.wait_for_load_state("load", timeout=20000)
            await page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass
        return
    raise PageLoadError(f"page did not load: {url} ({last})")


async def screenshot_pages(pages, port, selector=None):
    """Returns a list of (page, viewport, reason) for captures that failed."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("ERROR: Playwright not installed.")
        print("Run:  pip install playwright && playwright install chromium")
        sys.exit(1)

    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as p:
        iphone = p.devices["iPhone 14 Pro"]

        ipad = p.devices["iPad (gen 11)"]

        viewports = [
            ("desktop", {"viewport": {"width": 1440, "height": 900}}),
            ("tablet",  ipad),
            ("mobile",  iphone),
        ]

        chromium = await p.chromium.launch()
        failures = []

        for page_file in pages:
            page_file = page_file.replace("\\", "/")
            # Use full path slug to avoid collisions (e.g. el-salvador/index → el-salvador-index)
            name = page_file.replace("/", "-").removesuffix(".html")
            url = f"http://127.0.0.1:{port}/{page_file}"
            print(f"\n{page_file}")

            for vp_name, ctx_opts in viewports:
                ctx = await chromium.new_context(**ctx_opts)
                await ctx.route(ANALYTICS_RE, lambda route: route.abort())
                await ctx.route(f"http://127.0.0.1:{port}/**", serve_from_disk)
                page = await ctx.new_page()
                try:
                    await capture(page, url, page_file, name, vp_name, selector)
                except PageLoadError as e:
                    print(f"  [FAILED] {vp_name:<8} {e}")
                    failures.append((page_file, vp_name, str(e)))
                except Exception as e:
                    msg = f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''} ({url})"
                    print(f"  [FAILED] {vp_name:<8} {msg}")
                    failures.append((page_file, vp_name, msg))
                finally:
                    await ctx.close()

        await chromium.close()
        return failures



async def capture(page, url, page_file, name, vp_name, selector):
    await load_page(page, url, page_file)

    await page.wait_for_timeout(2000)  # let fonts and animations load

    # overflow-x:hidden on body causes Playwright to miscalculate scroll height
    # Also force-reveal any IntersectionObserver-hidden elements (opacity:0)
    await page.evaluate("""() => {
        document.documentElement.style.overflowX = 'visible';
        document.body.style.overflowX = 'visible';
        // Reveal elements hidden by IntersectionObserver scroll animations
        document.querySelectorAll('*').forEach(function(el) {
            var s = el.style;
            if (s.opacity === '0' && s.transform && s.transform.includes('translateY')) {
                s.opacity = '1';
                s.transform = 'translateY(0)';
            }
        });
    }""")

    # The reveal above is what STARTS the dest-card background fetches: Chromium
    # will not load a background-image for an element at opacity:0, so those
    # requests only go out once we flip them visible. Screenshotting immediately
    # caught the cards mid-fetch and every destinations/index capture came back
    # with blank cards (just the overlay gradient and the label). Wait for them.
    # onload/onerror rather than decode(), which rejects on a request still in
    # flight and would abort the whole run.
    try:
        await page.evaluate("""async () => {
            const urls = new Set();
            document.querySelectorAll('*').forEach(function(el) {
                const b = getComputedStyle(el).backgroundImage;
                if (!b || b === 'none') return;
                for (const m of b.matchAll(/url\\("?([^")]+)"?\\)/g)) urls.add(m[1]);
            });
            const all = Promise.all([...urls].map(u => new Promise(function(res) {
                const i = new Image();
                i.onload = i.onerror = res;
                i.src = u;
            })));
            // never let a stalled asset hold the capture hostage
            await Promise.race([all, new Promise(r => setTimeout(r, 8000))]);
        }""")
        await page.wait_for_timeout(400)
    except Exception:
        pass

    # Body photos and Explore More cards are loading="lazy", and a full-page capture never
    # scrolls, so everything below the first screen came out as blank boxes. Load them
    # all (the srcset choice is unchanged) and wait for each to finish or fail.
    try:
        await page.evaluate("""async () => {
            const imgs = [...document.images];
            imgs.forEach(function(i) { if (i.loading === 'lazy') i.loading = 'eager'; });
            const all = Promise.all(imgs.map(i => i.complete ? null : new Promise(function(res) {
                i.addEventListener('load', res, {once: true});
                i.addEventListener('error', res, {once: true});
            })));
            await Promise.race([all, new Promise(r => setTimeout(r, 20000))]);
        }""")
        await page.wait_for_timeout(400)
    except Exception:
        pass

    out_path = SCREENSHOTS_DIR / f"{name}-{vp_name}.png"
    if selector:
        el = page.locator(selector).first
        await el.screenshot(path=str(out_path), timeout=60000)
    else:
        await full_page_shot(page, out_path)
    print(f"  [ok] {vp_name:<8} -> {out_path.name}")


# Chromium paints nothing below 16384 DEVICE pixels in a one-shot full-page capture of
# some pages: belgrade.html and destinations.html came back white from there down on
# tablet (2.5x) and phone (3x), i.e. below ~6,500 / ~5,500 CSS px, while the Armenia
# itinerary, laid out differently, was fine at 82,000 px (found 2026-11-13). Clipped
# captures of the same page below that line are fine, so tall pages are captured in
# slices under the limit and stitched back into the one PNG.
MAX_SLICE_DEVICE_PX = 15000


async def full_page_shot(page, out_path):
    dpr, width, height = await page.evaluate("""() => [devicePixelRatio,
        document.documentElement.clientWidth,
        Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)]""")
    if height * dpr <= MAX_SLICE_DEVICE_PX:
        await page.screenshot(path=str(out_path), full_page=True, timeout=60000)
        return
    import io
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    step = int(MAX_SLICE_DEVICE_PX / dpr) // 4 * 4  # whole device pixels at 1.25/2.5/3x
    sheet = Image.new("RGB", (round(width * dpr), round(height * dpr)), "white")
    for y in range(0, height, step):
        h = min(step, height - y)
        png = await page.screenshot(clip={"x": 0, "y": y, "width": width, "height": h},
                                    full_page=True, timeout=60000)
        part = Image.open(io.BytesIO(png)).convert("RGB")
        sheet.paste(part, (0, round(y * dpr)))
    sheet.save(out_path, compress_level=3)


def main():
    parser = argparse.ArgumentParser(description="Screenshot tool for getawayguide")
    parser.add_argument("pages", nargs="*", help="HTML files to screenshot")
    parser.add_argument("--all", action="store_true", help="Screenshot all HTML files")
    parser.add_argument("--selector", default=None, help="CSS selector to crop screenshot to (e.g. '.cc-wrap')")
    args = parser.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)  # progress shows up when piped
    except Exception:
        pass

    if args.all:
        # recursive: include subdirectory pages (el-salvador/, new-zealand/, */field-notes.html)
        pages = sorted(
            str(p.relative_to(PROJECT_DIR)).replace("\\", "/")
            for p in PROJECT_DIR.rglob("*.html")
            if not any(part.startswith(".") or part == "_state" for part in p.relative_to(PROJECT_DIR).parts)
        )
    elif args.pages:
        pages = args.pages
    else:
        pages = ["index.html"]

    server, port = start_server()
    print(f"Serving the site at http://127.0.0.1:{port}/ ...")

    try:
        failures = asyncio.run(screenshot_pages(pages, port, selector=args.selector))
    finally:
        server.shutdown()
        server.server_close()

    if failures:
        print(f"\nFAILED: {len(failures)} capture(s) did not complete:")
        for page_file, vp_name, reason in failures:
            print(f"  {page_file} [{vp_name}]: {reason}")
        sys.exit(1)

    print(f"\nDone. Screenshots saved to .tmp/screenshots/")


if __name__ == "__main__":
    main()

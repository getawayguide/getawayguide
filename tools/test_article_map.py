#!/usr/bin/env python3
"""Phone + desktop test for the article map draft (tools/build_article_map.py), modeled on tools/test_map_touch.py.

    python tools/test_article_map.py            (run from PowerShell: the page loads amCharts from its CDN,
                                                 and the Bash tool has no internet)

1. Chromium, 390x844 phone at 1x, RAW touches through CDP Input.dispatchTouchEvent with explicit touch IDs (the
   method test_map_touch.py settled on): page scroll at rest, pinch, pan, pinch-out, resting thumb, palm in the
   edge band, pin taps, cluster taps (zoom, then spider), empty-map taps, filters, drafts toggle, and that a
   two-finger gesture or a drag never opens a card.
2. WebKit, Playwright's "iPhone 13": trusted taps through page.touchscreen, two-finger pinch and one-finger drag as
   TouchEvents dispatched in the page (WebKit has no CDP), card link navigation.
3. Chromium desktop 1440x900 at 1x: click a pin, click a cluster, the + button.
Also saves 1x captures to .tmp/article_map/shots/.

Takes the shared browser lock (.tmp/away/browser.lock) and refuses to start under 6.5 GB free on C:.
"""
import functools
import http.server
import json
import os
import shutil
import socketserver
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = "Drafts/Upcoming/site-map/articles-map.html"
SHOTS = ROOT / ".tmp" / "article_map" / "shots"
LOCK = ROOT / ".tmp" / "away" / "browser.lock"
results = []


def out(s):
    sys.stdout.buffer.write((s + "\n").encode("utf-8", "replace"))
    sys.stdout.flush()


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    out(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail) if detail != "" else ""))


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def copyfile(self, src, dst):            # 16 KiB pieces: big single sends stall on this machine (screenshot.py)
        while True:
            b = src.read(16 * 1024)
            if not b:
                break
            dst.write(b)

    def handle_error(self, *a):
        pass


def take_lock():
    free = shutil.disk_usage(str(ROOT)).free / 1e9      # the drive the repo is on (C: on the XPS)
    if free < 6.5:
        out("only %.1f GB free on C: (need 6.5); not starting a browser" % free)
        sys.exit(2)
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, ("article-map-test %s" % datetime.now().isoformat(timespec="seconds")).encode())
            os.close(fd)
            return
        except FileExistsError:
            age = time.time() - LOCK.stat().st_mtime
            if age > 20 * 60:
                LOCK.unlink(missing_ok=True)
                continue
            out("browser lock held (%ds old), waiting 60 s" % age)
            time.sleep(60)


def main():
    from playwright.sync_api import sync_playwright
    SHOTS.mkdir(parents=True, exist_ok=True)
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(ROOT)))
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/%s" % (port, PAGE)
    take_lock()
    try:
        with sync_playwright() as p:
            chromium_phone(p, url)
            webkit_phone(p, url)
            desktop(p, url)
            tablet_shot(p, url)
    finally:
        LOCK.unlink(missing_ok=True)
        httpd.shutdown()
    bad = [r for r in results if not r[1]]
    out("\n%d passed, %d failed" % (len(results) - len(bad), len(bad)))
    return 1 if bad else 0


def wait_map(pg):
    pg.wait_for_function("window.__artMap && window.__clusterState", timeout=30000)
    pg.wait_for_timeout(1200)


def state(pg):
    return pg.evaluate("window.__mapPins()")


def zoom(pg):
    return pg.evaluate("window.__artMap.zoomLevel")


def map_box(pg):
    return pg.evaluate("""()=>{const b=document.getElementById('world-map').getBoundingClientRect();
        return {x:b.x,y:b.y,w:b.width,h:b.height,cx:b.x+b.width/2,cy:b.y+b.height/2,bottom:b.bottom};}""")


def inside(pg, pt, pad=24):
    b = map_box(pg)
    return b["x"] + pad < pt["x"] < b["x"] + b["w"] - pad and b["y"] + pad < pt["y"] < b["bottom"] - pad


def card(pg):
    return pg.evaluate("window.__openCard")


def link_ok(pg, href):
    return pg.evaluate("(h)=>fetch(new URL(h, location.href)).then(r=>r.status)", href)


# ------------------------------------------------------------------ Chromium, raw CDP touches

def chromium_phone(p, url):
    out("\n== Chromium phone 390x844 @1x, raw CDP touches ==")
    br = p.chromium.launch()
    ctx = br.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, device_scale_factor=1)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    cdp = ctx.new_cdp_session(pg)

    def te(kind, pts):
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y, "id": i} for (i, x, y) in pts]})

    def drag(x, y, dx, dy, steps=14, held=(), tid=0):
        held = list(held)
        te("touchStart", held + [(tid, x, y)])
        for i in range(1, steps + 1):
            te("touchMove", held + [(tid, x + dx * i / steps, y + dy * i / steps)])
            time.sleep(0.018)
        te("touchEnd", held)
        pg.wait_for_timeout(450)

    def pinch(cx, cy, d0, d1, steps=14, held=()):
        held = list(held)
        te("touchStart", held + [(0, cx - d0 / 2, cy), (1, cx + d0 / 2, cy)])
        for i in range(1, steps + 1):
            d = d0 + (d1 - d0) * i / steps
            te("touchMove", held + [(0, cx - d / 2, cy), (1, cx + d / 2, cy)])
            time.sleep(0.018)
        te("touchEnd", held)
        pg.wait_for_timeout(600)

    def tap(x, y, tid=0):
        te("touchStart", [(tid, x, y)])
        time.sleep(0.05)
        te("touchEnd", [])
        pg.wait_for_timeout(700)

    def load():
        pg.goto(url, wait_until="domcontentloaded")
        wait_map(pg)
        pg.evaluate("document.getElementById('article-map').scrollIntoView({block:'start'})")
        pg.wait_for_timeout(500)

    load()
    pg.screenshot(path=str(SHOTS / "phone-1x-map.png"))
    st = state(pg)
    check("pins and clusters drawn at load", len(st["singles"]) + len(st["clusters"]) > 3,
          "%d singles, %d clusters" % (len(st["singles"]), len(st["clusters"])))
    check("no draft pins at load (toggle off)", not any(s["d"] for s in st["singles"]) and
          all(not any(i.startswith("Drafts/") for i in c["ids"]) for c in st["clusters"]))

    # page scroll at rest
    c = map_box(pg)
    y0 = pg.evaluate("window.scrollY")
    sc0 = pg.evaluate("({x:__artMap.seriesContainer.pixelX,y:__artMap.seriesContainer.pixelY})")
    drag(c["cx"], c["cy"], 0, -220)
    y1 = pg.evaluate("window.scrollY")
    sc1 = pg.evaluate("({x:__artMap.seriesContainer.pixelX,y:__artMap.seriesContainer.pixelY})")
    check("one-finger swipe at rest scrolls the page", y1 > y0 + 60, "scrollY %d -> %d" % (y0, y1))
    check("map does not drift while the page scrolls", abs(sc1["x"] - sc0["x"]) + abs(sc1["y"] - sc0["y"]) < 8)
    check("a swipe never opens a card", card(pg) is None)

    # pinch in / pan / pinch out
    load()
    c = map_box(pg)
    pinch(c["cx"], c["cy"], 60, 230)
    z1 = zoom(pg)
    check("pinch-in zooms", z1 > 1.3, "zoom %.2f" % z1)
    check("map-zoomed class set (map owns touches)", pg.evaluate("document.getElementById('am-shell').classList.contains('map-zoomed')"))
    check("amCharts pan stays off on phones", pg.evaluate("__artMap.panBehavior") == "none")
    check("a pinch never opens a card", card(pg) is None)
    sc0 = pg.evaluate("({x:__artMap.seriesContainer.pixelX,y:__artMap.seriesContainer.pixelY})")
    ys0 = pg.evaluate("window.scrollY")
    drag(c["cx"], c["cy"], 90, 60)
    sc1 = pg.evaluate("({x:__artMap.seriesContainer.pixelX,y:__artMap.seriesContainer.pixelY})")
    moved = abs(sc1["x"] - sc0["x"]) + abs(sc1["y"] - sc0["y"])
    check("one-finger drag pans the zoomed map, page stays", moved > 20 and pg.evaluate("window.scrollY") == ys0, "moved %.0fpx" % moved)
    check("a drag never opens a card", card(pg) is None)
    pinch(c["cx"], c["cy"], 260, 40)
    pinch(c["cx"], c["cy"], 260, 40)
    check("pinch-out returns to zoom 1", zoom(pg) < 1.1, "zoom %.2f" % zoom(pg))

    # resting thumb below the map + pinch; palm in the edge band + pinch
    load()
    c = map_box(pg)
    thumb = (7, c["cx"], min(c["bottom"] + 120, 830))
    te("touchStart", [thumb]); pg.wait_for_timeout(100)
    pinch(c["cx"], c["cy"], 60, 200, held=[thumb])
    check("pinch works with a thumb resting below the map", zoom(pg) > 1.3, "zoom %.2f" % zoom(pg))
    te("touchEnd", []); pg.wait_for_timeout(300)
    load()
    c = map_box(pg)
    palm = (8, c["x"] + 5, c["cy"])
    te("touchStart", [palm]); pg.wait_for_timeout(100)
    pinch(c["cx"], c["cy"], 60, 200, held=[palm])
    check("pinch works with a palm in the 16px edge band", zoom(pg) > 1.3, "zoom %.2f" % zoom(pg))
    te("touchEnd", []); pg.wait_for_timeout(300)

    # tap a single pin -> card; the card's link is a live page
    load()
    st = state(pg)
    one = next((s for s in st["singles"] if inside(pg, s)), None)
    if one:
        tap(one["x"], one["y"])
        check("tapping a pin opens its card", card(pg) == one["id"], "%s -> %s" % (one["id"], card(pg)))
        href = pg.evaluate("document.querySelector('#pin-card .pc-link').getAttribute('href')")
        check("the card links to a live page (HTTP 200)", link_ok(pg, href) == 200, href)
        check("card photo loaded", pg.evaluate("(()=>{const i=document.querySelector('#pin-card .pc-ph img');return !i.getAttribute('src')||i.complete&&i.naturalWidth>0})()"))
        pg.screenshot(path=str(SHOTS / "phone-1x-card.png"))
        b = map_box(pg)
        tap(b["x"] + 30, b["y"] + 40)
        check("tapping empty map closes the card", card(pg) is None)
    else:
        check("a single pin is on screen at load", False)

    # a pinch that starts on a pin is not a tap
    load()
    st = state(pg)
    one = next((s for s in st["singles"] if inside(pg, s, 60)), None)
    if one:
        pinch(one["x"], one["y"], 50, 140)
        check("two fingers on a pin zoom, no card", card(pg) is None and zoom(pg) > 1.2)

    # cluster taps: zoom in, then spider, then a spider pin opens its card
    load()
    st = state(pg)
    cl = max((c for c in st["clusters"] if inside(pg, c)), key=lambda c: c["n"], default=None)
    if cl:
        z0 = zoom(pg)
        tap(cl["x"], cl["y"])
        pg.wait_for_timeout(600)
        z1 = zoom(pg)
        sp = state(pg)["spider"]
        check("tapping a cluster zooms into it (or spiders it out)", z1 > z0 * 1.3 or len(sp) > 0,
              "%d-pin cluster, zoom %.2f -> %.2f, spider %d" % (cl["n"], z0, z1, len(sp)))
    # keep tapping the biggest cluster on screen until it spiders
    spidered = None
    for _ in range(10):
        st = state(pg)
        if st["spider"]:
            spidered = st["spider"]
            break
        cands = [c for c in st["clusters"] if inside(pg, c)]
        if not cands:
            break
        c2 = max(cands, key=lambda c: c["n"])
        tap(c2["x"], c2["y"])
        pg.wait_for_timeout(500)
    check("a cluster that cannot be split spiders out", bool(spidered),
          "%d pins fanned out at zoom %.1f" % (len(spidered or []), zoom(pg)))
    if spidered:
        pg.screenshot(path=str(SHOTS / "phone-1x-spider.png"))
        s0 = next((s for s in spidered if inside(pg, s, 12)), spidered[0])
        tap(s0["x"], s0["y"])
        check("tapping a spider pin opens its card", card(pg) == s0["id"], s0["id"])
        b = map_box(pg)
        tap(b["x"] + 30, b["y"] + 40)
        check("empty tap closes card and spider", card(pg) is None and not state(pg)["spider"])

    # filters
    load()

    def ids_on_map():
        st = state(pg)
        ids = [s["id"] for s in st["singles"]]
        for c in st["clusters"]:
            ids += c["ids"]
        return ids

    def chip(kind):
        el = pg.locator('.am-chip[data-kind="%s"]' % kind)
        el.scroll_into_view_if_needed()
        bb = el.bounding_box()
        te("touchStart", [(3, bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)])
        te("touchEnd", [])
        pg.wait_for_timeout(500)

    all_ids = ids_on_map()
    chip("fieldnotes")
    ids = ids_on_map()
    check("Field notes filter hides every field-notes pin", ids and not any(i.endswith("field-notes.html") for i in ids),
          "%d -> %d pins" % (len(all_ids), len(ids)))
    chip("fieldnotes")
    check("Field notes filter back on restores them", len(ids_on_map()) == len(all_ids))
    for k in ("guide", "itinerary", "top10"):
        chip(k)
    ids = ids_on_map()
    check("only field notes left after switching the other three off", ids and all(i.endswith("field-notes.html") for i in ids),
          "%d pins" % len(ids))
    for k in ("guide", "itinerary", "top10"):
        chip(k)
    chip("drafts")
    ids = ids_on_map()
    nd = sum(1 for i in ids if i.startswith("Drafts/"))
    check("drafts toggle adds the faint draft pins", nd > 0, "%d draft pins" % nd)
    pg.evaluate("document.getElementById('article-map').scrollIntoView({block:'start'})")
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(SHOTS / "phone-1x-drafts.png"))
    chip("drafts")
    check("drafts toggle off removes them again", not any(i.startswith("Drafts/") for i in ids_on_map()))
    check("no page errors (Chromium phone)", not errs, "; ".join(errs[:3]))
    br.close()


# ------------------------------------------------------------------ WebKit iPhone

WK_TOUCH = """
(args) => {
  // WebKit on Windows refuses `new Touch()`, so each event is a plain Event carrying touch lists with the
  // fields the page's handlers read (identifier, clientX/Y, length).
  const el = document.getElementById('world-map');
  const mk = (id, x, y) => ({identifier:id, target:el, clientX:x, clientY:y, pageX:x+scrollX, pageY:y+scrollY, screenX:x, screenY:y});
  const fire = (type, all, changed) => {
    const ev = new Event(type, {bubbles:true, cancelable:true, composed:true});
    const list = a => { const l = a.map(t=>mk(...t)); l.item = i => l[i]; return l; };
    Object.defineProperty(ev, 'touches', {value: list(all)});
    Object.defineProperty(ev, 'targetTouches', {value: list(all)});
    Object.defineProperty(ev, 'changedTouches', {value: list(changed)});
    el.dispatchEvent(ev);
  };
  window.__wkfire = fire;
  return true;
}
"""


def webkit_phone(p, url):
    out("\n== WebKit iPhone 13 (Playwright device) ==")
    dev = dict(p.devices["iPhone 13"])
    br = p.webkit.launch()
    ctx = br.new_context(**dev)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))

    def load():
        pg.goto(url, wait_until="domcontentloaded")
        wait_map(pg)
        pg.evaluate("document.getElementById('article-map').scrollIntoView({block:'start'})")
        pg.wait_for_timeout(500)
        return pg.evaluate(WK_TOUCH, None)

    can = load()
    check("WebKit touch-event helper installed (two-finger tests)", can)
    st = state(pg)
    one = next((s for s in st["singles"] if inside(pg, s)), None)
    if one:
        pg.touchscreen.tap(one["x"], one["y"])
        pg.wait_for_timeout(700)
        check("WebKit: tapping a pin opens its card", card(pg) == one["id"], one["id"])
        pg.screenshot(path=str(SHOTS / "webkit-iphone-card.png"))
        bx = pg.locator("#pin-card .pc-x").bounding_box()
        pg.touchscreen.tap(bx["x"] + bx["width"] / 2, bx["y"] + bx["height"] / 2)
        pg.wait_for_timeout(400)
        check("WebKit: the card's close button closes it", card(pg) is None)
    cl = max((c for c in st["clusters"] if inside(pg, c)), key=lambda c: c["n"], default=None)
    if cl:
        z0 = zoom(pg)
        pg.touchscreen.tap(cl["x"], cl["y"])
        pg.wait_for_timeout(1100)
        check("WebKit: tapping a cluster zooms or spiders", zoom(pg) > z0 * 1.3 or state(pg)["spider"],
              "zoom %.2f -> %.2f" % (z0, zoom(pg)))
    if can:
        load()
        c = map_box(pg)

        def fire(t, all_, ch):
            pg.evaluate("(a)=>window.__wkfire(a[0], a[1], a[2])", [t, all_, ch])

        cx, cy = c["cx"], c["cy"]
        fire("touchstart", [[0, cx - 30, cy], [1, cx + 30, cy]], [[0, cx - 30, cy], [1, cx + 30, cy]])
        for i in range(1, 15):
            d = 60 + 170 * i / 14
            fire("touchmove", [[0, cx - d / 2, cy], [1, cx + d / 2, cy]], [[0, cx - d / 2, cy], [1, cx + d / 2, cy]])
            pg.wait_for_timeout(16)
        fire("touchend", [], [[0, cx - 115, cy], [1, cx + 115, cy]])
        pg.wait_for_timeout(600)
        z = zoom(pg)
        check("WebKit: two-finger pinch zooms", z > 1.3, "zoom %.2f" % z)
        check("WebKit: the pinch opened no card", card(pg) is None)
        sc0 = pg.evaluate("({x:__artMap.seriesContainer.pixelX,y:__artMap.seriesContainer.pixelY})")
        fire("touchstart", [[5, cx, cy]], [[5, cx, cy]])
        for i in range(1, 15):
            fire("touchmove", [[5, cx + 6 * i, cy + 4 * i]], [[5, cx + 6 * i, cy + 4 * i]])
            pg.wait_for_timeout(16)
        fire("touchend", [], [[5, cx + 84, cy + 56]])
        pg.wait_for_timeout(500)
        sc1 = pg.evaluate("({x:__artMap.seriesContainer.pixelX,y:__artMap.seriesContainer.pixelY})")
        moved = abs(sc1["x"] - sc0["x"]) + abs(sc1["y"] - sc0["y"])
        check("WebKit: one-finger drag pans the zoomed map", moved > 20, "moved %.0fpx" % moved)
        check("WebKit: the drag opened no card", card(pg) is None)
        # pinch out back home
        fire("touchstart", [[0, cx - 130, cy], [1, cx + 130, cy]], [[0, cx - 130, cy], [1, cx + 130, cy]])
        for i in range(1, 15):
            d = 260 - 220 * i / 14
            fire("touchmove", [[0, cx - d / 2, cy], [1, cx + d / 2, cy]], [[0, cx - d / 2, cy], [1, cx + d / 2, cy]])
            pg.wait_for_timeout(16)
        fire("touchend", [], [[0, cx - 20, cy], [1, cx + 20, cy]])
        pg.wait_for_timeout(600)
        check("WebKit: pinch-out zooms back out", zoom(pg) < z * 0.6, "zoom %.2f -> %.2f" % (z, zoom(pg)))
    # filters by real taps
    load()
    pg.locator('.am-chip[data-kind="drafts"]').scroll_into_view_if_needed()
    pg.wait_for_timeout(300)
    bb = pg.locator('.am-chip[data-kind="drafts"]').bounding_box()
    pg.touchscreen.tap(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
    pg.wait_for_timeout(600)
    st = state(pg)
    ids = [s["id"] for s in st["singles"]] + [i for c in st["clusters"] for i in c["ids"]]
    check("WebKit: drafts chip shows draft pins", any(i.startswith("Drafts/") for i in ids))
    pg.touchscreen.tap(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
    pg.wait_for_timeout(600)
    # follow a card link
    st = state(pg)
    one = next((s for s in st["singles"] if inside(pg, s) and not s["d"]), None)
    if one:
        pg.touchscreen.tap(one["x"], one["y"])
        pg.wait_for_timeout(700)
        bb = pg.locator("#pin-card .pc-title").bounding_box()
        pg.touchscreen.tap(bb["x"] + 20, bb["y"] + bb["height"] / 2)
        try:
            pg.wait_for_url("**/" + one["id"], timeout=15000)
            check("WebKit: tapping the card opens the article", True, pg.url.split("/", 3)[-1])
        except Exception:
            check("WebKit: tapping the card opens the article", False, pg.url)
    check("no page errors (WebKit)", not errs, "; ".join(errs[:3]))
    br.close()


# ------------------------------------------------------------------ desktop

def desktop(p, url):
    out("\n== Chromium desktop 1440x900 @1x ==")
    br = p.chromium.launch()
    pg = br.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(url, wait_until="domcontentloaded")
    wait_map(pg)
    pg.evaluate("document.getElementById('article-map').scrollIntoView({block:'start'})")
    pg.wait_for_timeout(600)
    pg.screenshot(path=str(SHOTS / "desktop-1x-map.png"))
    st = state(pg)
    one = next((s for s in st["singles"] if inside(pg, s) and not s["d"]), None)
    if one:
        pg.mouse.move(one["x"], one["y"]); pg.wait_for_timeout(300)
        pg.mouse.click(one["x"], one["y"]); pg.wait_for_timeout(700)
        check("desktop: clicking a pin opens its card", card(pg) == one["id"], one["id"])
        pg.screenshot(path=str(SHOTS / "desktop-1x-card.png"))
        pg.mouse.click(map_box(pg)["x"] + 40, map_box(pg)["y"] + 60); pg.wait_for_timeout(500)
        check("desktop: clicking empty map closes it", card(pg) is None)
    cl = max((c for c in st["clusters"] if inside(pg, c)), key=lambda c: c["n"], default=None)
    if cl:
        z0 = zoom(pg)
        pg.mouse.click(cl["x"], cl["y"]); pg.wait_for_timeout(1200)
        check("desktop: clicking a cluster zooms or spiders", zoom(pg) > z0 * 1.3 or state(pg)["spider"],
              "%d-pin cluster, zoom %.2f -> %.2f" % (cl["n"], z0, zoom(pg)))
        pg.screenshot(path=str(SHOTS / "desktop-1x-zoomed.png"))
    pg.evaluate("__artMap.goHome(0)"); pg.wait_for_timeout(800)
    z0 = zoom(pg)
    pg.evaluate("__artMap.zoomControl.plusButton.dispatchImmediately('hit')"); pg.wait_for_timeout(900)
    check("desktop: + button zooms in", zoom(pg) > z0 * 1.4, "zoom %.2f -> %.2f" % (z0, zoom(pg)))
    check("no page errors (desktop)", not errs, "; ".join(errs[:3]))
    br.close()


def tablet_shot(p, url):
    br = p.chromium.launch()
    pg = br.new_page(viewport={"width": 820, "height": 1180}, device_scale_factor=1, is_mobile=True, has_touch=True)
    pg.goto(url, wait_until="domcontentloaded")
    wait_map(pg)
    pg.evaluate("document.getElementById('article-map').scrollIntoView({block:'start'})")
    pg.wait_for_timeout(600)
    pg.screenshot(path=str(SHOTS / "tablet-1x-map.png"))
    br.close()


if __name__ == "__main__":
    sys.exit(main())

"""The photo library's album cards (Kevin, 2026-12-30: "Israel and Jordan flags are not showing"; "All of the albums show
zero photos and zero point 0.0 gigabytes. Can we just remove that"; "the photos number is duplicative of the number on the
right"; "So maybe just remove the whole bottom part of it").

An album card is now one line: the flag, the album's name and its count on the right. The "N photos · N videos · N GB"
line under it is gone: it repeated the count, and the cloud's album list has no sizes, so every album read 0 and 0.0 GB.

The flags: editor.html names Israel's and Jordan's (il, jo) as it always did; the cloud app (get apps, stage_blog.used_flags)
shipped only the flags the drafts and the country list use, and neither country has a page, so both came back 404 there.
A3 holds the editor's half: the Israel and Jordan albums ask for flags/il.png and flags/jo.png, and draw them when served.

Headless, against the read-only stand-in photo server (tools/editor_stub_server.py); /api/albums is answered the way the
cloud answers it (get apps worker/blog_editor.mjs: onDisk = the album's photos, mb 0, videos 0) and the flags come from the
site repo's git (the checkout may leave Images/ out).

  A1  every album draws a card with its name and its count on the right, and none has the line under it (.sub)
  A2  no card says "GB", "photos ·" or "videos"
  A3  Israel (2023) and Jordan (2023) ask for flags/il.png and flags/jo.png, and both images draw (naturalWidth > 0)
  A4  the header's album total still reads (N albums · N photos & videos)
  A5  no page errors

    python tools/test_editor_album_cards.py
"""
import json
import os
import pathlib
import re
import subprocess
import sys

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "tools"))
from editor_stub_server import photo_api, laptop_guard  # noqa: E402
SPARE = photo_api().base
GUARD = laptop_guard(SPARE)

ALBUMS = ["Israel (2023)", "Jordan (2023)", "Italy (2023)", "Tunisia (2026)", "Amsterdam _ Utrecht (2023)"]
CLOUD = {"albums": [{"name": n, "onDisk": 120 + i, "mb": 0, "videos": 0, "videosMb": 0, "videosOnDrive": 0, "driveOnline": None,
                     "cloud": {"slug": re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-"), "rows": 120 + i}}
                    for i, n in enumerate(ALBUMS)], "cloud": True}


def flag_bytes(code):
    """a flag as the site repo has it (git, so a sparse checkout without Images/ still has it); None when there is none"""
    p = ROOT / "Images" / "web" / "flags" / (code + ".png")
    if p.is_file():
        return p.read_bytes()
    r = subprocess.run(["git", "show", "HEAD:Images/web/flags/%s.png" % code], capture_output=True)
    return r.stdout if r.returncode == 0 and r.stdout else None


fails = []


def ok(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(detail)[:400]))
    if not cond:
        fails.append(name)


def main():
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 900})
        pg = ctx.new_page()
        errs, flags = [], []
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
        H = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}

        def handler(route):
            req, u = route.request, route.request.url
            if req.method == "OPTIONS":
                return route.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"})
            m = re.search(r"/site/Images/web/flags/([a-z-]+)\.png", u)
            if m:
                flags.append(m.group(1))
                data = flag_bytes(m.group(1))
                if data is None:
                    return route.fulfill(status=404, body=b"", headers={"Access-Control-Allow-Origin": "*"})
                return route.fulfill(status=200, body=data, headers={"Content-Type": "image/png", "Access-Control-Allow-Origin": "*"})
            if "/api/albums" in u:
                return route.fulfill(status=200, body=json.dumps(CLOUD), headers=H)
            if "/api/backup_browse" in u:
                return route.fulfill(status=200, body=json.dumps({"album": "", "photos": [], "cloud": True}), headers=H)
            if req.method == "POST":
                return route.fulfill(status=200, body='{"ok":true}', headers=H)
            return route.fallback()
        pg.route(re.compile(r"^http://127\.0\.0\.1:(5003|%s)/.*" % SPARE.rsplit(":", 1)[1]), handler)
        pg.goto(SPARE + "/browser", wait_until="domcontentloaded")
        pg.wait_for_timeout(1500)
        pg.evaluate("() => { document.getElementById('app-library').hidden = false; return window.__libRefresh(); }")
        pg.wait_for_function("() => document.querySelectorAll('#albums .alb[data-album]').length >= 5", timeout=10000)
        pg.wait_for_timeout(800)

        cards = pg.evaluate("""() => [...document.querySelectorAll('#albums .alb[data-album]')].map(el => ({
            album: el.dataset.album, text: el.innerText, sub: !!el.querySelector('.sub'),
            cnt: (el.querySelector('.cnt') || {}).textContent || '',
            flag: (el.querySelector('img.afl') || {}).src || '', drawn: (el.querySelector('img.afl') || {}).naturalWidth || 0 }))""")
        ok("A1 a card per album, each with its name and the count on the right, none with the line under it",
           len(cards) == len(ALBUMS) and all(c["cnt"].strip().isdigit() and not c["sub"] for c in cards), cards)
        ok("A2 no card says GB, 'photos ·' or videos", not any(re.search(r"GB|photos ·|videos", c["text"]) for c in cards),
           [c["text"] for c in cards])
        by = {c["album"]: c for c in cards}
        il, jo = by.get("Israel (2023)", {}), by.get("Jordan (2023)", {})
        ok("A3 Israel and Jordan ask for flags/il.png and flags/jo.png and both draw",
           il.get("flag", "").endswith("/flags/il.png") and jo.get("flag", "").endswith("/flags/jo.png")
           and il.get("drawn", 0) > 0 and jo.get("drawn", 0) > 0, {"il": il, "jo": jo, "asked": flags})
        hdr = pg.evaluate("() => document.getElementById('hdr-albums').textContent")
        ok("A4 the header's album total still reads", re.search(r"^%d albums · [\d,]+ photos & videos" % len(ALBUMS), hdr or ""), hdr)
        ok("A5 no page errors", not errs, errs)
        shots = os.environ.get("ALBUM_SHOTS")
        if shots:
            pg.locator("#albums").screenshot(path=os.path.join(shots, "albums_desktop.png"))
            pg.set_viewport_size({"width": 390, "height": 844})
            pg.wait_for_timeout(600)
            pg.screenshot(path=os.path.join(shots, "albums_phone.png"))
        b.close()
    if hasattr(GUARD, "check"):
        GUARD.check()
    print("%d failed" % len(fails) if fails else "all passed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()

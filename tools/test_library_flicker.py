"""The Photo Library and the editor's photo sidebar must not blank thumbnails that are already on screen, and a
thumbnail the browser has must not be asked for again (Kevin, 2026-12-17: "still getting the flickering while photos
are loading", "flickering happens on photo library page too", "any way to load photos faster too?").

What it was: the Library's render() emptied the grid and made a new <img> for every tile, and the 6 s refresh calls it
whenever the album's photo list changed, which is every refresh while an album is still downloading (the places
arriving and a filter call it too). Every thumbnail on screen went blank and loaded again, four at a time, and the ones
still waiting lost their place in the queue. The sidebar did the same on each 2.5 s places poll with a place chosen.
And /bthumb answered "no-cache", so a page opened again asked the server about every thumbnail (a 304 each).

Everything runs against a SPARE server started here on a throwaway port (PHOTO_EDITOR_NO_WORKER=1) with its home folder
pointed at .tmp/qa/library_flicker/home, where a made-up album of drawn JPEGs lives: Kevin's ~/Backup, his picks and
the live :5003 are never touched. Nothing outside .tmp/ is written.

  S1  the listings carry each photo's version (backup_browse, picks, browse), and /bthumb lets the browser keep an
      address that names the current version ("private, immutable"); no v, a wrong v, or the v of a photo that has
      since changed stays "no-cache"
  L1  photos landing in the album (the 6 s refresh rebuilds the grid): every tile that was on screen keeps its own
      <img>, no frame shows one of them blank, the scroll position holds, the new photos get tiles
  L2  the Blog picks filter on and off again: the tiles come back with the same <img> elements, none blank
  L3  the page opened again: the first screen's thumbnails come from the browser, no /bthumb request reaches the server
  L4  a photo edited on disk shows its new thumbnail in the same tile, with no reload of the page
  L5  the viewer opens the clicked photo at 2000 px from a versioned address, the arrow steps to the next, Esc closes
      and the grid is where it was; a pick made from a tile paints that tile
  L6  the Blog picks panel drawn again after a pick keeps the thumbnails it had
  P1  the editor's photo sidebar: a place filter applied again (what the 2.5 s places poll does while photos are
      still being located) keeps every tile and its picture, and the scroll position

    python tools/test_library_flicker.py
    FLICKER_HEADED=1 python tools/test_library_flicker.py        (watch it)
Run a copy of this file from a checkout of the code before the fix to see S1, L1-L6 and P1 fail there (14 of 27 checks).
"""
import http.client
import json
import os
import pathlib
import random
import re
import shutil
import site
import socket
import subprocess
import sys
import time
import urllib.parse

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
SCR = ROOT / ".tmp" / "qa" / "library_flicker"
ALBUM = "Flicker Test (2026)"
checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


def free_port():
    for p in range(5101, 5140):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise SystemExit("no free port")


def draw(dst, i, solid=None):
    """one made-up photo: a colored field with shapes and its number (or one flat color: the "edited" photo)"""
    w, h = (1200, 900) if i % 3 else (900, 1200)
    rnd = random.Random(i)
    im = Image.new("RGB", (w, h), solid or tuple(rnd.randint(40, 215) for _ in range(3)))
    if not solid:
        d = ImageDraw.Draw(im)
        for _ in range(10):
            x, y, r = rnd.randint(0, w), rnd.randint(0, h), rnd.randint(40, 260)
            d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(rnd.randint(0, 255) for _ in range(3)))
        d.text((40, 40), "%04d" % i, fill=(255, 255, 255))
    im.save(dst, "JPEG", quality=85)


PORT = free_port()
if SCR.exists():
    shutil.rmtree(SCR)
HOME = SCR / "home"
ALB = HOME / "Backup" / ALBUM
POOL = SCR / "pool"                         # the photos that "have not downloaded yet"
ALB.mkdir(parents=True)
POOL.mkdir()
for i in range(1, 121):
    draw((POOL if i % 5 == 0 else ALB) / ("IMG_%04d.JPG" % i), i)
late = sorted(p.name for p in POOL.iterdir())
LOG = SCR / "server.log"


def get(path):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
    c.request("GET", path)
    r = c.getresponse()
    out = r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    c.close()
    return out


def thumb(name, s=400, v=None):
    return "/bthumb?album=%s&name=%s&s=%d%s" % (urllib.parse.quote(ALBUM), urllib.parse.quote(name), s, "&v=" + v if v else "")


def log_size():
    return LOG.stat().st_size if LOG.exists() else 0


def thumbs_asked(since):
    """the names of the /bthumb requests the server logged after byte offset `since`"""
    with open(LOG, "rb") as f:
        f.seek(since)
        lines = f.read().decode("utf-8", "replace").splitlines()
    return [urllib.parse.unquote((re.search(r"name=([^& ]+)", ln) or [None, ""])[1]) for ln in lines if "GET /bthumb" in ln]


# the page side: which tiles are on screen, which of them show no picture, and a per-frame watch between arm and disarm
WATCH = r"""(sel) => {
  const box = document.querySelector(sel.box);
  const nm = im => { const m = /name=([^&]+)/.exec((im && (im.getAttribute('src') || im.dataset.q)) || ''); return m ? decodeURIComponent(m[1]) : ''; };
  const key = el => el.dataset.name || nm(el.querySelector('img'));
  const blankImg = im => !im || !im.getAttribute('src') || !im.complete || !im.naturalWidth;
  const vis = () => { const r = box.getBoundingClientRect(); return [...document.querySelectorAll(sel.tile)].filter(el => { const b = el.getBoundingClientRect(); return b.width > 0 && b.bottom > r.top + 2 && b.top < r.bottom - 2; }); };
  const W = window.__fw = { on: false, start: new Map(), frames: 0, blankFrames: 0, maxBlank: 0 };
  W.vis = () => vis().map(key);
  W.blank = () => vis().filter(el => blankImg(el.querySelector('img'))).length;
  W.arm = () => { W.start = new Map(vis().map(el => [key(el), el.querySelector('img')])); W.frames = W.blankFrames = W.maxBlank = 0; W.on = true; return [...W.start.keys()]; };
  W.disarm = () => { W.on = false; let kept = 0, replaced = 0, gone = 0;
    const now = new Map([...document.querySelectorAll(sel.tile)].map(el => [key(el), el.querySelector('img')]));
    W.start.forEach((im, n) => { const c = now.get(n); if (!c) gone++; else if (c === im) kept++; else replaced++; });
    return { shown: W.start.size, kept, replaced, gone, frames: W.frames, blankFrames: W.blankFrames, maxBlank: W.maxBlank }; };
  const tick = () => { if (W.on) { const b = vis().filter(el => W.start.has(key(el)) && blankImg(el.querySelector('img'))).length;
      W.frames++; if (b) W.blankFrames++; if (b > W.maxBlank) W.maxBlank = b; } requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
}"""
LIB = {"box": "#app-library main", "tile": "#grid .ph"}
SIDE = {"box": "#pl-grid", "tile": "#pl-grid .pl-ph"}
FILLED = "() => window.__fw && window.__fw.vis().length > 0 && window.__fw.blank() === 0"
TOP = "() => document.querySelector('#app-library main').scrollTop"

env = dict(os.environ, PHOTO_EDITOR_PORT=str(PORT), PHOTO_EDITOR_NO_WORKER="1", PYTHONIOENCODING="utf-8",
           HOME=str(HOME), USERPROFILE=str(HOME))
env.pop("BLOG_STATE", None)                 # picks and ratings in the made-up home, never in Drafts/_state
if os.path.isdir(site.getuserbase()):
    env["PYTHONUSERBASE"] = site.getuserbase()          # the made-up home has no packages of its own
log = open(LOG, "wb")
srv = subprocess.Popen([sys.executable, "-u", str(ROOT / "tools" / "photo_editor.py")], cwd=str(ROOT), env=env, stdout=log,
                       stderr=subprocess.STDOUT, creationflags=0x08000000 if sys.platform == "win32" else 0)
try:
    t0 = time.time()
    while time.time() - t0 < 90:
        try:
            if get("/api/build")[0] == 200:
                break
        except OSError:
            time.sleep(0.5)
    else:
        raise SystemExit("the spare server did not start")
    print("spare server on :%d, album %r with %d photos, %d more to land" % (PORT, ALBUM, len(list(ALB.iterdir())), len(late)), flush=True)

    # ------------------------------------------------------------------ S1 versions and the cache lifetime
    q = urllib.parse.quote(ALBUM)
    photos = json.loads(get("/api/backup_browse?album=" + q)[2])["photos"]
    vers = {p["n"]: p.get("v") for p in photos}
    one = photos[0]["n"]
    ok("S1 backup_browse gives every photo a version", len(photos) == len(list(ALB.iterdir())) and all(re.fullmatch(r"[0-9a-f]+", v or "") for v in vers.values()),
       list(vers.items())[:3])
    st, h, body = get(thumb(one, 400, vers[one]))
    ok("S1 /bthumb with the current version may be kept by the browser (private, immutable)",
       st == 200 and body[:2] == b"\xff\xd8" and "immutable" in h.get("cache-control", "") and "private" in h.get("cache-control", "")
       and "max-age=31536000" in h.get("cache-control", ""), (st, h.get("cache-control")))
    st2, h2, _ = get(thumb(one, 2000, vers[one]))
    ok("S1 the 2000 px viewer image too", st2 == 200 and "immutable" in h2.get("cache-control", ""), (st2, h2.get("cache-control")))
    plain, wrong = get(thumb(one))[1].get("cache-control", ""), get(thumb(one, 400, "abc123"))[1].get("cache-control", "")
    ok("S1 without a version, or with a wrong one, it is no-cache as before", plain == "no-cache" and wrong == "no-cache", (plain, wrong))
    two = photos[1]["n"]
    time.sleep(0.05)
    draw(ALB / two, 9001)                                                    # the photo changes on disk
    v_new = {p["n"]: p.get("v") for p in json.loads(get("/api/backup_browse?album=" + q)[2])["photos"]}[two]
    old_cc, new_cc = get(thumb(two, 400, vers[two]))[1].get("cache-control", ""), get(thumb(two, 400, v_new))[1].get("cache-control", "")
    ok("S1 a changed photo has a new version; its old address is no-cache, its new one immutable",
       v_new and v_new != vers[two] and old_cc == "no-cache" and "immutable" in new_cc, (vers[two], v_new, old_cc, new_cc))
    root = json.loads(get("/api/pick_root")[2])["root"]
    br = json.loads(get("/api/browse?root=%s&path=%s" % (root, q))[2])
    ok("S1 the sidebar's listing (browse) carries the versions too", isinstance(br.get("v"), dict) and br["v"].get(one) == vers[one], str(br.get("v"))[:200])

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=os.environ.get("FLICKER_HEADED") != "1")
        ctx = browser.new_context(viewport={"width": 1400, "height": 900})
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)[:300]))

        def filled(timeout=60000):
            page.wait_for_function(FILLED, timeout=timeout, polling=50)

        def tiles():
            return page.evaluate("() => document.querySelectorAll('#grid .ph').length")

        def land(n):
            """n more photos arrive in the album; wait for the 6 s refresh to show them"""
            before = tiles()
            for name in [late.pop(0) for _ in range(n)]:
                shutil.copyfile(POOL / name, ALB / name)
            page.wait_for_function("n => document.querySelectorAll('#grid .ph').length > n", arg=before, timeout=30000, polling=16)
            filled()
            page.wait_for_timeout(600)

        page.goto("http://127.0.0.1:%d/editor/#library" % PORT)
        page.wait_for_selector("#grid .ph", timeout=60000)
        page.evaluate(WATCH, LIB)
        filled()
        page.wait_for_timeout(3000)                                          # the server finishes the album's thumbnails

        # -------------------------------------------------------------- L1 photos land: the refresh rebuilds the grid
        page.evaluate("() => { document.querySelector('#app-library main').scrollTop = 500; }")
        page.wait_for_timeout(700)
        filled()
        top0, n0, off = page.evaluate(TOP), tiles(), log_size()
        shown = page.evaluate("() => window.__fw.arm()")
        land(4)
        r = page.evaluate("() => window.__fw.disarm()")
        again = [n for n in thumbs_asked(off) if n in shown]
        ok("L1 photos landed and the grid was rebuilt with them (%d -> %d tiles)" % (n0, tiles()), tiles() == n0 + 4, tiles())
        ok("L1 every tile that was on screen kept its own <img> (%d of %d)" % (r["kept"], r["shown"]), r["shown"] >= 8 and r["kept"] == r["shown"], r)
        ok("L1 no frame showed one of them blank (%d frames watched)" % r["frames"], r["frames"] > 30 and r["blankFrames"] == 0 and r["maxBlank"] == 0, r)
        ok("L1 none of them was asked from the server again", not again, again)
        ok("L1 the scroll position held", abs(page.evaluate(TOP) - top0) < 2, (top0, page.evaluate(TOP)))

        # -------------------------------------------------------------- L5 (first half) a pick from a tile
        page.evaluate("() => { const el = [...document.querySelectorAll('#grid .ph')].find(e => { const b = e.getBoundingClientRect(); return b.top > 150 && b.width > 0; }); el.querySelector('.pick').click(); }")
        page.wait_for_function("() => document.querySelectorAll('#grid .ph.picked').length === 1", timeout=10000)
        page.wait_for_timeout(400)
        ok("L5 a pick from a tile paints that tile and the count", page.evaluate("() => document.getElementById('f-picks-n').textContent") == "1")

        # -------------------------------------------------------------- L2 the picks filter on, then off
        page.evaluate("() => window.__fw.arm()")
        page.click("#f-picks")
        page.wait_for_timeout(400)
        only = tiles()
        page.click("#f-picks")
        page.wait_for_timeout(120)
        blank_now = page.evaluate("() => window.__fw.blank()")
        page.evaluate("() => { document.querySelector('#app-library main').scrollTop = 500; }")
        page.wait_for_timeout(500)
        r = page.evaluate("() => window.__fw.disarm()")
        ok("L2 the picks filter showed the one pick, and every photo came back", only == 1 and tiles() == n0 + 4, (only, tiles()))
        ok("L2 the tiles came back with the <img> they had, none blank", r["kept"] == r["shown"] and blank_now == 0 and r["blankFrames"] == 0, (r, blank_now))

        # -------------------------------------------------------------- L6 the picks panel drawn again
        page.evaluate("() => openPicks()")
        page.wait_for_function("() => { const i = document.querySelector('#pick-body .pk > img'); return i && i.complete && i.naturalWidth > 0; }", timeout=20000)
        page.evaluate("() => { window.__pkImg = document.querySelector('#pick-body .pk > img'); }")
        ta = page.locator("#pick-body .pk textarea").first
        if ta.count():
            ta.fill("a note")                                               # a saved note redraws the panel
            ta.blur()
        page.wait_for_timeout(1500)
        page.evaluate("() => openPicks()")                                  # and so does opening it again
        page.wait_for_timeout(800)
        same = page.evaluate("() => { const i = document.querySelector('#pick-body .pk > img'); return i === window.__pkImg && i.complete && i.naturalWidth > 0; }")
        ok("L6 the Blog picks panel drawn again kept its thumbnail", same)
        page.evaluate("() => closePicks()")

        # -------------------------------------------------------------- L5 the viewer
        page.wait_for_timeout(300)
        top1 = page.evaluate(TOP)
        clicked = page.evaluate("() => { const el = [...document.querySelectorAll('#grid .ph')].find(e => { const b = e.getBoundingClientRect(); return b.top > 150 && b.width > 0; }); el.click(); return decodeURIComponent(/name=([^&]+)/.exec(el.querySelector('img').src)[1]); }")
        page.wait_for_function("() => { const i = document.querySelector('#light-img'); return document.querySelector('#light').classList.contains('open') && i.complete && i.naturalWidth > 0; }", timeout=30000)
        v1 = page.evaluate("() => ({ src: document.querySelector('#light-img').src, w: document.querySelector('#light-img').naturalWidth, n: document.querySelector('#light-count').textContent })")
        ok("L5 the viewer opens the clicked photo, large, from a versioned address",
           urllib.parse.quote(clicked) in v1["src"] and "s=2000" in v1["src"] and re.search(r"[?&]v=[0-9a-f]+", v1["src"]) and v1["w"] >= 1000, v1)
        page.wait_for_timeout(400)
        page.keyboard.press("ArrowRight")
        page.wait_for_function("s => { const i = document.querySelector('#light-img'); return i.src !== s && i.complete && i.naturalWidth > 0; }", arg=v1["src"], timeout=30000)
        n2 = page.evaluate("() => document.querySelector('#light-count').textContent")
        ok("L5 the arrow steps to the next photo", int(n2.split("/")[0]) == int(v1["n"].split("/")[0]) + 1, (v1["n"], n2))
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        ok("L5 Esc closes the viewer and the grid is where it was",
           not page.evaluate("() => document.querySelector('#light').classList.contains('open')") and abs(page.evaluate(TOP) - top1) < 2, (top1, page.evaluate(TOP)))

        # -------------------------------------------------------------- L4 a photo edited on disk
        page.evaluate("() => { document.querySelector('#app-library main').scrollTop = 0; }")
        page.wait_for_timeout(600)
        filled()
        first = page.evaluate("() => window.__fw.vis()[0]")
        COLOR = """n => { const im = [...document.querySelectorAll('#grid .ph img')].find(i => (i.getAttribute('src') || '').includes('name=' + encodeURIComponent(n)));
          if (!im || !im.complete || !im.naturalWidth) return null; const c = document.createElement('canvas'); c.width = c.height = 4;
          const x = c.getContext('2d'); x.drawImage(im, 0, 0, 4, 4); return [...x.getImageData(1, 1, 1, 1).data].slice(0, 3); }"""
        page.evaluate("() => window.__fw.arm()")
        draw(ALB / first, 0, solid=(255, 0, 0))
        got = None
        for _ in range(40):
            page.wait_for_timeout(500)
            c = page.evaluate(COLOR, first)
            if c and c[0] > 200 and c[1] < 60 and c[2] < 60:
                got = c
                break
        r = page.evaluate("() => window.__fw.disarm()")
        ok("L4 a photo edited on disk shows its new thumbnail, no reload", got is not None, page.evaluate(COLOR, first))
        ok("L4 in the same tile, and no other tile was touched", r["kept"] == r["shown"], r)

        # -------------------------------------------------------------- L3 the page opened again
        page.wait_for_timeout(500)
        off = log_size()
        page.reload()
        page.wait_for_selector("#grid .ph", timeout=60000)
        page.evaluate(WATCH, LIB)
        filled()
        page.wait_for_timeout(700)
        asked = thumbs_asked(off)
        ok("L3 opened again, the first screen fills from the browser: no /bthumb request reached the server", not asked, asked[:8])

        # -------------------------------------------------------------- P1 the editor's photo sidebar
        page.goto("http://127.0.0.1:%d/editor/" % PORT)
        page.wait_for_function("() => window.plPickCountry && window.plSetGeoForTest && window.plDebug && window.loadFile", timeout=60000)
        # the sidebar shows once an article is open: a made-up one, read from memory, its save a stub (nothing on disk)
        page.evaluate("""async () => { const text = '<!doctype html><html><head><title>t</title></head><body><div class="article-body"><h2>Somewhere</h2><p>Hello there.</p></div></body></html>';
          await window.loadFile({ kind: 'file', name: 'flicker-test.html', getFile: async () => new File([text], 'flicker-test.html', { type: 'text/html' }),
            createWritable: async () => ({ write: async () => {}, close: async () => {} }) }); }""")
        page.evaluate("() => { showView('editor'); if (!document.body.classList.contains('photos-open')) sideTab('photos'); }")
        page.wait_for_function("() => window.plDebug().backupRoot !== null", timeout=30000)
        page.evaluate("a => window.plPickCountry(a)", ALBUM)
        page.wait_for_selector("#pl-grid .pl-ph", timeout=30000)
        page.evaluate(WATCH, SIDE)
        filled()
        names = page.evaluate("() => [...document.querySelectorAll('#pl-grid .pl-ph')].map(d => d.dataset.name)")
        versioned = page.evaluate("() => /[?&]v=[0-9a-f]+/.test(document.querySelector('#pl-grid .pl-ph img').src)")
        ok("P1 the sidebar's tiles use versioned addresses", versioned, page.evaluate("() => document.querySelector('#pl-grid .pl-ph img').src"))
        there = names[: (len(names) * 2) // 3]                                # two thirds of the album are "at the Spot"
        geo = {"total": len(names), "located": len(there), "noGps": len(names) - len(there), "pending": 5, "aliases": {},
               "groups": [{"city": "Town", "n": len(there), "places": [{"name": "Spot", "n": len(there)}]}],
               "photos": {n: {"place": "Spot", "city": "Town", "dto": "2026:01:01 10:%02d:00" % (i % 60)} for i, n in enumerate(there)}}
        page.evaluate("g => window.plSetGeoForTest(g)", geo)
        page.select_option("#pl-place", "Spot")
        page.wait_for_timeout(300)
        filled()
        page.evaluate("() => { document.querySelector('#pl-grid').scrollTop = 300; }")
        page.wait_for_timeout(700)
        filled()
        ptop = page.evaluate("() => document.querySelector('#pl-grid').scrollTop")
        page.evaluate("() => window.__fw.arm()")
        for _ in range(3):                                                    # what each places poll does while photos are being located
            page.evaluate("g => window.plSetGeoForTest(g)", geo)
            page.evaluate("() => { const s = document.querySelector('#pl-place'); s.value = 'Spot'; s.dispatchEvent(new Event('change')); }")
            page.wait_for_timeout(400)
        r = page.evaluate("() => window.__fw.disarm()")
        ok("P1 the place filter kept its photos (%d tiles)" % len(there), page.evaluate("() => document.querySelectorAll('#pl-grid .pl-ph').length") == min(len(there), 300))
        ok("P1 applied again, every tile on screen kept its <img> and none went blank (%d of %d)" % (r["kept"], r["shown"]),
           r["shown"] >= 4 and r["kept"] == r["shown"] and r["blankFrames"] == 0, r)
        ok("P1 and the scroll position held", ptop > 0 and abs(page.evaluate("() => document.querySelector('#pl-grid').scrollTop") - ptop) < 2,
           (ptop, page.evaluate("() => document.querySelector('#pl-grid').scrollTop")))
        page.select_option("#pl-place", "")
        page.wait_for_timeout(400)
        filled()
        ok("P1 All places puts the whole album back, pictures in place", page.evaluate("() => document.querySelectorAll('#pl-grid .pl-ph').length") == min(len(names), 300)
           and page.evaluate("() => window.__fw.blank()") == 0)

        ok("no page errors", not errors, errors)
        browser.close()
finally:
    srv.terminate()
    try:
        srv.wait(timeout=10)
    except Exception:
        srv.kill()
    log.close()

bad = [n for n, c in checks if not c]
print("\n%d checks, %d failed" % (len(checks), len(bad)))
sys.exit(1 if bad else 0)

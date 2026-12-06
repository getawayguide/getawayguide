"""Covers (tools/hero_picker.py, the editor's Covers tab) at phone and desktop widths.

Stress test 2026-11-15: at 393 px the Covers frame scrolled 59 px sideways. The 400 px photo-strip column was wider
than the window, so the stage (the hero preview and its tools) sat off screen to its right. Since 2026-11-21 it is one
column under 760 px: the stage first, the strip under it. The desktop layout is unchanged.

The picker runs on a free port from this test, with every cache and store it could write (thumbnails, album index,
picks, stars) pointed into a temp folder that is deleted at the end, and its background thumbnail warm-up switched
off. The browser answers every image with a 1 px stub and every POST itself, so no save is ever sent and no photo is
decoded. Nothing outside the temp folder is written (memory feedback_test_cleanup_never_in_real_folders). The albums are
a fixture album of a few small photos made in the temp folder, so the test runs the same with no ~/Backup at all (a fresh
clone, a cloud session) and never reads the real ones.

  C1  393 px, embedded as in the editor: no sideways scroll; the stage is on screen at full width and the strip is
      under it; the strip's hide arrow is gone
  C2  393 px: the same for the Article banner and the Article thumbnail shapes
  C3  393 px with the strip hidden on the desktop (side:heroes = 1): the strip still shows, nothing sideways
  C4  393 px standalone (not embedded), 360 px and 760 px: no sideways scroll, one column
  C5  1440 and 1024 px: the desktop layout as before: a 400 px strip on the left, the stage beside it, the hide arrow
      shown; hiding the strip still gives the stage the whole width
  C6  no page errors, and no POST was made

    python tools/test_covers_narrow.py        (screenshots to .tmp/qa/covers_narrow/)
"""
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright
# 2026-12-06 (launch test 2, M3): every browser context of this suite refuses the laptop's servers (:5002-:5004, :5009,
# :5017) unless a route of its own answered; the last check proves no request reached them (tools/editor_stub_server.py)
from editor_stub_server import laptop_guard  # noqa: E402
GUARD = laptop_guard()

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
SHOTS = ROOT / ".tmp" / "qa" / "covers_narrow"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0f01f0005000201a5f8a8a70000000049454e44ae426082")
checks = []

BOOT = r"""
import sys, pathlib
sys.path.insert(0, sys.argv[1])
tmp = pathlib.Path(sys.argv[2])
import hero_picker as hp
hp.CACHE = tmp / "cache"; hp.CACHE.mkdir(exist_ok=True)
# its stores in the scratch folder (since 2026-12-04 PICKS / STARS / THUMB_PICKS are None until a test sets them: the
# real ones come from tools/state_paths.py)
for k, name in (("PICKS", "hero_picks.json"), ("STARS", "hero_stars.json"), ("THUMB_PICKS", "thumb_picks.json"),
                ("MATCH_CACHE", "thumb_match_cache.json")):
    setattr(hp, k, tmp / name)
hp.warm = lambda folder, rows: None          # no thumbnail cutting or focus scoring in the background
# the albums: the fixture album this test made (2026-12-06, launch test 2 M2: with an empty HOME, as in a fresh clone or a
# cloud session, there is no ~/Backup and the strip waited forever). Never Kevin's real albums.
hp.BACKUP = tmp / "Backup"
hp.app.run(host="127.0.0.1", port=int(sys.argv[3]), debug=False, threaded=True)
"""


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:600]), flush=True)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait_port(port, t=40):
    end = time.time() + t
    while time.time() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def make_albums(backup):
    """a fixture album (Greece, as the real ones are named) of six flat photos, wide enough to be hero-sharp (HERO_MIN) so the
    default filter shows them: enough to fill the strip at every width"""
    from PIL import Image
    album = backup / "Greece"
    album.mkdir(parents=True)
    for i in range(6):
        Image.new("RGB", (3000, 2000), (40 * i, 120, 200 - 30 * i)).save(album / ("IMG_%04d.jpg" % (100 + i)), quality=70)


GEO = """() => { const r = e => { const b = e && e.getBoundingClientRect(); return b ? { l: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom), w: Math.round(b.width) } : null; };
  const main = document.querySelector('.main'), stage = document.querySelector('.main > .stage'), strip = document.getElementById('strip'), h = document.getElementById('side-handle');
  return { W: innerWidth, sw: document.documentElement.scrollWidth, bw: document.body.scrollWidth, mainSw: main.scrollWidth, mainCw: main.clientWidth,
    stage: r(stage), strip: r(strip), stripVis: getComputedStyle(strip).visibility, handle: h && h.getClientRects().length ? r(h) : null,
    cols: getComputedStyle(main).gridTemplateColumns, disp: getComputedStyle(main).display }; }"""


def main():
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="covers_narrow_"))
    make_albums(tmp / "Backup")
    port = free_port()
    log = open(tmp / "picker.log", "wb")              # its output, so a picker that dies at start says why (C0)
    srv = subprocess.Popen([sys.executable, "-c", BOOT, str(ROOT / "tools"), str(tmp), str(port)], cwd=str(ROOT),
                           stdout=log, stderr=subprocess.STDOUT,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)
    try:
        up = wait_port(port)
        ok("C0 the picker came up on a spare port", up, port)
        if not up:
            log.flush()
            print((tmp / "picker.log").read_text(encoding="utf-8", errors="replace")[-1500:])
            raise SystemExit("the Covers picker did not start (its last lines are above)")
        url = f"http://127.0.0.1:{port}/"
        with sync_playwright() as p:
            b = p.chromium.launch()
            errs, posts = [], []

            def page(w, h=852, embed=True, hidden=False):
                ctx = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
                ctx.add_init_script("try { localStorage.setItem('side:heroes', '%s'); } catch (e) {}" % ("1" if hidden else "0"))
                pg = ctx.new_page()
                pg.on("pageerror", lambda e: errs.append(str(e)[:300]))

                def handler(route):
                    rq = route.request
                    if rq.method != "GET":
                        posts.append(rq.url)
                        return route.fulfill(status=200, body="{}", headers={"Content-Type": "application/json"})
                    if rq.resource_type == "image":
                        return route.fulfill(status=200, body=PNG, headers={"Content-Type": "image/png"})
                    return route.fallback()             # the laptop guard next (M3)
                pg.route("**/*", handler)
                pg.goto(url + ("?embed=1" if embed else ""))
                pg.wait_for_function("document.querySelectorAll('#strip .t').length > 0 || /No photos|nothing/i.test(document.getElementById('strip').textContent)", timeout=60000)
                pg.wait_for_timeout(800)
                return ctx, pg

            def shape(pg, v):
                pg.evaluate("v => { const s = document.getElementById('shape'); s.value = v; s.dispatchEvent(new Event('change')); }", v)
                pg.wait_for_timeout(900)

            def narrow_ok(g, w):
                return g["sw"] <= w and g["bw"] <= w and g["mainSw"] <= g["mainCw"] + 1

            def one_column(g):
                return (g["stage"]["l"] >= 0 and g["stage"]["r"] <= g["W"] and g["stage"]["w"] >= g["W"] - 2
                        and g["strip"]["l"] >= 0 and g["strip"]["r"] <= g["W"] and g["strip"]["t"] >= g["stage"]["b"] - 1)

            # C1, C2: 393 embedded
            ctx, pg = page(393)
            g = pg.evaluate(GEO)
            pg.screenshot(path=str(SHOTS / "covers-393-home.png"))
            ok("C1 393 px embedded: no sideways scroll (it was 59 px)", narrow_ok(g, 393), g)
            ok("C1 393 px: the stage is on screen at full width, the strip is under it", one_column(g), g)
            ok("C1 393 px: the strip's hide arrow is gone", g["handle"] is None, g["handle"])
            for v in ("article", "thumb"):
                shape(pg, v)
                g = pg.evaluate(GEO)
                pg.screenshot(path=str(SHOTS / f"covers-393-{v}.png"))
                ok(f"C2 393 px, {v} shape: no sideways scroll, one column", narrow_ok(g, 393) and one_column(g), g)
            ctx.close()

            # C3: hidden strip remembered from the desktop
            ctx, pg = page(393, hidden=True)
            g = pg.evaluate(GEO)
            ok("C3 393 px with the strip hidden on the desktop: the strip still shows, nothing sideways",
               pg.evaluate("document.documentElement.classList.contains('strip-hidden')") and g["stripVis"] == "visible" and g["strip"]["w"] > 300 and narrow_ok(g, 393), g)
            ctx.close()

            # C4: standalone, 360, 760
            for w, embed in ((393, False), (360, True), (760, True)):
                ctx, pg = page(w, embed=embed)
                g = pg.evaluate(GEO)
                ok(f"C4 {w} px{'' if embed else ' standalone'}: no sideways scroll, one column", narrow_ok(g, w) and one_column(g), g)
                ctx.close()

            # C5: desktop unchanged
            for w in (1440, 1024):
                ctx, pg = page(w, 900)
                g = pg.evaluate(GEO)
                pg.screenshot(path=str(SHOTS / f"covers-{w}.png"))
                ok(f"C5 {w} px: the desktop layout as before (400 px strip on the left, the stage beside it, the hide arrow shown)",
                   g["disp"] == "grid" and g["cols"].startswith("400px") and g["strip"]["l"] == 0 and g["strip"]["w"] == 400
                   and g["stage"]["l"] >= 399 and g["stage"]["r"] <= w and g["handle"] is not None and narrow_ok(g, w), g)
                pg.click("#side-handle"); pg.wait_for_timeout(400)
                g2 = pg.evaluate(GEO)
                ok(f"C5 {w} px: hiding the strip gives the stage the whole width", g2["stage"]["l"] <= 1 and g2["stage"]["w"] >= w - 2 and g2["stripVis"] == "hidden", g2)
                pg.evaluate("localStorage.setItem('side:heroes', '0')")
                ctx.close()

            ok("C6 no page errors", not errs, errs[:3])
            ok("C6 no POST was made (nothing saved)", not posts, posts[:3])
            ok(*GUARD.check())
            b.close()
    finally:
        srv.kill()
        try:
            srv.wait(10)
        except Exception:                                  # noqa: BLE001
            pass
        log.close()
        shutil.rmtree(tmp, ignore_errors=True)
    n_ok = sum(1 for c in checks if c[1])
    print(f"\n{n_ok}/{len(checks)} checks passed")
    return 0 if n_ok == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())

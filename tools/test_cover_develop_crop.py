"""A cover's develop bakes its crop (Kevin, 2026-12-21: "when I develop a cover, it doesn't update the actual cover in
the 3 up view. For example in Takrouna, I am trying to edit the current cover photo and it doesn't update the mobile
version to crop out the factory").

Covers opens the article editor's develop window, crop tool and all, but the crop was never sent with the import, so the
developed copy came back as the whole photo; Covers only slides the photo per window size, so the factory stayed in.
Now heroDevelopInsert (editor.html) sends the rectangle as fractions of the photo as shown, and import_photo
(tools/photo_editor.py) cuts the developed copy to it, last. A save in Covers whose photo is not on the server answers
built: False, so its "did not build" message shows instead of a bare "Pick saved."

  K1  a crop cuts the copy to its region (the right half, "the factory", is gone) and the size follows
  K2  the crop is measured on the photo as shown: after a rotation it cuts the rotated photo
  K3  a crop with a develop: the sliders still apply, the size is the crop's
  K4  crop=None is as before: a JPEG is copied byte for byte, a developed one has the same pixels as with no crop asked
  K5  crops that are no crop (the whole frame, a sliver, text, NaN, a list) leave the copy byte for byte; one that
      runs over the edge is clamped
  K6  the recipe carries the crop (Develop again reopens the rectangle), and carries none when there was none
  K7  /api/import's two import_photo calls pass the crop; the editor's heroDevelopInsert sends it
  K8  Covers' save with a photo that is not on the server: built False and a log line naming the photo
  K9  the real editor.html in headless Chromium, opened the way Covers opens it (a 4:3 photo, so the rectangle the
      window opens with does not cover it): Use in Covers with nothing touched, or only a slider moved, sends
      crop null; a resized rectangle is sent as its fractions of the stage; a locked 1:1 crop is sent; "Original"
      sends null; a recipe's crop puts the rectangle back (Develop again) and is sent again. /api/import is played
      by the test and the photo API is tools/editor_stub_server.py's stand-in. Skipped, and said so, where
      Playwright or its Chromium is missing.
  K10 the develop button's label: a body photo opened after Covers' Develop says Insert, also once its angle moves (the
      label without the angle, kept in data-base, held Use in Covers); Covers' Develop after it says Use in Covers

Everything is written under a temp folder that is deleted at the end; the picks store is pointed there too.

    python tools/test_cover_develop_crop.py
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ["PHOTO_EDITOR_NO_WORKER"] = "1"      # a test instance: no workers, the tracked source list is not rewritten
os.environ["COVERS_NO_WARM"] = "1"
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
from PIL import Image  # noqa: E402

PASS, FAIL = [], []
RED, BLUE = (200, 30, 30), (30, 30, 200)


def ok(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  ok    " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(extra)[:600]))


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def near(px, color, tol=40):
    return all(abs(a - b) <= tol for a, b in zip(px[:3], color))


def corners(p):
    """size and the four corner colors (8 px in from each edge, clear of the JPEG's edge blur)"""
    with Image.open(p) as im:
        im = im.convert("RGB")
        w, h = im.size
        return (w, h), [im.getpixel(xy) for xy in ((8, 8), (w - 9, 8), (8, h - 9), (w - 9, h - 9))]


OPEN = """async ([text, name]) => { folderHandle = null; window.__disk = text;
  await window.loadFile({ kind: 'file', name, getFile: async () => new File([window.__disk], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async h => { window.__disk = h; }, close: async () => {} }) }); }"""
PAGE = ('<!doctype html><html><head><title>T</title><link rel="canonical" href="https://example.invalid/zz-test/t.html"></head>'
        '<body><div class="article-body"><h2>Town</h2><p>Words.</p></div></body></html>')
GEO = """() => { const r = document.getElementById('crop-rect').style, s = document.getElementById('crop-stage').getBoundingClientRect();
  return { x: parseFloat(r.left) / s.width, y: parseFloat(r.top) / s.height, w: parseFloat(r.width) / s.width, h: parseFloat(r.height) / s.height }; }"""
CHIP = "t => [...document.querySelectorAll('#crop-aspects .chip')].find(c => c.textContent === t).click()"


def browser_checks():
    import io
    import re
    os.environ.setdefault("EDITOR_STUB_API", "1")          # the stand-in photo API, never the laptop's live server
    try:
        from playwright.sync_api import sync_playwright
        from editor_stub_server import photo_api, laptop_guard
    except Exception as e:
        print("  skip  K9 the editor in a browser: Playwright is not here (%s)" % str(e)[:80])
        return
    photo = photo_api()
    guard = laptop_guard(photo)
    buf = io.BytesIO()
    Image.new("RGB", (1600, 1200), (150, 170, 190)).save(buf, "JPEG", quality=70)
    jpg, bodies, errs = buf.getvalue(), [], []
    same = lambda a, b: bool(a) and bool(b) and all(abs(a[k] - b[k]) < .003 for k in "xywh")   # noqa: E731
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            print("  skip  K9 the editor in a browser: Chromium did not start (%s)" % str(e)[:80])
            return
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("dialog", lambda d: d.dismiss())
        if photo.url("http://127.0.0.1:5003/") != "http://127.0.0.1:5003/":
            pg.route(re.compile(r"^http://127\.0\.0\.1:5003/.*"), lambda r: r.continue_(url=photo.url(r.request.url)))
        pg.route(re.compile(r".*/(thumb|api/planes)\?.*"), lambda r: r.fulfill(body=jpg, content_type="image/jpeg", headers={"Access-Control-Allow-Origin": "*"}))
        pg.route("**/api/photo_meta*", lambda r: r.fulfill(json={"ok": True, "orient": "landscape", "w": 1600, "h": 1200, "width": 1600, "height": 1200, "hasOriginal": True}))

        def played(r):
            bodies.append(json.loads(r.request.post_data or "{}"))
            r.fulfill(json={"ok": True, "src": "Images/Testland/Town/IMG_7150-3.jpg", "w": 800, "h": 600})
        pg.route("**/api/import", played)
        pg.goto((HERE.parent / "editor.html").as_uri() + "#editor")
        pg.wait_for_timeout(1500)
        pg.evaluate(OPEN, [PAGE, "t.html"])
        pg.wait_for_timeout(1500)
        pho = {"root": 5, "path": "Testland/IMG_7150.jpg", "name": "IMG_7150.jpg"}

        def open_():
            pg.evaluate("ph => window.openCropForPhoto(ph, { where: 'hero', el: null, hero: true, thumb: false })", pho)
            pg.wait_for_selector("#crop-backdrop.open", timeout=60000)
            pg.wait_for_function("document.getElementById('crop-rect').style.width", timeout=30000)
            pg.wait_for_timeout(1200)
            pg.evaluate("document.getElementById('crop-country').value = 'Testland'")

        def go():
            n = len(bodies)
            pg.click("#crop-go")
            pg.wait_for_timeout(900)
            pg.evaluate("window.showView && showView('editor')")
            pg.wait_for_timeout(300)
            return bodies[n] if len(bodies) > n else {"crop": "no /api/import was sent"}

        open_()
        g = pg.evaluate(GEO)
        ok("K9 the window opens with a rectangle that does not cover the 4:3 photo", g["h"] < .95 and g["w"] > .99, g)
        bd = go()
        ok("K9 Use in Covers with nothing touched: crop is sent as null (the whole photo, as before)", "crop" in bd and bd["crop"] is None, bd.get("crop"))
        open_()
        pg.evaluate("() => { const i = document.querySelector('#dev-sliders input[type=range]'); i.value = +i.max * .5; i.dispatchEvent(new Event('input', { bubbles: true })); }")
        bd = go()
        ok("K9 only a slider moved: the develop goes, crop null", any(bd.get("dev", {}).values()) and "crop" in bd and bd["crop"] is None, (bd.get("crop"), bd.get("dev")))
        open_()
        hb = pg.locator('#crop-rect .crop-h[data-h="se"]').bounding_box()
        pg.mouse.move(hb["x"] + hb["width"] / 2, hb["y"] + hb["height"] / 2)
        pg.mouse.down()
        pg.mouse.move(hb["x"] - 300, hb["y"] - 100, steps=5)
        pg.mouse.up()
        g, bd = pg.evaluate(GEO), go()
        ok("K9 a resized rectangle is sent as its fractions of the photo shown", same(bd.get("crop"), g) and g["w"] < .8, (bd.get("crop"), g))
        open_()
        pg.evaluate(CHIP, "1:1")
        box = pg.locator("#crop-rect").bounding_box()
        pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        pg.mouse.down()
        pg.mouse.move(box["x"] - 500, box["y"] + box["height"] / 2, steps=5)
        pg.mouse.up()
        pg.click("#crop-lock")
        pg.wait_for_timeout(500)
        bd = go()
        ok("K9 a 1:1 crop slid to the left edge and locked is sent (x 0, w 0.75, full height)", same(bd.get("crop"), {"x": 0, "y": 0, "w": .75, "h": 1}), bd.get("crop"))
        open_()
        pg.evaluate(CHIP, "16:9")
        pg.evaluate(CHIP, "Original")
        bd = go()
        ok('K9 "Original" sends crop null', "crop" in bd and bd["crop"] is None, bd.get("crop"))
        want = {"x": .1, "y": .2, "w": .5, "h": .6}
        pg.evaluate("([ph, crop]) => { window.__recipeFor = { path: ph.path, recipe: { v: 1, dev: {}, masks: [], erases: [], crop } }; }", [pho, want])
        open_()
        g, bd = pg.evaluate(GEO), go()
        ok("K9 Develop again: the recipe's crop puts the rectangle back, and it is sent again", same(g, want) and same(bd.get("crop"), want), (g, bd.get("crop")))
        # K10 (2026-12-21, Kevin: "sometimes the photo button in the developer says 'use in covers' when it isn't a cover,
        # but a body photo"): goLabel() kept Covers' label in data-base, so a body photo's button read Use in Covers as soon
        # as its angle moved
        ANG = "v => { const a = document.getElementById('crop-angle'); a.value = v; a.dispatchEvent(new Event('input', { bubbles: true })); }"
        LBL = "document.getElementById('crop-go').textContent"
        open_()
        pg.evaluate(ANG, 2)
        hero_lbl = pg.evaluate(LBL)
        body = {"root": 5, "path": "Testland/IMG_7018.jpg", "name": "IMG_7018.jpg"}
        pg.evaluate("ph => window.openCropForPhoto(ph, { where: 'end', el: null })", body)
        pg.wait_for_function("document.getElementById('crop-go').textContent.indexOf('Covers') < 0", timeout=30000)
        pg.wait_for_timeout(1200)
        pg.evaluate(ANG, 3)
        body_lbl = pg.evaluate(LBL)
        ok("K10 a body photo opened after Covers' Develop: the button says Insert, also once its angle moves",
           hero_lbl.startswith("Use in Covers") and body_lbl.startswith("Insert") and "Covers" not in body_lbl, (hero_lbl, body_lbl))
        pg.evaluate("ph => window.openCropForPhoto(ph, { where: 'hero', el: null, hero: true, thumb: false })", pho)
        pg.wait_for_function("document.getElementById('crop-go').textContent.indexOf('Covers') >= 0", timeout=30000)
        pg.wait_for_timeout(1200)
        pg.evaluate(ANG, 1)
        ok("K10 ...and Covers' Develop after it says Use in Covers again", pg.evaluate(LBL).startswith("Use in Covers"), pg.evaluate(LBL))
        ok("K9 no page errors", not errs, errs[:3])
        b.close()
    name, good, info = guard.check()
    ok("K9 " + name, good, info)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="cover_crop_"))
    try:
        import photo_editor as pe
        src = tmp / "lib" / "IMG_7150.jpg"            # 1200x800: the left half red (the village), the right half blue (the factory)
        src.parent.mkdir(parents=True)
        im = Image.new("RGB", (1200, 800), RED)
        im.paste(BLUE, (600, 0, 1200, 800))
        im.save(src, "JPEG", quality=95)
        cdir = tmp / "Images" / "Testland"
        imp = lambda **kw: pe.import_photo(src, cdir, "Town", **kw)       # noqa: E731

        # ---- K1
        try:
            d = imp(crop={"x": 0, "y": 0.1, "w": 0.5, "h": 0.8})
            size, cs = corners(d)
            ok("K1 a crop cuts the copy to its region: 600x640, the blue half gone", size == (600, 640) and all(near(c, RED) for c in cs), (size, cs))
            d = imp(crop={"x": 0.75, "y": 0.5, "w": 0.25, "h": 0.5})
            size, cs = corners(d)
            ok("K1 a crop at the far corner: 300x400, all of it blue", size == (300, 400) and all(near(c, BLUE) for c in cs), (size, cs))
        except TypeError as e:
            ok("K1 import_photo takes a crop", False, e)

        # ---- K2: rot=90 is counter-clockwise, so the shown photo is 800x1200 with the blue (right) half on top
        try:
            d = imp(rot=90, crop={"x": 0, "y": 0.5, "w": 1, "h": 0.5})
            size, cs = corners(d)
            ok("K2 after a rotation the crop cuts the photo as shown (its bottom half: 800x600, red)",
               size == (800, 600) and all(near(c, RED) for c in cs), (size, cs))
        except TypeError as e:
            ok("K2 import_photo takes a crop with a rotation", False, e)

        # ---- K3
        try:
            d = imp(dev={"exposure": 0.6}, crop={"x": 0, "y": 0, "w": 0.5, "h": 1})
            size, cs = corners(d)
            whole = imp(dev={"exposure": 0.6})
            wsize, wcs = corners(whole)
            ok("K3 a develop with a crop: the crop's size, the developed color", size == (600, 800) and wsize == (1200, 800)
               and all(abs(a - b) <= 3 for a, b in zip(cs[0], wcs[0])) and cs[0] != RED, (size, cs, wsize, wcs))
        except TypeError as e:
            ok("K3 import_photo takes a crop with a develop", False, e)

        # ---- K4
        plain = pe.import_photo(src, cdir, "Town")
        ok("K4 no crop asked: a JPEG is copied byte for byte", sha(plain) == sha(src))
        try:
            d = imp(crop=None)
            ok("K4 crop=None: byte for byte too", sha(d) == sha(src))
            a, b = imp(dev={"contrast": 0.3}, crop=None), pe.import_photo(src, cdir, "Town", dev={"contrast": 0.3})
            with Image.open(a) as ia, Image.open(b) as ib:
                ok("K4 crop=None with a develop: the same pixels as with no crop asked", ia.size == ib.size == (1200, 800) and ia.tobytes() == ib.tobytes())
        except TypeError as e:
            ok("K4 import_photo takes crop=None", False, e)

        # ---- K5
        bad = [{"x": 0, "y": 0, "w": 1, "h": 1}, {"x": 0.001, "y": 0.002, "w": 0.998, "h": 0.997}, {"x": 0.2, "y": 0.2, "w": 0.01, "h": 0.5},
               {"x": 0.2, "y": 0.2, "w": 0.5, "h": 0.04}, "0,0,0.5,0.5", {"x": "a", "y": 0, "w": 0.5, "h": 0.5}, {"x": 0, "y": 0, "w": 0.5},
               {"x": float("nan"), "y": 0, "w": 0.5, "h": 0.5}, [0, 0, 0.5, 0.5], 7, {}, {"x": 1.2, "y": 0, "w": 0.5, "h": 0.5}]
        try:
            left = [c for c in bad if sha(imp(crop=c)) != sha(src)]
            ok("K5 a whole-frame, sliver or unreadable crop leaves the copy byte for byte", not left, left)
            ok("K5 _crop_frac answers None for each of them", all(pe._crop_frac(c) is None for c in bad), [c for c in bad if pe._crop_frac(c) is not None])
            d = imp(crop={"x": 0.5, "y": -0.2, "w": 0.9, "h": 0.7})       # over the right edge and above the top: x .5-1, y 0-.7
            size, cs = corners(d)
            ok("K5 a crop over the edge is clamped to the photo (600x560, blue)", size == (600, 560) and all(near(c, BLUE) for c in cs), (size, cs))
            ok("K5 a crop only as wide as the photo, but shorter, is a crop", pe._crop_frac({"x": 0, "y": 0.2, "w": 1, "h": 0.6}) == (0.0, 0.2, 1.0, 0.6))
        except (TypeError, AttributeError) as e:
            ok("K5 crops are validated", False, e)

        # ---- K6
        d0 = {"root": 0, "path": "Testland/IMG_7150.jpg", "dev": {}, "masks": []}
        r1 = pe.recipe_for(dict(d0, crop={"x": 0, "y": 0.1, "w": 0.5, "h": 0.8}))
        ok("K6 the recipe carries the crop", r1.get("crop") == {"x": 0.0, "y": 0.1, "w": 0.5, "h": 0.8}, r1)
        ok("K6 no crop, or a whole-frame one: the recipe has no crop key", "crop" not in pe.recipe_for(d0)
           and "crop" not in pe.recipe_for(dict(d0, crop=None)) and "crop" not in pe.recipe_for(dict(d0, crop={"x": 0, "y": 0, "w": 1, "h": 1})))
        try:
            d = imp(crop=r1.get("crop"), recipe=r1)
            ok("K6 the cropped copy can be read back with its recipe and crop", (pe.read_recipe(d) or {}).get("crop") == r1.get("crop"), pe.read_recipe(d))
        except TypeError as e:
            ok("K6 the cropped copy carries its recipe", False, e)

        # ---- K7: the wiring, read from the sources
        py = (HERE / "photo_editor.py").read_text(encoding="utf-8")
        run = py[py.index("erased_src = ERASED /"):py.index("if from_upload:")]
        ok("K7 /api/import passes the crop on both import_photo calls", run.count("import_photo(") == 2 and run.count('crop=d.get("crop")') == 2, run[-700:])
        ed = (HERE.parent / "editor.html").read_text(encoding="utf-8")
        fn = ed[ed.index("async function heroDevelopInsert("):ed.index("async function performInsert(")]
        ok("K7 the editor's heroDevelopInsert sends the crop", "crop: heroCropFrac()" in fn and "function heroCropFrac()" in ed)

        # /api/import's own run, its folders pointed into the temp folder: the answer's w/h are the cropped copy's, which
        # is what Covers' stage takes its shape from (hero-developed: w, h)
        keep = {k: getattr(pe, k) for k in ("ROOT", "IMAGES", "BACKUP", "SOURCES")}
        try:
            pe.ROOT, pe.IMAGES, pe.BACKUP = tmp, tmp / "Images", tmp / "lib"
            pe.SOURCES = [{"label": "Lib", "path": str(tmp / "lib")}]
            body = {"root": 0, "path": "IMG_7150.jpg", "country": "Testland", "city": "Town", "dev": {}, "masks": [],
                    "crop": {"x": 0, "y": 0.25, "w": 0.5, "h": 0.5}, "recipe": {"erases": []}}
            out, code = pe._import_run(body)
            ok("K7 /api/import with a crop answers the cropped size (600x400, portrait-or-not from it)",
               code == 200 and (out.get("w"), out.get("h")) == (600, 400) and out.get("orient") == "landscape", out)
            ok("K7 ...and the copy's recipe holds the crop", (pe.read_recipe(tmp / out["src"]) or {}).get("crop") == {"x": 0.0, "y": 0.25, "w": 0.5, "h": 0.5})
            out, code = pe._import_run(dict(body, crop=None))
            ok("K7 /api/import with crop null answers the whole photo", code == 200 and (out.get("w"), out.get("h")) == (1200, 800), out)
        finally:
            for k, v in keep.items():
                setattr(pe, k, v)

        # ---- K8: Covers' save, in this process, its stores and its site in the temp folder
        import hero_picker as hp
        hp.PICKS = tmp / "hero_picks.json"
        hp.SITE, hp.BACKUP = tmp / "site", tmp / "Backup"
        (hp.SITE / "Images" / "web" / "Testland").mkdir(parents=True)
        (hp.BACKUP / "Testland").mkdir(parents=True)
        ran = []
        hp._refit = lambda *a, **k: ran.append(a)
        cl = hp.app.test_client()
        body = {"country": "Testland", "path": "site:Images/Testland/Town/IMG_7150-3.jpg", "article": "Drafts/Upcoming/testland/town.html", "slug": "town"}
        r = cl.post("/save", json=body).get_json()
        ok("K8 a developed copy that is not on the server: the pick is saved, built is False",
           r.get("ok") is True and r.get("built") is False, r)
        ok("K8 ...and the log names the photo", "IMG_7150-3.jpg" in (r.get("log") or "") and "not built" in (r.get("log") or ""), r)
        r = cl.post("/save", json=dict(body, path="Testland/IMG_0001.jpg")).get_json()
        ok("K8 the same for an album photo that is gone", r.get("built") is False and "IMG_0001.jpg" in (r.get("log") or ""), r)
        ok("K8 the pick itself was stored, and nothing was built or fitted",
           json.loads(hp.PICKS.read_text(encoding="utf-8"))[body["article"]]["path"] == "Testland/IMG_0001.jpg" and not ran
           and not list((hp.SITE / "Images" / "web" / "Testland").iterdir()))
        r = cl.post("/save", json={"country": "Testland", "path": "Testland/IMG_0001.jpg"}).get_json()
        ok("K8 a pick with no article open builds nothing and says nothing of a build, as before", r.get("ok") is True and "built" not in r, r)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    browser_checks()
    print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())

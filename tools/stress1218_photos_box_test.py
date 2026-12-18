#!/usr/bin/env python3
"""Stress 2026-12-18: the cloud photo pipeline, the BOX's half, run for real on synthetic photos.

    python3 tools/stress1218_photos_box_test.py [--keep]

What runs: get apps' box/box_app.py (the editor box's server) around this checkout's UNMODIFIED tools/photo_editor.py, on a
SCRATCH copy of the site (STRESS_DIR/root, default /home/user/stress-photo/root: `git ls-files` minus Images/, plus a scratch
Images/ and Drafts/), a scratch HOME, port 5713. Photos are generated here (PIL), with fake Exif GPS, never Kevin's.
Nothing is written outside STRESS_DIR. One accommodation: the scratch copy of fit_image_tiers.py reads its port from
PHOTO_EDITOR_PORT (the tool hard-codes 5003, which another run may hold).

The flow is the cloud editor's: POST /api/import (a photo placed), POST /api/box/sync (the Worker brings the autosaved draft
with the raw <img>), the box's AUTOQ queues it, 75 s later the compress queue cuts the tiers and swaps the markup, and
GET /api/box/changed + /api/box/file is what the Worker carries back to D1.

  I   import: names (-2/-3, spaces, accents, %, upper-case, PNG, HEIC, long, tier-like), what -2 holds, the straighten record
  S   the swap: every raw <img> becomes a <picture>; alt, crop and captions kept; every file the markup names exists, is the
      right photo, has its declared width and carries no Exif
  E   edits before the tiers exist (re-crop, delete, text): the final page is the edit, swapped; nothing comes back
  R   a text sync landing while the tiers are being cut: no edit lost, the page is still swapped in the end
  C   a crash's leftovers (0-byte and truncated tier files): never left in a page as a photo
  T   run twice: the second run changes nothing

Exit 1 when a check fails. The checks marked BUG are findings of the 12-18 stress run: they assert the wanted behaviour.
"""
import hashlib, io, json, os, random, re, shutil, subprocess, sys, time, urllib.error, urllib.request, warnings
from pathlib import Path
from urllib.parse import unquote

warnings.simplefilter("ignore")
from PIL import Image, ImageDraw, ImageOps

SITE_SRC = Path(__file__).resolve().parent.parent
BASE_DIR = Path(os.environ.get("STRESS_DIR") or "/home/user/stress-photo")
ROOT = BASE_DIR / "root"
HOME = BASE_DIR / "home"
APP = Path(os.environ.get("BOX_APP") or BASE_DIR / "get-apps" / "box" / "box_app.py")
FIX = BASE_DIR / "fixtures"
KEY = "k" * 40
PORT = int(os.environ.get("STRESS_PORT") or 5713)
URL = "http://127.0.0.1:%d" % PORT
RESULTS = []


def ok(name, cond, extra=None, bug=False):
    RESULTS.append((name, bool(cond), bug))
    print("  %s  %s%s" % ("ok   " if cond else "FAIL ", name, "" if cond else "   " + json.dumps(extra, default=str)[:900]), flush=True)


# ------------------------------------------------------------------ the scratch site
def setup():
    if not (ROOT / "tools" / "photo_editor.py").is_file():
        ROOT.mkdir(parents=True, exist_ok=True)
        files = subprocess.run(["git", "ls-files", "-z"], cwd=SITE_SRC, capture_output=True).stdout.split(b"\0")
        for f in files:
            f = f.decode()
            if not f or f.startswith("Images/") or not (SITE_SRC / f).is_file():
                continue
            (ROOT / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SITE_SRC / f, ROOT / f)
        p = ROOT / "tools" / "fit_image_tiers.py"
        s = p.read_text(encoding="utf-8")
        p.write_text(s.replace('SITE = "http://127.0.0.1:5003/site/"',
                               'SITE = "http://127.0.0.1:%s/site/" % (__import__("os").environ.get("PHOTO_EDITOR_PORT") or "5003")   # stress harness only'), encoding="utf-8")
    for d in ("Images/web", "Drafts/_state", "Drafts/Upcoming/testland", ".tmp/photo_editor/uploads"):
        (ROOT / d).mkdir(parents=True, exist_ok=True)
    (HOME / "Backup" / "_meta").mkdir(parents=True, exist_ok=True)
    (BASE_DIR / "boxlog").mkdir(exist_ok=True)
    FIX.mkdir(exist_ok=True)
    sys.path.insert(0, str(ROOT / "tools"))
    import state_paths as sp                                  # as box-entry.sh: the drafts position, every store's folder
    (ROOT / "Drafts" / "_state" / sp.MARKER).write_text(json.dumps({"made": "stress", "by": "stress harness", "layout": sp.LAYOUT}, indent=1) + "\n")
    for sub in set(sp.LAYOUT.values()):
        (ROOT / "Drafts" / "_state" / sub).mkdir(parents=True, exist_ok=True)


def wipe():
    """a clean slate inside the scratch folders only (never a real Images/: these paths are under STRESS_DIR by construction)"""
    assert str(ROOT).startswith(str(BASE_DIR)) and "stress" in str(BASE_DIR)
    for d in (ROOT / "Images" / "Testland", ROOT / "Images" / "web" / "Testland", ROOT / "Drafts" / "Upcoming" / "testland",
              ROOT / ".tmp" / "box_base", HOME / "Backup" / "Testland (2026)"):
        shutil.rmtree(d, ignore_errors=True)
    for f in (HOME / "Backup" / "_meta" / "compress_queue.json", ROOT / "Drafts" / "_state" / "photos" / "straighten.json"):
        f.unlink(missing_ok=True)
    (ROOT / "Drafts" / "Upcoming" / "testland").mkdir(parents=True, exist_ok=True)


def start():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("EDITOR_", "BLOG_STATE", "BOX_"))}
    env.update(HOME=str(HOME), USERPROFILE=str(HOME), BLOG_STATE="drafts", PYTHONIOENCODING="utf-8", BOX_ROOT=str(ROOT), BOX_STORAGE="local",
               BOX_LOG=str(BASE_DIR / "boxlog"), BOX_LISTEN="127.0.0.1", QUEUE_TAB_READONLY="1", PHOTO_EDITOR_PORT=str(PORT),
               EDITOR_BOX_KEY=KEY, BOX_COVERS_PORT="5714", BOX_MAPS_PORT="5715", BOX_CACHE="0")
    env.setdefault("PYTHONUSERBASE", __import__("site").getuserbase())
    (ROOT / "tools" / "photo_editor_sources.json").write_text(json.dumps([
        {"label": "Images/ (repo archive)", "path": str(ROOT / "Images")}, {"label": "Backup (blog picks)", "path": str(HOME / "Backup")},
        {"label": "Uploaded photos", "path": str(ROOT / ".tmp/photo_editor/uploads")}]))
    log = open(BASE_DIR / "boxlog" / "box.log", "ab")
    p = subprocess.Popen([sys.executable, "-u", str(APP)], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(240):
        try:
            if call("GET", "/api/box/health")[0] == 200:
                return p
        except Exception:
            pass
        if p.poll() is not None:
            raise SystemExit("the box died at start: see %s" % (BASE_DIR / "boxlog" / "box.log"))
        time.sleep(0.5)
    raise SystemExit("the box did not start")


def call(method, path, body=None, timeout=180, raw=False):
    h = {"X-Box-Key": KEY}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(URL + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            st, b = r.status, r.read()
    except urllib.error.HTTPError as e:
        st, b = e.code, e.read()
    if raw:
        return st, b
    try:
        return st, json.loads(b)
    except ValueError:
        return st, b


# ------------------------------------------------------------------ synthetic photos (fake Exif GPS)
def make(path, w=3000, h=2000, seed=1, orientation=None, fmt="JPEG"):
    r = random.Random(seed)
    im = Image.new("RGB", (w, h), (r.randrange(256), r.randrange(256), r.randrange(256)))
    d = ImageDraw.Draw(im)
    for _ in range(40):
        x, y = r.randrange(w), r.randrange(h)
        d.rectangle([x, y, x + r.randrange(50, 400), y + r.randrange(50, 400)], fill=(r.randrange(256), r.randrange(256), r.randrange(256)))
    d.rectangle([0, 0, w, h // 20], fill=(255, 255, 255))            # a white bar along the top: a wrong rotation shows
    ex = Image.Exif()
    ex[0x010F] = "FakeCam"
    if orientation:
        ex[0x0112] = orientation
    ex[0x8825] = {1: "N", 2: (33.0, 48.0, 27.36), 3: "E", 4: (10.0, 51.0, 28.08)}
    if fmt == "JPEG":
        im.save(path, "JPEG", quality=92, exif=ex.tobytes())
    else:
        im.save(path, fmt, exif=ex.tobytes())


def exif_of(p):
    im = Image.open(p)
    ex = im.getexif()
    try:
        gps = dict(ex.get_ifd(0x8825))
    except Exception:
        gps = {}
    return dict(ex), gps


def sig(im, n=8):
    return list(ImageOps.exif_transpose(im).convert("RGB").resize((n, n), Image.BILINEAR).getdata())


def dist(a, b):
    return sum(abs(x - y) for p, q in zip(a, b) for x, y in zip(p, q)) / (len(a) * 3)


# ------------------------------------------------------------------ pages shaped like the editor's (djerba.html, 2026-12-18)
HEAD = ('<!DOCTYPE html>\n<html lang="en"><head>\n<meta charset="UTF-8">\n<meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        '<title>Stress page</title>\n<link rel="stylesheet" href="../../../styles.css">\n</head>\n<body>\n<div class="page active fade-in" id="page-article-stress">\n'
        '  <div class="article-body" style="max-width:825px;margin:0 auto;padding:1.5rem 3rem 6rem">\n')
TAIL = "  </div>\n</div>\n</body></html>\n"
CAP = ('    <div class="img-caption" style="width:79%;margin:-1rem auto 1.75rem;text-align:center;font-family:Hanken Grotesk,sans-serif;'
       'font-size:.85rem;font-style:italic;color:rgba(28,40,33,.55)">{}</div>\n')
src = lambda rel: "../../../" + rel.replace(" ", "%20")           # editor.html placeImported: only spaces are encoded


def cropped(rel, alt, pos="51.6% 100%", scale="1.125"):
    return ('<span style="display:block;position:relative;overflow:hidden;width:100%;aspect-ratio:2/3;border-radius:2px"><img src="{s}" alt="{a}" '
            'style="position: absolute; top: 0px; left: 0px; width: 100%; height: 100%; object-fit: cover; object-position: {p}; transform: scale({z}); '
            'transform-origin: {p};"></span>').format(s=src(rel), a=alt, p=pos, z=scale)


def pair(a, b, cap):
    return '    <div class="img-pair">\n    ' + a + "\n    " + b + "\n  </div>\n" + CAP.format(cap)


def landscape(rel, alt, cap, pos="50% 24.7%"):
    return ('    <div class="img-landscape"><img src="{s}" alt="{a}" style="position: absolute; top: 0px; left: 0px; width: 100%; height: 100%; '
            'object-fit: cover; object-position: {p};"></div>\n').format(s=src(rel), a=alt, p=pos) + CAP.format(cap)


para = lambda t: "    <p>" + t + "</p>\n"
build = lambda blocks: HEAD + "".join(blocks) + TAIL
sha = lambda t: hashlib.sha256(t.encode()).hexdigest()


def urls_of(tag):
    out = []
    for m in re.finditer(r'\b(?:src|srcset)="([^"]*)"', tag):
        for part in m.group(1).split(","):
            part = part.strip()
            u = part.rsplit(" ", 1)[0] if re.search(r"\s\d+w$|\s[\d.]+x$", part) else part
            if "Images/" in u:
                out.append((u, part.rsplit(" ", 1)[1] if u != part else None))
    return out


def photos_of(html):
    """[(alt, 'picture' | 'img', tag)] for the body's photos, in order"""
    body = html[html.find('class="article-body"'):]
    out = []
    for tag in re.findall(r"<picture\b.*?</picture>|<img\b[^>]*>", body, re.S):
        if "Images/" not in tag:
            continue
        alt = re.search(r'alt="([^"]*)"', re.search(r"<img\b[^>]*>", tag).group(0))
        out.append((alt.group(1) if alt else "", "picture" if tag.startswith("<picture") else "img", tag))
    return out


def audit(html, alt_to_orig):
    """every file the page names: there, readable, no Exif, the declared width, and the pixels of the photo its alt says"""
    probs = []
    sigs = {a: (sig(Image.open(ROOT / o)), (lambda t: t.width / t.height)(ImageOps.exif_transpose(Image.open(ROOT / o)))) for a, o in alt_to_orig.items()}
    for alt, kind, tag in photos_of(html):
        if kind != "picture":
            probs.append(("not-a-picture", alt, tag[:120]))
        for u, label in urls_of(tag):
            p = ROOT / unquote(u).replace("../../../", "")
            if "Images/web/" not in u:
                probs.append(("still-the-original", alt, u))
                continue
            if not p.is_file():
                probs.append(("missing-file", alt, u))
                continue
            try:
                im = Image.open(p)
                im.load()
            except Exception as e:
                probs.append(("unreadable-file", alt, u, str(e)[:60]))
                continue
            ex, gps = exif_of(p)
            if ex or gps:
                probs.append(("exif-in-a-tier", alt, u, sorted(ex)))
            if label and label.endswith("w") and im.width != int(label[:-1]):
                probs.append(("width-label", alt, u, label, im.width))
            if alt in sigs:
                s0, ar = sigs[alt]
                if dist(sig(im), s0) > 12 or abs(im.width / im.height - ar) > 0.06:
                    probs.append(("wrong-photo", alt, u, "color distance %.1f, aspect %.2f, the photo's %.2f" % (dist(sig(im), s0), im.width / im.height, ar)))
    return probs


def kept(before, after):
    """alt, the crop style and the captions of `before` are all in `after`"""
    lost = []
    for m in re.finditer(r'<img src="[^"]*" alt="([^"]*)" style="([^"]*)"', before):
        mm = re.search(r'<img\b[^>]*alt="%s"[^>]*>' % re.escape(m.group(1)), after)
        if not mm:
            lost.append(("photo gone", m.group(1)))
        elif 'style="%s"' % m.group(2) not in mm.group(0):
            lost.append(("crop changed", m.group(1)))
    for cap in re.findall(r'img-caption"[^>]*>([^<]*)<', before):
        if cap not in after:
            lost.append(("caption gone", cap))
    for t in re.findall(r"<p>([^<]*)</p>", before):
        if t not in after:
            lost.append(("text gone", t))
    return lost


def sync(rel, text, by="phone"):
    return call("POST", "/api/box/sync", {"files": [{"rel": rel, "text": text, "sha": sha(text), "by": by}]})


def box_text(rel):
    st, b = call("GET", "/api/box/file?rel=" + urllib.request.quote(rel, safe=""), raw=True)
    return b.decode("utf-8") if st == 200 else None


def jobs():
    j = call("GET", "/api/jobs")[1]
    return {x.get("id", "")[len("compress:"):]: x.get("status") for x in (j.get("jobs") or []) if str(x.get("id", "")).startswith("compress:")}


def wait_done(rels, limit=900, on_running=None):
    """until none of rels is queued or running; on_running(rel) is called once when rel starts"""
    t0, fired, seen = time.time(), set(), None
    while time.time() - t0 < limit:
        js = jobs()
        cur = {r: js.get(r) for r in rels if js.get(r)}
        if cur != seen:
            print("      %4ds %s" % (time.time() - t0, {k.rsplit("/", 1)[-1]: v for k, v in cur.items()} or "idle"), flush=True)
            seen = cur
        for r, st in cur.items():
            if st == "running" and on_running and r not in fired:
                fired.add(r)
                on_running(r)
        if not cur:
            return True
        # a page the queue gave up on (three failed tries) stays listed as "queued" for ever: not worth waiting for
        try:
            q = json.loads((HOME / "Backup" / "_meta" / "compress_queue.json").read_text())
        except (OSError, ValueError):
            q = {}
        if all((q.get(r) or {}).get("tries", 0) >= 3 for r in cur):
            return False
        time.sleep(1)
    return False


def main():
    setup()
    wipe()
    alb = HOME / "Backup" / "Testland (2026)"
    alb.mkdir(parents=True)
    photos = {"a": ("IMG_0001.jpg", {}), "rot": ("IMG_0002.jpg", {"orientation": 6}), "uni": ("Café Été 01.jpg", {}),
              "p1234": ("IMG_1234.jpg", {}), "p1234_2x": ("IMG_1234-2x.jpg", {"w": 2000, "h": 3000}), "w100": ("x-100w.jpg", {}),
              "x": ("x.jpg", {"w": 2000, "h": 3000}), "mob": ("pic-mob.jpg", {}), "pic": ("pic.jpg", {"w": 2000, "h": 3000}),
              "upper": ("UPPER.JPG", {}), "png": ("shot.png", {"fmt": "PNG", "w": 1600, "h": 1200}), "long": ("L" + "o" * 110 + "ng.jpg", {}),
              "pct": ("100% done & more #1.jpg", {}), "sp": ("CoZi 3.jpg", {}), "e1": ("E_0001.jpg", {}), "e2": ("E_0002.jpg", {}), "e3": ("E_0003.jpg", {}),
              "c1": ("C_0001.jpg", {}), "c2": ("C_0002.jpg", {})}
    for i in range(8):
        photos["r%d" % i] = ("R_%04d.jpg" % i, {})
    for n, (k, (name, kw)) in enumerate(photos.items()):
        make(alb / name, seed=n + 1, **kw)
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
        make(alb / "_t.jpg", seed=99)
        im = Image.open(alb / "_t.jpg")
        im.save(alb / "IMG_0003.HEIC", exif=im.info.get("exif"))
        (alb / "_t.jpg").unlink()
        photos["heic"] = ("IMG_0003.HEIC", {})
    except Exception as e:
        print("  (no HEIC writer here: %s)" % e)

    box = start()
    try:
        # ---------------------------------------------------------------- I. import
        print("I. import")
        S = {}

        def imp(k, **extra):
            body = dict(root=1, path="Testland (2026)/" + photos[k][0], country="testland", city="Testville", cid="i" + hashlib.md5((k + repr(time.time())).encode()).hexdigest()[:10])
            body.update(extra)
            st, j = call("POST", "/api/import", body)
            return j["src"] if st == 200 and isinstance(j, dict) and j.get("ok") else "FAILED %s %s" % (st, j)
        for k in photos:
            S[k] = imp(k)
        S["a2"] = imp("a")
        S["a3"] = imp("a", angle=-2.0)
        ok("I1 every source imports (jpg, upper-case .JPG, png, HEIC, spaces, accents, %, a 110-character name)", not [v for v in S.values() if v.startswith("FAILED")], S)
        b = lambda k: (ROOT / S[k]).read_bytes()
        ok("I2 the same photo placed again is IMG_0001-2.jpg, a third time -3: three files, none overwritten",
           [S["a"], S["a2"], S["a3"]] == ["Images/Testland/Testville/IMG_0001.jpg", "Images/Testland/Testville/IMG_0001-2.jpg", "Images/Testland/Testville/IMG_0001-3.jpg"], [S["a"], S["a2"], S["a3"]])
        ok("I3 a re-import with no develop, rotation or straighten is a byte copy: -2 has the first one's exact bytes (the crop is CSS on the page, never pixels)", b("a") == b("a2"))
        st_ = json.loads((ROOT / "Drafts/_state/photos/straighten.json").read_text()) if (ROOT / "Drafts/_state/photos/straighten.json").is_file() else {}
        ok("I4 a straighten is baked into ITS copy only (-3 differs, smaller frame) and recorded under that copy's name alone",
           b("a3") != b("a") and Image.open(ROOT / S["a3"]).size != Image.open(ROOT / S["a"]).size and list(st_) == [S["a3"]] and st_[S["a3"]]["angle"] == -2.0, [list(st_)])
        ok("I5 (fact, not a fault) the archive originals keep their Exif GPS: byte copy, HEIC and PNG re-encodes alike", all(exif_of(ROOT / S[k])[1] for k in ("a", "heic", "png", "a3") if k in S),
           {k: bool(exif_of(ROOT / S[k])[1]) for k in ("a", "heic", "png", "a3") if k in S})
        tierlike = [S[k] for k in S if re.search(r"(?:-(?:mob-)?[123]x|-mob|-\d{2,4}w)\.\w+$", S[k])]
        ok("I6 BUG the import never makes a file whose name ends like a tier (-2x, -mob, -100w): the tier tools and the Worker's photoTier read such a name as ANOTHER photo's tier",
           not tierlike, tierlike, bug=True)
        ok("I7 unsafe characters are cleaned out of a name (% & #), spaces and accents kept", S["pct"].endswith("/100 done more 1.jpg") and S["uni"].endswith("/Café Été 01.jpg"), [S["pct"], S["uni"]])

        # ---------------------------------------------------------------- pages
        ALT = {"A": "a", "A2": "a2", "ROT": "rot", "A3": "a3", "UNI": "uni", "P1234": "p1234", "P1234-2X": "p1234_2x", "W100": "w100", "X": "x",
               "MOB": "mob", "PIC": "pic", "UPPER": "upper", "PNG": "png", "LONG": "long", "PCT": "pct", "SP": "sp"}
        if "heic" in S:
            ALT["HEIC"] = "heic"
        A = lambda name: "ALT-" + name
        main_blocks = [
            para("Intro paragraph one of the stress page."), landscape(S["a"], A("A"), "CAP-A caption"), para("Second paragraph between photos."),
            pair(cropped(S["a2"], A("A2"), pos="10% 20%", scale="1.3"), cropped(S["rot"], A("ROT"), pos="58.6% 95.2%"), "CAP pair one"),
            pair(cropped(S["a3"], A("A3"), pos="42.7% 55.9%", scale="1.076"), cropped(S.get("heic", S["sp"]), A("HEIC") if "heic" in S else "ALT-SP2"), "CAP pair two"),
            landscape(S["uni"], A("UNI"), "CAP unicode"), landscape(S["sp"], A("SP"), "CAP space"),
            pair(cropped(S["p1234"], A("P1234")), cropped(S["p1234_2x"], A("P1234-2X")), "CAP 1234 pair"),
            pair(cropped(S["w100"], A("W100")), cropped(S["x"], A("X")), "CAP 100w pair"),
            pair(cropped(S["mob"], A("MOB")), cropped(S["pic"], A("PIC")), "CAP mob pair"),
            landscape(S["upper"], A("UPPER"), "CAP upper"), landscape(S["png"], A("PNG"), "CAP png"), landscape(S["long"], A("LONG"), "CAP long"),
            landscape(S["pct"], A("PCT"), "CAP pct"), para("Closing paragraph."),
        ]
        MAIN, EDIT, RACE, CRASH = ["Drafts/Upcoming/testland/%s.html" % n for n in ("main", "edit", "race", "crash")]
        main0 = build(main_blocks)
        edit1 = build([para("Edit page, first text."), landscape(S["e1"], "ALT-E1", "CAP-E1"), para("Middle."),
                       pair(cropped(S["e2"], "ALT-E2", pos="10% 20%", scale="1.3"), cropped(S["e3"], "ALT-E3"), "CAP-E pair"), para("End.")])
        # the edit made before any tier exists: E1 re-cropped, E3 deleted from its pair (the pair becomes one landscape), text changed
        edit2 = build([para("Edit page, REWRITTEN text."), landscape(S["e1"], "ALT-E1", "CAP-E1 reworded", pos="77% 33%"), para("Middle."),
                       landscape(S["e2"], "ALT-E2", "CAP-E pair"), para("End.")])
        race0 = build([para("Race page text ONE.")] + [landscape(S["r%d" % i], "ALT-R%d" % i, "CAP-R%d" % i) for i in range(8)] + [para("Race end.")])
        race1 = race0.replace("Race page text ONE.", "Race page text TWO, typed while the tiers were cut.")
        crash0 = build([para("Crash page."), pair(cropped(S["c1"], "ALT-C1"), cropped(S["c2"], "ALT-C2"), "CAP-C")])
        # C: what a box that died mid-cut leaves in the bucket: an empty desktop file, a truncated mobile file, a truncated tier
        web = ROOT / "Images/web/Testland/Testville"
        web.mkdir(parents=True, exist_ok=True)
        (web / "C_0001.jpg").write_bytes(b"")
        whole = io.BytesIO()
        Image.open(ROOT / S["c1"]).resize((500, 333)).save(whole, "JPEG")
        (web / "C_0001-mob-2x.jpg").write_bytes(whole.getvalue()[:900])
        (web / "C_0002-1x.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
        (web / "C_0002-mob-2x.webp").write_bytes(b"")

        print("S/E/R/C. the swap (four pages queued; each waits 75 s after its last sync, then runs)")
        r = sync(MAIN, main0)
        ok("S1 a synced draft with raw originals is queued for its tiers by the box itself (AUTOQ)", r[0] == 200 and r[1].get("queued") == [MAIN], r)
        sync(EDIT, edit1)
        sync(RACE, race0)
        sync(CRASH, crash0)
        # the originals are what the page shows until then: there, on the box's disk (in the cloud: R2 site/Images/..., through the mount)
        time.sleep(8)
        r = sync(EDIT, edit2)
        ok("E1 a newer text of a page whose tiers are not cut yet is taken (and re-queued)", r[0] == 200 and not r[1].get("refused"), r)
        raced = {}

        def on_running(rel):
            if rel == RACE:
                time.sleep(2.0)                                   # into draft_images' run
                raced["r"] = sync(RACE, race1)
                raced["at"] = time.time()
        done = wait_done([MAIN, EDIT, RACE, CRASH], on_running=on_running)
        stuck = {}
        try:
            stuck = {r.rsplit("/", 1)[-1]: (v.get("tries"), (v.get("error") or "")[-160:]) for r, v in json.loads((HOME / "Backup" / "_meta" / "compress_queue.json").read_text()).items()}
        except (OSError, ValueError):
            pass
        ok("S2 the three ordinary pages finished", not any(k in stuck for k in ("main.html", "edit.html", "race.html")), stuck)
        ok("C0 BUG a page whose photo has a crash's leftover tier file (0 bytes) is not stuck for ever: today its run fails three times and the page keeps its raw originals "
           "until someone deletes the file by hand (and it is listed as 'queued' all along, which keeps the box up)", "crash.html" not in stuck, stuck, bug=True)
        # the race page runs once more for the text that came in mid-run
        if raced:
            time.sleep(3)
            wait_done([RACE])
        out = {rel: box_text(rel) for rel in (MAIN, EDIT, RACE, CRASH)}
        (FIX / "swap_base.html").write_text(main0, encoding="utf-8")
        (FIX / "swap_box.html").write_text(out[MAIN] or "", encoding="utf-8")
        for rel in out:
            (FIX / (Path(rel).stem + "_after.html")).write_text(out[rel] or "", encoding="utf-8")

        m = out[MAIN]
        ph = photos_of(m)
        ok("S3 every raw <img> of the page became a <picture> (%d photos)" % len(ph), len(ph) == len(photos_of(main0)) and all(k == "picture" for _, k, _ in ph), [(a, k) for a, k, _ in ph if k != "picture"])
        ok("S4 alt text, crop (object-position, transform) and captions are exactly as placed; no text lost", not kept(main0, m), kept(main0, m))
        probs = audit(m, {A(n): S[k] for n, k in ALT.items()})
        names = lambda kind: sorted({(p[1], p[2].rsplit("/", 1)[-1]) for p in probs if p[0] == kind})
        ok("S5 every file the swapped page names exists and opens", not names("missing-file") and not names("unreadable-file"), names("missing-file") + names("unreadable-file"))
        ok("S6 no tier carries Exif or GPS (privacy)", not names("exif-in-a-tier"), names("exif-in-a-tier"))
        ok("S7 every srcset width is its file's width", not names("width-label"), names("width-label"))
        wrong = names("wrong-photo")
        ok("S8 BUG every file a photo's <picture> names holds THAT photo (a stem ending -mob / -2x / -100w shares file names with another photo's tiers)", not wrong, wrong[:8], bug=True)
        plain = [p for p in wrong if not re.search(r"MOB|PIC|P1234|W100|ALT-X", p[0])]
        ok("S8b ...and for ordinary names (IMG_0001, its -2 and -3 copies, spaces, accents, .JPG, PNG, HEIC, long) it does", not plain, plain[:8])
        # the desktop file the FIRST swap names (<source media=(min-width:769px) srcset=".../IMG_0002.jpg">), before the fitter runs or when it fails
        d = Image.open(web / "IMG_0002.jpg")
        o = ImageOps.exif_transpose(Image.open(ROOT / S["rot"]))
        ok("S9 BUG a JPEG with an Exif rotation (copied as it is): its desktop file is upright like its other tiers (recompress_desktop.py ignores Exif Orientation)",
           (d.width > d.height) == (o.width > o.height), {"desktop file": d.size, "the photo, upright": o.size, "mob-2x": Image.open(web / "IMG_0002-mob-2x.jpg").size}, bug=True)

        e = out[EDIT]
        ok("E2 the page that was edited before its tiers existed ends as the EDIT, swapped: new text, new crop, the deleted photo not back",
           e and "REWRITTEN text" in e and "CAP-E1 reworded" in e and "77% 33%" in e and "ALT-E3" not in e and all(k == "picture" for _, k, _ in photos_of(e)) and len(photos_of(e)) == 2,
           [(a, k) for a, k, _ in photos_of(e or "")])
        ok("E3 ...and its files are right", not audit(e, {"ALT-E1": S["e1"], "ALT-E2": S["e2"]}), audit(e, {"ALT-E1": S["e1"], "ALT-E2": S["e2"]})[:5])

        rc = out[RACE]
        ok("R1 the text sync that landed while the tiers were being cut was taken", raced.get("r") and raced["r"][0] == 200, raced.get("r"))
        refused = bool(raced.get("r") and raced["r"][1].get("refused"))
        print("      (R: the mid-run sync was %s)" % ("REFUSED by the box (its tools had already changed the page: the Worker merges at the write-back)" if refused else "written into the box"))
        if refused:
            ok("R2 the box kept its swapped page; the Worker's merge carries the text (see stress1218_photos_merge_test.mjs M1)", rc and all(k == "picture" for _, k, _ in photos_of(rc)))
        else:
            ok("R2 no edit lost: the page ends with the NEW text and every photo swapped", rc and "text TWO" in rc and all(k == "picture" for _, k, _ in photos_of(rc)) and len(photos_of(rc)) == 8,
               ["text TWO" in (rc or ""), [(a, k) for a, k, _ in photos_of(rc or "") if k != "picture"]])
        ok("R3 ...and its files are right", not audit(rc, {"ALT-R%d" % i: S["r%d" % i] for i in range(8)}), audit(rc, {"ALT-R%d" % i: S["r%d" % i] for i in range(8)})[:5])

        c = out[CRASH]
        cp = audit(c, {"ALT-C1": S["c1"], "ALT-C2": S["c2"]})
        ok("C1 BUG a crash's leftovers (0-byte or truncated tier files of a photo) are cut again, never left as the photo a page shows", not cp, cp[:6], bug=True)
        left = [n for n in ("C_0001.jpg", "C_0001-mob-2x.jpg", "C_0002-1x.webp", "C_0002-mob-2x.webp") if not _opens(web / n)]
        ok("C2 BUG ...and no broken file is left in the web folder under a tier's name (the Worker serves whatever is there)", not left, left, bug=True)

        # ---------------------------------------------------------------- T. twice
        print("T. the same page again")
        before = {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in web.iterdir()}
        st, j = call("POST", "/api/pipeline/queue", {"page": MAIN, "tab": "t"})
        time.sleep(2)
        call("POST", "/api/editor/open", {"page": MAIN, "tab": "t", "closing": True})
        wait_done([MAIN])
        m2 = box_text(MAIN)
        after = {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in web.iterdir()}
        ok("T1 a second run of the same page leaves its text byte for byte", m2 == m, [len(m2 or ""), len(m or "")])
        changed = sorted(n for n in after if before.get(n) != after[n])
        ok("T2 ...and rewrites no tier file", not changed, changed[:8])
    finally:
        box.terminate()
        try:
            box.wait(10)
        except Exception:
            box.kill()
    bad = [n for n, good, bug in RESULTS if not good]
    print(json.dumps({"pass": sum(1 for _, g, _ in RESULTS if g), "fail": len(bad), "failed": [n.split(" ")[0] for n in bad],
                      "known_findings": [n.split(" ")[0] for n, g, bug in RESULTS if bug and not g]}))
    return 1 if bad else 0


def _opens(p):
    try:
        Image.open(p).load()
        return True
    except Exception:
        return False


if __name__ == "__main__":
    sys.exit(main())

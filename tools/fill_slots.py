#!/usr/bin/env python3
"""Fill a draft's empty [PHOTO] slots with Kevin's own photos (Kevin, 2026-10-24: "Add photos in empty slots").

The choosing is judgment (which photo shows what this paragraph is about); everything else is mechanical and lives
here, so a choice is placed exactly the way the editor places one:

    python tools/fill_slots.py slots "<draft>"              # the empty slots, in page order, with their context (JSON)
    python tools/fill_slots.py photos "<Album (Year)>"      # every photo: time, GPS, the site's place name, Kevin's star
    python tools/fill_slots.py sheet "<Album>" [--place X] [--picks] [--files a,b,..] [--out f.jpg]
                                                            # a labeled contact sheet (EXIF-rotated thumbnails, 4 across)
    python tools/fill_slots.py used <country>               # photos already on the country's pages (never use one twice)
    python tools/fill_slots.py apply "<draft>" plan.json [--no-pipeline]
    python tools/fill_slots.py swap "<draft>" swap.json [--no-pipeline]     # another photo into a filled frame
    python tools/fill_slots.py crop "<draft>" crop.json [--no-pipeline]     # a photo's framing (focal point, zoom)

plan.json: {"slots": <the count `slots` reported>, "photos": [{"slot": 3, "photo": "Greece (2023)/IMG_1234.HEIC",
            "alt": "...", "city": "Athens", "pos": "50% 40%"}, ...]}
           optional per photo: "reuse": true (allow a photo already on another page), "country": "chile" (a
           cross-border page: archive under that country's Images folder and reuse its copy)

apply: each photo is archived through the photo server's /api/import (HEIC -> JPEG, ICC kept, Images/<Country>/<City>/;
Kevin's edited copy is reused when it is already there), the slot's [PHOTO] placeholder is replaced by the <img> the
editor's slotAdopt() writes for that frame, the page is written once (refused if it changed meanwhile), then the
draft pipeline runs (tools/draft_images.py, tools/fit_image_tiers.py). Photo markup never goes through a review round.
Needs the photo server on :5003. A plan photo may also say "zoom": 1.25 (the editor's zoom form, below).

swap.json: {"target": {"src": "<the photo's src as the page has it>", "before": "<words just before it>"},
            "photo": "Greece (2023)/IMG_1234.HEIC", "alt": "...", "city": "Athens", "pos": "50% 40%", "zoom": 1.0}
crop.json: {"target": {...as above}, "pos": "50% 40%", "zoom": 1.25}

swap (phone build-out phase F3, 2026-11-30; editor.html imgSwap + the replace branch of its insert): the photo's frame is
kept and its <picture> (the old photo's tiers) or <img> is replaced by a bare <img> of the new photo, archived exactly as
`apply` archives one, with the frame's fill style and the framing asked for; then the same pipeline. The old archive copy
stays (originals are never deleted). crop: the photo's object-position and the editor's zoom form (transform:scale with
its origin at the focal point, editor.html positionInFrame) are rewritten on that <img> only, never its pixels; then
fit_image_tiers.py for the page (a zoom changes the drawn width, so the tiers are cut again at 1.85x/2.8x/3.7x).
A target is found by its src AND the words before it, never by its number alone (the N1 lesson); a photo that is not
exactly once on the page as the phone saw it is refused and nothing is written.
"""
import argparse
import html as htmllib
import io
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))
API = os.environ.get("FILL_SLOTS_API") or "http://127.0.0.1:5003"     # the tests point it at a stand-in, never the live one
import paths                     # noqa: E402  ~/Backup and its _meta, overridable (tools/paths.py)
BACKUP = paths.BACKUP
import state_paths as _state  # noqa: E402
PICKS = _state.picks_file(default=paths.META / "picks.json")   # or Drafts/_state/picks (BLOG_STATE, cloud editor v2 phase 2)
CACHE = ROOT / ".tmp" / "fill_slots"
IMG_EXT = (".jpg", ".jpeg", ".heic", ".png")
SLOT = re.compile(r'<(div|span) class="photo-ph"[^>]*>\[PHOTO\]</\1>')     # span: the editor's single Portrait frame
# the 2024 drafts (New Zealand): the frame itself is the placeholder, `<div style="aspect-ratio:2/3;...">[photo]</div>` in
# an .img-pair or `<div class="img-landscape" style="...">[photo]</div>`; filled, it becomes today's markup
OLD_SLOT = re.compile(r'<div\b([^>]*)>\s*\[(?:photo|picture)\]\s*</div>')      # [picture]: the NZ itinerary's day boxes
PAIR_CELL = "display:block;position:relative;overflow:hidden;width:100%;aspect-ratio:2/3;border-radius:2px;"


def _slot_matches(s):
    """every empty slot in the article BODY, in page order: (match, old). A "[picture]" left in the New Zealand
    itinerary's hero is the cover's placeholder, not a photo slot (covers are Kevin's, in Covers)."""
    a = s.find('class="article-body"')
    a = a if a >= 0 else s.find('class="artbody"')
    ms = [(m, False) for m in SLOT.finditer(s)] + [(m, True) for m in OLD_SLOT.finditer(s)]
    return sorted([x for x in ms if x[0].start() > a], key=lambda x: x[0].start())
OPEN_TAG = re.compile(r"<(span|div)\b([^>]*)>\s*$", re.S)
COUNTRY_DIR = {"turkiye": "Turkiye", "new-zealand": "New Zealand", "north-macedonia": "North Macedonia",
               "el-salvador": "El Salvador"}


def _read(p):
    return io.open(p, encoding="utf-8", newline="").read()


def _text(h):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)).strip()


def _get(path):
    with urllib.request.urlopen(API + path, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(path, body):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read().decode("utf-8"))


def country_dir(country):
    return COUNTRY_DIR.get(country, country.replace("-", " ").title())


# ------------------------------------------------------------------------------------------------ slots
def slots(page):
    """[{slot, shape, ratio, section, before, after}] for every empty slot, in page order"""
    s = _read(ROOT / page)
    out = []
    heads = [(m.start(), m.group(1), _text(m.group(2))) for m in re.finditer(r"<(h2|h3)\b[^>]*>(.*?)</\1>", s, re.S)]
    for i, (m, old) in enumerate(_slot_matches(s)):
        if old:
            portrait = "2/3" in m.group(1)
            shape, ratio = ("pair", 2 / 3) if portrait else ("landscape", 1.5)
        else:
            pre = s[max(0, m.start() - 600):m.start()]
            po = OPEN_TAG.search(pre)
            tag, attrs = (po.group(1), po.group(2)) if po else ("?", "")
            cls = (re.search(r'class="([^"]*)"', attrs) or [None, ""])[1]
            ar = re.search(r"aspect-ratio:\s*([\d.]+)\s*/\s*([\d.]+)", attrs + m.group(0))
            ratio = float(ar.group(1)) / float(ar.group(2)) if ar else (1.5 if "img-landscape" in cls or cls in ("ls",) else 2 / 3)
            shape = ("pair" if tag == "span" else "landscape" if "img-landscape" in cls else cls or ("frame" if ar else "?"))
        sec = [h for at, lv, h in heads if at < m.start()]
        h2 = [h for at, lv, h in heads if at < m.start() and lv == "h2"]
        before = _text(s[max(0, m.start() - 2500):m.start()])[-320:]
        after = _text(s[m.end():m.end() + 2500])[:320]
        out.append({"slot": i, "shape": shape, "orient": "portrait" if ratio < 1 else "landscape", "ratio": round(ratio, 3),
                    "section": sec[-1] if sec else "", "h2": h2[-1] if h2 else "",
                    "before": before, "after": after})
    return out


# ------------------------------------------------------------------------------------------------ photos
def _picks():
    try:
        return json.load(open(PICKS, encoding="utf-8"))
    except Exception:
        return {}


def album_files(d):
    """the photos in one album folder that photos() reads (no videos, posters, dot or underscore files)"""
    return sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXT and not p.name.startswith((".", "_"))
                  and "thumb_" not in p.name)


def _finish(album, rows, names):
    """the per-call fields on top of a photo's cached row: path, star, note, orientation, edited"""
    picks = _picks()
    heics = {Path(n).stem.lower() for n in names if Path(n).suffix.lower() == ".heic"}
    out = []
    for row in rows:
        r = dict(row)
        name = r["name"]
        stem, ext = Path(name).stem, Path(name).suffix.lower()
        r["path"] = "%s/%s" % (album, name)
        pk = picks.get(r["path"])
        r["picked"] = bool(pk)
        r["note"] = (pk or {}).get("note", "") if isinstance(pk, dict) else ""
        r["orient"] = "portrait" if r["h"] > r["w"] * 1.05 else "landscape" if r["w"] > r["h"] * 1.05 else "square"
        # his edits: "IMG_1(1).jpg", or a .jpg/.JPEG twin of a .HEIC original (Guatemala has ten: IMG_8255.JPEG is the arch)
        r["edited"] = (bool(re.search(r"\(\d\)\.(jpe?g)$", name, re.I)) or bool(re.search(r"\scopy$", stem, re.I))   # "IMG_4093 Copy.JPG" = his edit
                       or (ext in (".jpg", ".jpeg") and stem.lower() in heics))
        out.append(r)
    return out


def photos(album):
    """every photo in a Backup album with time, GPS, place (the site's names), size, star and note; cached per album.
    With no ~/Backup album on this machine (a Claude cloud session) the rows come from the drafts repo's photo index
    (tools/photo_index.py, built from this same function on the laptop): the same rows, without GPS."""
    d = BACKUP / album
    if not d.is_dir():
        import photo_index
        rows = photo_index.rows(album)
        if rows is None:
            raise FileNotFoundError("no album %r in %s or in the photo index %s" % (album, BACKUP, photo_index.INDEX))
        return _finish(album, [dict(r, lat=None, lon=None) for r in rows], [r["name"] for r in rows])
    import photo_geo
    files = album_files(d)
    CACHE.mkdir(parents=True, exist_ok=True)
    cf = CACHE / (re.sub(r"[^\w.-]+", "_", album) + ".json")
    cache = json.load(open(cf, encoding="utf-8")) if cf.is_file() else {}
    out = []
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except Exception:
        pass
    from PIL import Image, ImageOps
    changed = False
    for p in files:
        key = "%s|%d" % (p.name, int(p.stat().st_mtime))
        row = cache.get(key)
        if not row:
            try:
                lat, lon, dto = photo_geo.exif_geo(p)
            except Exception:
                lat = lon = dto = None
            w = h = 0
            try:
                with Image.open(p) as im:
                    w, h = im.size
                    o = im.getexif().get(0x0112, 1)
                    if o in (5, 6, 7, 8):
                        w, h = h, w
            except Exception:
                pass
            place, city = photo_geo.assign(lat, lon) if lat is not None else ("", "")
            row = {"name": p.name, "time": dto or "", "lat": lat, "lon": lon, "place": place or "", "city": city or "", "w": w, "h": h}
            cache[key] = row
            changed = True
        out.append(row)
    if changed:
        json.dump(cache, open(cf, "w", encoding="utf-8"), ensure_ascii=False)
    return _finish(album, out, [p.name for p in files])


def sheet(album, files, out, cols=4, size=300):
    """a contact sheet of the given photos (album-relative names), numbered, with name / place / star under each"""
    from PIL import Image, ImageDraw, ImageFont
    root = _get("/api/pick_root")["root"]
    rows = (len(files) + cols - 1) // cols
    W, H = cols * (size + 10) + 10, rows * (size + 52) + 10
    sh = Image.new("RGB", (W, H), (245, 243, 238))
    dr = ImageDraw.Draw(sh)
    font = None
    # arial.ttf is found by name on Windows only; macOS keeps Arial as Arial.ttf (Pillow matches case), Linux
    # has DejaVu (Pillow searches the system font folders for a bare name)
    for name in ("arial.ttf", "Arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
        try:
            font = ImageFont.truetype(name, 13)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()
    meta = {r["name"]: r for r in photos(album)}
    for i, name in enumerate(files):
        x, y = 10 + (i % cols) * (size + 10), 10 + (i // cols) * (size + 52)
        try:
            q = urllib.parse.urlencode({"root": root, "path": "%s/%s" % (album, name), "s": 400})
            with urllib.request.urlopen(API + "/thumb?" + q, timeout=120) as r:
                im = Image.open(io.BytesIO(r.read())).convert("RGB")
            im.thumbnail((size, size))
            sh.paste(im, (x + (size - im.width) // 2, y + (size - im.height) // 2))
        except Exception as e:
            dr.text((x + 8, y + 8), "no thumb: %s" % e, fill=(160, 40, 40), font=font)
        m = meta.get(name, {})
        dr.text((x, y + size + 4), "%d. %s%s" % (i + 1, name, "  ★" if m.get("picked") else ""), fill=(28, 40, 33), font=font)
        dr.text((x, y + size + 22), (m.get("place") or m.get("city") or "no GPS")[:44] + "  " + (m.get("time") or "")[5:16],
                fill=(90, 100, 94), font=font)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sh.save(out, quality=86)
    return str(out)


def _ascii(city):
    """City folders are plain ASCII ("Sao Paulo", like "Turkiye"): a plan that says "São Paulo" made a second folder
    beside the first one (Brazil top 10, 2026-10-30)."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", city) if not unicodedata.combining(c))


def _key(stem):
    """one photo's key on BOTH sides of the repeat check. His edited copy "IMG_8406(1)" and an archive's collision
    suffix "IMG_8406-1" are the same photo as IMG_8406; the capture time then tells true repeats from trips that reuse
    IMG numbers. (2026-10-25: apply stripped "(1)" but used_files kept it, so an edited copy on a guide could be
    picked again for the itinerary.) His other edit names are the same photo too: "IMG_4093 Copy" (Belgium: brighter,
    retouched), "IMG_1855 Copy Copy Copy", "IMG_5060_jpg" (2026-10-25: the Copy edits on one page left the HEIC free for
    another). Suffixes are peeled until none is left."""
    s = stem
    while True:
        t = re.sub(r"(?:\(\d+\)|-\d+|\s+copy|_jpe?g)$", "", s, flags=re.I)
        # a "-N" is a collision suffix only on a camera-numbered name; GoPro exports are GPTempDownload, -1, -2 ... and
        # each is a DIFFERENT photo (Ilha Grande, 2026-10-30: the rocks and the starfish were refused as repeats of the turtle)
        if t != s and s[len(t):].startswith("-") and not re.match(r"^(?:IMG|DSC|DSCF|PXL|DJI|GOPR|GX|GH|G0)[_\d]", t, re.I):
            return s.lower()
        if t == s:
            return s.lower()
        s = t


def used_files(country):
    """{key: {(page, archive original or None)}} for every photo on the country's pages (live and drafts)"""
    import draft_paths as dp
    pages = sorted((ROOT / country).glob("*.html")) + dp.draft_pages(country)
    pages = [p for p in pages if not p.name.startswith(("_", "."))]   # the pipeline's own _draft-*.html working copy
    out = {}
    for p in pages:
        h, pg = _read(p), p.relative_to(ROOT).as_posix()
        for src in re.findall(r'Images/(?!web/)[^"\'\s>]+\.(?:jpe?g|png|heic)', h, re.I):
            rel = urllib.parse.unquote(src)
            out.setdefault(_key(Path(rel).stem), set()).add((pg, rel if (ROOT / rel).is_file() else None))
        for src in re.findall(r'Images/web/[^"\'\s>]+?-(?:mob-)?\dx\.(?:jpg|webp)', h, re.I):
            rel = urllib.parse.unquote(src)
            base = re.sub(r"-(?:mob-)?\dx$", "", Path(rel).stem)
            orig = next((o for o in (Path("Images") / Path(rel).parent.relative_to("Images/web") / (base + e)
                                     for e in (".jpg", ".jpeg", ".JPG", ".png")) if (ROOT / o).is_file()), None)
            out.setdefault(_key(base), set()).add((pg, orig.as_posix() if orig else None))
    return out


def used(country):
    """photo stems already on any of the country's pages (live and drafts): a photo goes on one page only"""
    return {k: sorted({pg for pg, _ in v}) for k, v in used_files(country).items()}


_DTO = {}
def _dto(path):
    """the photo's capture time (EXIF DateTimeOriginal), or None"""
    path = str(path)
    if path not in _DTO:
        try:
            import photo_geo
            _DTO[path] = photo_geo.exif_geo(Path(path))[2] or None
        except Exception:
            _DTO[path] = None
    return _DTO[path]


def _same_photo(archive_rel, src_dto):
    """is this archive copy the photo shot at src_dto? (unknown on either side: assume it is, the safe answer)"""
    if not archive_rel or not src_dto:
        return True
    d = _dto(ROOT / archive_rel)
    return d is None or d == src_dto


# ------------------------------------------------------------------------------------------------ apply
def _existing_copy(country, stem, src_dto=None):
    """Kevin's edited copy (or an earlier import) of THIS photo already under Images/<Country>/, if any. Same name is not
    enough: IMG numbers repeat across trips, so a copy counts only when its capture time matches the source's (a copy
    with no capture time is used only when no time is known for the source either)."""
    d = ROOT / "Images" / country_dir(country)
    if not d.is_dir():
        return None
    hits = [p for p in d.rglob("*") if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg")
            and re.fullmatch(re.escape(stem) + r"(-\d+)?", p.stem, re.I) and "web" not in p.relative_to(ROOT / "Images").parts]
    hits = [p for p in hits if (_dto(p) == src_dto if src_dto else _dto(p) is None)]
    return sorted(hits, key=lambda p: (len(p.stem), p.stem))[0] if hits else None


def _img(src_rel, depth, alt, pos, positioned, zoom=1.0):
    url = "../" * depth + src_rel.replace(" ", "%20")
    fill = "position:absolute;top:0;left:0;" if positioned else "display:block;"
    alt = alt.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
    return '<img src="%s" alt="%s" style="%swidth:100%%;height:100%%;object-fit:cover;object-position:%s;%s">' % (
        url, alt, fill, pos or "50% 50%", _zoom_css(pos, zoom))


def _zoom_css(pos, zoom):
    """the editor's zoom form (positionInFrame): scale about the focal point; nothing at 1x"""
    try:
        z = float(zoom or 1)
    except (TypeError, ValueError):
        z = 1.0
    if z <= 1.001:
        return ""
    return "transform:scale(%.3f);transform-origin:%s;" % (min(z, 3.0), pos or "50% 50%")


def _archive(page, cty, it, taken, root, log, label):
    """one album photo into the archive (Images/<Country>/<City>/) the way the editor's import does, or the copy already
    there; refused when it is on another page of the country (same key AND capture time) unless it says reuse: true"""
    name = it["photo"].split("/", 1)[1]
    stem = re.sub(r"\(\d+\)$", "", Path(name).stem)
    key = _key(Path(name).stem)
    src_dto = _dto(BACKUP / it["photo"])
    clash = sorted({pg for pg, ar in taken.get(key, ()) if _same_photo(ar, src_dto)})
    if clash and not it.get("reuse"):
        raise SystemExit("%s is already on %s: pick another (or say reuse: true)" % (stem, ", ".join(clash)))
    taken.setdefault(key, set()).add((page, None if not src_dto else "__pending__%s" % src_dto))
    hit = _existing_copy(cty, stem, src_dto)
    if hit:
        log.append("%s: %s (the copy already in %s)" % (label, hit.name, hit.parent.relative_to(ROOT).as_posix()))
        return hit.relative_to(ROOT).as_posix()
    r = _post("/api/import", {"root": root, "path": it["photo"], "country": country_dir(cty), "city": _ascii(it.get("city", "")),
                              "rot": 0, "flip": None, "angle": 0, "dev": {}, "masks": [], "recipe": {"erases": []}})
    if not r.get("ok"):
        raise SystemExit("import failed for %s: %s" % (it["photo"], r))
    log.append("%s: %s -> %s" % (label, it["photo"], r["src"]))
    return r["src"]


def apply(page, plan, pipeline=True):
    import draft_paths as dp
    p = ROOT / page
    country = dp.country_of(page)
    s0 = _read(p)
    stamp = p.stat().st_mtime_ns
    found = _slot_matches(s0)
    if plan.get("slots") is not None and len(found) != plan["slots"]:
        raise SystemExit("the page has %d empty slots now, the plan was made for %d: list them again" % (len(found), plan["slots"]))
    taken = used_files(country)
    chosen = {}
    root = _get("/api/pick_root")["root"]
    depth = len(page.split("/")) - 1
    log = []
    for it in plan["photos"]:
        i = int(it["slot"])
        if i in chosen or not 0 <= i < len(found):
            raise SystemExit("slot %s is out of range or chosen twice" % i)
        # a cross-border page (Drafts/.../argentina/patagonia-itinerary.html, 2026-11-12) takes photos of the other
        # country too: "country": "chile" archives the photo under Images/Chile/<City>/ (and finds the Chile copy
        # already there) instead of making a second copy under the page's own country
        cty = (it.get("country") or country).lower()
        if cty != country:
            for k, v in used_files(cty).items():
                taken.setdefault(k, set()).update(v)
        src = _archive(page, cty, it, taken, root, log, "slot %d" % i)
        chosen[i] = (src, it.get("alt", ""), it.get("pos", "50% 50%"), it.get("zoom", 1.0))
    s = _read(p)
    if p.stat().st_mtime_ns != stamp or s != s0:
        raise SystemExit("the page changed while the photos were archived (an editor save?): nothing written; run apply again")
    for i in sorted(chosen, reverse=True):
        m, old = found[i]
        src, alt, pos, zoom = chosen[i]
        if old:                                                          # the old frame is replaced by today's frame
            img = _img(src, depth, alt, pos, True, zoom)
            rep = ('<span style="%s">%s</span>' % (PAIR_CELL, img)) if "2/3" in m.group(1) else '<div class="img-landscape">%s</div>' % img
        else:
            po = OPEN_TAG.search(s[max(0, m.start() - 600):m.start()])
            tag, attrs = (po.group(1), po.group(2)) if po else ("div", "")
            positioned = tag == "span" or "img-landscape" in attrs       # editor.html slotAdopt()
            rep = _img(src, depth, alt, pos, positioned, zoom)
        s = s[:m.start()] + rep + s[m.end():]
    io.open(p, "w", encoding="utf-8", newline="").write(s)
    log.append("%s: %d slot(s) filled, %d left empty" % (page, len(chosen), len(found) - len(chosen)))
    if pipeline:
        _pipeline(page, log, strict=False)
    return log


def _pipeline(page, log, tools=("draft_images.py", "fit_image_tiers.py"), strict=True):
    """the draft pipeline (tools/draft_images.py: the six-step tier tools; tools/fit_image_tiers.py: the tiers recut from
    the original at the drawn width, 1.85x/2.8x/3.7x on desktop). Needs the photo server. strict: a failed step stops
    here with its words (swap/crop: the phone's job then needs a look); apply keeps its old way (a line in the log)."""
    for t in tools:
        cmd = [sys.executable, str(TOOLS / t), page]
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=7200)
        tail = (r.stdout or r.stderr).strip().splitlines()[-2:]
        log.append("%s: %s" % (t, "ok" if r.returncode == 0 else "FAILED (%d)" % r.returncode) + (" | " + " / ".join(tail) if tail else ""))
        if strict and r.returncode != 0:
            raise SystemExit("%s failed on %s: %s" % (t, page, " / ".join(tail)))


# ------------------------------------------------------------------------------------------------ swap and crop (F3)
IMG_TAG = re.compile(r"<img\b[^>]*>", re.I)
PICTURE = re.compile(r"<picture\b[^>]*>.*?</picture\s*>", re.I | re.S)


def squash(t):
    """words as letters and digits only, lower case: the phone's DOM text and this file's tag-stripped text agree on it"""
    return re.sub(r"[\W_]+", "", htmllib.unescape(t or "").lower())


def _attr(tag, name):
    m = re.search(r"\s%s\s*=\s*(\"([^\"]*)\"|'([^']*)')" % re.escape(name), tag, re.I)
    return None if not m else (m.group(2) if m.group(2) is not None else m.group(3))


def _body_at(s):
    a = s.find('class="article-body"')
    return a if a >= 0 else s.find('class="artbody"')


def body_photos(s):
    """every photo in the article body, in page order: {start, end (its <picture> when it has one, else the <img>),
    img (the tag), tag_at, src}"""
    a = _body_at(s)
    pics = [(m.start(), m.end()) for m in PICTURE.finditer(s)]
    out = []
    for m in IMG_TAG.finditer(s):
        if m.start() < a:
            continue
        box = next(((x, y) for x, y in pics if x <= m.start() < y), (m.start(), m.end()))
        out.append({"start": box[0], "end": box[1], "img": m.group(0), "tag_at": m.start(),
                    "src": htmllib.unescape(_attr(m.group(0), "src") or "")})
    return out


def _before(s, at):
    return squash(_text(s[max(0, at - 2500):at]))


def find_photo(s, target):
    """the one body photo the phone meant: same src, and (when that src is there more than once) the words just before
    it. Raises SystemExit (nothing written) when it is not there exactly once."""
    src = htmllib.unescape(str((target or {}).get("src") or ""))
    if not src:
        raise SystemExit("the job names no photo")
    hits = [p for p in body_photos(s) if p["src"] == src]
    if not hits:
        raise SystemExit("that photo is no longer on the page (changed at home?): nothing done")
    want = squash((target or {}).get("before"))[-40:]
    if len(hits) > 1:
        hits = [p for p in hits if want and _before(s, p["start"]).endswith(want)]
        if len(hits) != 1:
            raise SystemExit("that photo is on the page more than once and the words before it do not tell which: nothing done")
    return hits[0]


def find_slot(s, anchor):
    """(index, count) of the empty slot the phone meant, by the words just before it (then its heading), never by its
    number alone"""
    found = _slot_matches(s)
    want = squash((anchor or {}).get("before"))[-40:]
    if not want:
        raise SystemExit("the job does not say where the slot is")
    hits = [i for i, (m, _o) in enumerate(found) if _before(s, m.start()).endswith(want)]
    head = squash((anchor or {}).get("heading"))
    if len(hits) > 1 and head:
        heads = [(m.start(), _text(m.group(2))) for m in re.finditer(r"<(h2|h3)\b[^>]*>(.*?)</\1>", s, re.S)]
        hits = [i for i in hits if squash(([h for at, h in heads if at < found[i][0].start()] or [""])[-1]) == head]
    if len(hits) == 1:
        return hits[0], len(found)
    if not hits:
        raise SystemExit("that empty slot is not on the page any more (filled, or the words around it changed): nothing done")
    raise SystemExit("more than one empty slot reads like that one: nothing done")


def _style(tag):
    out = []
    for part in (_attr(tag, "style") or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out.append([k.strip().lower(), v.strip()])
    return out


def _with_style(tag, decls):
    css = "".join("%s:%s;" % (k, v) for k, v in decls).replace('"', "'")
    if re.search(r"\sstyle\s*=", tag, re.I):
        return re.sub(r"(\sstyle\s*=\s*)(\"[^\"]*\"|'[^']*')", lambda m: m.group(1) + '"' + css + '"', tag, count=1, flags=re.I)
    return re.sub(r"\s*/?>$", lambda m: ' style="%s"%s' % (css, m.group(0).strip()), tag, count=1)


def _framing(decls, pos, zoom):
    """object-position and the zoom (transform:scale about the focal point) set on a style, everything else kept"""
    keep = [d for d in decls if d[0] not in ("object-position", "transform", "transform-origin")]
    keep.append(["object-position", pos])
    z = _zoom_css(pos, zoom)
    if z:
        keep += [["transform", re.search(r"transform:([^;]+)", z).group(1)], ["transform-origin", pos]]
    return keep


def _pos(v):
    m = re.fullmatch(r"\s*(\d{1,3}(?:\.\d+)?)%\s+(\d{1,3}(?:\.\d+)?)%\s*", str(v or "50% 50%"))
    if not m or float(m.group(1)) > 100 or float(m.group(2)) > 100:
        raise SystemExit("a focal point is two percentages, like 50% 40%")
    f = lambda x: ("%.1f" % float(x)).rstrip("0").rstrip(".")
    return "%s%% %s%%" % (f(m.group(1)), f(m.group(2)))


def _zoom(v):
    try:
        z = float(v or 1)
    except (TypeError, ValueError):
        raise SystemExit("a zoom is a number from 1 to 3")
    if not 1 <= z <= 3:
        raise SystemExit("a zoom is a number from 1 to 3")
    return z


def _host(s, at):
    """the element the photo sits in when the photo is all it holds: (tag, attrs), else (None, "")"""
    po = OPEN_TAG.search(s[max(0, at - 600):at])
    return (po.group(1).lower(), po.group(2)) if po else (None, "")


def _write_if_same(p, s0, stamp, s):
    if p.stat().st_mtime_ns != stamp or _read(p) != s0:
        raise SystemExit("the page changed meanwhile (an editor save?): nothing written; ask again")
    io.open(p, "w", encoding="utf-8", newline="").write(s)


def swap(page, plan, pipeline=True):
    """another album photo into a filled frame: the frame stays, the old <picture>/<img> goes, a bare <img> of the new
    photo takes its place with the frame's fill and the framing asked for (editor.html imgSwap, replace branch)"""
    import draft_paths as dp
    p = ROOT / page
    country = dp.country_of(page)
    s0 = _read(p)
    stamp = p.stat().st_mtime_ns
    hit = find_photo(s0, plan.get("target"))
    pos, zoom = _pos(plan.get("pos")), _zoom(plan.get("zoom"))
    log = []
    cty = (plan.get("country") or country).lower()
    taken = used_files(country)
    if cty != country:
        for k, v in used_files(cty).items():
            taken.setdefault(k, set()).update(v)
    root = _get("/api/pick_root")["root"]
    alt = plan.get("alt")
    if alt is None:
        alt = htmllib.unescape(_attr(hit["img"], "alt") or "")
    src = _archive(page, cty, {"photo": plan["photo"], "city": plan.get("city", ""), "reuse": plan.get("reuse")}, taken, root, log, "swap")
    depth = len(page.split("/")) - 1
    tag, attrs = _host(s0, hit["start"])
    cls = (re.search(r'class="([^"]*)"', attrs) or [None, ""])[1].split()
    framed = tag is not None and ("img-landscape" in cls or "ls" in cls or "fr" in cls
                                  or "aspect-ratio" in (re.search(r'style="([^"]*)"', attrs) or [None, ""])[1])
    if framed:
        rep = _img(src, depth, alt, pos, tag == "span" or "img-landscape" in cls, zoom)
    else:                                       # a block photo: its own look stays, with the new photo and its framing
        decls = [d for d in _style(hit["img"]) if d[0] != "filter"]
        if any(d[0] == "object-fit" and d[1] == "cover" for d in decls):
            decls = _framing(decls, pos, zoom)
        a2 = alt.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
        bare = '<img src="%s" alt="%s">' % ("../" * depth + src.replace(" ", "%20"), a2)
        rep = _with_style(bare, decls) if decls else bare
    s = s0[:hit["start"]] + rep + s0[hit["end"]:]
    _write_if_same(p, s0, stamp, s)
    log.append("%s: swapped %s for %s%s" % (page, Path(hit["src"]).name, Path(src).name, " in its frame" if framed else ""))
    if pipeline:
        _pipeline(page, log)
    return log


def crop(page, plan, pipeline=True):
    """a framed photo's framing: object-position + the zoom, on that <img> only (never its pixels); its tiers recut"""
    p = ROOT / page
    s0 = _read(p)
    stamp = p.stat().st_mtime_ns
    hit = find_photo(s0, plan.get("target"))
    decls = _style(hit["img"])
    if not any(d[0] == "object-fit" and d[1] == "cover" for d in decls):
        raise SystemExit("that photo is not in a frame (it shows whole), so there is nothing to crop: change it in the editor at home")
    pos, zoom = _pos(plan.get("pos")), _zoom(plan.get("zoom"))
    new = _with_style(hit["img"], _framing(decls, pos, zoom))
    s = s0[:hit["tag_at"]] + new + s0[hit["tag_at"] + len(hit["img"]):]
    log = []
    if s == s0:
        log.append("%s: the framing was already %s at %.2fx; nothing to change" % (page, pos, zoom))
        return log
    _write_if_same(p, s0, stamp, s)
    log.append("%s: %s framed at %s, %.2fx" % (page, Path(hit["src"]).name, pos, zoom))
    if pipeline:
        _pipeline(page, log, ("fit_image_tiers.py",))
    return log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["slots", "photos", "sheet", "used", "apply", "swap", "crop"])
    ap.add_argument("arg")
    ap.add_argument("plan", nargs="?")
    ap.add_argument("--place", action="append", default=[], help="sheet: only photos whose place or city contains this")
    ap.add_argument("--picks", action="store_true", help="sheet: only Kevin's starred photos")
    ap.add_argument("--files", help="sheet: these album files, comma-separated, in this order")
    ap.add_argument("--orient", choices=["portrait", "landscape"])
    ap.add_argument("--max", type=int, default=24)
    ap.add_argument("--out")
    ap.add_argument("--no-pipeline", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if a.cmd == "slots":
        print(json.dumps({"page": a.arg, "slots": slots(a.arg)}, ensure_ascii=False, indent=1))
    elif a.cmd == "photos":
        print(json.dumps(photos(a.arg), ensure_ascii=False, indent=0))
    elif a.cmd == "used":
        print(json.dumps(used(a.arg), ensure_ascii=False, indent=1))
    elif a.cmd == "sheet":
        rows = photos(a.arg)
        if a.files:
            names = [f.strip() for f in a.files.split(",") if f.strip()]
        else:
            rows = [r for r in rows if (not a.picks or r["picked"]) and (not a.orient or r["orient"] == a.orient)
                    and (not a.place or any(x.lower() in (r["place"] + " " + r["city"]).lower() for x in a.place))]
            names = [r["name"] for r in rows][:a.max]
        out = a.out or str(CACHE / "sheets" / ("%s-%s.jpg" % (re.sub(r"[^\w-]+", "_", a.arg), re.sub(r"[^\w-]+", "_", "-".join(a.place) or "all"))))
        print(sheet(a.arg, names, out))
        print("%d photos: %s" % (len(names), ", ".join(names)))
    elif a.cmd in ("apply", "swap", "crop"):
        plan = json.load(open(a.plan, encoding="utf-8"))
        print("\n".join({"apply": apply, "swap": swap, "crop": crop}[a.cmd](a.arg, plan, not a.no_pipeline)))


if __name__ == "__main__":
    main()

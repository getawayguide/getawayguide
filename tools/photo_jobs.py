"""One photo job from the phone, done on the laptop (phone build-out phase F3, 2026-11-30; get apps/.tmp/phone_buildout/
plan.md section (c); get apps/tools/blog_jobs.py runs it for the kinds photo_place, photo_swap and photo_crop).

    python tools/photo_jobs.py <job.json>

job.json is written by the job runner (never typed by anyone): {"kind", "rel", "params", "seen"}, where params were checked
by the Worker and again by the runner:
    photo   the album photo as the phone saw it in R2: "<album-slug>/<stem>-<sha12>" (tools/r2_photos.py keys). It is found
            again HERE, in ~/Backup, by its album, its name AND the first 12 hex of its sha256: a photo replaced or renamed
            since is refused, never guessed.
    x, y    the focal point in percent; zoom 1-3 (the editor's crop: CSS framing only, never cut pixels)
    alt     the alt text (optional); reuse (true: allow a photo already on another page of the country)
and seen is what the phone saw: {"slot": {"before", "heading"}} for a place, {"target": {"src", "before"}} for a swap or a crop.

What it does, all through tools/fill_slots.py (the editor's own rules): place = `apply` for that one slot (re-found by the
words before it, refused if it is no longer empty); swap = `swap`; crop = `crop`. The original is archived by the photo
server's /api/import (HEIC -> JPEG q95, ICC and EXIF kept), then the six-step tier pipeline (tools/draft_images.py) and
tools/fit_image_tiers.py (1.85x/2.8x/3.7x desktop tiers); a crop needs only the latter. Media never goes through a round: the
draft file is written directly, the sync brings it to the phone. Then the page's new tiers go up to R2
(tools/r2_site_tiers.py --pages), so the phone shows the real photo.

Exit 0: done (the last line says what was done). Exit 3: refused, nothing written (the last line says why: the phone shows
it under "Needs a look"). Exit 1: it broke.
"""
import json
import re
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fill_slots as fs                     # noqa: E402
import r2_photos as r2                      # noqa: E402  (the album and file slugs of the R2 keys)

ROOT = HERE.parent
KEY_RE = re.compile(r"([a-z0-9-]{1,80})/([A-Za-z0-9_.-]{1,80})-([0-9a-f]{12})")


class Refused(Exception):
    pass


def resolve_photo(key, backup=None):
    """"<album-slug>/<stem>-<sha12>" -> "<Album folder>/<file>", checked by sha; Refused when it is not there exactly"""
    m = KEY_RE.fullmatch(str(key or ""))
    if not m:
        raise Refused("the job does not name a photo")
    slug, stem, sha12 = m.groups()
    backup = Path(backup or fs.BACKUP)
    albums = [d for d in r2.list_albums(backup) if r2.album_slug(d.name) == slug]
    if not albums:
        raise Refused("the album of that photo is not on this computer (%s)" % slug)
    for d in albums:
        for p in r2.album_photos(d):
            if r2.stem_slug(p.stem) != stem:
                continue
            if r2.hash_file(p)[0][:12] == sha12:
                return "%s/%s" % (d.name, p.name)
    raise Refused("that photo is not in its album on this computer any more (moved, renamed or edited since it went up)")


def city_of(backup, photo):
    """the site's city for the photo's GPS (tools/photo_geo.py), "" when it has none"""
    try:
        import photo_geo
        lat, lon, _t = photo_geo.exif_geo(Path(backup) / photo)
        if lat is None:
            return ""
        return photo_geo.assign(lat, lon)[1] or ""
    except Exception:
        return ""


def pos_of(p):
    x, y = float(p.get("x", 50)), float(p.get("y", 50))
    if not (0 <= x <= 100 and 0 <= y <= 100):
        raise Refused("the focal point is off the photo")
    return "%s%% %s%%" % (("%.1f" % x).rstrip("0").rstrip("."), ("%.1f" % y).rstrip("0").rstrip("."))


def upload_tiers(rel, log):
    """the page's tiers up to R2, so the phone shows the real photo (skipped, with a line, when R2 is not set up here)"""
    env = r2.load_env()
    if not (env.get("R2_ACCESS_KEY_ID") and env.get("R2_SECRET_ACCESS_KEY")):
        log.append("R2: no key on this computer, the new tiers go up with the next r2_site_tiers.py run")
        return
    try:
        import r2_site_tiers as st
        code = st.main(["run", "--pages", rel, "--quiet"])
        log.append("R2: the page's tiers are up" if code == 0 else "R2: the upload stopped (code %s); the next run finishes it" % code)
    except SystemExit as e:
        log.append("R2: %s" % e)
    except Exception as e:                      # the draft is done either way; the tiers go up with the next run
        log.append("R2: %s: %s" % (type(e).__name__, str(e)[:200]))


def run(job, pipeline=True, upload=True):
    kind, rel, p, seen = job.get("kind"), job.get("rel"), job.get("params") or {}, job.get("seen") or {}
    if not isinstance(rel, str) or not rel.startswith("Drafts/") or ".." in rel.split("/") or not (ROOT / rel).is_file():
        raise Refused("that draft is not on this computer: %s" % rel)
    zoom = float(p.get("zoom") or 1)
    if not 1 <= zoom <= 3:
        raise Refused("a zoom is 1 to 3")
    pos = pos_of(p)
    log = []
    tools = ("draft_images.py", "fit_image_tiers.py")
    try:
        if kind == "photo_place":
            photo = resolve_photo(p.get("photo"))
            s = fs._read(ROOT / rel)
            i, count = fs.find_slot(s, seen.get("slot"))
            it = {"slot": i, "photo": photo, "alt": str(p.get("alt") or ""), "city": city_of(fs.BACKUP, photo), "pos": pos,
                  "zoom": zoom, "reuse": bool(p.get("reuse"))}
            log += fs.apply(rel, {"slots": count, "photos": [it]}, pipeline=False)
            done = "Placed %s in the slot%s." % (photo.split("/", 1)[1], _under(seen.get("slot")))
        elif kind == "photo_swap":
            photo = resolve_photo(p.get("photo"))
            plan = {"target": seen.get("target"), "photo": photo, "city": city_of(fs.BACKUP, photo), "pos": pos, "zoom": zoom,
                    "reuse": bool(p.get("reuse"))}
            if p.get("alt"):
                plan["alt"] = str(p["alt"])
            log += fs.swap(rel, plan, pipeline=False)
            done = "Swapped in %s." % photo.split("/", 1)[1]
        elif kind == "photo_crop":
            log += fs.crop(rel, {"target": seen.get("target"), "pos": pos, "zoom": zoom}, pipeline=False)
            tools = ("fit_image_tiers.py",)               # no new photo; run even when the framing was already so (a retry)
            done = "Framed again at %s, %s." % (pos, "%.2fx" % zoom if zoom > 1.001 else "no zoom")
        else:
            raise Refused("no such photo job: %s" % kind)
    except SystemExit as e:                     # fill_slots' refusals: nothing was written
        raise Refused(str(e))
    if pipeline:
        try:
            fs._pipeline(rel, log, tools)
        except SystemExit as e:                 # the draft has the photo; its tiers did not get made
            raise Refused("The draft has it, but the tiers were not made (%s). Ask for “Redo the photo tiers” once that is fixed." % e)
    if upload:
        upload_tiers(rel, log)
    log.append(done)
    return log


def _under(slot):
    h = (slot or {}).get("heading")
    return " under “%s”" % h[:60] if h else ""


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if len(argv) != 1:
        print("usage: photo_jobs.py <job.json>")
        return 1
    try:
        job = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
        for line in run(job):
            print(line)
        return 0
    except Refused as e:
        print(str(e))
        return 3
    except Exception as e:
        traceback.print_exc(limit=3, file=sys.stdout)
        print("%s: %s" % (type(e).__name__, str(e)[:300]))
        return 1


if __name__ == "__main__":
    sys.exit(main())

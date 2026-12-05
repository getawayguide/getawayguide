"""The photo files the cloud editor's box wrote, down to this computer (2026-12-04, get apps/.tmp/cloud_editor_v2/box_state).

The box cuts tiers, heroes, cards, mobile copies and city-map rasters into ITS Images/web/, which is the R2 bucket's
site/Images/web/ prefix (box-entry.sh mounts site/Images). Nothing on this computer ever writes that prefix with a file
extension (r2_archive.py leaves Images/web/ out; r2_site_tiers.py writes one extension-less key per photo, site/<base>), so
every site/Images/web/<file>.<ext> object is a file the box wrote. Kevin saved a new Estonia hero in the cloud on 12-04: the
draft came home, the eight hero-tallinn files did not, and the laptop showed (and would have published) the old hero.

    python tools/r2_web_pull.py run [--originals] [--dry-run] [--quiet]
                                                               list the prefix, bring down what the box wrote since;
                                                               --originals: then ORIGINALS DOWN (below)
    python tools/r2_web_pull.py originals [--dry-run] [--quiet]   ORIGINALS DOWN alone
    python tools/r2_web_pull.py push [--limit N] [--workers N] [--dry-run] [--quiet]
                                                               the other way: this computer's Images/web/ up (below)
    python tools/r2_web_pull.py status                         what was pulled, pushed, kept, waiting

Per object (its ETag and LastModified, from the listing; one LIST per 1,000 keys):
  * seen before with the same ETag and time: nothing (no download)
  * the local file is newer than the box's write (its mtime >= LastModified): the LAPTOP's copy wins and stays, recorded
    as "kept" (the box's version is not looked at again until the box writes that key again)
  * the local file changed in the last 2 minutes (a tier cut running on :5003): left for the next run
  * otherwise downloaded (GET), and when the bytes differ, written beside the file and moved over it (os.replace) only if
    the file has not changed since it was looked at; its mtime set to the box's write time. Byte for byte as the box wrote
    it (the ICC profile and all); nothing outside Images/web/ is ever written, nothing is ever deleted.
Its record: .tmp/r2_photos/web_pull.json. The R2 client, the .env keys and the op ledger are r2_photos.py's (the Class A
caps hold for the listing). Secrets are never printed.

Run by get apps' tools/blog_photos.py (the PC sync's photo step) in the background every `web_pull_every_min` minutes.
Tests: python tools/test_r2_web_pull.py

PUSH (2026-12-04, the other way): the box's tools open a page's REAL tier files (Crop, the launch and tier checks, fit_*),
and R2 held only what the box wrote plus r2_site_tiers.py's extension-less one-key copies, so Crop on a draft answered "a
photo isn't in the site folder". `push` puts this computer's Images/web/ files up under their own names,
site/Images/web/<rel>:
  * first, with no network: every file whose size and mtime are the ones it last settled at is skipped (the steady state
    costs a walk of the folder and NO request); only when something is new or changed is the prefix LISTed once
  * missing in R2: uploaded. In R2 and the local file is newer and differs (Content-MD5 against the ETag): uploaded. In R2
    and as new or newer than the local file: NEVER overwritten (the box's write wins; `run` brings it down)
  * every upload is conditional (2026-12-05): a key the listing did not have goes up with If-None-Match: *, a replace with
    If-Match: <the listed ETag>. A 412 means someone else (the box) wrote the key after the listing: skipped, counted as
    "r2_moved", not settled, so the next run lists it again
  * bytes as they are (the ICC profile and all), Content-Type by extension, Cache-Control "private, no-cache" (a recut keeps
    the file name, so the immutable caching of r2_photos.py's content-addressed keys would be wrong here; the Worker sets
    its own header when it serves them anyway), the sha256 as metadata, Content-MD5 checked by R2
  * every key it uploaded (or found identical) is recorded in web_pull.json with its ETag, so `run` never downloads
    them back to compare: `run` treats a key whose ETag it has on record as seen
  * r2_photos.py's ledger and caps: each put reserves against cap_gb, the daily and monthly Class A ops, C:'s free
    space and the STOP file (.tmp/r2_photos/STOP); a cap ends the run cleanly and the next run carries on from where it
    stopped (resumable: what is up is skipped without hashing, by the LIST's LastModified)

ORIGINALS DOWN (2026-12-04, queue item 20): an Edit/resize in the cloud editor saves a new ORIGINAL into the article's
folder (Images/Estonia/Estonia Before You Go/IMG_5475.jpg = R2 site/Images/...), and the draft points at it until the
tiers are cut. Only Images/web/ came down, so the laptop's copy of the draft showed a broken photo, and once the tiers
were cut the laptop still had no original for them (the archive this computer keeps). `run --originals` (or `originals`):
  * which: no LIST of the archive (about 6,000 originals). The drafts here (Drafts/Upcoming, Full Articles, Field Notes,
    a few MB of HTML read from disk, no request) name what they need: an original itself (a bare <img src=".../Images/
    <dir>/IMG_1.jpg">), or a tier (Images/web/<dir>/IMG_1-2x.webp), whose original is Images/<dir>/IMG_1.* (the stem,
    any photo type, case-insensitive, as photo_editor's resolve_original finds it). One the laptop holds costs nothing.
  * for each missing one: ONE LIST of site/Images/<dir>/<stem> (Class A; usually one key back). Nothing there, or only the
    LAPTOP's own upload (r2_archive.py writes a sha256 metadata the box's writes through the mount never carry; one HEAD,
    Class B, tells them apart): recorded in orig_checks and not asked again for a day (RECHECK_S). Explore More's cards and
    guide/hero/card files are cut from album photos and have no original under Images/: never asked. Measured 2026-12-04
    (a dry run on the real drafts and bucket): the drafts name 4,338 originals, the laptop lacked 2 (one of them the box's
    new IMG_5475-2.jpg): 2 LISTs and 1 HEAD, 6 s; after that about one LIST a day and no request in between.
  * a box-written original the laptop lacks: GET, checked against the listing (size, and the MD5 ETag when it is one),
    written beside it as a dot temp file with the box's write time as its mtime, then hard-linked to its name, which
    REFUSES an existing file: an existing file under Images/ is never overwritten or modified (feedback_image_files), even
    when R2's bytes differ. Byte for byte (the ICC profile untouched). A key written in the last 2 minutes waits; web/
    keys, folder markers (zero bytes), dot files and anything outside Images/ are never written.
  * recorded in web_pull.json "originals" (key -> etag, time, size, sha, how). r2_archive.py, the other way, never fights
    it: the file it would find here is byte-identical to the object (at worst it uploads the same bytes once, with its
    metadata). Nothing is deleted, in R2 or here.
"""
import argparse
import base64
import hashlib
import threading
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PREFIX = "site/Images/web/"
EXT = re.compile(r"\.(?:jpe?g|webp|png|gif|svg|avif)$", re.I)
SKIP = re.compile(r"(?:^|/)(?:__box_bench__|\.)")       # the box's mount benchmark; dot files
BUSY_S = 120
SKEW_S = 2.0
WEB_CACHE = "private, no-cache"
CTYPE = {".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
         ".svg": "image/svg+xml", ".avif": "image/avif"}


STATE_FIELDS = ("keys", "pushed", "originals", "orig_checks")   # the record's per-key maps, each merged on save


def sha(b):
    return hashlib.sha256(b).hexdigest()


def state_file(work):
    return Path(work) / "web_pull.json"


class _Tracked(dict):
    """a dict that remembers which entries this run set, so its save merges into what another run saved meanwhile"""
    def __init__(self, *a):
        super().__init__(*a)
        self.touched = set()

    def __setitem__(self, k, v):
        self.touched.add(k)
        super().__setitem__(k, v)


def load_state(work):
    try:
        st = json.loads(state_file(work).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {"keys": {}, "runs": []}
    for f in STATE_FIELDS:
        st[f] = _Tracked(st.get(f) or {})
    return st


class _Lock:
    """a short cross-process lock beside the record (the pull and a days-long push may run at once)"""
    def __init__(self, work):
        self.p = Path(work) / "web_pull.lock"

    def __enter__(self):
        self.p.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.p, "a+b")
        for _ in range(600):
            try:
                if sys.platform == "win32":
                    import msvcrt
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("web_pull.lock is held by another run for over a minute")

    def __exit__(self, *exc):
        try:
            if sys.platform == "win32":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self.f.close()


def save_state(work, st, runs_field=None, run_rec=None):
    """this run's entries merged into the record as it is on disk now (another run's entries kept), then written whole"""
    p = state_file(work)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _Lock(work):
        cur = load_state(work)
        for f in STATE_FIELDS:
            mine = st.get(f) or {}
            for k in getattr(mine, "touched", mine.keys()):
                if k in mine:
                    dict.__setitem__(cur[f], k, mine[k])
        if runs_field and run_rec is not None:
            cur[runs_field] = (cur.get(runs_field) or [])[-49:] + [run_rec]
        out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in cur.items()}
        tmp = p.with_name(p.name + ".%d.tmp" % os.getpid())
        tmp.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)


def listing(be, prefix=PREFIX):
    """(key, size, etag, last_modified epoch) of every object under the prefix"""
    if hasattr(be, "list_meta"):                     # the tests' stand-in
        yield from be.list_meta(prefix)
        return
    token = None
    while True:
        kw = dict(Bucket=be.bucket, Prefix=prefix, MaxKeys=1000)
        if token:
            kw["ContinuationToken"] = token
        be._count("a")
        r = be.s3.list_objects_v2(**kw)
        for o in r.get("Contents", []):
            yield o["Key"], o["Size"], str(o.get("ETag") or "").strip('"'), o["LastModified"].timestamp()
        if not r.get("IsTruncated"):
            return
        token = r["NextContinuationToken"]


def local_path(root, key):
    """the file under <root>/Images/web/ for a key, or None for anything that would land elsewhere"""
    rel = unicodedata.normalize("NFC", key[len("site/"):])
    web = (Path(root) / "Images" / "web").resolve()
    p = (Path(root) / rel).resolve()
    return p if web in p.parents else None


def _replace(tmp, dst, tries=6):
    for i in range(tries):
        try:
            os.replace(tmp, dst)
            return True
        except PermissionError:                      # the photo server is reading it this instant (Windows)
            time.sleep(0.2 * (i + 1))
    try:
        os.unlink(tmp)
    except OSError:
        pass
    return False


def run(be, root=ROOT, work=None, dry=False, log=print, now=None, originals=False):
    """one pass; returns the counts (with `originals`, the ORIGINALS DOWN pass after it, recorded in the same save)"""
    work = Path(work) if work is not None else Path(root) / ".tmp" / "r2_photos"
    st = load_state(work)
    keys = st.setdefault("keys", {})
    n = {"listed": 0, "same": 0, "pulled": 0, "identical": 0, "kept_local_newer": 0, "busy": 0, "moved_meanwhile": 0,
         "locked": 0, "refused": 0, "errors": 0}
    t_now = now if now is not None else time.time()
    for key, size, etag, lm in listing(be):
        if not EXT.search(key) or SKIP.search(key[len(PREFIX):]):
            continue
        n["listed"] += 1
        rec = keys.get(key)
        if rec and rec.get("etag") == etag:              # the same object version (pulled, pushed from here, or kept)
            n["same"] += 1
            continue
        dst = local_path(root, key)
        if dst is None:
            n["refused"] += 1
            continue
        try:
            st0 = dst.stat()
        except OSError:
            st0 = None
        if st0 is not None:
            if t_now - st0.st_mtime < BUSY_S:
                n["busy"] += 1                       # being written here right now: the next run looks again
                continue
            if st0.st_mtime >= lm - SKEW_S:
                keys[key] = {"etag": etag, "lm": lm, "how": "kept: the laptop's copy is newer", "at": t_now}
                n["kept_local_newer"] += 1
                continue
        if dry:
            log("  would pull %s (%d bytes)" % (key, size))
            n["pulled"] += 1
            continue
        try:
            data = be.get(key)
        except Exception as e:
            n["errors"] += 1
            log("  %s: %s" % (key, str(e)[:200]))
            continue
        h = sha(data)
        if st0 is not None and dst.is_file() and sha(dst.read_bytes()) == h:
            keys[key] = {"etag": etag, "lm": lm, "sha": h, "how": "same bytes", "at": t_now}
            n["identical"] += 1
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(".%s.r2pull.tmp" % dst.name)
        tmp.write_bytes(data)
        os.utime(tmp, (lm, lm))
        try:
            st1 = dst.stat()
        except OSError:
            st1 = None
        if (st0 is None) != (st1 is None) or (st0 is not None and (st1.st_mtime_ns, st1.st_size) != (st0.st_mtime_ns, st0.st_size)):
            os.unlink(tmp)                           # the laptop wrote it while this was downloading: its copy stays
            n["moved_meanwhile"] += 1
            continue
        if not _replace(tmp, dst):
            n["locked"] += 1
            continue
        keys[key] = {"etag": etag, "lm": lm, "sha": h, "how": "pulled", "at": t_now}
        n["pulled"] += 1
        log("  pulled %s" % key[len("site/"):])
    if originals:
        n.update(originals_down(be, root, work, dry=dry, log=log, now=t_now, st=st))
    if not dry:
        save_state(work, st, "runs", dict(n, at=t_now))
    return n


# ------------------------------------------------------------------ ORIGINALS DOWN (2026-12-04, below)
ORIG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}     # photo_editor's resolve_original set, and HEIF
DRAFT_FOLDERS = ("Upcoming", "Full Articles", "Field Notes")       # draft_paths.WORK
FURNITURE = {"flags", "icons", "og", "ui", "search", "continents", "Index", "Bio", "dest-cards", "city-maps", "itinerary-maps",
             "explore"}                                           # photo_editor's _FURNITURE, and Explore More's cut cards
DERIVED = re.compile(r"^(?:guide-card|card|hero)-", re.I)          # cut from album photos: no original under Images/ to fetch
TIER = re.compile(r"-(?:mob-)?[123]x\.[A-Za-z0-9]+$")
ATTR = re.compile(r"""\b(srcset|src|href|data-src|data-srcset|content|poster)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"]*))\s*\)""", re.I)
RECHECK_S = 86400                     # a referenced original R2 does not hold (or holds as the laptop's own) is asked again a day later


def page_refs(text):
    """every Images/... path a page names (src, srcset, href, content, poster, CSS url()), decoded, as repo paths"""
    import html as _html
    from urllib.parse import unquote
    vals = []
    for m in ATTR.finditer(text):
        v = m.group(2) if m.group(2) is not None else m.group(3)
        if m.group(1).lower().endswith("srcset"):
            for part in _html.unescape(v).split(","):          # "url 758w, url 1148w": the descriptor dropped
                part = part.strip()
                bits = part.rsplit(None, 1)
                vals.append(bits[0] if len(bits) == 2 and re.fullmatch(r"[\d.]+[wx]", bits[1]) else part)
        else:
            vals.append(_html.unescape(v))
    for m in CSS_URL.finditer(text):
        vals.append(_html.unescape(next(g for g in m.groups() if g is not None)))
    out = set()
    for v in vals:
        i = v.find("Images/")
        if i < 0 or (i and v[i - 1] not in "/\"' "):
            continue
        rel = unquote(re.split(r"[?#]", v[i:], 1)[0]).strip()
        if rel and ".." not in rel.split("/") and "\\" not in rel:
            out.add(unicodedata.normalize("NFC", rel))
    return out


def wanted_originals(root):
    """{stem path ('Images/<dir>/<stem>'): exact file name or None (any photo type)} of the originals the drafts need:
    an original a draft names itself (a bare <img src="../Images/<dir>/IMG_1.jpg">, what an Edit/resize in the cloud saves
    until the tiers are cut), and the original behind every tier a draft names (Images/web/<dir>/IMG_1-2x.webp ->
    Images/<dir>/IMG_1.*, the way photo_editor's resolve_original finds it), whatever the laptop already holds"""
    want = {}
    for f in DRAFT_FOLDERS:
        for p in sorted((Path(root) / "Drafts" / f).glob("*/*.html")):
            if p.parent.name.startswith("."):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for rel in page_refs(text):
                sub = rel[len("Images/"):]
                if sub.startswith("web/"):
                    s2 = sub[len("web/"):]
                    if "/" not in s2 or s2.split("/", 1)[0] in FURNITURE or not TIER.search(s2) or DERIVED.match(s2.rsplit("/", 1)[1]):
                        continue                         # site furniture, or a web file with no original (heroes, cards)
                    want["Images/" + TIER.sub("", s2)] = None      # any photo type with that stem
                elif "/" in sub and os.path.splitext(sub)[1].lower() in ORIG_EXT and not any(x.startswith(".") for x in sub.split("/")):
                    stem = "Images/" + os.path.splitext(sub)[0]
                    if want.get(stem, "") is not None:   # a tier ref already asks for any type: that covers it
                        want[stem] = sub.rsplit("/", 1)[1]
    return want


def _variants(name):
    return {name, unicodedata.normalize("NFC", name), unicodedata.normalize("NFD", name)}


def has_local(root, stem_path, exact):
    """does the laptop hold that original already (any photo type with that stem, case-insensitive; or the exact file)?"""
    folder = Path(root) / os.path.dirname(stem_path)
    if exact:
        return any((folder / v).exists() for v in _variants(exact))
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    stem = unicodedata.normalize("NFC", os.path.basename(stem_path)).lower()
    return any(unicodedata.normalize("NFC", os.path.splitext(x)[0]).lower() == stem and os.path.splitext(x)[1].lower() in ORIG_EXT
               for x in names)


def original_path(root, key):
    """the file under <root>/Images/ (never Images/web/) for an original's key, or None for anything that would land elsewhere"""
    if not key.startswith("site/Images/") or key.startswith("site/Images/web/"):
        return None
    rel = unicodedata.normalize("NFC", key[len("site/"):])
    if any(x in ("", ".", "..") or x.startswith(".") for x in rel.split("/")):
        return None
    images = (Path(root) / "Images").resolve()
    p = (Path(root) / rel).resolve()
    if images not in p.parents or (images / "web") in p.parents or p == images / "web":
        return None
    return p


def head_meta(be, key):
    """(size, etag, last_modified epoch, user metadata) of one object, or None"""
    if hasattr(be, "head_meta"):                    # the tests' stand-in
        return be.head_meta(key)
    from botocore.exceptions import ClientError
    be._count("b")
    try:
        r = be.s3.head_object(Bucket=be.bucket, Key=key)
    except ClientError as e:
        if str(e.response.get("Error", {}).get("Code")) in ("404", "NoSuchKey", "NotFound"):
            return None
        raise
    return r["ContentLength"], str(r.get("ETag") or "").strip('"'), r["LastModified"].timestamp(), dict(r.get("Metadata") or {})


def _place_new(tmp, dst):
    """tmp -> dst ONLY if dst does not exist (never over a file): a hard link refuses an existing name on every OS"""
    try:
        os.link(tmp, dst)
        return True
    except FileExistsError:
        return False
    except OSError:
        if sys.platform != "win32":
            raise
        try:
            os.rename(tmp, dst)                      # no hard links on this volume: Windows' rename refuses an existing name too
            return True
        except FileExistsError:
            return False
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def originals_down(be, root=ROOT, work=None, dry=False, log=print, now=None, st=None):
    """the originals the box saved that the drafts here need and this computer lacks, down into Images/ (module docstring,
    ORIGINALS DOWN); returns the counts. With `st` it records into that record (run() saves it), else it saves its own."""
    work = Path(work) if work is not None else Path(root) / ".tmp" / "r2_photos"
    own = st is None
    if own:
        st = load_state(work)
    recs, checks = st.setdefault("originals", _Tracked()), st.setdefault("orig_checks", _Tracked())
    t_now = now if now is not None else time.time()
    n = {"orig_wanted": 0, "orig_missing": 0, "orig_settled": 0, "orig_listed": 0, "orig_pulled": 0, "orig_laptop": 0,
         "orig_local": 0, "orig_none": 0, "orig_busy": 0, "orig_refused": 0, "orig_errors": 0}
    want = wanted_originals(root)
    n["orig_wanted"] = len(want)
    for stem_path, exact in sorted(want.items()):
        if has_local(root, stem_path, exact):
            continue
        n["orig_missing"] += 1
        c = checks.get(stem_path)
        if c and t_now - c.get("at", 0) < RECHECK_S:
            n["orig_settled"] += 1                   # asked R2 within the day: nothing there for us (or the laptop's own)
            continue
        folder, stem = os.path.dirname(stem_path), unicodedata.normalize("NFC", os.path.basename(stem_path)).lower()
        n["orig_listed"] += 1
        hits = []
        try:
            for key, size, etag, lm in listing(be, "site/" + unicodedata.normalize("NFC", stem_path)):
                kdir, name = key.rsplit("/", 1)
                if kdir != "site/" + unicodedata.normalize("NFC", folder) or name.startswith(".") or size <= 0:
                    continue                         # a deeper folder, a dot file, a folder marker
                base, ext = os.path.splitext(name)
                if ext.lower() not in ORIG_EXT or unicodedata.normalize("NFC", base).lower() != stem:
                    continue                         # IMG_1 Copy.jpg for IMG_1, a sidecar
                if exact and unicodedata.normalize("NFC", name).lower() != unicodedata.normalize("NFC", exact).lower():
                    continue
                hits.append((key, size, etag, lm))
        except Exception as e:
            n["orig_errors"] += 1
            log("  originals: listing %s: %s" % (stem_path, str(e)[:200]))
            continue
        settled = True
        for key, size, etag, lm in hits:
            dst = original_path(root, key)
            if dst is None:
                n["orig_refused"] += 1
                continue
            if dst.exists():
                n["orig_local"] += 1                 # a type the stem test missed, or it arrived meanwhile: never touched
                continue
            if t_now - lm < BUSY_S:
                n["orig_busy"] += 1                  # the box is writing it right now: the next run
                settled = False
                continue
            rec = recs.get(key)
            if rec and rec.get("etag") == etag and rec.get("how") == "laptop's own upload":
                n["orig_laptop"] += 1
                continue
            try:
                h = head_meta(be, key)
            except Exception as e:
                n["orig_errors"] += 1
                settled = False
                log("  originals: %s: %s" % (key, str(e)[:200]))
                continue
            if h is None:
                continue                             # gone since the listing
            if (h[3] or {}).get("sha256"):
                # r2_archive.py's upload (it writes the sha256 metadata; the box's writes through the mount carry none): the
                # laptop's own original, which it no longer has here. Never brought back.
                recs[key] = {"etag": etag, "lm": lm, "size": size, "how": "laptop's own upload", "at": t_now}
                n["orig_laptop"] += 1
                continue
            if dry:
                log("  would pull the original %s (%d bytes)" % (key, size))
                n["orig_pulled"] += 1
                continue
            try:
                data = be.get(key)
            except Exception as e:
                n["orig_errors"] += 1
                settled = False
                log("  originals: %s: %s" % (key, str(e)[:200]))
                continue
            if len(data) != size or (re.fullmatch(r"[0-9a-f]{32}", etag or "") and hashlib.md5(data).hexdigest() != etag):
                n["orig_errors"] += 1                # not the bytes R2 listed (a write landing between the two): the next run
                settled = False
                log("  originals: %s: the bytes differ from the listing; left for the next run" % key)
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(".%s.r2pull.tmp" % dst.name)
            tmp.write_bytes(data)
            os.utime(tmp, (lm, lm))                  # the box's write time: its tiers (cut after it) stay newer than it
            if not _place_new(tmp, dst):
                n["orig_local"] += 1                 # the laptop made that file during the download: its copy stays
                continue
            recs[key] = {"etag": etag, "lm": lm, "size": size, "sha": sha(data), "how": "pulled", "at": t_now}
            n["orig_pulled"] += 1
            log("  pulled the original %s" % key[len("site/"):])
        if settled and not dry:
            checks[stem_path] = {"at": t_now, "found": len(hits)}
    if own and not dry:
        save_state(work, st, "orig_runs", dict(n, at=t_now))
    return n


def hash_file(path):
    """(sha256 hex, md5 base64), as r2_photos.hash_file"""
    sh, md = hashlib.sha256(), hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            sh.update(chunk)
            md.update(chunk)
    return sh.hexdigest(), base64.b64encode(md.digest()).decode()


def local_files(root):
    """(path, repo rel) of every photo file under <root>/Images/web/, dot files and the box's bench folder left out"""
    base = Path(root) / "Images" / "web"
    for d, dirs, names in os.walk(base):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x != "__box_bench__")
        for nm in sorted(names):
            if EXT.search(nm) and not nm.startswith("."):
                p = Path(d) / nm
                yield p, unicodedata.normalize("NFC", p.relative_to(root).as_posix())


class Precondition(Exception):
    """R2 answered 412: the object is no longer what the listing showed (someone else wrote it meanwhile)"""


def put_condition(listed):
    """the condition of an upload: a key the listing did not have must still be missing (If-None-Match: *), a listed one
    must still be the version listed (If-Match: its ETag)"""
    if listed is None:
        return {"IfNoneMatch": "*"}
    etag = str(listed[1] or "").strip('"')
    return {"IfMatch": '"%s"' % etag} if etag else {}


def _put(be, key, path, ctype, sha_hex, md5_b64, cond=None):
    """one CONDITIONAL upload (put_condition); returns the ETag R2 gave it. A 412 raises Precondition: the box (or another
    run) wrote the key after the listing, and its write wins (2026-12-05 launch test: the put used to be unconditional)."""
    cond = dict(cond or {})
    if hasattr(be, "put_meta"):                      # the tests' stand-in
        return be.put_meta(key, Path(path).read_bytes(), ctype, WEB_CACHE, sha_hex, md5_b64, **cond)
    be._count("a")
    try:
        with open(path, "rb") as f:
            r = be.s3.put_object(Bucket=be.bucket, Key=key, Body=f, ContentType=ctype, CacheControl=WEB_CACHE,
                                 ContentMD5=md5_b64, Metadata={"sha256": sha_hex}, **cond)
    except Exception as e:
        resp = getattr(e, "response", None) or {}
        code = str((resp.get("Error") or {}).get("Code") or "")
        status = (resp.get("ResponseMetadata") or {}).get("HTTPStatusCode")
        if status == 412 or code in ("PreconditionFailed", "412"):
            raise Precondition(key) from None
        raise
    return str(r.get("ETag") or "").strip('"') or base64.b64decode(md5_b64).hex()


def push(be, root=ROOT, work=None, ledger=None, caps=None, rate=None, dry=False, log=print, limit=None, workers=1, now=None,
         stop_exc=()):
    """this computer's Images/web/ up to site/Images/web/<rel> (module docstring, PUSH); returns the counts"""
    work = Path(work) if work is not None else Path(root) / ".tmp" / "r2_photos"
    st = load_state(work)
    keys, settled = st.setdefault("keys", {}), st.setdefault("pushed", {})
    n = {"files": 0, "settled": 0, "candidates": 0, "pushed": 0, "bytes": 0, "identical": 0, "r2_newer": 0, "busy": 0,
         "moved_meanwhile": 0, "r2_moved": 0, "errors": 0, "stopped": ""}
    t_now = now if now is not None else time.time()
    cands = []
    for p, rel in local_files(root):
        n["files"] += 1
        try:
            s = p.stat()
        except OSError:
            continue
        if settled.get(rel) == [s.st_size, s.st_mtime_ns]:
            n["settled"] += 1
            continue
        cands.append((p, rel, s))
    n["candidates"] = len(cands)
    if not cands:
        return n                                     # nothing new here: no request at all
    remote = {k: (size, etag, lm) for k, size, etag, lm in listing(be)}
    lock = threading.Lock()
    todo = []
    for p, rel, s in cands:
        key = "site/" + rel
        r = remote.get(key)
        if t_now - s.st_mtime < BUSY_S:
            n["busy"] += 1                           # being cut right now: the next run
            continue
        if r is not None and s.st_mtime <= r[2] + SKEW_S:
            n["r2_newer"] += 1                       # R2's is as new or newer (the box's write, or already up): never over it
            settled[rel] = [s.st_size, s.st_mtime_ns]
            if r[1] and key not in keys:
                keys[key] = {"etag": r[1], "lm": r[2], "how": "already up (push)", "at": t_now}
            continue
        todo.append((p, rel, s, key, r))
    if limit:
        todo = todo[:int(limit)]

    def one(item):
        p, rel, s, key, r = item
        if dry and r is None:                        # missing in R2: it would go up; no need to read it to say so
            with lock:
                n["pushed"] += 1
                n["bytes"] += s.st_size
            return
        info = ledger.file_info(p, s) if ledger else None
        if info and info.get("md5"):
            sha_hex, md5_b64 = info["sha256"], info["md5"]
        else:
            sha_hex, md5_b64 = hash_file(p)
            if ledger:
                ledger.set_file(p, s, sha_hex, md5_b64, None)
        md5_hex = base64.b64decode(md5_b64).hex()
        if r is not None and r[1] == md5_hex:
            with lock:
                keys[key] = {"etag": r[1], "lm": r[2], "sha": sha_hex, "how": "same bytes (push)", "at": t_now}
                settled[rel] = [s.st_size, s.st_mtime_ns]
                n["identical"] += 1
            return
        if dry:
            with lock:
                n["pushed"] += 1
                n["bytes"] += s.st_size
            log("  would push %s (%d bytes)" % (rel, s.st_size))
            return
        if caps:
            caps.reserve(s.st_size, is_new=r is None)
        try:
            if rate:
                rate.wait()
            t0 = time.time()
            try:
                etag = _put(be, key, p, CTYPE.get(p.suffix.lower(), "application/octet-stream"), sha_hex, md5_b64,
                            cond=put_condition(r))
            except Precondition:
                # someone else wrote the key after the listing: theirs stays, nothing is settled, so the next run lists
                # it again (and `run` brings the box's write down when it is newer)
                with lock:
                    n["r2_moved"] += 1
                log("  skipped %s: R2's copy changed after the listing (someone else wrote it; the next run looks again)" % rel)
                return
            if ledger:
                ledger.record(key, s.st_size, sha_hex, "web", "", sha_hex, time.time() - t0, getattr(be, "name", ""))
        finally:
            if caps:
                caps.release(s.st_size)
        s2 = p.stat()
        with lock:
            keys[key] = {"etag": etag, "lm": time.time(), "sha": sha_hex, "how": "pushed", "at": t_now}
            if (s2.st_size, s2.st_mtime_ns) == (s.st_size, s.st_mtime_ns):
                settled[rel] = [s.st_size, s.st_mtime_ns]
            else:
                n["moved_meanwhile"] += 1            # cut again while it went up: the next run sends the new one
            n["pushed"] += 1
            n["bytes"] += s.st_size
            if n["pushed"] % 50 == 0:
                save_state(work, st)                 # resumable mid-run (merged with the pull's own saves)
        log("  pushed %s" % rel)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as ex:
        futs = [ex.submit(one, it) for it in todo]
        for f in futs:
            try:
                f.result()
            except stop_exc as e:                    # a cap: the rest waits for the next run
                if not n["stopped"]:
                    n["stopped"] = str(e)
                    for g in futs:
                        g.cancel()
            except Exception as e:
                n["errors"] += 1
                log("  push error: %s" % str(e)[:200])
    if not dry:
        save_state(work, st, "push_runs", dict(n, at=t_now))
    return n


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=["run", "push", "originals", "status"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--limit", type=int, help="push: at most this many uploads this run")
    ap.add_argument("--workers", type=int, help="push: uploads at once (default: r2_photos' workers)")
    ap.add_argument("--originals", action="store_true", help="run: also the ORIGINALS DOWN pass (blog_photos' web_pull_originals)")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(HERE))
    import r2_photos as r2
    if a.cmd == "status":
        st = load_state(r2.WORK)
        last = (st.get("runs") or [None])[-1]
        hows = {}
        for r in st.get("keys", {}).values():
            hows[r.get("how")] = hows.get(r.get("how"), 0) + 1
        print("keys on record: %d %s; last pull: %s" % (len(st.get("keys", {})), hows, last))
        print("settled for push: %d files; last push: %s" % (len(st.get("pushed", {})), (st.get("push_runs") or [None])[-1]))
        ohows = {}
        for r in st.get("originals", {}).values():
            ohows[r.get("how")] = ohows.get(r.get("how"), 0) + 1
        lastp = next((r for r in reversed((st.get("runs") or []) + (st.get("orig_runs") or [])) if "orig_wanted" in r), None)
        print("originals on record: %d %s; stems asked within the day: %d; last originals pass: %s" % (
            len(st.get("originals", {})), ohows,
            sum(1 for c in st.get("orig_checks", {}).values() if time.time() - c.get("at", 0) < RECHECK_S), lastp))
        return 0
    ledger = r2.Ledger(r2.WORK / "ledger.sqlite")
    cfg = r2.load_cfg()
    o = ledger.ops()
    if o["day_a"] + 5 > int(cfg["daily_ops"]) or o["month_a"] + 5 > min(int(cfg["monthly_ops"]), r2.HARD_MONTHLY_OPS):
        print("  r2_web_pull: the Class A caps are reached for now; nothing listed")
        return 0
    be = r2.S3Backend(cfg, r2.load_env(), ledger)
    if a.cmd == "push":
        if sys.platform == "win32":                  # below normal, like r2_photos.py: the editor first
            import ctypes
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
        r2.WORK.mkdir(parents=True, exist_ok=True)
        caps = r2.Caps(cfg, ledger, r2.WORK)
        n = push(be, ROOT, r2.WORK, ledger=ledger, caps=caps, rate=r2.Rate(cfg["puts_per_sec"]), dry=a.dry_run,
                 log=(lambda *x: None) if a.quiet else print, limit=a.limit, workers=a.workers or cfg.get("workers", 3),
                 stop_exc=(r2.Stop,))
        print("  r2_web_pull push: " + ", ".join("%s %s" % kv for kv in n.items() if kv[1]))
        return 1 if n["errors"] else 0
    quiet = (lambda *x: None) if a.quiet else print
    if a.cmd == "originals":
        n = originals_down(be, ROOT, r2.WORK, dry=a.dry_run, log=quiet)
        print("  r2_web_pull originals: " + ", ".join("%s %d" % kv for kv in n.items() if kv[1]))
        return 1 if n["orig_errors"] else 0
    n = run(be, ROOT, r2.WORK, dry=a.dry_run, log=quiet, originals=a.originals)
    print("  r2_web_pull: " + ", ".join("%s %d" % kv for kv in n.items() if kv[1]))
    return 1 if n["errors"] or n.get("orig_errors") else 0


if __name__ == "__main__":
    sys.exit(main())

"""The R2 photo pipeline: Kevin's album photos into the private R2 bucket `blog-photos`.

Phase F groundwork of the cloud editor plan (get apps/.tmp/phone_buildout/plan.md, section (c)). Kevin, 2026-11-30:
"let's go full speed ahead with the cloud build out": every album, videos excluded, the originals too (to edit photos
online later), active countries first.

What goes up, per photo (the top-level image files of ~/Backup/<Album>/; video posters, videos, _live/ and _meta skipped):

    orig/<album>/<stem>-<sha12>.<ext>    the file byte for byte, no re-encode. GPS stays in it: the bucket is private.
    view/<album>/<stem>-<sha12>.webp     2048 px long edge, WebP q80
    thumb/<album>/<stem>-<sha12>.webp    400 px long edge, WebP q72

The two derived copies carry the source's ICC profile (the photos are Display P3; dropping it turns them grey, CLAUDE.md
Image System) and an EXIF block holding ONLY the capture time (DateTimeOriginal, its offset and sub-seconds): GPS, XMP,
camera, everything else is gone. They are turned upright (exif_transpose), never enlarged. <sha12> is the ORIGINAL's
sha256, so a key never changes meaning and a cached copy is never stale.

Per album: manifest/albums/<album>.json, D1-friendly (a flat `rows` array, one object of scalars per photo), and
manifest/albums.json listing every album; both also written to .tmp/r2_photos/manifest/. Later phases list albums from
these, never by listing the bucket.

Order: albums of the `first` countries (Tunisia, once its album exists), then albums of every country with a draft in
Drafts/Upcoming or Drafts/Full Articles, then the rest; newest first inside each group. The derived copies of every
album go up before any original (the phone can browse after ~7 GB, the 40 GB of originals follow).

Safety: a local ledger (.tmp/r2_photos/ledger.sqlite) makes runs resumable and idempotent (a key already up with the
same size is skipped; with the S3 API a key missing from the ledger is HEADed first, a Class B op). Hard stops: the
stored total would pass cap_gb (48, GiB as R2 bills), the day's or month's Class A ops (60k / 900k, never over 1M),
C: under min_free_gb (8), the scratch folder over 1 GB, or a file named STOP in .tmp/r2_photos (the clean way to halt
a long run; delete it to carry on). Rate-limited (puts_per_sec); runs below normal priority. Nothing under Images/ or Backup/ is
ever written; secrets come from .env only and are never printed.

    python tools/r2_photos.py plan                       order, counts, projected totals (no network)
    python tools/r2_photos.py probe                      authenticated check: list, put+get+delete a tiny object
    python tools/r2_photos.py pilot --album "Kosovo (2025)" --limit 30 [--via wrangler]
    python tools/r2_photos.py run [--album A ...] [--kinds thumb,view,orig] [--limit N] [--dry-run]
    python tools/r2_photos.py status                     what the ledger says is up
    python tools/r2_photos.py reconcile                  list the bucket into the ledger (1 Class A op per 1,000 keys)

Tests: python tools/test_r2_photos.py
"""
import argparse
import base64
import datetime as _dt
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from PIL import Image, ImageCms, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
    HEIC_OK = True
except ImportError:                                    # the photo editor's path; without it HEICs cannot be derived
    HEIC_OK = False

Image.MAX_IMAGE_PIXELS = None                          # 48 MP iPhone ProRAW exports are not decompression bombs

ROOT = Path(__file__).resolve().parent.parent
BACKUP = Path(os.environ.get("R2_PHOTOS_BACKUP") or (Path.home() / "Backup"))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parent))
import state_paths as _state  # noqa: E402  (where the editor's state lives: .tmp/ or Drafts/_state/, BLOG_STATE)
# a test's R2_PHOTOS_BACKUP keeps its own picks; otherwise where tools/state_paths.py says (BLOG_STATE)
PICKS = BACKUP / "_meta" / "picks.json" if os.environ.get("R2_PHOTOS_BACKUP") else _state.picks_file(default=BACKUP / "_meta" / "picks.json")
CFG_PATH = ROOT / "tools" / "r2_photos.json"
WORK = Path(os.environ.get("R2_PHOTOS_WORK") or (ROOT / ".tmp" / "r2_photos"))
GIB = 1 << 30
HARD_MONTHLY_OPS = 1_000_000                           # R2's free Class A allowance; no setting can go past it

IMG_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp"}
THUMB_RE = re.compile(r"\.[A-Za-z0-9]+thumb_\d+\.[A-Za-z0-9]+$")   # video posters (<hash>.jpgthumb_00001.jpg)
EDITED_RE = re.compile(r"\(\d+\)$")                    # IMG_2305(1).jpg: an edited copy beside its original
YEAR_RE = re.compile(r"\((\d{4})\)\s*$")
CTYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".heic": "image/heic",
          ".heif": "image/heif", ".webp": "image/webp", ".json": "application/json"}
CACHE_CONTROL = "private, max-age=31536000, immutable"
KINDS = ("thumb", "view", "orig")
EXIF_KEEP = (36867, 36881, 37521)                      # DateTimeOriginal, OffsetTimeOriginal, SubSecTimeOriginal

DEFAULTS = {"bucket": "blog-photos", "account_id": "", "cap_gb": 48, "daily_ops": 60000, "monthly_ops": 900000,
            "min_free_gb": 8, "scratch_max_mb": 1024, "puts_per_sec": 8, "workers": 3, "thumb_px": 400,
            "thumb_q": 72, "view_px": 2048, "view_q": 80, "webp_method": 2, "first": ["tunisia"], "album_countries": {},
            "album_years": {}}


class Stop(Exception):
    """A hard stop: a cap was reached. The run ends cleanly; the next run resumes."""


def load_cfg(path=CFG_PATH):
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(Path(path).read_text(encoding="utf-8-sig")))
    except FileNotFoundError:
        pass
    cfg["monthly_ops"] = min(int(cfg["monthly_ops"]), HARD_MONTHLY_OPS)
    return cfg


def load_env(path=ROOT / ".env"):
    """R2 keys from the environment, else the repo's .env. Values are never printed."""
    vals = {}
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    for k in ("R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_ENDPOINT", "R2_ACCOUNT_ID"):
        if os.environ.get(k):
            vals[k] = os.environ[k]
    return vals


# ---------------------------------------------------------------- names and keys

def nfc(s):
    return unicodedata.normalize("NFC", s)


def fold(s):
    """ASCII, the way the repo folds Türkiye to Turkiye (hero_picker._web_country): NFKD, accents dropped."""
    return unicodedata.normalize("NFKD", nfc(s)).encode("ascii", "ignore").decode()


def album_slug(name):
    """'Amsterdam _ Utrecht (2023)' -> 'amsterdam-utrecht-2023', 'Türkiye (2026)' -> 'turkiye-2026'."""
    s = re.sub(r"[^a-z0-9]+", "-", fold(name).lower()).strip("-")
    return s or "album-" + hashlib.sha256(nfc(name).encode()).hexdigest()[:8]


def stem_slug(stem):
    """File stem, ASCII-safe, case kept: 'IMG_2305(1)' -> 'IMG_2305-1'."""
    s = re.sub(r"[^A-Za-z0-9_.-]+", "-", fold(stem)).strip("-.")[:80]
    return s or "photo"


def keys_for(album, filename, sha):
    a, p = album_slug(album), Path(filename)
    base = f"{a}/{stem_slug(p.stem)}-{sha[:12]}"
    return {"thumb": f"thumb/{base}.webp", "view": f"view/{base}.webp", "orig": f"orig/{base}{p.suffix.lower()}"}


def manifest_key(album):
    return f"manifest/albums/{album_slug(album)}.json"


# ---------------------------------------------------------------- albums, countries, order

def is_photo(p):
    return (p.is_file() and p.suffix.lower() in IMG_EXTS and not THUMB_RE.search(p.name)
            and not p.name.startswith(("_", ".")))


def list_albums(backup=BACKUP):
    return sorted((d for d in Path(backup).iterdir() if d.is_dir() and not d.name.startswith(("_", "."))),
                  key=lambda d: d.name.lower())


def album_photos(d):
    return sorted((p for p in Path(d).iterdir() if is_photo(p)), key=lambda p: p.name.lower())


def album_year(d, cfg):
    name = nfc(Path(d).name)
    if name in cfg.get("album_years", {}):
        return int(cfg["album_years"][name])
    m = YEAR_RE.search(name)
    if m:
        return int(m.group(1))
    try:
        return _dt.datetime.fromtimestamp(max(p.stat().st_mtime for p in album_photos(d))).year
    except ValueError:
        return 0


def album_countries(name, cfg):
    name = nfc(name)
    if name in cfg.get("album_countries", {}):
        return list(cfg["album_countries"][name])
    base = YEAR_RE.sub("", name)
    base = re.sub(r"\s+\d+(\.\d+)?\s*$", "", base.strip())          # "Greece 2.0" -> "Greece"
    return [album_slug(base)]


def draft_countries(root=ROOT):
    out = set()
    for sub in ("Upcoming", "Full Articles"):
        d = Path(root) / "Drafts" / sub
        if d.is_dir():
            out |= {album_slug(c.name) for c in d.iterdir() if c.is_dir() and not c.name.startswith(".")}
    return out


def ordered_albums(cfg, backup=BACKUP, root=ROOT):
    """[(album dir, group, countries, year)]: group 0 = `first` countries, 1 = countries with drafts, 2 = the rest;
    newest first inside a group."""
    first, active = set(cfg.get("first") or []), draft_countries(root)
    rows = []
    for d in list_albums(backup):
        cs = album_countries(d.name, cfg)
        g = 0 if first & set(cs) else 1 if active & set(cs) else 2
        rows.append((d, g, cs, album_year(d, cfg)))
    rows.sort(key=lambda r: (r[1], -r[3], r[0].name.lower()))
    return rows


def load_picks(path=PICKS):
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    return {nfc(k): v for k, v in raw.items()}


# ---------------------------------------------------------------- hashing, metadata, derive

def hash_file(path):
    sha, md5 = hashlib.sha256(), hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            sha.update(chunk)
            md5.update(chunk)
    return sha.hexdigest(), base64.b64encode(md5.digest()).decode()


def icc_desc(icc):
    if not icc:
        return ""
    try:
        return ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(icc))).strip()
    except Exception:
        return "unreadable"


def capture_time(exif):
    """(local ISO time, offset or None) from DateTimeOriginal, else IFD0 DateTime."""
    sub = exif.get_ifd(0x8769)
    raw = sub.get(36867) or exif.get(306)
    if not raw or not isinstance(raw, str):
        return None, None
    m = re.match(r"(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})", raw.strip())
    if not m or m.group(1) == "0000":
        return None, None
    t = "%s-%s-%sT%s:%s:%s" % m.groups()
    ss = str(sub.get(37521) or "").strip()
    if ss.isdigit():
        t += "." + ss[:3]
    off = str(sub.get(36881) or "").strip()
    return t, (off if re.fullmatch(r"[+-]\d{2}:\d{2}", off) else None)


def to_utc(t, off):
    if not t or not off:
        return None
    try:
        dt = _dt.datetime.fromisoformat(t + off)
        return dt.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def minimal_exif(exif):
    """EXIF bytes holding only the capture time (no GPS, camera, orientation, maker notes)."""
    sub = exif.get_ifd(0x8769)
    keep = {t: sub[t] for t in EXIF_KEEP if sub.get(t)}
    if 36867 not in keep and isinstance(exif.get(306), str):
        keep[36867] = exif.get(306)
    if not keep:
        return b""
    e = Image.Exif()
    e[0x8769] = keep
    return e.tobytes()


def _flatten(im):
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        return bg
    return im.convert("RGB")


def derive(path, cfg, kinds=("thumb", "view")):
    """One decode -> {kind: (webp bytes, w, h)} plus the photo's metadata. ICC grabbed BEFORE convert and passed on;
    EXIF reduced to the capture time; upright via exif_transpose; never enlarged."""
    with Image.open(path) as src:
        return _derive(src, cfg, kinds)


def _derive(src, cfg, kinds):
    icc = src.info.get("icc_profile")                   # grab BEFORE convert()
    exif = src.getexif()
    meta = describe(src, exif, icc)
    out = {}
    if kinds:
        vp = int(cfg["view_px"])
        if src.format == "JPEG":
            src.draft("RGB", (vp, vp))                  # JPEG DCT scaling: a big speed-up, still >= vp
        src.thumbnail((vp, vp), Image.Resampling.LANCZOS, reducing_gap=3.0)
        im = ImageOps.exif_transpose(src)               # pillow-heif already applied irot/imir and reset the tag
        if im.mode == "CMYK":                           # rare print exports: to sRGB through their own profile
            if icc:
                srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
                im = ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(icc)), srgb, outputMode="RGB")
                icc = srgb.tobytes()
            else:
                im = im.convert("RGB")
        im = _flatten(im)
        ex = minimal_exif(exif)
        for kind, px, q in (("view", vp, cfg["view_q"]), ("thumb", int(cfg["thumb_px"]), cfg["thumb_q"])):
            if kind not in kinds:
                continue
            k = im if kind == "view" else im.copy()
            if kind == "thumb":
                k.thumbnail((px, px), Image.Resampling.LANCZOS, reducing_gap=3.0)
            kw = {"quality": int(q), "method": int(cfg.get("webp_method", 2))}   # 4 doubled the time for 2% less
            if icc:
                kw["icc_profile"] = icc
            if ex:
                kw["exif"] = ex
            buf = io.BytesIO()
            k.save(buf, "WEBP", **kw)
            out[kind] = (buf.getvalue(), k.width, k.height)
    return out, meta


def describe(im, exif, icc):
    w, h = im.size
    try:
        if int(exif.get(0x0112, 1) or 1) in (5, 6, 7, 8):
            w, h = h, w
    except (TypeError, ValueError):
        pass
    t, off = capture_time(exif)
    desc = icc_desc(icc)
    nclx = im.info.get("nclx_profile") or {}
    color = ("p3" if "P3" in desc else "icc") if icc else ("nclx" if nclx else "none")
    return {"w": w, "h": h, "taken": t, "tz": off, "taken_utc": to_utc(t, off), "has_p3": int("P3" in desc),
            "color": color, "icc": desc or None}


# ---------------------------------------------------------------- the ledger

class Ledger:
    """sqlite under .tmp/r2_photos: what is up (key, size, sha), the cached hash + metadata per file, ops per day."""

    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self.lock = threading.RLock()
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS objects (key TEXT PRIMARY KEY, size INTEGER, sha256 TEXT, kind TEXT,
                album TEXT, src_sha TEXT, at REAL, secs REAL, via TEXT);
            CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, sha256 TEXT,
                md5 TEXT, meta TEXT);
            CREATE TABLE IF NOT EXISTS ops (day TEXT PRIMARY KEY, a INTEGER DEFAULT 0, b INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS errors (path TEXT PRIMARY KEY, msg TEXT, at REAL);
            """)
            self.db.commit()

    def close(self):
        with self.lock:
            self.db.close()

    def get(self, key):
        with self.lock:
            r = self.db.execute("SELECT size, sha256 FROM objects WHERE key=?", (key,)).fetchone()
        return {"size": r[0], "sha256": r[1]} if r else None

    def record(self, key, size, sha, kind, album, src_sha, secs=0.0, via=""):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO objects VALUES (?,?,?,?,?,?,?,?,?)",
                            (key, size, sha, kind, album, src_sha, time.time(), secs, via))
            self.db.commit()

    def forget(self, key):
        with self.lock:
            self.db.execute("DELETE FROM objects WHERE key=?", (key,))
            self.db.commit()

    def total_bytes(self):
        with self.lock:
            return self.db.execute("SELECT COALESCE(SUM(size),0) FROM objects").fetchone()[0]

    def file_info(self, path, st):
        with self.lock:
            r = self.db.execute("SELECT size, mtime_ns, sha256, md5, meta FROM files WHERE path=?",
                                (str(path),)).fetchone()
        if r and r[0] == st.st_size and r[1] == st.st_mtime_ns:
            return {"sha256": r[2], "md5": r[3], "meta": json.loads(r[4]) if r[4] else None}
        return None

    def set_file(self, path, st, sha, md5, meta):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?)",
                            (str(path), st.st_size, st.st_mtime_ns, sha, md5, json.dumps(meta) if meta else None))
            self.db.commit()

    def error(self, path, msg):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO errors VALUES (?,?,?)", (str(path), msg[:500], time.time()))
            self.db.commit()

    def clear_error(self, path):
        with self.lock:
            self.db.execute("DELETE FROM errors WHERE path=?", (str(path),))
            self.db.commit()

    def count_op(self, cls="a", n=1, day=None):
        day = day or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO ops(day) VALUES (?)", (day,))
            self.db.execute(f"UPDATE ops SET {cls}={cls}+? WHERE day=?", (n, day))
            self.db.commit()

    def ops(self, day=None):
        now = _dt.datetime.now(_dt.timezone.utc)
        day = day or now.strftime("%Y-%m-%d")
        with self.lock:
            d = self.db.execute("SELECT COALESCE(SUM(a),0), COALESCE(SUM(b),0) FROM ops WHERE day=?", (day,)).fetchone()
            m = self.db.execute("SELECT COALESCE(SUM(a),0), COALESCE(SUM(b),0) FROM ops WHERE day LIKE ?",
                                (day[:7] + "%",)).fetchone()
        return {"day_a": d[0], "day_b": d[1], "month_a": m[0], "month_b": m[1]}


# ---------------------------------------------------------------- caps and pacing

class Rate:
    def __init__(self, per_sec):
        self.gap, self.next, self.lock = 1.0 / max(0.1, float(per_sec)), 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next)
            self.next = t + self.gap
        if t > now:
            time.sleep(t - now)


class Caps:
    def __init__(self, cfg, ledger, scratch, disk=None):
        self.cfg, self.ledger, self.scratch = cfg, ledger, Path(scratch)
        self.cap = float(cfg["cap_gb"]) * GIB
        self.disk = disk or (lambda: shutil.disk_usage(str(ROOT.anchor or "C:\\")).free)
        self.lock = threading.Lock()
        self.pending = 0                                 # bytes promised to puts in flight

    def scratch_bytes(self):
        return sum(p.stat().st_size for p in self.scratch.rglob("*") if p.is_file()) if self.scratch.exists() else 0

    def reserve(self, size, is_new=True):
        """Called before every put. Raises Stop when a cap would be passed."""
        with self.lock:
            if is_new and self.ledger.total_bytes() + self.pending + size > self.cap:
                raise Stop(f"size cap: {self.cfg['cap_gb']} GB stored would be passed")
            o = self.ledger.ops()
            if o["day_a"] + 1 > int(self.cfg["daily_ops"]):
                raise Stop(f"daily cap: {self.cfg['daily_ops']} Class A ops today (UTC)")
            if o["month_a"] + 1 > min(int(self.cfg["monthly_ops"]), HARD_MONTHLY_OPS):
                raise Stop(f"monthly cap: {self.cfg['monthly_ops']} Class A ops this month")
            if (self.scratch / "STOP").exists():
                raise Stop("STOP file: .tmp/r2_photos/STOP (delete it to carry on)")
            if self.disk() < float(self.cfg["min_free_gb"]) * GIB:
                raise Stop(f"disk: C: under {self.cfg['min_free_gb']} GB free")
            if self.scratch_bytes() + size > float(self.cfg["scratch_max_mb"]) * (1 << 20):
                raise Stop("scratch: .tmp/r2_photos over its limit")
            self.pending += size

    def release(self, size):
        with self.lock:
            self.pending -= size


# ---------------------------------------------------------------- backends

class MemoryBackend:
    """For the tests: a dict standing in for the bucket."""
    name = "memory"

    def __init__(self):
        self.objects, self.puts, self.heads = {}, 0, 0

    def put(self, key, body, ctype, sha, md5=None):
        data = Path(body).read_bytes() if isinstance(body, (str, Path)) else body
        self.objects[key] = data
        self.puts += 1

    def head(self, key):
        self.heads += 1
        d = self.objects.get(key)
        return {"size": len(d)} if d is not None else None

    def get(self, key):
        return self.objects[key]

    def delete(self, key):
        self.objects.pop(key, None)

    def list(self, prefix=""):
        for k, v in sorted(self.objects.items()):
            if k.startswith(prefix):
                yield k, len(v)


class S3Backend:
    """R2 through its S3 API with the token in .env (R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_ENDPOINT)."""
    name = "s3"

    def __init__(self, cfg, env, ledger=None):
        try:                                             # Python's own CA bundle fails on this box (Norton inspects
            import truststore                            # TLS: "Python TLS is broken"); the Windows store trusts it
            truststore.inject_into_ssl()
        except ImportError:
            pass
        import boto3
        from botocore.config import Config
        endpoint = env.get("R2_ENDPOINT") or (
            f"https://{env.get('R2_ACCOUNT_ID') or cfg.get('account_id')}.r2.cloudflarestorage.com")
        endpoint = re.sub(r"/+$", "", endpoint)
        endpoint = re.sub(r"(\.r2\.cloudflarestorage\.com)/.*$", r"\1", endpoint)   # a pasted ".../blog-photos"
        if not (env.get("R2_ACCESS_KEY_ID") and env.get("R2_SECRET_ACCESS_KEY")):
            raise SystemExit("R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY are not in .env yet")
        self.bucket, self.ledger = cfg["bucket"], ledger
        self.s3 = boto3.client(
            "s3", endpoint_url=endpoint, aws_access_key_id=env["R2_ACCESS_KEY_ID"],
            aws_secret_access_key=env["R2_SECRET_ACCESS_KEY"],
            config=Config(region_name="auto", retries={"max_attempts": 6, "mode": "standard"},
                          request_checksum_calculation="when_required", response_checksum_validation="when_required",
                          max_pool_connections=max(10, int(cfg.get("workers", 3)) * 3),
                          connect_timeout=20, read_timeout=300))

    def _count(self, cls):
        if self.ledger:
            self.ledger.count_op(cls)

    def put(self, key, body, ctype, sha, md5=None):
        kw = dict(Bucket=self.bucket, Key=key, ContentType=ctype, CacheControl=CACHE_CONTROL, Metadata={"sha256": sha})
        if md5:
            kw["ContentMD5"] = md5                       # R2 refuses the put if the bytes arrived different
        self._count("a")
        if isinstance(body, (str, Path)):
            with open(body, "rb") as f:
                self.s3.put_object(Body=f, **kw)
        else:
            self.s3.put_object(Body=body, **kw)

    def head(self, key):
        from botocore.exceptions import ClientError
        self._count("b")
        try:
            r = self.s3.head_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return {"size": r["ContentLength"], "sha256": (r.get("Metadata") or {}).get("sha256")}

    def get(self, key):
        self._count("b")
        return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def delete(self, key):
        self.s3.delete_object(Bucket=self.bucket, Key=key)    # deletes are free

    def list(self, prefix=""):
        token = None
        while True:
            kw = dict(Bucket=self.bucket, Prefix=prefix, MaxKeys=1000)
            if token:
                kw["ContinuationToken"] = token
            self._count("a")
            r = self.s3.list_objects_v2(**kw)
            for o in r.get("Contents", []):
                yield o["Key"], o["Size"]
            if not r.get("IsTruncated"):
                return
            token = r["NextContinuationToken"]


class WranglerBackend:
    """`npx wrangler r2 object put --remote` (the OAuth login wrangler already has). Slow (~3 s a call); for a
    pilot without an API token. No HEAD: the ledger is the only record of what is up."""
    name = "wrangler"

    def __init__(self, cfg, scratch, ledger=None):
        self.bucket, self.scratch, self.ledger = cfg["bucket"], Path(scratch), ledger
        self.npx = shutil.which("npx.cmd") or shutil.which("npx") or "npx"

    def _run(self, args):
        env = dict(os.environ, WRANGLER_SEND_METRICS="false", CI="1")
        for attempt in range(3):
            r = subprocess.run([self.npx, "wrangler", *args], cwd=str(self.scratch), env=env, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=600)
            if r.returncode == 0:
                return r
            time.sleep(2 + attempt * 3)
        raise RuntimeError("wrangler failed: " + (r.stderr or r.stdout)[-400:])

    def put(self, key, body, ctype, sha, md5=None):
        tmp = None
        if not isinstance(body, (str, Path)):
            tmp = self.scratch / "stage" / (hashlib.sha1(key.encode()).hexdigest() + Path(key).suffix)
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(body)
            body = tmp
        try:
            if self.ledger:
                self.ledger.count_op("a")
            self._run(["r2", "object", "put", f"{self.bucket}/{key}", "--file", str(body), "--content-type", ctype,
                       "--cache-control", CACHE_CONTROL, "--remote"])
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def head(self, key):
        return None

    def get(self, key):
        out = self.scratch / "stage" / ("get-" + hashlib.sha1(key.encode()).hexdigest())
        out.parent.mkdir(parents=True, exist_ok=True)
        if self.ledger:
            self.ledger.count_op("b")
        self._run(["r2", "object", "get", f"{self.bucket}/{key}", "--file", str(out), "--remote"])
        try:
            return out.read_bytes()
        finally:
            out.unlink(missing_ok=True)

    def delete(self, key):
        self._run(["r2", "object", "delete", f"{self.bucket}/{key}", "--remote"])


# ---------------------------------------------------------------- the run

class Uploader:
    def __init__(self, cfg, backend, ledger, caps, rate=None, log=print, dry_run=False):
        self.cfg, self.backend, self.ledger, self.caps = cfg, backend, ledger, caps
        self.rate = rate or Rate(cfg["puts_per_sec"])
        self.log, self.dry = log, dry_run
        self.stop = threading.Event()
        self.stop_reason = None
        self.stats = {"put": 0, "skipped": 0, "found": 0, "bytes": 0, "errors": 0, "photos": 0, "derive_s": 0.0}
        self.slock = threading.Lock()

    def _bump(self, **kw):
        with self.slock:
            for k, v in kw.items():
                self.stats[k] += v

    def put(self, key, body, size, ctype, sha, md5, kind, album, src_sha):
        if self.stop.is_set():
            raise Stop(self.stop_reason or "stopped")
        try:
            self.caps.reserve(size, is_new=self.ledger.get(key) is None)
        except Stop as e:
            self.stop_reason = self.stop_reason or str(e)
            self.stop.set()
            raise
        try:
            if self.dry:
                return
            self.rate.wait()
            t0 = time.time()
            self.backend.put(key, body, ctype, sha, md5)
            secs = time.time() - t0
            self.ledger.record(key, size, sha, kind, album, src_sha, secs, self.backend.name)
            self._bump(put=1, bytes=size)
        finally:
            self.caps.release(size)

    def photo(self, album, path, kinds):
        """Everything one photo still needs. Returns its manifest row (or None for an unreadable file)."""
        st = path.stat()
        if st.st_size == 0:
            self.ledger.error(path, "empty file")
            return None
        info = self.ledger.file_info(path, st)
        if not info:
            sha, md5 = hash_file(path)
            info = {"sha256": sha, "md5": md5, "meta": None}
        keys = keys_for(album, path.name, info["sha256"])
        need = []
        for kind in kinds:
            k = keys[kind]
            rec = self.ledger.get(k)
            if rec and (kind != "orig" or rec["size"] == st.st_size):
                self._bump(skipped=1)
                continue
            h = None if self.dry else self.backend.head(k)
            if h and (kind != "orig" or h["size"] == st.st_size):
                self.ledger.record(k, h["size"], h.get("sha256") or (info["sha256"] if kind == "orig" else ""),
                                   kind, album, info["sha256"], 0, "found")
                self._bump(found=1)
                continue
            need.append(kind)
        derived = {}
        if [k for k in need if k != "orig"] or info["meta"] is None:
            try:
                t0 = time.time()
                derived, meta = derive(path, self.cfg, tuple(k for k in need if k != "orig"))
                self._bump(derive_s=time.time() - t0)
                info["meta"] = meta
                self.ledger.clear_error(path)
            except Exception as e:                      # undecodable: the original still goes up, no derived copies
                self.ledger.error(path, f"{type(e).__name__}: {e}")
                self._bump(errors=1)
                self.log(f"  ! {album}/{path.name}: {type(e).__name__}: {e}")
                info["meta"] = info["meta"] or {"bad": 1}
                need = [k for k in need if k == "orig"]
        self.ledger.set_file(path, st, info["sha256"], info["md5"], info["meta"])
        for kind in ("thumb", "view"):
            if kind in need and kind in derived:
                data = derived[kind][0]
                self.put(keys[kind], data, len(data), "image/webp", hashlib.sha256(data).hexdigest(),
                         base64.b64encode(hashlib.md5(data).digest()).decode(), kind, album, info["sha256"])
        if "orig" in need:
            self.put(keys["orig"], path, st.st_size, CTYPES.get(path.suffix.lower(), "application/octet-stream"),
                     info["sha256"], info["md5"], "orig", album, info["sha256"])
        self._bump(photos=1)
        return info

    def album(self, d, kinds, limit=None, workers=None):
        album = nfc(d.name)
        photos = album_photos(d)[:limit] if limit else album_photos(d)
        workers = int(workers or self.cfg["workers"])
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {}
            for p in photos:
                if self.stop.is_set():
                    break
                futs[ex.submit(self.photo, album, p, kinds)] = p
                while len([f for f in futs if not f.done()]) >= workers * 2 and not self.stop.is_set():
                    time.sleep(0.05)
            for f in as_completed(futs):
                try:
                    f.result()
                except Stop:
                    pass
                except Exception as e:
                    self._bump(errors=1)
                    self.ledger.error(futs[f], f"{type(e).__name__}: {e}")
                    self.log(f"  ! {album}/{futs[f].name}: {type(e).__name__}: {str(e)[:200]}")
        return photos


def manifest_rows(album, photos, ledger, picks):
    rows = []
    for p in photos:
        try:
            st = p.stat()
        except FileNotFoundError:
            continue
        info = ledger.file_info(p, st)
        if not info:
            continue
        keys = keys_for(album, p.name, info["sha256"])
        up = {k: ledger.get(keys[k]) for k in KINDS}
        if not (up["thumb"] and up["view"]) and not up["orig"]:
            continue
        m = info["meta"] or {}
        star = picks.get(f"{album}/{p.name}")
        rows.append({
            "album": album, "slug": album_slug(album), "file": p.name, "ext": p.suffix.lower().lstrip("."),
            "key": keys["orig"] if up["orig"] else None, "thumb_key": keys["thumb"] if up["thumb"] else None,
            "view_key": keys["view"] if up["view"] else None, "size": st.st_size, "sha256": info["sha256"],
            "thumb_size": up["thumb"]["size"] if up["thumb"] else None,
            "view_size": up["view"]["size"] if up["view"] else None,
            "taken": m.get("taken"), "tz": m.get("tz"), "taken_utc": m.get("taken_utc"),
            "w": m.get("w"), "h": m.get("h"), "has_p3": m.get("has_p3", 0), "color": m.get("color"),
            "star": 1 if star else 0, "star_note": (star or {}).get("note") or None,
            "edited": 1 if EDITED_RE.search(p.stem) else 0, "bad": m.get("bad", 0),
        })
    rows.sort(key=lambda r: (r["taken_utc"] or r["taken"] or "9999", r["file"].lower()))
    return rows


def manifest_doc(album, countries, year, rows, total):
    return {"v": 1, "album": album, "slug": album_slug(album), "countries": countries, "year": year,
            "photos": total, "rows": rows}


def dumps(doc):
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def put_json(up, key, doc, kind="manifest", local_dir=None):
    data = dumps(doc)
    sha = hashlib.sha256(data).hexdigest()
    if local_dir:
        lp = Path(local_dir) / key.replace("/", os.sep)
        lp.parent.mkdir(parents=True, exist_ok=True)
        lp.write_bytes(data)
    rec = up.ledger.get(key)
    if rec and rec["sha256"] == sha:
        return False
    up.put(key, data, len(data), "application/json", sha, base64.b64encode(hashlib.md5(data).digest()).decode(),
           kind, doc.get("album", ""), "")
    return True


def run(cfg, backend, ledger, albums=None, kinds=KINDS, limit=None, dry_run=False, derived_first=True, log=print,
        backup=BACKUP, root=ROOT, caps=None, on_album_done=None):
    """The whole pass. Returns the Uploader (stats, stop_reason)."""
    caps = caps or Caps(cfg, ledger, WORK)
    up = Uploader(cfg, backend, ledger, caps, log=log, dry_run=dry_run)
    order = ordered_albums(cfg, backup, root)
    if albums:
        want = {nfc(a) for a in albums}
        order = [r for r in order if nfc(r[0].name) in want]
    picks = load_picks(PICKS if Path(backup) == BACKUP else Path(backup) / "_meta" / "picks.json")
    kinds = tuple(k for k in KINDS if k in kinds)
    passes = ([tuple(k for k in kinds if k != "orig"), ("orig",)] if derived_first and "orig" in kinds
              and len(kinds) > 1 else [kinds])
    passes = [p for p in passes if p]
    local = WORK / "manifest"
    summary = {}
    for pi, pk in enumerate(passes):
        for d, group, countries, year in order:
            if up.stop.is_set():
                break
            album = nfc(d.name)
            t0, s0 = time.time(), dict(up.stats)
            photos = up.album(d, pk, limit)
            rows = manifest_rows(album, photos if limit else album_photos(d), ledger, picks)
            doc = manifest_doc(album, countries, year, rows, len(album_photos(d)))
            summary[album] = {"slug": album_slug(album), "countries": countries, "year": year, "group": group,
                              "photos": doc["photos"], "rows": len(rows),
                              "derived_up": sum(1 for r in rows if r["thumb_key"] and r["view_key"]),
                              "orig_up": sum(1 for r in rows if r["key"]),
                              "bytes_orig": sum(r["size"] for r in rows if r["key"]),
                              "manifest_key": manifest_key(album)}
            if not dry_run:
                try:
                    put_json(up, manifest_key(album), doc, local_dir=local)
                except Stop:
                    pass
            log(f"[{'derived' if 'orig' not in pk else 'orig' if pk == ('orig',) else 'all'}] {album}: "
                f"{up.stats['put'] - s0['put']} put, {up.stats['skipped'] - s0['skipped']} already up, "
                f"{(up.stats['bytes'] - s0['bytes']) / 1e6:.1f} MB in {time.time() - t0:.0f}s"
                f" (rows {len(rows)}/{doc['photos']})")
            if on_album_done:
                on_album_done(album, pk, summary[album], up)
        if up.stop.is_set():
            break
    if not dry_run:
        index = sorted(_index_rows(cfg, ledger, picks, backup, root), key=lambda r: (r["group"], -r["year"], r["album"]))
        try:
            put_json(up, "manifest/albums.json", {"v": 1, "album": "", "albums": index}, kind="index", local_dir=local)
        except Stop:
            pass
    if up.stop_reason:
        log(f"STOPPED: {up.stop_reason}")
    return up


def _index_rows(cfg, ledger, picks, backup, root):
    out = []
    for d, group, countries, year in ordered_albums(cfg, backup, root):
        album = nfc(d.name)
        mp = WORK / "manifest" / manifest_key(album).replace("/", os.sep)
        rec = ledger.get(manifest_key(album))
        try:
            doc = json.loads(mp.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            doc = None
        rows = doc["rows"] if doc else []
        out.append({"album": album, "slug": album_slug(album), "countries": countries, "year": year, "group": group,
                    "photos": doc["photos"] if doc else len(album_photos(d)), "rows": len(rows),
                    "derived_up": sum(1 for r in rows if r["thumb_key"] and r["view_key"]),
                    "orig_up": sum(1 for r in rows if r["key"]), "stars": sum(r["star"] for r in rows),
                    "first_taken": min((r["taken"] for r in rows if r["taken"]), default=None),
                    "last_taken": max((r["taken"] for r in rows if r["taken"]), default=None),
                    "manifest_key": manifest_key(album) if rec else None,
                    "manifest_sha": rec["sha256"] if rec else None})
    return out


# ---------------------------------------------------------------- commands

def cmd_plan(cfg, ledger, args):
    order = ordered_albums(cfg)
    n = b = 0
    print(f"{'grp':3} {'album':42} {'country':24} {'photos':>6} {'GB':>6}")
    for d, g, cs, y in order:
        ps = album_photos(d)
        s = sum(p.stat().st_size for p in ps)
        n, b = n + len(ps), b + s
        print(f"{g:<3} {d.name[:42]:42} {','.join(cs)[:24]:24} {len(ps):6d} {s / GIB:6.2f}")
    with ledger.lock:
        r = ledger.db.execute("SELECT kind, COUNT(*), AVG(size), AVG(secs) FROM objects WHERE via IN ('s3','wrangler') "
                              "GROUP BY kind").fetchall()
    avg = {k: (c, sz, s) for k, c, sz, s in r}
    tv = avg.get("thumb", (0, 30e3, 0))[1] + avg.get("view", (0, 450e3, 0))[1]
    derived = n * tv
    print(f"\n{n} photos, originals {b / GIB:.2f} GiB; derived ~{derived / GIB:.2f} GiB "
          f"(thumb+view avg {tv / 1e3:.0f} KB{' measured' if 'view' in avg else ' assumed'}); "
          f"total ~{(b + derived) / GIB:.2f} GiB vs cap {cfg['cap_gb']} GiB")
    print(f"Class A puts ~{n * 3 + 2 * len(order) + 2:,} (+ manifest rewrites); ledger has {ledger.total_bytes() / GIB:.2f} GiB up")


def cmd_status(cfg, ledger, args):
    with ledger.lock:
        rows = ledger.db.execute("SELECT kind, COUNT(*), SUM(size) FROM objects GROUP BY kind").fetchall()
        errs = ledger.db.execute("SELECT COUNT(*) FROM errors").fetchone()[0]
    for k, c, s in rows:
        print(f"{k:9} {c:7,d} objects {s / GIB:8.3f} GiB")
    print(f"total {ledger.total_bytes() / GIB:.3f} GiB of cap {cfg['cap_gb']}; ops {ledger.ops()}; errors {errs}")


def cmd_probe(cfg, ledger, args):
    be = S3Backend(cfg, load_env(), ledger)
    keys = [k for k, _ in zip((k for k, _ in be.list("")), range(5))]
    print(f"list ok ({len(keys)} keys shown of the first page): {keys}")
    key = f"_probe/{int(time.time())}.txt"
    body = b"r2_photos probe"
    be.put(key, body, "text/plain", hashlib.sha256(body).hexdigest(), base64.b64encode(hashlib.md5(body).digest()).decode())
    got = be.get(key)
    h = be.head(key)
    be.delete(key)
    gone = be.head(key) is None
    print(f"put+get {'ok' if got == body else 'MISMATCH'}; head sha meta {'ok' if h and h.get('sha256') else 'missing'};"
          f" delete {'ok' if gone else 'FAILED'}")
    from botocore.exceptions import ClientError
    try:                                                 # the token must be scoped to blog-photos only
        be.s3.list_objects_v2(Bucket="r2-photos-scope-check-nonexistent", MaxKeys=1)
        print("scope: other bucket names answered (unexpected)")
    except ClientError as e:
        print(f"scope: another bucket refused ({e.response.get('Error', {}).get('Code')})")


def cmd_reconcile(cfg, ledger, args):
    be = S3Backend(cfg, load_env(), ledger)
    n = added = 0
    for key, size in be.list(""):
        n += 1
        if not ledger.get(key):
            kind = key.split("/", 1)[0]
            ledger.record(key, size, "", kind if kind in KINDS else "manifest", "", "", 0, "listed")
            added += 1
    print(f"{n} keys in the bucket, {added} added to the ledger")


def make_backend(cfg, ledger, via):
    if via == "wrangler":
        return WranglerBackend(cfg, WORK, ledger)
    return S3Backend(cfg, load_env(), ledger)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=["plan", "probe", "pilot", "run", "status", "reconcile"])
    ap.add_argument("--album", action="append")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--kinds", default=",".join(KINDS))
    ap.add_argument("--via", choices=["s3", "wrangler"], default="s3")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--no-derived-first", action="store_true")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:
        pass
    cfg = load_cfg()
    if sys.platform == "win32":                          # below normal, like the editor's compress tools: typing first
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
    elif hasattr(os, "nice"):
        os.nice(10)
    if a.workers:
        cfg["workers"] = a.workers
    WORK.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(WORK / "ledger.sqlite")
    if a.cmd in ("plan", "status", "probe", "reconcile"):
        return {"plan": cmd_plan, "status": cmd_status, "probe": cmd_probe, "reconcile": cmd_reconcile}[a.cmd](
            cfg, ledger, a)
    if a.cmd == "pilot" and not (a.album and a.limit):
        raise SystemExit("pilot needs --album and --limit")
    kinds = tuple(k.strip() for k in a.kinds.split(",") if k.strip() in KINDS)
    be = make_backend(cfg, ledger, a.via)
    t0 = time.time()
    up = run(cfg, be, ledger, albums=a.album, kinds=kinds, limit=a.limit, dry_run=a.dry_run,
             derived_first=not a.no_derived_first and a.cmd == "run")
    s = up.stats
    print(f"done in {time.time() - t0:.0f}s: {s['photos']} photos, {s['put']} put ({s['bytes'] / 1e6:.1f} MB), "
          f"{s['skipped']} already up, {s['found']} found in the bucket, {s['errors']} errors; "
          f"ledger {ledger.total_bytes() / GIB:.3f} GiB; ops {ledger.ops()}")
    return 2 if up.stop_reason else 0


if __name__ == "__main__":
    sys.exit(main() or 0)

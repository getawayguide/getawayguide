"""The drafts' own web tiers into the private R2 bucket, for the phone editor (phone build-out phase F1, 2026-11-30;
get apps/.tmp/phone_buildout/plan.md section (c)). tools/r2_photos.py puts the ALBUMS up (orig/ view/ thumb/); this puts
up, for every photo a synced draft shows, the one tier the phone draws: the photo's -mob-2x.webp (else the next tier that
exists, in the order get apps/tools/stage_blog.py stages them and worker/blog.mjs photoTier() asks for them).

    site/<base>        base = the photo's path as the draft names it, Images/web/..., with its tier suffix (-1x, -mob-2x,
                       -mob, -1200w ...) and its extension taken off. One key per photo, whichever tier the page asks for,
                       so the Worker finds it with ONE R2 read. Content-Type and the file's sha256 ride on the object.

Which drafts: the folders the cloud syncs (get apps/blog_cloud.json "draft_folders": Upcoming and Full Articles). Which
photos: every Images/web/ path a draft's text names (photo tags, srcsets, a hero's CSS), icons and flags left out (the
Worker serves those from its own assets).

It shares r2_photos.py's ledger (.tmp/r2_photos/ledger.sqlite: what is up, the cached sha per file, the day's and the
month's Class A ops) and so its caps: cap_gb stored, daily_ops / monthly_ops, C: under min_free_gb, the STOP file. Run it
beside a running r2_photos.py: both count into the same ledger (SQLite, WAL), so the caps hold for the two together. A tier
already up with the same sha is skipped without a network call; a tier cut again since (fit_image_tiers.py, a crop job) goes
up again under the same key. Resumable: stop it any time. Nothing under Images/ is written; secrets come from .env only.

    python tools/r2_site_tiers.py plan                      how many photos, how big, what is up already (no network)
    python tools/r2_site_tiers.py run [--limit N] [--dry-run] [--pages REL ...] [--quiet]
    python tools/r2_site_tiers.py status

Tests: python tools/test_r2_site_tiers.py
"""
import argparse
import base64
import hashlib
import html as htmllib
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r2_photos as r2                     # noqa: E402  (ledger, caps, pacing and the S3 client; its own logic untouched)

ROOT = HERE.parent
GET_APPS_CFG = ROOT.parent / "get apps" / "blog_cloud.json"
PREFIX = "site/"
# the Worker's own pattern (worker/blog.mjs photoTier): base, then an optional tier suffix, then the extension
KEY_RE = re.compile(r"^(.*?)(?:-(?:mob-)?[123]x|-mob|-\d{2,4}w)?\.(jpe?g|webp|png|gif|svg)$", re.I)
# the one file sent per photo, first that exists (get apps/tools/stage_blog.py TIER_ORDER, photoTier's candidates)
TIER_ORDER = ("-mob-2x.webp", "-mob-2x.jpg", "-mob.webp", "-mob.jpg", "-1x.webp", "-1x.jpg", ".webp", ".jpg", ".png")
REF_RE = re.compile(r"((?:\.\./)*Images/web/[^\"'\s,]+?\.(?:jpe?g|webp|png|gif|svg|avif))(?![\w.])", re.I)
SKIP = ("Images/web/icons/", "Images/web/flags/")
CTYPE = {".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
         ".svg": "image/svg+xml"}


def draft_folders():
    try:
        return json.loads(GET_APPS_CFG.read_text(encoding="utf-8-sig")).get("draft_folders") or ["Upcoming", "Full Articles"]
    except (OSError, ValueError):
        return ["Upcoming", "Full Articles"]


def draft_pages(root=ROOT, folders=None):
    """every draft the cloud syncs, as get apps/tools/blog_cloud_sync.py walks them (dot folders and files left out)"""
    out = []
    for folder in folders or draft_folders():
        for d, dirs, names in os.walk(Path(root) / "Drafts" / folder):
            dirs[:] = sorted(x for x in dirs if not x.startswith("."))
            out += [Path(d) / n for n in sorted(names) if n.endswith(".html") and not n.startswith(".")]
    return sorted(out)


def _decode(ref):
    rel = htmllib.unescape(re.sub(r"^(\.\./)+", "", ref)).replace("%20", " ")
    try:
        rel = re.sub(r"(?:%[0-9A-Fa-f]{2})+", lambda m: bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8", "replace"), rel)
    except ValueError:
        pass
    return rel


def refs(page):
    """the Images/web paths a page names, decoded as the browser would ask for them"""
    try:
        t = Path(page).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return set()
    return {r for r in (_decode(m.group(1)) for m in REF_RE.finditer(t)) if not r.startswith(SKIP)}


def key_of(rel):
    """the R2 key for a photo the page names (any of its tiers): site/<base>"""
    m = KEY_RE.match(rel)
    return PREFIX + (m.group(1) if m else rel)


def pick(root, rel):
    """(file on disk, its repo path) of the tier sent for this photo, or (None, None)"""
    m = KEY_RE.match(rel)
    cands = [m.group(1) + s for s in TIER_ORDER] if m else []
    cands.append(rel)
    for c in cands:
        p = Path(root) / c
        if p.is_file():
            return p, c
    return None, None


def plan_items(root=ROOT, pages=None):
    """{key: (file, its rel, [pages])} for every photo the pages show; and the names with no file at all"""
    want, missing = {}, set()
    for pg in pages if pages is not None else draft_pages(root):
        for rel in refs(pg):
            k = key_of(rel)
            if k in want:
                want[k][2].append(Path(pg).name)
                continue
            f, frel = pick(root, rel)
            if f is None:
                missing.add(rel)
                continue
            want[k] = (f, frel, [Path(pg).name])
    return want, missing


class Run:
    def __init__(self, cfg, backend, ledger, caps, log=print, dry=False):
        self.cfg, self.be, self.ledger, self.caps, self.log, self.dry = cfg, backend, ledger, caps, log, dry
        self.rate = r2.Rate(cfg["puts_per_sec"])
        self.stats = {"put": 0, "same": 0, "bytes": 0, "errors": 0}
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.stop_reason = None

    def _sha(self, f):
        st = f.stat()
        info = self.ledger.file_info(f, st)
        if info:
            return info["sha256"], info["md5"], st
        sha, md5 = r2.hash_file(f)
        self.ledger.set_file(f, st, sha, md5, None)
        return sha, md5, st

    def one(self, key, f):
        if self.stop.is_set():
            return
        sha, md5, st = self._sha(f)
        rec = self.ledger.get(key)
        if rec and rec["sha256"] == sha:
            with self.lock:
                self.stats["same"] += 1
            return
        try:
            self.caps.reserve(st.st_size, is_new=rec is None)
        except r2.Stop as e:
            self.stop_reason = self.stop_reason or str(e)
            self.stop.set()
            return
        try:
            if self.dry:
                return
            self.rate.wait()
            t0 = time.time()
            self.be.put(key, f, CTYPE.get(f.suffix.lower(), "application/octet-stream"), sha, md5)
            self.ledger.record(key, st.st_size, sha, "site", "", sha, time.time() - t0, self.be.name)
            with self.lock:
                self.stats["put"] += 1
                self.stats["bytes"] += st.st_size
        finally:
            self.caps.release(st.st_size)

    def all(self, items, limit=None, workers=None):
        todo = sorted(items.items())[:limit] if limit else sorted(items.items())
        with ThreadPoolExecutor(max_workers=int(workers or self.cfg["workers"])) as ex:
            futs = {ex.submit(self.one, k, v[0]): k for k, v in todo}
            for fu in as_completed(futs):
                try:
                    fu.result()
                except Exception as e:                  # one file; the next run tries it again
                    with self.lock:
                        self.stats["errors"] += 1
                    self.log("  ! %s: %s: %s" % (futs[fu], type(e).__name__, str(e)[:200]))
        if self.stop_reason:
            self.log("STOPPED: " + self.stop_reason)
        return self.stats


def up_bytes(ledger):
    with ledger.lock:
        n, b = ledger.db.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM objects WHERE kind='site'").fetchone()
    return n, b


def cmd_plan(cfg, ledger, a):
    pages = draft_pages()
    items, missing = plan_items(ROOT, pages)
    total = sum(v[0].stat().st_size for v in items.values())
    by = {}
    for k, (f, frel, _p) in items.items():
        t = next((s for s in TIER_ORDER if frel.endswith(s)), "other")
        by.setdefault(t, [0, 0])
        by[t][0] += 1
        by[t][1] += f.stat().st_size
    n_up, b_up = up_bytes(ledger)
    print("%d drafts (%s), %d photos, %.1f MB (%.3f GiB) to keep in R2 under site/" % (
        len(pages), ", ".join(draft_folders()), len(items), total / 1e6, total / r2.GIB))
    for t, (n, b) in sorted(by.items(), key=lambda x: -x[1][0]):
        print("  %-14s %6d files %8.1f MB" % (t, n, b / 1e6))
    print("%d named photos have no file on this computer (placeholders on the phone, as today)" % len(missing))
    print("already up: %d objects, %.1f MB; Class A puts for the rest: ~%d (one each); ledger total %.2f GiB of cap %s GiB" % (
        n_up, b_up / 1e6, max(0, len(items) - n_up), ledger.total_bytes() / r2.GIB, cfg["cap_gb"]))


def cmd_status(cfg, ledger, a):
    n, b = up_bytes(ledger)
    print("site tiers up: %d objects, %.1f MB; ledger total %.2f GiB of cap %s; ops %s" % (
        n, b / 1e6, ledger.total_bytes() / r2.GIB, cfg["cap_gb"], ledger.ops()))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=["plan", "run", "status"])
    ap.add_argument("--pages", nargs="*", help="only these drafts (repo-relative): the photo job runner after a job")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--workers", type=int)
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:
        pass
    cfg = r2.load_cfg()
    r2.WORK.mkdir(parents=True, exist_ok=True)
    ledger = r2.Ledger(r2.WORK / "ledger.sqlite")
    if a.cmd == "plan":
        return cmd_plan(cfg, ledger, a)
    if a.cmd == "status":
        return cmd_status(cfg, ledger, a)
    if sys.platform == "win32":                       # below normal, like r2_photos.py
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
    elif hasattr(os, "nice"):
        os.nice(10)
    pages = [ROOT / p for p in a.pages] if a.pages else None
    if pages and any(not p.is_file() or "Drafts" not in p.parts for p in pages):
        raise SystemExit("--pages: drafts under Drafts/ only")
    items, missing = plan_items(ROOT, pages)
    be = r2.S3Backend(cfg, r2.load_env(), ledger)
    run = Run(cfg, be, ledger, r2.Caps(cfg, ledger, r2.WORK), log=(lambda *x: None) if a.quiet else print, dry=a.dry_run)
    t0 = time.time()
    s = run.all(items, a.limit, a.workers)
    print("site tiers: %d photos, %d put (%.1f MB), %d already up, %d errors, %d with no file, in %.0fs%s" % (
        len(items), s["put"], s["bytes"] / 1e6, s["same"], s["errors"], len(missing), time.time() - t0,
        "; STOPPED: " + run.stop_reason if run.stop_reason else ""))
    return 2 if run.stop_reason else (1 if s["errors"] else 0)


if __name__ == "__main__":
    sys.exit(main() or 0)

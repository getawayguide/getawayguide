"""The Images/ archive (the full-resolution originals the web tiers are cut from) into the private R2 bucket, for the
cloud editor's box (cloud editor v2 phase 5, 2026-12-01; get apps/.tmp/cloud_editor_v2/plan.md section 3 "Images", as
changed by phase 0 finding 3 / decisions.md #11).

    site/Images/<path under Images/>     the file byte for byte, at its repo path (NFC). Everything under Images/ EXCEPT
                                         Images/web/ (the tiers: in git for live pages, phase F's r2_site_tiers.py for
                                         drafts, and the box cuts them again from these).

Repo-relative on purpose: the box mounts the bucket and links Images -> <mount>/site/Images, so fit_image_tiers.py,
recompress_desktop.py and Covers open the same paths as on the XPS, unmodified. The Worker's public photo route serves
only site/Images/web/, never the originals beside it (the archive keeps its GPS: the bucket is private).

It shares r2_photos.py's ledger (.tmp/r2_photos/ledger.sqlite, kind 'archive') and therefore its caps: daily / monthly
Class A ops, cap_gb, C: under min_free_gb, the STOP file .tmp/r2_photos/STOP. Resumable and idempotent: a file whose sha
is already recorded for its key is skipped with no network call; a key missing from the ledger is HEADed first (Class B)
and recorded if R2 already has it at the same size and sha. Nothing under Images/ is ever written (read only); secrets come
from .env and are never printed. Runs below normal priority.

    python tools/r2_archive.py plan                         files, bytes, what is up already (no network)
    python tools/r2_archive.py run [--limit N] [--dry-run] [--only PREFIX ...] [--workers N]
    python tools/r2_archive.py verify [--sample N]          HEAD a sample: size and sha256 metadata equal the file's
    python tools/r2_archive.py status

At the end of a full run it writes manifest/site-images.json (one row per file: rel, size, sha256), so the box can know the
archive without listing the bucket.

Tests: python tools/test_r2_archive.py
"""
import argparse
import json
import os
import random
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r2_photos as r2                     # noqa: E402  (ledger, caps, pacing and the S3 client; its own logic untouched)

ROOT = HERE.parent
PREFIX = "site/"
KIND = "archive"
MANIFEST_KEY = "manifest/site-images.json"
JUNK = {"desktop.ini", "thumbs.db", ".ds_store"}
CTYPE = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif",
         ".heic": "image/heic", ".heif": "image/heif", ".svg": "image/svg+xml", ".tif": "image/tiff", ".tiff": "image/tiff"}


def key_of(rel):
    """site/<repo path>, NFC, forward slashes (the box's Linux paths and R2 keys are case- and form-exact)"""
    return PREFIX + unicodedata.normalize("NFC", rel.replace("\\", "/"))


def archive_files(root=ROOT, only=None):
    """[(file, repo rel)] under Images/ except Images/web/, sorted; OS junk and dot files left out"""
    base = Path(root) / "Images"
    out = []
    for d, dirs, names in os.walk(base):
        rd = Path(d).relative_to(root).as_posix()
        if rd == "Images":
            dirs[:] = [x for x in dirs if x != "web"]
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for n in sorted(names):
            if n.startswith(".") or n.lower() in JUNK:
                continue
            rel = rd + "/" + n
            if only and not any(rel.startswith(o) for o in only):
                continue
            out.append((Path(d) / n, rel))
    return out


class Run:
    def __init__(self, cfg, backend, ledger, caps, log=print, dry=False):
        self.cfg, self.be, self.ledger, self.caps, self.log, self.dry = cfg, backend, ledger, caps, log, dry
        self.rate = r2.Rate(cfg["puts_per_sec"])
        self.stats = {"put": 0, "same": 0, "found": 0, "bytes": 0, "errors": 0}
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.stop_reason = None
        self.rows = {}

    def _sha(self, f):
        st = f.stat()
        info = self.ledger.file_info(f, st)
        if info:
            return info["sha256"], info["md5"], st
        sha, md5 = r2.hash_file(f)
        self.ledger.set_file(f, st, sha, md5, None)
        return sha, md5, st

    def one(self, f, rel):
        if self.stop.is_set():
            return
        key = key_of(rel)
        sha, md5, st = self._sha(f)
        with self.lock:
            self.rows[rel] = {"rel": unicodedata.normalize("NFC", rel), "size": st.st_size, "sha256": sha}
        rec = self.ledger.get(key)
        if rec and rec["sha256"] == sha and rec["size"] == st.st_size:
            with self.lock:
                self.stats["same"] += 1
            return
        if rec is None and not self.dry:                      # ledger lost or a run from another copy: ask R2 first
            h = self.be.head(key)
            if h and h["size"] == st.st_size and (h.get("sha256") or "") == sha:
                self.ledger.record(key, st.st_size, sha, KIND, "", sha, 0, "found")
                with self.lock:
                    self.stats["found"] += 1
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
            self.ledger.record(key, st.st_size, sha, KIND, "", sha, time.time() - t0, self.be.name)
            self.ledger.clear_error(f)
            with self.lock:
                self.stats["put"] += 1
                self.stats["bytes"] += st.st_size
        finally:
            self.caps.release(st.st_size)

    def all(self, items, limit=None, workers=None):
        todo = items[:limit] if limit else items
        done = 0
        with ThreadPoolExecutor(max_workers=int(workers or self.cfg["workers"])) as ex:
            futs = {ex.submit(self.one, f, rel): (f, rel) for f, rel in todo}
            for fu in as_completed(futs):
                done += 1
                try:
                    fu.result()
                except Exception as e:                  # one file; the next run tries it again
                    with self.lock:
                        self.stats["errors"] += 1
                    self.ledger.error(futs[fu][0], "%s: %s" % (type(e).__name__, str(e)[:300]))
                    self.log("  ! %s: %s: %s" % (futs[fu][1], type(e).__name__, str(e)[:200]))
                if done % 200 == 0:
                    s = self.stats
                    self.log("  %d/%d  put %d (%.2f GB)  same %d  found %d  errors %d" % (
                        done, len(todo), s["put"], s["bytes"] / 1e9, s["same"], s["found"], s["errors"]))
        if self.stop_reason:
            self.log("STOPPED: " + self.stop_reason)
        return self.stats

    def manifest(self):
        rows = sorted(self.rows.values(), key=lambda r: r["rel"])
        return {"v": 1, "prefix": PREFIX, "files": len(rows), "bytes": sum(r["size"] for r in rows), "rows": rows}


def up_stats(ledger):
    with ledger.lock:
        n, b = ledger.db.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM objects WHERE kind=?", (KIND,)).fetchone()
    return n, b


def cmd_plan(cfg, ledger, a):
    items = archive_files(ROOT, a.only)
    total = sum(f.stat().st_size for f, _ in items)
    n_up, b_up = up_stats(ledger)
    by = {}
    for f, rel in items:
        c = rel.split("/")[1] if rel.count("/") > 1 else "(top)"
        by.setdefault(c, [0, 0])
        by[c][0] += 1
        by[c][1] += f.stat().st_size
    print("Images/ archive (Images/web/ left out): %d files, %.2f GiB -> R2 %sImages/..." % (len(items), total / r2.GIB, PREFIX))
    for c, (n, b) in sorted(by.items(), key=lambda x: -x[1][1])[:50]:
        print("  %-22s %6d files %8.2f GiB" % (c, n, b / r2.GIB))
    o = ledger.ops()
    print("already up: %d files, %.2f GiB; Class A for the rest ~%d (+1 manifest); today %d of %s, month %d of %s" % (
        n_up, b_up / r2.GIB, max(0, len(items) - n_up), o["day_a"], cfg["daily_ops"], o["month_a"], cfg["monthly_ops"]))


def cmd_status(cfg, ledger, a):
    n, b = up_stats(ledger)
    with ledger.lock:
        errs = ledger.db.execute("SELECT COUNT(*) FROM errors WHERE path LIKE ?", ("%" + os.sep + "Images" + os.sep + "%",)).fetchone()[0]
    print("archive up: %d files, %.2f GiB; ledger total %.2f GiB; ops %s; errors on record %d" % (
        n, b / r2.GIB, ledger.total_bytes() / r2.GIB, ledger.ops(), errs))


def cmd_verify(cfg, ledger, a, backend=None):
    items = archive_files(ROOT, a.only)
    with ledger.lock:
        up = {k for (k,) in ledger.db.execute("SELECT key FROM objects WHERE kind=?", (KIND,))}
    cands = [(f, rel) for f, rel in items if key_of(rel) in up]
    random.seed(a.seed)
    sample = random.sample(cands, min(a.sample, len(cands)))
    be = backend or r2.S3Backend(cfg, r2.load_env(), ledger)
    bad = 0
    for f, rel in sample:
        sha, _md5 = r2.hash_file(f)
        h = be.head(key_of(rel))
        good = bool(h) and h["size"] == f.stat().st_size and (h.get("sha256") or "") == sha
        bad += not good
        if not good:
            print("  MISMATCH %s: R2 %s" % (rel, h))
    print("verify: %d of %d sampled keys match the file byte count and sha256" % (len(sample) - bad, len(sample)))
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=["plan", "run", "status", "verify"])
    ap.add_argument("--only", nargs="*", help="repo-relative prefixes, e.g. 'Images/Armenia/'")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--sample", type=int, default=40)
    ap.add_argument("--seed", type=int, default=5)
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
    if a.cmd == "verify":
        return cmd_verify(cfg, ledger, a)
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
    elif hasattr(os, "nice"):
        os.nice(10)
    items = archive_files(ROOT, a.only)
    be = r2.S3Backend(cfg, r2.load_env(), ledger)
    run = Run(cfg, be, ledger, r2.Caps(cfg, ledger, r2.WORK), log=(lambda *x: None) if a.quiet else print, dry=a.dry_run)
    t0 = time.time()
    s = run.all(items, a.limit, a.workers)
    full = not (a.only or a.limit or a.dry_run or run.stop_reason or s["errors"])
    if full:
        doc = run.manifest()
        r2.put_json(r2.Uploader(cfg, be, ledger, r2.Caps(cfg, ledger, r2.WORK)), MANIFEST_KEY, doc, kind="manifest")
    print("archive: %d files, %d put (%.2f GB), %d already up, %d found in R2, %d errors, in %.0fs%s%s" % (
        len(items), s["put"], s["bytes"] / 1e9, s["same"], s["found"], s["errors"], time.time() - t0,
        "; manifest written" if full else "", "; STOPPED: " + run.stop_reason if run.stop_reason else ""))
    return 2 if run.stop_reason else (1 if s["errors"] else 0)


if __name__ == "__main__":
    sys.exit(main() or 0)

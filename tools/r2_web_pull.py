"""The photo files the cloud editor's box wrote, down to this computer (2026-12-04, get apps/.tmp/cloud_editor_v2/box_state).

The box cuts tiers, heroes, cards, mobile copies and city-map rasters into ITS Images/web/, which is the R2 bucket's
site/Images/web/ prefix (box-entry.sh mounts site/Images). Nothing on this computer ever writes that prefix with a file
extension (r2_archive.py leaves Images/web/ out; r2_site_tiers.py writes one extension-less key per photo, site/<base>), so
every site/Images/web/<file>.<ext> object is a file the box wrote. Kevin saved a new Estonia hero in the cloud on 12-04: the
draft came home, the eight hero-tallinn files did not, and the laptop showed (and would have published) the old hero.

    python tools/r2_web_pull.py run [--dry-run] [--quiet]     list the prefix, bring down what the box wrote since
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
  * bytes as they are (the ICC profile and all), Content-Type by extension, Cache-Control "private, no-cache" (a recut keeps
    the file name, so the immutable caching of r2_photos.py's content-addressed keys would be wrong here; the Worker sets
    its own header when it serves them anyway), the sha256 as metadata, Content-MD5 checked by R2
  * every key it uploaded (or found identical) is recorded in web_pull.json with its ETag, so `run` never downloads
    them back to compare: `run` treats a key whose ETag it has on record as seen
  * r2_photos.py's ledger and caps: each put reserves against cap_gb, the daily and monthly Class A ops, C:'s free
    space and the STOP file (.tmp/r2_photos/STOP); a cap ends the run cleanly and the next run carries on from where it
    stopped (resumable: what is up is skipped without hashing, by the LIST's LastModified)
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
    for f in ("keys", "pushed"):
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
        for f in ("keys", "pushed"):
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


def run(be, root=ROOT, work=None, dry=False, log=print, now=None):
    """one pass; returns the counts"""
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
    if not dry:
        save_state(work, st, "runs", dict(n, at=t_now))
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


def _put(be, key, path, ctype, sha_hex, md5_b64):
    """one upload; returns the ETag R2 gave it"""
    if hasattr(be, "put_meta"):                      # the tests' stand-in
        return be.put_meta(key, Path(path).read_bytes(), ctype, WEB_CACHE, sha_hex, md5_b64)
    be._count("a")
    with open(path, "rb") as f:
        r = be.s3.put_object(Bucket=be.bucket, Key=key, Body=f, ContentType=ctype, CacheControl=WEB_CACHE,
                             ContentMD5=md5_b64, Metadata={"sha256": sha_hex})
    return str(r.get("ETag") or "").strip('"') or base64.b64decode(md5_b64).hex()


def push(be, root=ROOT, work=None, ledger=None, caps=None, rate=None, dry=False, log=print, limit=None, workers=1, now=None,
         stop_exc=()):
    """this computer's Images/web/ up to site/Images/web/<rel> (module docstring, PUSH); returns the counts"""
    work = Path(work) if work is not None else Path(root) / ".tmp" / "r2_photos"
    st = load_state(work)
    keys, settled = st.setdefault("keys", {}), st.setdefault("pushed", {})
    n = {"files": 0, "settled": 0, "candidates": 0, "pushed": 0, "bytes": 0, "identical": 0, "r2_newer": 0, "busy": 0,
         "moved_meanwhile": 0, "errors": 0, "stopped": ""}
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
            etag = _put(be, key, p, CTYPE.get(p.suffix.lower(), "application/octet-stream"), sha_hex, md5_b64)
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
    ap.add_argument("cmd", choices=["run", "push", "status"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--limit", type=int, help="push: at most this many uploads this run")
    ap.add_argument("--workers", type=int, help="push: uploads at once (default: r2_photos' workers)")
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
    n = run(be, ROOT, r2.WORK, dry=a.dry_run, log=(lambda *x: None) if a.quiet else print)
    print("  r2_web_pull: " + ", ".join("%s %d" % kv for kv in n.items() if kv[1]))
    return 1 if n["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())

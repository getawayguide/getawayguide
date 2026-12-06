#!/usr/bin/env python3
"""The editor's screenshots in the cloud too (2026-12-06). Kevin: "I just want to make sure all screenshots like the one I
pasted will also be in the cloud. They will be deleted after I'm done with the request, but they are needed for the cloud to
operate independently."

Two kinds, each a flat prefix of the private bucket blog-photos, under the same file names as on this computer:

    kind    here                                   R2 key                       the cloud editor serves it at
    push    <push package>/shots/<file>            push_package/shots/<file>    /api/push/file/shots/<file>
            (push_package.py shoot: before/after crops)
    review  .tmp/review_hub/shots/<file>           review_hub/shots/<file>      /site/.tmp/review_hub/shots/<file>
            (review_hub_shot.py: a to-do's <id>-desktop.jpg / <id>-phone.jpg)

What R2 holds (the keep rule; get apps worker/blog_shots.mjs applies the same one, keep the two in step):
    push    the shots of every item of the package that is not settled (open, or Claude on it). An item Kevin is done with
            (settled) loses its R2 copies. Once the push carrying the package is live (the Worker's move of main, or
            `push_package.py archive` here) every item's go except a held-back item's, which did not go live; archive also
            deletes this computer's copies then. Files no item of the package names are left alone unless --orphans.
    review  exactly the shots of the to-dos that are not done: a done or deleted to-do's R2 copies go. This computer's copies
            are never deleted (the store keeps them).

    python tools/cloud_shots.py status [--push] [--review]          what R2 holds against the rule (one LIST a kind, no writes)
    python tools/cloud_shots.py sync [--push] [--review] [--orphans] [--dry-run]
                                                                    upload what R2 lacks or holds at another size, delete
                                                                    what the rule says goes
    python tools/cloud_shots.py cloud-shoot --pkg-dir <dir> --job <id> --take <take> [--dry-run]
        In the "Prepare a push" routine (get apps cloud/routines/push_prepare.md), from its clone of the private twin at
        work's head: reads the package in <dir> (its clone of the drafts repo, _state/push_package), asks the Worker which
        shots R2 holds (sync op shots_list), shoots the open items that have none (push_package.shoot, base = origin/main
        from the clone's own history) and uploads each through the Worker (sync op shots_put). The session sends no key
        itself: its cloud environment adds the report key for the Worker's host, and the Worker also wants this run's own
        job and take, so only a live push_prepare run can write, and only under push_package/shots/. No R2 key in the cloud.

Hooks, each only when cloud_on() (the real stores on this computer, get apps blog_cloud.json "sync_enabled" true and
"shots_cloud" not false; CLOUD_SHOTS=0/1 overrides; never in a test store or the editor box): push_package.py shoot uploads
what it made; push_package.py done and every saved answer prune; archive lands the package; queue_tab.py's save_todo keeps
the review kind in step (in the background, at most every 30 s).

R2 through tools/r2_photos.py's client (its .env keys, truststore TLS, the ledger's op counts, Caps). Objects go up as
"private, no-cache" with the picture's width and height as metadata (the Worker reads them when the package does not list
the tier). Deletes are refused for any key outside the two prefixes. Secrets are never printed.
Tests: python tools/test_cloud_shots.py
"""
import argparse
import base64
import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

PREFIX = {"push": "push_package/shots/", "review": "review_hub/shots/"}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,150}\.(jpe?g|png)$")
REVIEW_REL = ".tmp/review_hub/shots/"
CACHE = "private, no-cache"
SOFT_DAY_A = 60000
GAP = {"push": 0, "review": 30}           # seconds between two background runs of a kind
_backend_factory = None                  # the tests: a callable -> (backend, ledger or None, cfg)
_log = print


def say(msg):
    sys.stdout.buffer.write((str(msg) + "\n").encode("utf-8", "replace"))
    sys.stdout.flush()


def shot_name(n):
    return isinstance(n, str) and bool(NAME_RE.match(n)) and ".." not in n


def key_for(kind, name):
    """the R2 key of a screenshot; raises on anything but a known kind and a flat, plain file name"""
    if kind not in PREFIX or not shot_name(name):
        raise ValueError(f"not a screenshot: {kind} {name!r}")
    return PREFIX[kind] + name


def work_dir():
    return Path(os.environ.get("CLOUD_SHOTS_WORK") or (ROOT / ".tmp" / "cloud_shots"))


def review_dir():
    return Path(os.environ.get("CLOUD_SHOTS_REVIEW_DIR") or (ROOT / REVIEW_REL))


def push_dir():
    import push_package as pp
    return pp.pkg_dir() / "shots"


# ------------------------------------------------------------------------------------- is the cloud on?
def _real_push():
    import push_package as pp
    import state_paths as sp
    try:
        return pp.pkg_dir().resolve() == sp.push_dir(default=ROOT / ".tmp" / "push_package").resolve()
    except Exception:
        return False


def _real_review():
    import state_paths as sp
    if os.environ.get("QUEUE_TAB_DIR") or os.environ.get("CLOUD_SHOTS_REVIEW_DIR"):
        return False
    st = os.environ.get("QUEUE_TAB_STATE")
    try:
        real = sp.queue_dir(default=ROOT / ".tmp").resolve()
        return not st or Path(st).resolve() == real
    except Exception:
        return False


def cloud_on(kind):
    """the hooks' switch: the real stores, and the cloud editor in use (get apps blog_cloud.json); read at each call"""
    v = os.environ.get("CLOUD_SHOTS")
    if v in ("0", "1"):
        return v == "1"
    if os.environ.get("BOX_ROOT"):
        return False
    if not (_real_push() if kind == "push" else _real_review()):
        return False
    f = Path(os.environ.get("CLOUD_SHOTS_CFG") or (ROOT.parent / "get apps" / "blog_cloud.json"))
    try:
        cfg = json.loads(f.read_text(encoding="utf-8-sig"))
    except Exception:
        return False
    return cfg.get("sync_enabled") is True and cfg.get("shots_cloud", True) is not False


# ------------------------------------------------------------------------------------- the keep rule
def entry_names(e, names):
    """the file names one package item owns among `names`: its tiers' pictures and every <shots id>-<width>-<mode>.jpg"""
    out = set()
    for t in e.get("shots") or []:
        for m in ("before", "after"):
            s = ((t or {}).get(m) or {}).get("src") if isinstance((t or {}).get(m), dict) else None
            if isinstance(s, str) and s.startswith("shots/") and shot_name(s[6:]):
                out.add(s[6:])
    sid = e.get("shots_id") or (e["id"] if e.get("shoot") else None)
    if sid:
        rx = re.compile("^" + re.escape(sid) + r"-(\d{3,4})-(before|after)\.jpg$")
        out |= {n for n in names if rx.match(n)}
    return out


def push_plan(pkg, store, done, names, landed=False):
    """-> (keep, drop, owned): not landed, an item keeps its shots unless it is settled; landed, only a held item keeps them.
    A file a kept and a dropped item share is kept; `owned` = every name some item claims."""
    import push_package as pp
    st = pp.statuses(pkg, store, done)
    A = (store or {}).get("answers") or {}
    keep, drop, owned = set(), set(), set()
    for _k, e in pp.all_entries(pkg):
        mine = entry_names(e, names)
        owned |= mine
        held = bool((A.get(e["id"]) or {}).get("hold"))
        k = held if landed else (st.get(e["id"], {}).get("state") != "settled")
        (keep if k else drop).update(mine)
    return keep, drop - keep, owned


def load_push():
    """the package, its answers and Claude's log, as push_package reads them -> (pkg, store, done) | (None, None, None)"""
    import push_package as pp
    pkg, _v = pp.load_package()
    if not pkg:
        return None, None, None
    store, _old = pp.load_answers(pkg["id"])
    return pkg, store, pp.load_done(pkg["id"])


def review_keep():
    """the file names of every to-do that is not done (its shots under .tmp/review_hub/shots/)"""
    import queue_tab as qt
    obj, _v = qt.load_todo()
    keep = set()
    for it in obj.get("items") or []:
        if it.get("status") == "done":
            continue
        for v in (it.get("shots") or {}).values():
            v = str(v or "").replace("\\", "/")
            if v.startswith(REVIEW_REL) and shot_name(v[len(REVIEW_REL):]):
                keep.add(v[len(REVIEW_REL):])
    return keep


def local_names(d):
    d = Path(d)
    return {f.name for f in d.iterdir() if f.is_file() and shot_name(f.name)} if d.is_dir() else set()


# ------------------------------------------------------------------------------------- R2
def backend():
    """-> (backend, ledger, cfg): the tests' stand-in, else R2 through r2_photos (its .env keys; never printed)"""
    if _backend_factory:
        return _backend_factory()
    import r2_photos as r2
    cfg = r2.load_cfg()
    ledger = r2.Ledger(r2.WORK / "ledger.sqlite")
    try:
        return r2.S3Backend(cfg, r2.load_env(), ledger), ledger, cfg
    except BaseException:
        ledger.close()
        raise


def r2_list(be, kind):
    """{name: size} of a kind's prefix"""
    out = {}
    for k, size in be.list(PREFIX[kind]):
        n = k[len(PREFIX[kind]):]
        if shot_name(n):
            out[n] = size
    return out


def _dims(path):
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:
        return 0, 0


def r2_put(be, kind, path):
    key = key_for(kind, Path(path).name)
    data = Path(path).read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    md5 = base64.b64encode(hashlib.md5(data).digest()).decode()
    ctype = "image/png" if key.lower().endswith(".png") else "image/jpeg"
    w, h = _dims(path)
    if hasattr(be, "s3"):
        be._count("a")
        be.s3.put_object(Bucket=be.bucket, Key=key, Body=data, ContentType=ctype, CacheControl=CACHE, ContentMD5=md5,
                         Metadata={"sha256": sha, "w": str(w), "h": str(h)})
    else:                                                 # the tests' MemoryBackend
        be.put(key, data, ctype, sha, md5)
    return len(data)


def r2_delete(be, kind, names):
    n = 0
    for name in sorted(names):
        key = key_for(kind, name)
        if not key.startswith(PREFIX[kind]):            # key_for guarantees it; said again where it matters
            raise ValueError("refusing to delete " + key)
        be.delete(key)
        n += 1
    return n


class Sent:
    """.tmp/cloud_shots/sent.json: key -> [size, mtime_ns] of what this computer last put, so a file shot again at the same
    size still goes up"""

    def __init__(self):
        self.path = work_dir() / "sent.json"
        try:
            self.rows = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self.rows = {}

    def changed(self, key, st):
        r = self.rows.get(key)
        return r is not None and r != [st.st_size, st.st_mtime_ns]

    def add(self, key, st):
        self.rows[key] = [st.st_size, st.st_mtime_ns]

    def drop(self, key):
        self.rows.pop(key, None)

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.rows, indent=0, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)


# ------------------------------------------------------------------------------------- one kind, both ways
def plan_kind(kind, have, orphans=False, landed=False):
    """-> {up: [local names to put], delete: [R2 names], keep, local} against `have` ({name: size} in R2)"""
    d = push_dir() if kind == "push" else review_dir()
    local = local_names(d)
    if kind == "push":
        pkg, store, done = load_push()
        if pkg is None:
            return {"up": [], "delete": [], "keep": set(), "local": local, "dir": d, "none": True}
        keep, drop, owned = push_plan(pkg, store, done, local | set(have), landed)
        delete = (drop & set(have)) | ((set(have) - owned) if orphans else set())
    else:
        keep = review_keep()
        delete = set(have) - keep                          # the open to-dos' shots and nothing else
    up = sorted(n for n in keep & local)
    return {"up": up, "delete": sorted(delete - keep), "keep": keep, "local": local, "dir": d}


def sync_kind(kind, be, ledger=None, cfg=None, dry=False, orphans=False, landed=False, log=None):
    log = log or _log
    have = r2_list(be, kind)
    p = plan_kind(kind, have, orphans=orphans, landed=landed)
    sent = Sent()
    st = {"kind": kind, "uploaded": 0, "bytes": 0, "same": 0, "deleted": 0, "kept": len(p["keep"]), "in_r2": len(have),
          "stopped": None}
    caps = None
    if ledger is not None and cfg is not None:
        import r2_photos as r2
        caps = r2.Caps(dict(cfg, cap_gb=max(float(cfg.get("cap_gb", 48)), 1e6)), ledger, r2.WORK)
    todo = []
    for n in p["up"]:
        f = p["dir"] / n
        fs = f.stat()
        key = key_for(kind, n)
        if n in have and have[n] == fs.st_size and not sent.changed(key, fs):
            st["same"] += 1
            sent.add(key, fs)
            continue
        todo.append((n, f, fs, key))
    if dry:
        st.update(would_upload=[t[0] for t in todo], would_delete=p["delete"])
        return st
    for n, f, fs, key in todo:
        if ledger is not None and ledger.ops()["day_a"] >= SOFT_DAY_A:
            st["stopped"] = "soft daily cap: %d Class A ops today (UTC)" % SOFT_DAY_A
            break
        if caps:
            try:
                caps.reserve(fs.st_size, is_new=n not in have)
            except Exception as e:                        # r2_photos.Stop: a cap, the STOP file, the disk
                st["stopped"] = str(e)
                break
        try:
            st["bytes"] += r2_put(be, kind, f)
        finally:
            if caps:
                caps.release(fs.st_size)
        sent.add(key, fs)
        st["uploaded"] += 1
    if p["delete"]:
        st["deleted"] = r2_delete(be, kind, p["delete"])
        for n in p["delete"]:
            sent.drop(key_for(kind, n))
    sent.save()
    return st


def land_local_and_cloud(be=None, dry=False):
    """the push carrying the package is live (push_package.py archive): R2 (when the cloud is on, or a backend is given) and
    this computer keep only a held item's shots. -> stats {deleted, local_deleted, ...}"""
    st = {}
    if be is not None or cloud_on("push"):
        ledger = None
        if be is None:
            be, ledger, _cfg = backend()
        try:
            st = sync_kind("push", be, dry=dry, landed=True)
        finally:
            if ledger is not None:
                ledger.close()
    pkg, store, done = load_push()
    if pkg is None:
        return st
    d = push_dir()
    keep, drop, _owned = push_plan(pkg, store, done, local_names(d), landed=True)
    gone = 0
    for n in sorted(drop):
        f = (d / n)
        if f.parent.resolve() != d.resolve() or not shot_name(n):
            continue
        if not dry and f.is_file():
            f.unlink()
            gone += 1
    st["local_deleted"] = gone
    return st


# ------------------------------------------------------------------------------------- the hooks (background, coalesced)
_runs = {}
_rlock = threading.Lock()


def _bg_run(kind):
    while True:
        with _rlock:
            r = _runs[kind]
            wait = r["last"] + GAP[kind] - time.time()
        if wait > 0:
            time.sleep(wait)
        with _rlock:
            r["again"] = False
            r["last"] = time.time()
        try:
            be, ledger, cfg = backend()
            try:
                r["result"] = sync_kind(kind, be, ledger, cfg, log=lambda *_: None)
            finally:
                if ledger is not None:
                    ledger.close()
        except BaseException as e:                       # SystemExit (no keys), a network error: the next run tries again
            r["result"] = {"error": str(e)[:200]}
        with _rlock:
            if not r["again"]:
                r["thread"] = None
                return


def kick(kind):
    """bring R2 in step with the rule for this kind, in the background (one run at a time; a kick during a run means one
    more run after it). Nothing at all unless cloud_on(kind)."""
    try:
        if not cloud_on(kind):
            return False
    except Exception:
        return False
    with _rlock:
        r = _runs.setdefault(kind, {"thread": None, "again": False, "last": 0.0, "result": None})
        if r["thread"] is not None:
            r["again"] = True
            return True
        r["thread"] = threading.Thread(target=_bg_run, args=(kind,), daemon=True, name="cloud_shots-" + kind)
        r["thread"].start()
    return True


def flush(timeout=120):
    """wait for the background runs (a command line tool calls this before it exits) -> {kind: last result}"""
    end = time.time() + timeout
    while True:
        with _rlock:
            ts = [r["thread"] for r in _runs.values() if r["thread"] is not None]
        if not ts or time.time() > end:
            break
        ts[0].join(max(0.1, end - time.time()))
    return {k: r.get("result") for k, r in _runs.items()}


# ------------------------------------------------------------------------------------- in the cloud: the Prepare routine
JOB_RE = re.compile(r"^j[a-z0-9]{6,30}$")
TAKE_RE = re.compile(r"^[0-9]{1,6}\.[0-9a-f]{18}$")


def _worker_url():
    return (os.environ.get("WORKER_URL") or "https://getswoll.kevindphan.workers.dev").rstrip("/")


def _worker_call(method, op, query, data=None, timeout=60, headers=None):
    """-> (status, json). No key is sent from here in a cloud session: its environment adds the report key for the Worker's
    host. `headers` carries the laptop's sync key when cloud_list asks with it."""
    import urllib.error
    import urllib.parse
    import urllib.request
    url = _worker_url() + "/health?blogsync=" + op + "&" + urllib.parse.urlencode(query)
    h = dict(headers or {}, **{"User-Agent": "getawayguide-cloud-shots/1"})
    if data is not None:
        h["Content-Type"] = "image/jpeg"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            return e.code, {}
    except (OSError, ValueError) as e:
        return 0, {"error": str(e)[:200]}


def cloud_list(kind="push", call=None):
    """the file names R2 holds for a kind, asked of the Worker (sync op shots_list) as cloud-shoot asks -> (names | None, why).
    A cloud session names its live push_prepare run (PUSH_SHOTS_JOB and PUSH_SHOTS_TAKE, copied from the payload; the
    environment adds the report key); a computer with the sync key (BLOG_SYNC_KEY) sends that. PUSH_SHOTS_CLOUD=0: never ask.
    push_package.validate uses it (2026-12-06, launch test 2 M1): in a clone the shots are in R2, not on disk."""
    if os.environ.get("PUSH_SHOTS_CLOUD") == "0":
        return None, "PUSH_SHOTS_CLOUD=0"
    job, take = os.environ.get("PUSH_SHOTS_JOB", "").strip(), os.environ.get("PUSH_SHOTS_TAKE", "").strip()
    q, hdr = {"kind": kind}, {}
    if job or take:
        if not (JOB_RE.match(job) and TAKE_RE.match(take)):
            return None, "PUSH_SHOTS_JOB and PUSH_SHOTS_TAKE are not a job and a take as the payload gives them"
        q.update(job=job, take=take)
    elif os.environ.get("BLOG_SYNC_KEY"):
        hdr["X-Blog-Key"] = os.environ["BLOG_SYNC_KEY"]
    else:
        return None, "the cloud was not asked: set PUSH_SHOTS_JOB and PUSH_SHOTS_TAKE to the run's job and take"
    code, j = (call or _worker_call)("GET", "shots_list", q, headers=hdr)
    if code != 200 or not (j or {}).get("ok"):
        return None, "the Worker's list of shots: HTTP %d %s" % (code, str((j or {}).get("error") or "")[:160])
    return {x["name"] for x in j.get("names") or [] if shot_name((x or {}).get("name"))}, ""


def cloud_put(kind, path, job, take, call=None):
    """one screenshot up through the Worker (sync op shots_put), as a cloud session sends it: the run's own job and take in
    the query, no key from here (the environment adds the report key for the Worker's host) -> (ok, why).
        POST <WORKER_URL>/health?blogsync=shots_put&kind=<push|review>&name=<file>&w=<px>&h=<px>&job=<job>&take=<take>
             body: the JPEG or PNG bytes (Content-Type image/jpeg), at most 4 MB
    The Worker decides which runs may write which kind (get apps worker/blog_shots.mjs)."""
    f = Path(path)
    if kind not in PREFIX or not (shot_name(f.name) and f.is_file()):
        return False, "not a screenshot: %s %s" % (kind, f.name)
    if not JOB_RE.match(job or "") or not TAKE_RE.match(take or ""):
        return False, "--job and --take exactly as the payload gave them"
    w, h = _dims(f)
    code, j = (call or _worker_call)("POST", "shots_put", {"kind": kind, "job": job, "take": take, "name": f.name, "w": w, "h": h}, f.read_bytes())
    if code == 200 and (j or {}).get("ok"):
        return True, ""
    return False, "HTTP %d %s" % (code, str((j or {}).get("error") or "")[:120])


def cloud_shoot(pkg_dir, job, take, dry=False, call=None, shoot=None, log=None):
    """the Prepare routine's step -> {ok, shot, uploaded, failed, error?}"""
    log = log or say
    call = call or _worker_call
    if not JOB_RE.match(job or "") or not TAKE_RE.match(take or ""):
        return {"ok": False, "error": "--job and --take exactly as the payload gave them"}
    os.environ["PUSH_PACKAGE_DIR"] = str(Path(pkg_dir).resolve())
    import push_package as pp
    pkg, store, done = load_push()
    if pkg is None:
        return {"ok": True, "shot": 0, "uploaded": 0, "note": "no push package in " + str(pkg_dir)}
    q = {"kind": "push", "job": job, "take": take}
    code, j = call("GET", "shots_list", q)
    if code != 200 or not j.get("ok"):
        return {"ok": False, "error": "the Worker's list of shots: HTTP %d %s" % (code, str(j.get("error") or "")[:200])}
    have = {x["name"] for x in j.get("names") or [] if shot_name(x.get("name"))}
    st = pp.statuses(pkg, store, done)
    want = []
    for _k, e in pp.all_entries(pkg):
        if not e.get("shoot") or (st.get(e["id"]) or {}).get("state") == "settled":
            continue
        sid = e.get("shots_id") or e["id"]
        if not any(n.endswith("-after.jpg") for n in entry_names(dict(e, shots=[]), have)):
            want.append(sid)
    log("cloud_shots cloud-shoot: %d open item(s) with a shoot spec have no shots in R2%s" % (len(want), " (dry run)" if dry else ""))
    if dry or not want:
        return {"ok": True, "shot": 0, "uploaded": 0, "want": want}
    made = (shoot or pp.shoot)(want)
    up, failed = 0, []
    d = pp.pkg_dir() / "shots"
    for n in made:
        f = d / n
        if not (shot_name(n) and f.is_file()):
            continue
        good, why = cloud_put("push", f, job, take, call=call)
        if good:
            up += 1
        else:
            failed.append("%s: %s" % (n, why))
    for x in failed[:10]:
        log("  FAILED " + x)
    log("cloud_shots cloud-shoot: %d made, %d uploaded, %d failed" % (len(made), up, len(failed)))
    return {"ok": not failed, "shot": len(made), "uploaded": up, "failed": failed}


# ------------------------------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=("status", "sync", "cloud-shoot"))
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--review", action="store_true")
    ap.add_argument("--orphans", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pkg-dir")
    ap.add_argument("--job")
    ap.add_argument("--take")
    a = ap.parse_args(argv)
    if a.cmd == "cloud-shoot":
        if not a.pkg_dir:
            ap.error("cloud-shoot needs --pkg-dir")
        try:
            r = cloud_shoot(a.pkg_dir, a.job, a.take, dry=a.dry_run)
        except ImportError as e:
            r = {"ok": False, "error": "cannot shoot here (%s): install Playwright and its Chromium" % e}
        say(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1
    kinds = [k for k in ("push", "review") if getattr(a, k)] or ["push", "review"]
    be, ledger, cfg = backend()
    try:
        rc = 0
        for kind in kinds:
            if a.cmd == "status":
                have = r2_list(be, kind)
                p = plan_kind(kind, have, orphans=a.orphans)
                missing = [n for n in p["up"] if n not in have]
                say("%-6s R2 holds %d; the rule keeps %d (%d on this computer); %d to upload, %d to delete%s"
                    % (kind, len(have), len(p["keep"]), len(p["up"]), len(missing), len(p["delete"]),
                       " (no package)" if p.get("none") else ""))
                continue
            st = sync_kind(kind, be, ledger, cfg, dry=a.dry_run, orphans=a.orphans)
            if a.dry_run:
                say("%-6s would upload %d, delete %d (R2 holds %d, the rule keeps %d)"
                    % (kind, len(st["would_upload"]), len(st["would_delete"]), st["in_r2"], st["kept"]))
            else:
                say("%-6s uploaded %d (%.1f MB), %d already there, deleted %d; R2 held %d, the rule keeps %d%s"
                    % (kind, st["uploaded"], st["bytes"] / 1e6, st["same"], st["deleted"], st["in_r2"], st["kept"],
                       "; STOPPED: " + st["stopped"] if st["stopped"] else ""))
                rc |= 1 if st["stopped"] else 0
        return rc
    finally:
        if ledger is not None:
            ledger.close()


if __name__ == "__main__":
    sys.exit(main())

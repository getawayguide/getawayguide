#!/usr/bin/env python3
"""Move the Social tab's big files to R2, once (cloud editor plan B, 2026-12-05; Kevin approved moving them).

The Social tab's documents already travel through the drafts repo (Drafts/_state/social); its big files did not: they
lived only on this computer. This tool puts them in the private bucket `blog-photos`, where the cloud box mounts them
back at the same paths (social/ig -> ROOT/.tmp/ig, social/previews -> ROOT/.tmp/previews/social-pilot), so
tools/social_tab.py runs unchanged there.

    python tools/social_migrate.py --plan       slugs, sizes, what would go up; HEAD-checks every manifest photo's
                                                original in R2 (site/Images/... for Images/..., orig/... for a ~/Backup
                                                album photo, the way tools/r2_photos.py names it); reports the missing
    python tools/social_migrate.py --rewrite    absolute C:/Users/<you>/Backup/<album>/<file> originals in the manifests
                                                -> ~/Backup/<album>/<file> (a copy of each manifest it changes goes to
                                                .tmp/social_migrate/manifest_backup/<time>/ first)
    python tools/social_migrate.py --upload     .tmp/ig/<slug>/{manifest.json,web,out,stories,carousel} -> social/ig/...
                                                and .tmp/previews/social-pilot -> social/previews/...; plus any file
                                                under .tmp/ig a manifest names as an original

What goes where:
    .tmp/ig/<slug>/<path>                  social/ig/<slug>/<path>
    .tmp/previews/social-pilot/<path>      social/previews/<path>
Not uploaded: .tmp/ig/<slug>/state/ (the documents: the drafts repo carries them), and anything else in a slug's folder
(logs, catalogs, backups), which --plan lists as left behind.

Resumable: .tmp/social_migrate/done.tsv records every key that is up (key, size, mtime); a file whose size and mtime
match is skipped with no network call. A key not in it is HEADed first (Class B) and skipped when R2 already holds that
key at the same size. Paced and capped like tools/r2_photos.py, sharing its ledger (.tmp/r2_photos/ledger.sqlite) for the
op counts: puts stop when today's Class A count reaches SOFT_DAY_A (60,000 of the 75,000 a day the photo pipeline
allows), or at r2_photos' own stops (the STOP file .tmp/r2_photos/STOP, disk, the monthly cap). Social files change, so
they go up with Cache-Control "private, no-cache" (the album photos' "immutable" would be wrong). While a
tools/r2_web_pull.py run is going, puts wait for it to finish (the two never overlap).

Nothing under Images/ or ~/Backup is ever written; secrets come from .env (through r2_photos.load_env) and are never
printed. Tests: python tools/test_social_migrate.py
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r2_photos as r2                    # noqa: E402  (config, .env, ledger, caps, pacing, the S3 client with truststore)

ROOT = HERE.parent
PARTS = ("manifest.json", "web", "out", "stories", "carousel")
SOFT_DAY_A = 60000
CACHE = "private, no-cache"
CTYPES = {".json": "application/json", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
          ".webp": "image/webp", ".gif": "image/gif", ".txt": "text/plain; charset=utf-8", ".html": "text/html; charset=utf-8",
          ".mp4": "video/mp4", ".mov": "video/quicktime", ".heic": "image/heic"}
JUNK = {"desktop.ini", "thumbs.db", ".ds_store"}


def ig_dir():
    return Path(os.environ.get("SOCIAL_MIGRATE_IG") or (ROOT / ".tmp" / "ig"))


def previews_dir():
    return Path(os.environ.get("SOCIAL_MIGRATE_PREVIEWS") or (ROOT / ".tmp" / "previews" / "social-pilot"))


def work_dir():
    return Path(os.environ.get("SOCIAL_MIGRATE_WORK") or (ROOT / ".tmp" / "social_migrate"))


def backup_root():
    """the photo library (~/Backup), the way social_tab.py and r2_photos.py find it"""
    return Path(os.environ.get("SOCIAL_BACKUP_DIR") or r2.BACKUP)


def nfc(s):
    return unicodedata.normalize("NFC", s)


def slugs():
    d = ig_dir()
    return sorted(p.name for p in d.iterdir() if p.is_dir() and (p / "manifest.json").is_file()) if d.is_dir() else []


def load_manifest(slug):
    return json.loads((ig_dir() / slug / "manifest.json").read_text(encoding="utf-8-sig"))


# ------------------------------------------------------------------------------------- originals and their R2 keys
def _norm(p):
    return str(p).replace("\\", "/").rstrip("/")


def _abs_backup_rel(o):
    """'<album>/<file>' when `o` is an absolute path inside the photo library (any case, either slash), else None"""
    s = _norm(o)
    for base in {_norm(backup_root()), _norm(Path.home() / "Backup")}:
        if s.lower().startswith(base.lower() + "/"):
            return s[len(base) + 1:]
    return None


def classify(o):
    """a manifest original -> (kind, rel, local file). kind: site (Images/...), orig (a ~/Backup album photo, rel =
    '<album>/<file>'), social (a file under .tmp/ig, uploaded by --upload), other (no R2 home: reported)"""
    s = _norm(o)
    if s.startswith("Images/"):
        return "site", s, ROOT / s
    if s.startswith("~/Backup/"):
        rel = s[len("~/Backup/"):]
        return "orig", rel, backup_root() / rel
    rel = _abs_backup_rel(s)
    if rel is not None:
        return "orig", rel, backup_root() / rel
    if s.startswith(".tmp/ig/"):
        return "social", s[len(".tmp/ig/"):], ig_dir() / s[len(".tmp/ig/"):]
    return "other", s, None


def file_sha(path, ledger):
    """sha256 of an album file: r2_photos' cached hash when size and mtime still match, else read it (not cached here)"""
    st = path.stat()
    info = ledger.file_info(path, st) if ledger else None
    if info and info.get("sha256"):
        return info["sha256"]
    return r2.hash_file(path)[0]


def original_key(kind, rel, local, ledger):
    """the R2 key a manifest original should be at, or (None, why)"""
    if kind == "site":
        return "site/" + nfc(rel), None
    if kind == "social":
        return "social/ig/" + nfc(rel), None
    if kind == "orig":
        parts = rel.split("/")
        if len(parts) != 2:
            return None, "not a top-level album photo (r2_photos uploads only those)"
        if not local.is_file():
            return None, "the album file is not on this computer"
        return r2.keys_for(parts[0], parts[1], file_sha(local, ledger))["orig"], None
    return None, "no R2 home for this path"


# ------------------------------------------------------------------------------------- what goes up
def upload_files():
    """[(local file, key)] for --upload, sorted, plus the files left behind (not uploaded) per slug"""
    files, left = [], {}
    for slug in slugs():
        base = ig_dir() / slug
        for part in PARTS:
            p = base / part
            if p.is_file():
                files.append((p, "social/ig/%s/%s" % (slug, part)))
            elif p.is_dir():
                for f in sorted(p.rglob("*")):
                    if f.is_file() and f.name.lower() not in JUNK:
                        files.append((f, "social/ig/%s/%s" % (slug, nfc(f.relative_to(base).as_posix()))))
        named = set()
        try:
            for ph in load_manifest(slug).get("photos") or []:
                kind, rel, local = classify(ph.get("original") or "")
                if kind == "social" and local is not None and local.is_file():
                    named.add(local.resolve())
                    files.append((local, "social/ig/" + nfc(rel)))
        except (OSError, ValueError):
            pass
        for f in base.iterdir():
            if f.name in PARTS or f.name == "state":
                continue
            if f.is_file():
                left.setdefault(slug, []).append(f.name)
            elif f.is_dir():
                n = sum(1 for g in f.rglob("*") if g.is_file() and g.resolve() not in named)
                if n:
                    left.setdefault(slug, []).append("%s/ (%d files)" % (f.name, n))
    pv = previews_dir()
    if pv.is_dir():
        for f in sorted(pv.rglob("*")):
            if f.is_file() and f.name.lower() not in JUNK:
                files.append((f, "social/previews/" + nfc(f.relative_to(pv).as_posix())))
    seen, out = set(), []
    for f, k in files:
        if k not in seen:
            seen.add(k)
            out.append((f, k))
    return out, left


# ------------------------------------------------------------------------------------- R2
def backend(cfg, ledger):
    return r2.S3Backend(cfg, r2.load_env(), ledger)


def put_file(be, key, path, sha, md5):
    """one PUT with the Social Cache-Control (S3Backend.put hard-codes the album photos' immutable one)"""
    ctype = CTYPES.get(Path(path).suffix.lower(), "application/octet-stream")
    if hasattr(be, "s3"):
        be._count("a")
        with open(path, "rb") as f:
            be.s3.put_object(Bucket=be.bucket, Key=key, Body=f, ContentType=ctype, CacheControl=CACHE,
                             Metadata={"sha256": sha}, ContentMD5=md5)
    else:                                                 # the tests' MemoryBackend
        be.put(key, path, ctype, sha, md5)


def web_pull_running():
    """is a tools/r2_web_pull.py run going right now? (Windows: Win32_Process command lines; elsewhere: ps)"""
    me = os.getpid()
    try:
        if sys.platform == "win32":
            ps = ("Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
                  "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                               text=True, timeout=60, creationflags=0x08000000)
        else:
            r = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    for line in (r.stdout or "").splitlines():
        pid, _, cmd = line.strip().partition("\t" if sys.platform == "win32" else " ")
        if "r2_web_pull" in cmd and pid.strip() != str(me):
            return True
    return False


class Gate:
    """puts wait while an r2_web_pull run is going (checked at most once a minute)"""

    def __init__(self, probe=web_pull_running, every=60, log=print):
        self.probe, self.every, self.log = probe, every, log
        self.last, self.busy, self.lock = 0.0, False, threading.Lock()

    def wait(self):
        while True:
            with self.lock:
                if time.time() - self.last >= self.every:
                    was, self.busy, self.last = self.busy, self.probe(), time.time()
                    if self.busy and not was:
                        self.log("  waiting: an r2_web_pull run is going")
                    elif was and not self.busy:
                        self.log("  r2_web_pull finished; carrying on")
                busy = self.busy
            if not busy:
                return
            time.sleep(min(self.every, 15))


class DoneList:
    """.tmp/social_migrate/done.tsv: key <tab> size <tab> mtime_ns, appended as each object is known to be up"""

    def __init__(self, path):
        self.path, self.lock, self.rows = Path(path), threading.Lock(), {}
        if self.path.is_file():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                parts = line.split("\t")
                if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                    self.rows[parts[0]] = (int(parts[1]), int(parts[2]))

    def has(self, key, st):
        return self.rows.get(key) == (st.st_size, st.st_mtime_ns)

    def add(self, key, st):
        with self.lock:
            self.rows[key] = (st.st_size, st.st_mtime_ns)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8", newline="\n") as f:
                f.write("%s\t%d\t%d\n" % (key, st.st_size, st.st_mtime_ns))


# ------------------------------------------------------------------------------------- commands
def cmd_plan(cfg, ledger, be, log=print, workers=6):
    files, left = upload_files()
    by_part, total = {}, 0
    for f, k in files:
        part = "previews" if k.startswith("social/previews/") else (k.split("/")[3] if k.count("/") >= 3 else "?")
        n, b = by_part.get(part, (0, 0))
        sz = f.stat().st_size
        by_part[part] = (n + 1, b + sz)
        total += sz
    # every manifest original, once per key
    checks, missing, other = {}, [], []
    for slug in slugs():
        for ph in load_manifest(slug).get("photos") or []:
            o = ph.get("original") or ""
            kind, rel, local = classify(o)
            try:
                key, why = original_key(kind, rel, local, ledger)
            except OSError as e:
                key, why = None, "unreadable: %s" % e
            if key is None:
                missing.append({"slug": slug, "id": ph.get("id"), "original": o, "why": why})
            elif kind == "social":
                if not (local and local.is_file()):
                    missing.append({"slug": slug, "id": ph.get("id"), "original": o, "why": "not on this computer"})
            else:
                checks.setdefault(key, []).append({"slug": slug, "id": ph.get("id"), "original": o})
    log("social_migrate --plan: %d slugs; %d objects, %.1f MB to put under social/" % (len(slugs()), len(files), total / 1e6))
    for part, (n, b) in sorted(by_part.items()):
        log("  %-14s %6d files %9.1f MB" % (part, n, b / 1e6))
    for slug, names in sorted(left.items()):
        log("  left behind in %s: %s" % (slug, ", ".join(names)))
    log("  HEAD-checking %d distinct originals in R2 ..." % len(checks))
    absent = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(be.head, k): k for k in checks}
        for fu in as_completed(futs):
            k = futs[fu]
            try:
                h = fu.result()
            except Exception as e:                       # one odd answer is a finding, not the end of the plan
                h, err = None, str(e)[:120]
            else:
                err = None
            if h is None:
                for ref in checks[k]:
                    absent.append(dict(ref, key=k, why=err or "not in R2"))
    missing += absent
    kinds = {}
    for o in [r for refs in checks.values() for r in refs]:
        kinds[classify(o["original"])[0]] = kinds.get(classify(o["original"])[0], 0) + 1
    rep = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "slugs": len(slugs()), "objects": len(files), "bytes": total,
           "by_part": {k: {"files": v[0], "bytes": v[1]} for k, v in by_part.items()}, "left_behind": left,
           "originals_checked": len(checks), "original_refs": kinds, "missing": sorted(missing, key=lambda m: (m["slug"], str(m["id"]))),
           "absolute_originals": sum(1 for s in slugs() for ph in load_manifest(s).get("photos") or []
                                     if _abs_backup_rel(ph.get("original") or "") is not None)}
    work_dir().mkdir(parents=True, exist_ok=True)
    (work_dir() / "plan.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    log("  originals: %d distinct keys HEADed (manifest references: %s); %d missing or without an R2 home"
        % (len(checks), ", ".join("%s %d" % kv for kv in sorted(kinds.items())), len(missing)))
    for m in rep["missing"][:40]:
        log("    MISSING %s %s: %s (%s)" % (m["slug"], m["id"], m["original"], m["why"]))
    log("  %d manifest original(s) are absolute paths (--rewrite turns them into ~/Backup/...)" % rep["absolute_originals"])
    log("  report: %s" % (work_dir() / "plan.json"))
    return rep


def cmd_rewrite(log=print, dry=False):
    stamp = time.strftime("%Y%m%d-%H%M%S")
    changed = 0
    for slug in slugs():
        f = ig_dir() / slug / "manifest.json"
        raw = f.read_bytes().decode("utf-8")
        man = json.loads(raw.lstrip("\ufeff"))
        subs = []
        for ph in man.get("photos") or []:
            o = ph.get("original")
            rel = _abs_backup_rel(o) if isinstance(o, str) else None
            if rel is not None:
                subs.append((o, "~/Backup/" + rel))
        if not subs:
            continue
        new = raw
        for old, nv in subs:
            # the exact `"original": "<old>"` text, so the file keeps its own layout and line endings
            pat = re.compile(r'("original"\s*:\s*)' + re.escape(json.dumps(old, ensure_ascii=False)))
            new, n = pat.subn(lambda m: m.group(1) + json.dumps(nv, ensure_ascii=False), new)
            if not n:
                raise SystemExit("social_migrate: could not find %r in %s; nothing written" % (old, f))
        chk = json.loads(new.lstrip("\ufeff"))
        if [p.get("original") for p in chk.get("photos") or []] != [dict(subs).get(p.get("original"), p.get("original"))
                                                                     for p in man.get("photos") or []]:
            raise SystemExit("social_migrate: the rewrite of %s changed more than the originals; nothing written" % f)
        for old, nv in subs:
            log("  %s: %s -> %s" % (slug, old, nv))
        if dry:
            changed += 1
            continue
        bk = work_dir() / "manifest_backup" / stamp / slug / "manifest.json"
        bk.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, bk)
        tmp = f.with_name("manifest.json.migrate.tmp")
        tmp.write_bytes(new.encode("utf-8"))
        if f.read_bytes().decode("utf-8") != raw:         # the Social tab wrote it meanwhile: leave it, run again
            tmp.unlink()
            raise SystemExit("social_migrate: %s changed while it was being rewritten; run --rewrite again" % f)
        os.replace(tmp, f)
        changed += 1
    log("social_migrate --rewrite: %d manifest(s) %s%s" % (changed, "rewritten" if not dry else "would change",
                                                          ("; backups in %s" % (work_dir() / "manifest_backup" / stamp)) if changed and not dry else ""))
    return 0 if dry else changed


def cmd_upload(cfg, ledger, be, log=print, workers=3, gate=None, dry=False, soft_day_a=SOFT_DAY_A, limit=None):
    files, _left = upload_files()
    done = DoneList(work_dir() / "done.tsv")
    caps = r2.Caps(dict(cfg, cap_gb=max(float(cfg.get("cap_gb", 48)), 1e6)), ledger, r2.WORK)
    rate = r2.Rate(cfg.get("puts_per_sec", 8))
    gate = gate or Gate(log=log)
    stats = {"uploaded": 0, "skipped_done": 0, "skipped_present": 0, "failed": 0, "bytes": 0, "stopped": None}
    lock = threading.Lock()
    failures = []
    todo = []
    for f, k in files:
        st = f.stat()
        if done.has(k, st):
            stats["skipped_done"] += 1
        else:
            todo.append((f, k, st))
    if limit:
        todo = todo[:limit]
    log("social_migrate --upload: %d objects, %d already done, %d to check%s" % (len(files), stats["skipped_done"], len(todo),
                                                                               " (dry run)" if dry else ""))
    if dry:
        return stats
    log_f = work_dir() / "upload.log"
    work_dir().mkdir(parents=True, exist_ok=True)

    def one(item):
        f, k, st = item
        if stats["stopped"]:
            return
        h = be.head(k)
        if h is not None and h.get("size") == st.st_size:
            done.add(k, st)
            with lock:
                stats["skipped_present"] += 1
            return
        gate.wait()
        if ledger.ops()["day_a"] >= soft_day_a:
            raise r2.Stop("soft daily cap: %d Class A ops today (UTC)" % soft_day_a)
        caps.reserve(st.st_size, is_new=True)
        try:
            sha, md5 = r2.hash_file(f)
            rate.wait()
            put_file(be, k, f, sha, md5)
        finally:
            caps.release(st.st_size)
        done.add(k, st)
        with lock:
            stats["uploaded"] += 1
            stats["bytes"] += st.st_size

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(one, it): it for it in todo}
        n = 0
        for fu in as_completed(futs):
            n += 1
            try:
                fu.result()
            except r2.Stop as e:
                if not stats["stopped"]:
                    stats["stopped"] = str(e)
                    log("  STOPPED: %s" % e)
            except Exception as e:                       # one failed file is retried by the next run
                with lock:
                    stats["failed"] += 1
                    failures.append((futs[fu][1], str(e)[:200]))
            if n % 250 == 0 or n == len(todo):
                line = ("  %d/%d checked: %d put (%.1f MB), %d already there, %d failed, %.0fs"
                        % (n, len(todo), stats["uploaded"], stats["bytes"] / 1e6, stats["skipped_present"], stats["failed"], time.time() - t0))
                log(line)
                with open(log_f, "a", encoding="utf-8") as lf:
                    lf.write(time.strftime("%H:%M:%S ") + line.strip() + "\n")
    for k, e in failures[:20]:
        log("  FAILED %s: %s" % (k, e))
    log("social_migrate --upload: %d put (%.1f MB), %d already there, %d already done, %d failed%s"
        % (stats["uploaded"], stats["bytes"] / 1e6, stats["skipped_present"], stats["skipped_done"], stats["failed"],
           "; STOPPED: " + stats["stopped"] if stats["stopped"] else ""))
    return stats


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--rewrite", action="store_true")
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    if not (a.plan or a.rewrite or a.upload):
        ap.error("pick --plan, --rewrite or --upload")
    cfg = r2.load_cfg()
    ledger = r2.Ledger(r2.WORK / "ledger.sqlite")
    try:
        if a.rewrite:
            cmd_rewrite(dry=a.dry_run)
        if a.plan:
            cmd_plan(cfg, ledger, backend(cfg, ledger))
        if a.upload:
            st = cmd_upload(cfg, ledger, None if a.dry_run else backend(cfg, ledger), workers=a.workers, dry=a.dry_run, limit=a.limit)
            return 1 if st["failed"] or st["stopped"] else 0
    finally:
        ledger.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

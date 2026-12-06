"""Move album videos off the PC onto the external backup drive, verified file by file.

Kevin, 2026-11-30: "To save space, videos should just be on the drive since we don't need them for the
website. We can clean the computer copy after."

For every video (.mov/.mp4/.m4v/.3gp, Live Photo clips in _live/ included) under ~/Backup/<Album>/:
  1. the drive copy is paths.VIDEO_DIR/<Album>/<same relative path> (the robocopy backup's layout);
     missing or a different size -> copy it there first (copy2, timestamps kept)
  2. SHA-256 of the WHOLE file on both sides; a mismatch is copied again once and re-hashed
  3. only on a match: the file goes into <Album>/_videos_moved.json and the CSV manifest, THEN the PC copy is
     deleted. Anything in doubt (missing, unreadable, still different) is left on the PC and reported.
Video posters (<hash>.jpgthumb_00001.jpg) are not videos and stay. Nothing outside ~/Backup is ever touched,
and nothing on the drive is ever deleted.

    python tools/move_videos.py status                       # per album: videos on the PC / on the drive
    python tools/move_videos.py move --all                   # dry run: what would move
    python tools/move_videos.py move --all --apply           # verify + delete PC copies
    python tools/move_videos.py move --album "Tunisia (2026)" --apply
    python tools/move_videos.py check --album "Turkey (2023)" # re-hash the drive copies against the record

Runs at below-normal priority. Manifest: .tmp/video_move/moved_manifest.csv (appended; album, rel, size,
sha256, drive path, moved at). See tools/video_store.py for how the other tools find a moved video.

ROUTINE AFTER EVERY ALBUM DOWNLOAD (Kevin, 2026-11-30: "let's make the video clean up a routine thing whenever a
new album is downloaded"): tools/ingest_icloud_download.py --apply calls after_ingest(album) unless --keep-videos:
  a. the whole album folder is copied to the drive (robocopy, copy only: no /MIR, no /PURGE) and checked: every
     file on the PC is on the drive at the same size;
  b. then the verified video move above, for that album.
The album goes into .tmp/video_move/pending.json FIRST and leaves it only when both steps are clean. With the drive
unplugged nothing is deleted: the album waits there, with a note, and the next ingest, `move --pending`, or the
photo server's hourly check (it spawns `move --pending` when the list is non-empty and the drive is back) clears it.

    python tools/move_videos.py move --pending --apply       # the backlog, once the drive is back
"""
import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths  # noqa: E402
import video_store as vs  # noqa: E402

ROOT = paths.ROOT
MANIFEST = ROOT / ".tmp" / "video_move" / "moved_manifest.csv"
PENDING = ROOT / ".tmp" / "video_move" / "pending.json"
LOCK = ROOT / ".tmp" / "video_move" / "move.lock"
FIELDS = ["album", "rel", "size", "sha256", "drive_path", "moved_at"]
BATCH = 20                 # files verified, recorded, then deleted together


def below_normal():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
        except Exception:
            pass
    else:
        try:
            os.nice(10)
        except Exception:
            pass


def sha256(p, buf=8 << 20):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            b = f.read(buf)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def albums(backup, names=None):
    out = []
    for d in sorted(backup.iterdir(), key=lambda x: x.name.lower()):
        if not d.is_dir() or d.name.startswith("_") or d.name.endswith(".replacing"):
            continue
        if names and d.name not in names:
            continue
        out.append(d)
    if names:
        missing = set(names) - {d.name for d in out}
        if missing:
            sys.exit("No such album under %s: %s" % (backup, ", ".join(sorted(missing))))
    return out


def videos_of(album_dir):
    return sorted(p for p in album_dir.rglob("*") if p.is_file() and vs.is_video(p))


def _safe_target(src, backup):
    """Paranoia (feedback_test_cleanup_never_in_real_folders): only files inside ~/Backup/<Album>/, never the
    repo's Images/, never a non-video."""
    src = src.resolve()
    b = backup.resolve()
    if b not in src.parents or not vs.is_video(src):
        return False
    if ROOT.resolve() in src.parents:
        return False
    return True


def verify_one(src, dst, retry=True):
    """-> (ok, sha, note). Copies when the drive copy is missing or a different size; never deletes anything."""
    size = src.stat().st_size
    note = ""
    if not dst.is_file() or dst.stat().st_size != size:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        note = "copied"
    with ThreadPoolExecutor(2) as ex:                  # the two disks read in parallel
        fs, fd = ex.submit(sha256, src), ex.submit(sha256, dst)
        hs, hd = fs.result(), fd.result()
    if hs == hd and dst.stat().st_size == size:
        return True, hs, note
    if retry:
        shutil.copy2(src, dst)
        ok, h, _ = verify_one(src, dst, retry=False)
        return ok, h, "recopied after a hash mismatch" if ok else "STILL DIFFERENT after a re-copy"
    return False, hs, "hash mismatch"


def append_manifest(rows, path=MANIFEST):
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)
        f.flush()
        os.fsync(f.fileno())


def move(album_dirs, root, backup, apply, manifest=MANIFEST, log=print):
    if not root:
        sys.exit("No video drive configured (paths.VIDEO_DIR / BLOG_VIDEO_DIR).")
    if not vs.drive_online(root, fresh=True):
        sys.exit(vs.offline_message("the albums", None, root))
    tot = {"moved": 0, "bytes": 0, "copied": 0, "failed": [], "albums": 0}
    for d in album_dirs:
        vids = [p for p in videos_of(d) if _safe_target(p, backup)]
        if not vids:
            continue
        tot["albums"] += 1
        gb = sum(p.stat().st_size for p in vids) / 1e9
        log(f"{d.name}: {len(vids)} videos, {gb:.2f} GB on the PC")
        if not apply:
            tot["would"] = tot.get("would", 0) + len(vids)
            tot["would_bytes"] = tot.get("would_bytes", 0) + sum(p.stat().st_size for p in vids)
            continue
        rec = vs.moved_record(d)
        t0 = time.time()
        for i in range(0, len(vids), BATCH):
            ok_batch = []
            for src in vids[i:i + BATCH]:
                rel = src.relative_to(d).as_posix()
                dst = vs.drive_path(d, rel, root)
                try:
                    ok, h, note = verify_one(src, dst)
                except OSError as e:
                    ok, h, note = False, "", f"{type(e).__name__}: {e}"
                if note.startswith("copied") or note.startswith("recopied"):
                    tot["copied"] += 1
                if not ok:
                    tot["failed"].append(f"{d.name}/{rel}: {note}")
                    log(f"  KEPT on the PC: {rel} ({note})")
                    continue
                ok_batch.append((src, rel, dst, h, src.stat().st_size))
            if not ok_batch:
                continue
            now = datetime.now().isoformat(timespec="seconds")
            for src, rel, dst, h, size in ok_batch:
                rec[rel] = {"size": size, "sha256": h, "moved": now}
            vs.write_moved_record(d, rec, root)            # recorded BEFORE anything is deleted
            append_manifest([{"album": d.name, "rel": rel, "size": size, "sha256": h, "drive_path": str(dst),
                              "moved_at": now} for src, rel, dst, h, size in ok_batch], manifest)
            for src, rel, dst, h, size in ok_batch:
                # last look: the drive copy is still there at the same size, and the PC file did not change
                if dst.is_file() and dst.stat().st_size == size and src.stat().st_size == size:
                    src.unlink()
                    tot["moved"] += 1
                    tot["bytes"] += size
                else:
                    tot["failed"].append(f"{d.name}/{rel}: changed between hash and delete")
        log(f"  moved {sum(1 for r in rec.values() if r.get('moved'))} recorded, {time.time() - t0:.0f}s")
    return tot


def check(album_dirs, root):
    """Re-hash every recorded drive copy against _videos_moved.json."""
    bad = 0
    n = 0
    for d in album_dirs:
        for rel, r in vs.moved_record(d).items():
            p = vs.drive_path(d, rel, root)
            n += 1
            if not p.is_file() or p.stat().st_size != r.get("size") or sha256(p) != r.get("sha256"):
                bad += 1
                print(f"  BAD {d.name}/{rel}")
    print(f"checked {n} moved videos, {bad} bad")
    return bad


def status(album_dirs, root):
    online = vs.drive_online(root, fresh=True)
    print(f"drive {root}: {'plugged in' if online else 'NOT plugged in'}")
    tp = tdr = 0
    for d in album_dirs:
        pc = videos_of(d)
        rec = vs.moved_record(d)
        if pc or rec:
            print(f"  {d.name:42s} PC {len(pc):5d} ({sum(p.stat().st_size for p in pc) / 1e9:6.2f} GB)   "
                  f"drive {len(rec):5d} ({sum(r.get('size') or 0 for r in rec.values()) / 1e9:6.2f} GB)")
        tp += len(pc); tdr += len(rec)
    print(f"total: {tp} videos on the PC, {tdr} on the drive")


# ---------------------------------------------------------------- the routine after every album download

def _write_json(p, obj):
    """utf-8 WITHOUT a BOM (a BOM crashed the R2 uploader on 2026-11-30), atomically."""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def load_pending(path=None):
    path = Path(path or PENDING)
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")).get("albums") or {}
    except (OSError, ValueError):
        return {}


def save_pending(albums, path=None):
    _write_json(path or PENDING, {"albums": albums})


def add_pending(album, note, path=None):
    p = load_pending(path)
    rec = p.get(album) or {"since": datetime.now().isoformat(timespec="seconds")}
    rec["note"] = note
    rec["last"] = datetime.now().isoformat(timespec="seconds")
    p[album] = rec
    save_pending(p, path)


def drop_pending(album, path=None):
    p = load_pending(path)
    if album in p:
        p.pop(album)
        save_pending(p, path)


def pending_due(root=None, path=None):
    """The photo server's hourly check: is there a backlog AND is the drive back?"""
    root = root if root is not None else vs.drive_dir()
    return bool(load_pending(path)) and vs.drive_online(root, fresh=True)


class run_lock:
    """One move at a time (an ingest's routine, `move --pending` from the photo server, a hand run). A lock whose
    process is gone is taken over."""

    def __init__(self, path=None):
        self.path = Path(path or LOCK)
        self.held = False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                self.held = True
                return self
            except FileExistsError:
                try:
                    pid = int(self.path.read_text().strip() or 0)
                except (OSError, ValueError):
                    pid = 0
                if pid and pid != os.getpid() and _alive(pid):
                    return self
                try:
                    self.path.unlink()
                except OSError:
                    return self
        return self

    def __exit__(self, *a):
        if self.held:
            try:
                self.path.unlink()
            except OSError:
                pass


def _alive(pid):
    if os.name == "nt":
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)    # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return code.value == 259                                       # STILL_ACTIVE
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _walk_sizes(d):
    out = {}
    for p in Path(d).rglob("*"):
        if p.is_file():
            out[p.relative_to(d).as_posix()] = p.stat().st_size
    return out


def backup_album(album_dir, root, log=print):
    """Copy the whole album folder to <root>/<Album> (copy only: never /MIR, never /PURGE, nothing on the drive is
    deleted) and check every PC file is there at the same size. -> (ok, note)."""
    album_dir = Path(album_dir)
    dst = Path(root) / album_dir.name
    dst.mkdir(parents=True, exist_ok=True)
    if os.name == "nt" and shutil.which("robocopy"):
        r = subprocess.run(["robocopy", str(album_dir), str(dst), "/S", "/E", "/DCOPY:DAT", "/COPY:DAT", "/NP", "/XJ",
                            "/MT:8", "/R:1", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS"],
                           capture_output=True, text=True, creationflags=0x4000)        # BELOW_NORMAL_PRIORITY_CLASS
        if r.returncode >= 8:
            return False, f"robocopy exit {r.returncode}: {(r.stdout or r.stderr).strip()[-300:]}"
    else:
        for p in album_dir.rglob("*"):
            if p.is_file():
                q = dst / p.relative_to(album_dir)
                if not q.is_file() or q.stat().st_size != p.stat().st_size:
                    q.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, q)
    pc, dr = _walk_sizes(album_dir), _walk_sizes(dst)
    bad = [k for k, s in pc.items() if dr.get(k) != s]
    if bad:
        return False, f"{len(bad)} of {len(pc)} files not on the drive at the same size, e.g. {bad[:3]}"
    return True, f"{len(pc)} files, {sum(pc.values()) / 1e9:.2f} GB on the drive"


def process_pending(backup=None, root=None, log=print, manifest=None, path=None, only=None):
    """Back up + move videos for every album in the pending list (or just `only`). Albums leave the list only when
    both steps are clean. -> {"done": [...], "waiting": [...], "failed": {album: why}, "moved": n, "bytes": n}"""
    backup = Path(backup or paths.BACKUP)
    root = root if root is not None else vs.drive_dir()
    manifest = manifest or MANIFEST
    out = {"done": [], "waiting": [], "failed": {}, "moved": 0, "bytes": 0}
    todo = [a for a in load_pending(path) if only is None or a in only]
    if not todo:
        return out
    if not root or not vs.drive_online(root, fresh=True):
        out["waiting"] = todo
        log(f"VIDEOS KEPT ON THE PC for now: the backup drive ({root}) is not plugged in. Waiting: {', '.join(todo)}. "
            f"Nothing was deleted. Plug the drive in and run: python tools/move_videos.py move --pending --apply "
            f"(the next album import, or the photo server's hourly check, does it too).")
        return out
    with run_lock() as lk:
        if not lk.held:
            out["waiting"] = todo
            log("another video move is running; the pending albums wait for the next run")
            return out
        for album in todo:
            d = backup / album
            if not d.is_dir():
                drop_pending(album, path)
                log(f"{album}: no such album any more; dropped from the pending list")
                continue
            ok, note = backup_album(d, root, log)
            log(f"{album}: album copied to the drive: {note}")
            if not ok:
                add_pending(album, "backup check failed: " + note, path)
                out["failed"][album] = note
                continue
            t = move([d], root, backup, True, manifest, log=log)
            out["moved"] += t["moved"]; out["bytes"] += t["bytes"]
            if t["failed"]:
                add_pending(album, f"{len(t['failed'])} videos kept on the PC: " + "; ".join(t["failed"][:3]), path)
                out["failed"][album] = t["failed"]
                continue
            drop_pending(album, path)
            out["done"].append(album)
            log(f"{album}: videos moved to the drive: {t['moved']} files, {t['bytes'] / 1e9:.2f} GB freed on the PC")
    return out


def after_ingest(album, backup=None, root=None, log=print, manifest=None, path=None):
    """Called by ingest_icloud_download.py --apply: record the album as pending, then clear the whole backlog
    (this album and any that waited for the drive)."""
    add_pending(album, "imported, waiting for the backup + video move", path)
    return process_pending(backup, root, log, manifest, path)


def spawn_pending():
    """Start `move --pending --apply` detached at below-normal priority (the photo server's hourly check)."""
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200 | 0x08000000 | 0x4000   # DETACHED, NEW_GROUP, NO_WINDOW, BELOW_NORMAL
    (ROOT / ".tmp" / "video_move").mkdir(parents=True, exist_ok=True)
    with open(ROOT / ".tmp" / "video_move" / "pending_run.log", "a", encoding="utf-8") as logf:
        return subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "move", "--pending", "--apply"],
                                cwd=str(ROOT), stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                creationflags=flags)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=["status", "move", "check"])
    ap.add_argument("--album", action="append", help="album folder name (repeatable)")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--pending", action="store_true",
                    help="move: the albums in .tmp/video_move/pending.json (album copied to the drive first)")
    ap.add_argument("--apply", action="store_true", help="move: verify and delete the PC copies")
    ap.add_argument("--manifest", default=str(MANIFEST))
    a = ap.parse_args()
    below_normal()
    backup, root = paths.BACKUP, vs.drive_dir()
    if a.cmd == "move" and a.pending:
        if not a.apply:
            p = load_pending()
            print("pending:", ", ".join(f"{k} ({v.get('note', '')})" for k, v in p.items()) if p else "none")
            return
        r = process_pending(backup, root, manifest=Path(a.manifest))
        print(f"\nPENDING: done {r['done'] or 'none'}, waiting {r['waiting'] or 'none'}, failed {list(r['failed']) or 'none'}; "
              f"{r['moved']} videos, {r['bytes'] / 1e9:.2f} GB freed")
        sys.exit(1 if r["failed"] else 0)
    if a.cmd == "move" and not (a.album or a.all):
        sys.exit("move needs --album NAME, --all or --pending")
    dirs = albums(backup, a.album)
    if a.cmd == "status":
        status(dirs, root)
        p = load_pending()
        print("pending (waiting for the drive or a clean run):", ", ".join(p) if p else "none")
    elif a.cmd == "check":
        sys.exit(1 if check(dirs, root) else 0)
    else:
        if a.apply:
            with run_lock() as lk:
                if not lk.held:
                    sys.exit("another video move is running (.tmp/video_move/move.lock); try again when it ends")
                t = move(dirs, root, backup, a.apply, Path(a.manifest))
        else:
            t = move(dirs, root, backup, a.apply, Path(a.manifest))
        if not a.apply:
            print(f"\nwould move (dry run): albums {t['albums']}, files {t.get('would', 0)}, "
                  f"{t.get('would_bytes', 0) / 1e9:.2f} GB")
            return
        print(f"\n{'MOVED' if a.apply else 'would move (dry run)'}: albums {t['albums']}, "
              f"files {t['moved']}, {t['bytes'] / 1e9:.2f} GB freed, {t['copied']} (re)copied to the drive, "
              f"{len(t['failed'])} kept on the PC")
        for f in t["failed"]:
            print("  kept:", f)
        sys.exit(1 if t["failed"] else 0)


if __name__ == "__main__":
    main()

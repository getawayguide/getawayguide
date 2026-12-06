"""Where an album's videos are: on the PC, or on the external backup drive.

Kevin, 2026-11-30: "To save space, videos should just be on the drive since we don't need them for the
website." tools/move_videos.py copies each video of ~/Backup/<Album>/ to the drive (paths.VIDEO_DIR, the
robocopy backup D:\\Projects\\Photo Library, same <Album>/<sub>/<file> layout), checks a full SHA-256 on both
sides, and only then deletes the PC copy. Every moved file is recorded in the album's own

    ~/Backup/<Album>/_videos_moved.json   {"drive": "...", "files": {"videos/IMG_1.MOV": {"size", "sha256", "moved"}}}

so the PC still knows the album's videos (names, sizes, count) when the drive is NOT plugged in. Posters
(<hash>.jpgthumb_00001.jpg) are photos for this purpose and stay on the PC.

Any tool that needs a video file asks `resolve(album_dir, "videos/IMG_1.MOV")`: the PC copy if there is one,
else the drive's copy, else None. `require()` raises VideoOffline with a message that says to plug the drive
in, instead of the tool deciding the video is missing (and, say, importing it again).
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths  # noqa: E402

VIDEO_EXTS = {".mov", ".mp4", ".m4v", ".3gp"}
MOVED = "_videos_moved.json"


def is_video(p):
    return Path(p).suffix.lower() in VIDEO_EXTS


def drive_dir():
    """The drive's album root (paths.VIDEO_DIR), read at call time so tests can point it elsewhere."""
    return paths.VIDEO_DIR


_online = {}          # root -> (checked at, answer): the editor lists albums every 6 s, and a sleeping USB disk
ONLINE_TTL = 60      # takes seconds to spin up, so the answer is reused for a minute


def drive_online(root=None, fresh=False):
    root = root if root is not None else drive_dir()
    if not root:
        return False
    import time
    hit = _online.get(str(root))
    if hit and not fresh and time.time() - hit[0] < ONLINE_TTL:
        return hit[1]
    try:
        ok = Path(root).is_dir()
    except OSError:
        ok = False
    _online[str(root)] = (time.time(), ok)
    return ok


class VideoOffline(Exception):
    pass


def offline_message(album, rel=None, root=None):
    root = root if root is not None else drive_dir()
    what = f"{album}/{rel} is" if rel else f"{album}'s videos are"
    return (f"{what} on the external drive ({root}), which is not plugged in. "
            f"Plug the backup drive in and try again; nothing was changed.")


def moved_record(album_dir):
    """{rel: {size, sha256, moved}} of the album's videos that live on the drive ({} if none)."""
    p = Path(album_dir) / MOVED
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8-sig")).get("files") or {}
    except (OSError, ValueError):
        return {}


def write_moved_record(album_dir, files, root=None):
    """Write the record atomically, utf-8 without a BOM."""
    root = root if root is not None else drive_dir()
    p = Path(album_dir) / MOVED
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps({"drive": str(root), "files": dict(sorted(files.items()))}, indent=1,
                              ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def _rel(rel):
    return str(rel).replace("\\", "/")


def is_moved(album_dir, rel):
    return _rel(rel) in moved_record(album_dir)


def drive_path(album_dir, rel, root=None):
    root = root if root is not None else drive_dir()
    if not root:
        return None
    return Path(root) / Path(album_dir).name / Path(_rel(rel))


def resolve(album_dir, rel, root=None):
    """The video's file: the PC copy if it exists, else the drive copy if the drive is plugged in, else None."""
    local = Path(album_dir) / Path(_rel(rel))
    if local.is_file():
        return local
    dp = drive_path(album_dir, rel, root)
    try:
        if dp is not None and dp.is_file():
            return dp
    except OSError:
        pass
    return None


def require(album_dir, rel, root=None):
    """resolve(), but a moved video with the drive unplugged raises VideoOffline (never 'missing')."""
    p = resolve(album_dir, rel, root)
    if p is None and is_moved(album_dir, rel):
        raise VideoOffline(offline_message(Path(album_dir).name, _rel(rel), root))
    return p


def exists(album_dir, rel, root=None):
    """True when the video is on the PC, or recorded as moved to the drive (plugged in or not)."""
    return (Path(album_dir) / Path(_rel(rel))).is_file() or is_moved(album_dir, rel)


def album_videos(album_dir, sub="videos", root=None):
    """The album's videos under <sub> ("videos", "_live", ...), wherever they are:
    [{"name", "rel", "size", "where": "pc" | "drive" | "offline", "path": Path | None}], sorted by name."""
    album_dir = Path(album_dir)
    out = {}
    d = album_dir / sub
    if d.is_dir():
        for p in d.iterdir():
            if p.is_file() and is_video(p):
                out[p.name] = {"name": p.name, "rel": f"{sub}/{p.name}", "size": p.stat().st_size,
                               "where": "pc", "path": p}
    online = drive_online(root)
    for rel, r in moved_record(album_dir).items():
        if rel.rsplit("/", 1)[0] != sub:
            continue
        name = rel.rsplit("/", 1)[-1]
        if name in out:
            continue                              # back on the PC (a re-import): the PC copy wins
        dp = drive_path(album_dir, rel, root) if online else None
        out[name] = {"name": name, "rel": rel, "size": r.get("size") or 0,
                     "where": "drive" if online else "offline", "path": dp}
    return [out[k] for k in sorted(out)]

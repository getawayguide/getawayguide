#!/usr/bin/env python3
"""The album photo index: what fill_slots.photos() knows about every photo in ~/Backup, kept in the private drafts repo so
a machine without the photo library (a Claude cloud session with the laptop off) can still build Shadow's source packs
(tools/article_sources.py) and list an album's photos (2026-12-06).

    Drafts/_state/photo_index/albums.json      {"v": 1, "albums": [<album folder name>, ...], "files": {<album>: <file>}}
    Drafts/_state/photo_index/<album>.json     {"v": 1, "album": <name>, "rows": [{name, time, place, city, w, h}, ...]}

One row per photo, exactly the row fill_slots caches on the laptop (EXIF capture time, the site's place and city names, the
upright size) minus the GPS coordinates: the place and city names are all the source packs use, and the raw coordinates of
every photo he has taken stay on the laptop. Stars and notes are not here: they live in the picks store
(Drafts/_state/picks/picks.json), which fill_slots reads on both machines.

The laptop rebuilds it from the live albums on every run of tools/sync_shadow_reviewer.py (hourly; ~8 s with fill_slots'
cache warm) and writes only the albums whose rows changed. An album that disappears from ~/Backup keeps its index file
(nothing is ever deleted); albums.json then lists only the albums that exist.

    python tools/photo_index.py build [--dry-run]     rebuild from ~/Backup (laptop)
    python tools/photo_index.py status                what the index holds
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import paths  # noqa: E402

INDEX = paths.PHOTO_INDEX
FIELDS = ("name", "time", "place", "city", "w", "h")
LIST = "albums.json"


def file_of(album):
    """the index file's name for an album folder ("Amsterdam _ Utrecht (2023)" -> Amsterdam_Utrecht_2023_.json)"""
    return re.sub(r"[^\w.-]+", "_", album).strip("_") + ".json"


def _load(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _dump(doc):
    # one photo per line: a re-run that changes one row changes one line of the diff
    head = {k: v for k, v in doc.items() if k != "rows"}
    lines = [json.dumps(head, ensure_ascii=False, sort_keys=True)[:-1] + ', "rows": [']
    rows = doc.get("rows", [])
    lines += ["  " + json.dumps(r, ensure_ascii=False, sort_keys=True) + ("," if i < len(rows) - 1 else "") for i, r in enumerate(rows)]
    lines.append("]}")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------------ reading (any machine)
def albums(index=None):
    """album folder names, in the order the laptop's ~/Backup lists them; [] when there is no index"""
    doc = _load(Path(index or INDEX) / LIST)
    return list(doc.get("albums", [])) if doc else []


def rows(album, index=None):
    """the album's rows ({name, time, place, city, w, h}), or None when the index has no such album"""
    index = Path(index or INDEX)
    lst = _load(index / LIST) or {}
    doc = _load(index / (lst.get("files", {}).get(album) or file_of(album)))
    if not doc or doc.get("album") != album:
        return None
    return [dict(r) for r in doc.get("rows", [])]


# ------------------------------------------------------------------------------------------------ building (the laptop)
def album_dirs(backup=None):
    backup = Path(backup or paths.BACKUP)
    return [d for d in sorted(backup.iterdir()) if d.is_dir() and not d.name.startswith((".", "_"))]


def build(index=None, backup=None, dry=False, photos=None):
    """rebuild the index from ~/Backup. -> (changed file paths, report lines). Writes only what changed; deletes nothing."""
    index = Path(index or INDEX)
    backup = Path(backup or paths.BACKUP)
    if not backup.is_dir():
        return [], ["photo index: no photo library here (%s); left as it is" % backup]
    if photos is None:
        import fill_slots
        photos = fill_slots.photos
    changed, names, files, photos_n, failed = [], [], {}, 0, []
    for d in album_dirs(backup):
        try:
            got = photos(d.name)
        except Exception as e:                       # one unreadable album never stops the rest
            failed.append("%s (%s)" % (d.name, type(e).__name__))
            continue
        doc = {"v": 1, "album": d.name, "rows": [{k: r.get(k) for k in FIELDS} for r in got]}
        fn = file_of(d.name)
        names.append(d.name)
        files[d.name] = fn
        photos_n += len(doc["rows"])
        text = _dump(doc)
        p = index / fn
        try:
            old = p.read_text(encoding="utf-8").replace("\r\n", "\n")
        except OSError:
            old = None
        if old != text:
            if not dry:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8", newline="\n")
            changed.append(p)
    lst = json.dumps({"v": 1, "albums": names, "files": files}, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    p = index / LIST
    try:
        old = p.read_text(encoding="utf-8").replace("\r\n", "\n")
    except OSError:
        old = None
    if old != lst:
        if not dry:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(lst, encoding="utf-8", newline="\n")
        changed.append(p)
    line = "photo index: %d albums, %d photos; %s" % (
        len(names), photos_n, ("%s %d file(s)" % ("would update" if dry else "updated", len(changed))) if changed else "current")
    out = [line]
    if failed:
        out.append("photo index: could not read " + ", ".join(failed))
    return changed, out


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "build":
        _changed, lines = build(dry="--dry-run" in argv)
        print("\n".join(lines))
        return 0
    if cmd == "status":
        names = albums()
        n = sum(len(rows(a) or []) for a in names)
        print("photo index %s: %d albums, %d photos" % (INDEX, len(names), n))
        return 0 if names else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

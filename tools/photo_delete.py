"""Delete album photos from every copy the photo library keeps, the way IMG_5390 (Tunisia 2026) went by hand on 2026-12-12.
Kevin: "I want to delete photos on icloud and my other backups stay in sync with that" (.tmp/away_queue.md item 29).

Per photo, in ~/Backup/<Album>/<file>:
  the file           moved to the Trash as "<stem> (<Album>)<ext>" (never rm: the Trash is the undo until he empties it)
  the editor thumbs  .tmp/photo_editor/thumbs/*<path>* (a cache; regrown if the photo ever comes back)
  the star           unpicked through the editor's /api/pick when it is running (its lock and version), else reported
  R2                 orig/view/thumb keys of the album photo (blog-photos bucket), and forgotten in the ledger
  the manifest       rebuilt once per album afterwards (r2_photos.py run --album A --kinds thumb: nothing new goes up,
                     the album's manifest and albums.json are written again without the row)
  expected.json      the album's item count minus the photos deleted (the iCloud album has one fewer)
Not here: the Seagate copy (the weekly backup moves a removed file to _superseded, kept 30 days; the drive must be
plugged in), and iCloud itself (delete it there too, or the next album download brings it back).

A photo an article uses is refused unless --even-if-used: the article keeps its own copy under Images/<Country>/, but the
album original is what a re-crop or a swap in the cloud editor is cut from.

    python tools/photo_delete.py "Tunisia (2026)" IMG_5390.HEIC [more files]     # what would go (nothing changes)
    python tools/photo_delete.py "Tunisia (2026)" IMG_5390.HEIC --apply

Tests: python tools/test_photo_delete.py
"""
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r2_photos as r2  # noqa: E402

ROOT = HERE.parent
THUMBS = ROOT / ".tmp" / "photo_editor" / "thumbs"
TRASH = Path.home() / ".Trash"
SUITE = os.environ.get("PHOTO_DELETE_SUITE", "http://127.0.0.1:5003")


def thumb_tag(text):
    """the photo editor's cache names spell a path with every character that is not a letter or digit as '_'
    (bk__Users_kevinphan_Backup_Tunisia__2026__IMG_5390_HEIC_<mtime>_400.jpg; the PC's were C__Users_kevin_Backup_...)"""
    return "".join(ch if ch.isalnum() else "_" for ch in str(text))


def used_by_articles(album, filename, cfg, root=ROOT):
    """Images/<Country>/**/<stem>.* for the album's countries: the article copies of this photo, if any"""
    stem = Path(filename).stem.lower()
    hits = []
    for c in r2.album_countries(album, cfg) or []:
        d = root / "Images" / c
        if d.is_dir():
            hits += [p for p in d.rglob("*") if p.is_file() and p.stem.lower() == stem]
    return hits


def plan(album, files, backup, ledger, cfg, root=ROOT, thumbs=THUMBS):
    """what deleting these photos touches: [{file, path, sha, r2: [keys], thumbs: [paths], starred, used: [paths]}]"""
    picks = r2.load_picks(Path(backup) / "_meta" / "picks.json") if (Path(backup) / "_meta" / "picks.json").exists() else {}
    out = []
    for f in files:
        p = Path(backup) / album / f
        item = {"file": f, "path": p, "exists": p.is_file(), "r2": [], "thumbs": [], "starred": False, "used": []}
        rec = ledger.db.execute("SELECT sha256 FROM files WHERE path=?", (str(p),)).fetchone()
        sha = rec[0] if rec and rec[0] else (r2.hash_file(p)[0] if p.is_file() else None)
        item["sha"] = sha
        if sha:
            keys = r2.keys_for(album, f, sha)
            item["r2"] = [k for k in (keys["orig"], keys["view"], keys["thumb"]) if ledger.get(k)]
        tag = "_" + thumb_tag("Backup/%s/%s" % (album, f)) + "_"       # either machine's home folder in front of it
        if Path(thumbs).is_dir():
            item["thumbs"] = sorted(t for t in Path(thumbs).iterdir() if tag in t.name)
        item["starred"] = f"{album}/{f}" in (picks or {})
        item["used"] = used_by_articles(album, f, cfg, root)
        out.append(item)
    return out


def unpick(album, name):
    body = json.dumps({"album": album, "name": name, "picked": False}).encode()
    req = urllib.request.Request(SUITE + "/api/pick", data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode()).get("ok") is True


def apply(album, items, backend, ledger, backup, trash=TRASH, log=print, unpick_fn=unpick):
    """does it; returns the number of album files moved to the Trash"""
    moved = 0
    for it in items:
        for k in it["r2"]:
            backend.delete(k)
            ledger.forget(k)
            log("  R2 deleted  %s" % k)
        for t in it["thumbs"]:
            t.unlink(missing_ok=True)
            log("  thumb gone  %s" % t.name)
        if it["starred"]:
            try:
                log("  star        " + ("removed" if unpick_fn(album, it["file"]) else "NOT removed (the editor said no)"))
            except Exception as e:
                log("  star        NOT removed: the photo editor is not reachable (%s); unstar it there" % e)
        if it["exists"]:
            p = Path(it["path"])
            dst = Path(trash) / ("%s (%s)%s" % (p.stem, album, p.suffix))
            n = 2
            while dst.exists():
                dst = Path(trash) / ("%s (%s) %d%s" % (p.stem, album, n, p.suffix))
                n += 1
            Path(trash).mkdir(parents=True, exist_ok=True)
            p.rename(dst)
            moved += 1
            log("  to Trash    %s" % dst.name)
        with ledger.lock:
            ledger.db.execute("DELETE FROM files WHERE path=?", (str(it["path"]),))
            ledger.db.commit()
    ep = Path(backup) / "_meta" / "expected.json"
    if moved and ep.exists():
        raw = ep.read_text(encoding="utf-8")
        d = json.loads(raw)
        if isinstance(d.get(album), int):
            d[album] = max(0, d[album] - moved)
            line = raw.split("\n")[1] if "\n" in raw else ""
            ep.write_text(json.dumps(d, indent=len(line) - len(line.lstrip()) or 1, ensure_ascii=False) + ("\n" if raw.endswith("\n") else ""),
                          encoding="utf-8")
            log("  expected    %s now %d" % (album, d[album]))
    return moved


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    do, even = "--apply" in a, "--even-if-used" in a
    a = [x for x in a if not x.startswith("--")]
    if len(a) < 2:
        print(__doc__)
        return 2
    album, files = a[0], a[1:]
    cfg = r2.load_cfg()
    ledger = r2.Ledger(r2.WORK / "ledger.sqlite")
    try:
        items = plan(album, files, r2.BACKUP, ledger, cfg)
        refuse = False
        for it in items:
            print("%s/%s" % (album, it["file"]))
            print("  album file  %s" % ("there" if it["exists"] else "NOT there"))
            print("  R2          %s" % (", ".join(it["r2"]) or "nothing up"))
            print("  thumbs      %d cached" % len(it["thumbs"]))
            print("  starred     %s" % ("yes" if it["starred"] else "no"))
            if it["used"]:
                print("  USED        " + ", ".join(str(p.relative_to(ROOT)) for p in it["used"]))
                refuse = refuse or not even
        if not any(it["exists"] or it["r2"] for it in items):
            print("nothing to delete")
            return 1
        if refuse:
            print("refused: an article uses one of these (its own copy stays under Images/); --even-if-used to go ahead")
            return 1
        if not do:
            print("dry run: nothing changed (--apply to delete)")
            return 0
        backend = r2.S3Backend(cfg, r2.load_env(), ledger)
        apply(album, items, backend, ledger, r2.BACKUP)
    finally:
        ledger.close()
    print("rebuilding the album manifest ...")
    r = subprocess.run([sys.executable, str(HERE / "r2_photos.py"), "run", "--album", album, "--kinds", "thumb"],
                       capture_output=True, text=True, cwd=ROOT)
    print("  " + "\n  ".join((r.stdout or r.stderr).strip().splitlines()[-2:]))
    print("left to do: delete it on iCloud too if not done; the drive's copy goes at the next weekly backup (eject after)")
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())

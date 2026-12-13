#!/usr/bin/env python3
"""Queue the image pipeline for drafts that came home showing full-size originals (2026-12-12, Tunis round 2).

A photo placed in the cloud editor lands in the draft as a bare original, <img src="../../../Images/Tunisia/Tunis/X.jpg">,
13 MB at worst. Phone Safari runs out of image memory on a page full of those and stops drawing photos (Tunis had 35).
On this computer a save in the photo editor queues the six pipeline tools (CLAUDE.md "Image System"), but a draft
that arrives from GitHub was never saved here, so nothing queued it, and the originals stayed in the page until
someone ran the pipeline by hand.

This looks at every synced draft (Drafts/Upcoming, Drafts/Full Articles) for <img> tags whose src is an original
(under Images/ but not Images/web/), or for photos the cloud box converted but never fitted (a desktop <source> with one
file and no width labels: the box does that within a minute of the save, before this computer ever sees the originals,
found 2026-12-13), and, when every such original is on this computer, queues the page on the photo
server (POST 127.0.0.1:5003/api/pipeline/queue, the editor's own save call). The server waits until the page has not
been open for 75 s, runs draft_images.py and the fitters, and the PC sync commits the result like any other edit.

  * an original not on this computer yet: the page waits (r2_web_pull.py --originals brings it down every 15 min)
  * a page already in the queue (Backup/_meta/compress_queue.json): left alone, so a page that keeps failing is not
    re-queued every 5 minutes with its tries reset
  * the photo server not running: said once per run, nothing written; the next run tries again

Called by tools/drafts_remote_sync.py after each sync. By hand:
    python tools/drafts_bare_photos.py            queue what needs it
    python tools/drafts_bare_photos.py --dry-run  list it, queue nothing
Tests: python tools/test_drafts_bare_photos.py
"""
import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import paths                                         # noqa: E402  (BLOG_META_DIR, as photo_suite reads it)

FOLDERS = ("Drafts/Upcoming", "Drafts/Full Articles")
SERVER = "http://127.0.0.1:5003"
QUEUE_FILE = paths.META / "compress_queue.json"     # photo_editor.CQ_FILE

_IMG = re.compile(r"<img\b[^>]*?\ssrc\s*=\s*\"([^\"]+)\"", re.I)


def bare_originals(text):
    """the src of every <img> that points at an original (Images/..., not Images/web/), in page order"""
    out = []
    for m in _IMG.finditer(text):
        src = m.group(1).strip()
        if re.match(r"^(?:https?:|data:|//)", src, re.I):
            continue
        path = unquote(re.split(r"[?#]", src, maxsplit=1)[0])
        parts = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".", "..")]
        if parts and parts[0] == "Images" and (len(parts) < 2 or parts[1] != "web"):
            out.append(src)
    return out


_UNFITTED = re.compile(r'<source\b[^>]*\bmedia="\(min-width:769px\)"[^>]*\bsrcset="([^"\s,]+)"', re.I)


def unfitted(text):
    """desktop sources with ONE file and no width labels: the cloud box's own photo pass converts a placed photo
    (bare original -> <picture>) about a minute after the save, but never fits it, so by the time this computer looks
    the originals are gone and only this shape is left (Tunis, 2026-12-13, commit d994477: 14 photos)"""
    return _UNFITTED.findall(text)


def original_path(page, src):
    """the file an <img src> names, relative to the page (decoded)"""
    path = unquote(re.split(r"[?#]", src, maxsplit=1)[0])
    return (page.parent / path).resolve()


def needs_pipeline(root=ROOT, folders=FOLDERS):
    """[(rel, n unprocessed, n missing)] for every draft that shows an original or an unfitted photo"""
    found = []
    for folder in folders:
        base = root / folder
        if not base.is_dir():
            continue
        for page in sorted(base.rglob("*.html")):
            try:
                text = page.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            srcs = bare_originals(text)
            loose = unfitted(text)
            if srcs or loose:
                missing = sum(1 for s in srcs if not original_path(page, s).is_file())
                found.append((page.relative_to(root).as_posix(), len(srcs) + len(loose), missing))
    return found


def queued_pages(queue_file=QUEUE_FILE):
    try:
        q = json.loads(queue_file.read_text(encoding="utf-8"))
        return set(q) if isinstance(q, dict) else set()
    except (OSError, ValueError):
        return set()


def post_queue(rel, server=SERVER, timeout=10):
    """True when the photo server queued the page"""
    req = urllib.request.Request(server + "/api/pipeline/queue", data=json.dumps({"page": rel, "tab": "drafts-sync"}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return bool(json.loads(r.read().decode() or "{}").get("ok"))


def run(root=ROOT, server=SERVER, queue_file=QUEUE_FILE, dry_run=False, say=print, post=post_queue):
    """queue what needs it; returns the pages queued"""
    have = queued_pages(queue_file)
    done = []
    for rel, n, missing in needs_pipeline(root):
        if rel in have:
            continue
        if missing:
            say("bare photos: %s shows %d unprocessed photo(s), %d original(s) not on this computer yet; waits" % (rel, n, missing))
            continue
        if dry_run:
            say("bare photos: %s shows %d unprocessed photo(s); would queue the pipeline" % (rel, n))
            continue
        try:
            ok = post(rel, server)
        except (urllib.error.URLError, OSError, ValueError) as e:
            say("bare photos: the photo server did not answer (%s); %s waits for the next run" % (getattr(e, "reason", e), rel))
            break                                   # it is down: the other pages would only fail the same way
        if ok:
            done.append(rel)
            say("bare photos: %s shows %d unprocessed photo(s); pipeline queued" % (rel, n))
        else:
            say("bare photos: the photo server refused %s" % rel)
    return done


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    run(dry_run=a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())

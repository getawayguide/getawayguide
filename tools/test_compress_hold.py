"""The compress queue's hold on a page that an editor tab has open (queue item 33, 2026-12-13): Tunis waited 15+ minutes
as "after the page is closed" while Kevin worked in the cloud editor, because an editor tab on the Mac, in the
background, kept beating. Now a tab that has been hidden for HIDDEN_RELEASE (10 min) with nothing unsaved lets go, and
the Jobs list says why a queued page waits.

  H1  a visible, beating tab holds the page, and the reason says so
  H2  hidden for a minute: still held, the reason names the background tab and the minutes left
  H3  hidden for over 10 minutes with everything saved: released, the page is ready
  H4  hidden that long with unsaved changes: still held, the reason says unsaved changes
  H5  the tab back in front: it holds again at once
  H6  an editor from before this change (no "hidden" in its beat) holds as it always did
  H7  a closing beat forgets the tab
  H8  /api/jobs carries the reason and the page for each queued page
  H9  a save (/api/pipeline/queue) comes from a tab in front: its hidden time is cleared

    python tools/test_compress_hold.py

Nothing real is written: the queue file is a temp file, the Recent list is stubbed, and the worker is off.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ["PHOTO_EDITOR_NO_WORKER"] = "1"

import photo_editor as pe  # noqa: E402

FAILS = []
PAGE = "Drafts/Upcoming/tunisia/tunis.html"     # read only (it must exist for the server to accept it)


def ok(name, cond, extra=""):
    print(("  ok    " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(extra)))
    if not cond:
        FAILS.append(name)


def main():
    if not (pe.ROOT / PAGE).is_file():
        print("skipped: %s is not on this computer" % PAGE)
        return 0
    tmp = tempfile.mkdtemp(prefix="cq-hold-")
    pe.CQ_FILE = Path(tmp) / "compress_queue.json"
    pe._note_recent = lambda rel: None
    c = pe.app.test_client()

    def beat(tab, **kw):
        r = c.post("/api/editor/open", json=dict(page=PAGE, tab=tab, **kw))
        assert r.status_code == 200, r.status_code

    def reason():
        with pe._cq_lock:
            return pe._cq_wait_reason(PAGE, pe._cq_load(), time.time())

    def ready():
        with pe._cq_lock:
            return pe._cq_ready(PAGE, pe._cq_load(), time.time())

    def age_hidden(tab, secs):
        pe._cq_tabinfo[(PAGE, tab)]["hidden_since"] = time.time() - secs

    pe._cq_save({PAGE: {"queued": time.time() - 900, "tries": 0}})

    beat("a", hidden=False, dirty=False)
    ok("H1 a visible tab holds the page", not ready())
    ok("H1 and the reason says an editor tab has it open", reason().startswith("open in an editor tab"), reason())

    beat("a", hidden=True, dirty=False)
    age_hidden("a", 60)
    ok("H2 hidden a minute: still held", not ready())
    ok("H2 the reason names the background tab and about 9 minutes", "background editor tab" in reason() and "about 9 min" in reason(), reason())

    age_hidden("a", pe.HIDDEN_RELEASE + 5)
    beat("a", hidden=True, dirty=False)                 # a later beat keeps the first hidden time
    ok("H3 hidden over 10 minutes, nothing unsaved: released, the page is ready", ready(), pe._cq_tabinfo.get((PAGE, "a")))
    ok("H3 the reason is 'next in line'", reason() == "next in line", reason())

    beat("a", hidden=True, dirty=True)
    ok("H4 hidden that long with unsaved changes: still held", not ready())
    ok("H4 the reason says unsaved changes", "unsaved changes" in reason(), reason())

    beat("a", hidden=False, dirty=False)
    ok("H5 back in front: held again at once", not ready() and pe._cq_tabinfo[(PAGE, "a")]["hidden_since"] is None)

    beat("a", closing=True)
    beat("old")                                          # an editor from before: no hidden, no dirty
    pe._cq_tabinfo.pop((PAGE, "old"), None)
    ok("H6 an older editor's beat holds as before", not ready())
    beat("old", closing=True)
    ok("H7 a closing beat forgets the tab", (PAGE, "old") not in pe._cq_tabinfo and PAGE not in pe._cq_open and ready())

    beat("b", hidden=True, dirty=False)
    age_hidden("b", 120)
    jobs = c.get("/api/jobs").get_json()["jobs"]
    mine = [j for j in jobs if j.get("page") == PAGE]
    ok("H8 /api/jobs gives the queued page its reason", len(mine) == 1 and "background editor tab" in mine[0]["note"]
       and mine[0]["queued"], mine)

    r = c.post("/api/pipeline/queue", json={"page": PAGE, "tab": "b"})
    ok("H9 a save from the tab clears its hidden time", r.status_code == 200 and (PAGE, "b") not in pe._cq_tabinfo and not ready())

    beat("b", closing=True)
    print("test_compress_hold: %d failed" % len(FAILS) if FAILS else "test_compress_hold: all passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())

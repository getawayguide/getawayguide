"""The Queue tab fixes from the 2026-11-15 stress test (queue.js, tools/queue_tab.py, tools/queue_status.py,
tools/push_package.py). Everything runs on a scratch store in the system temp folder, served by the standalone
`python tools/queue_tab.py --serve <port>`; the editor is loaded from file:// with window.QUEUE_API on that port. The
real .tmp stores and the live servers are never touched.

  CAT    an agent's cat "upgrades" lands in Review beside its article; case and names match; an unknown category goes
         to mine WITH a hint; update moves between categories; --repair-cats (dry run writes nothing; the real run moves
         upgrade-* and review items with a country, nothing else, and is idempotent)
  VALID  bad input is a 400 with a sentence and writes nothing: order of mixed types, a date that is no date,
         done: "false", links as a list, a dict title, an odd id; the queue ops too
  RUN    the running count reads the marks only; Hold on a running item is refused and not offered
  BYTES  a queue file / to-do store with cp1252 bytes opens, and a write keeps the odd byte
  WATCH  Watchdog On removes a stale stop file, but not while a watchdog is still running; repeats are not logged twice
  SYNC   a read that changes nothing does not rewrite the store
  VERDICT rebuild/merge refresh the verdict line; a hand-written one stands until the package moves
  UI     typed text survives every redraw and the minute refresh waits for it; "edit" on a reply writes nothing until
         Send; a failed send keeps the text; quick clicks on a checkbox and on Move down all count; a stale tab's move
         lands; Escape cancels a drag; the edit form moves an item to another category; country rows move with arrows;
         a new Review to-do is in sight; odd localStorage still draws; the viewer keeps the focus, traps Tab and saves
         the note on Escape; the Push package says when it cannot be read and keeps a refused reply; 24 px targets at 393

    python tools/test_queue_fixes_1115.py
"""
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright
# 2026-12-06 (launch test 2, M3): every browser context of this suite refuses the laptop's servers (:5002-:5004, :5009,
# :5017) unless a route of its own answered; the last check proves no request reached them (tools/editor_stub_server.py)
from editor_stub_server import laptop_guard  # noqa: E402
GUARD = laptop_guard()

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "tools"))
EDITOR = (ROOT / "editor.html").as_uri()
checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


def until(cond, t=12.0, page=None):
    """poll cond() until it holds or t seconds pass -> its last value. A write and its redraw took seconds on this
    machine's slow loopback (2026-12-06), where the fixed 1-2 s waits judged too early; with a page, the pause is the
    page's own (Playwright only delivers its request events while it is called)"""
    end = time.time() + t
    v = cond()
    while not v and time.time() < end:
        (page.wait_for_timeout(250) if page else time.sleep(0.25))
        v = cond()
    return v


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


SCRATCH = pathlib.Path(tempfile.mkdtemp(prefix="queue_fixes_test_"))
assert not str(SCRATCH.resolve()).startswith(str(ROOT.resolve())), "not a scratch folder"
RL = SCRATCH / "redline"
(RL / "_comments").mkdir(parents=True)
MD, TODO, PP = SCRATCH / "away_queue.md", SCRATCH / "kevin_todo.json", SCRATCH / "push_package"
PP.mkdir()
PORT = free_port()
URL = f"http://127.0.0.1:{PORT}"
FIXTURE = """# Away queue: test

## Queue (in order)

**No input from you.**
- [~] **Running thing.** Claude is on it (started 2026-11-15 09:00)
- [ ] **Refresh menus.** Waits until no country upgrade is running.
- [ ] **Item C.** Third.
- [ ] **Item D.** Fourth.
- [ ] **Item E.** Fifth.
- [ ] **Item F.** Sixth.
- [ ] **Item G.** Seventh.

**You review it later.**
- [ ] **Item H.** Eighth.
- [x] **Old one.** Done Nov 6.

## Log
- 2026-11-06: start.
"""


def seed():
    MD.write_bytes(FIXTURE.encode("utf-8"))
    art = lambda c, s: {"editor": f"Drafts/Full Articles/{c}/{s}.html"}
    items = [{"id": f"round-{s}-r1", "cat": "rounds", "kind": "review", "title": f"{s.title()}, round 1", "status": "new", "links": art(c, s),
              "shots": {"desktop": f".tmp/review_hub/shots/none-{s}.jpg"}} for c, s in (("greece", "athens"), ("greece", "naxos"), ("serbia", "belgrade"), ("croatia", "split"), ("albania", "tirana"))]
    items += [{"id": "q-1", "cat": "feedback", "kind": "question", "title": "Which fare?", "status": "new", "links": {}},
              {"id": "f-2", "cat": "feedback", "kind": "todo", "title": "A note for Claude", "status": "seen", "links": {}},
              {"id": "map-a", "cat": "maps", "kind": "review", "title": "Map A", "status": "seen", "links": {}},
              {"id": "map-b", "cat": "maps", "kind": "review", "title": "Map B", "status": "seen", "links": {}}]
    items += [{"id": f"m-{k}", "cat": "mine", "kind": "todo", "title": f"Mine {k}", "status": "seen", "links": {}} for k in range(1, 9)]
    items += [{"id": "upgrade-split", "cat": "mine", "kind": "review", "title": "Split upgraded", "status": "new", "links": art("croatia", "split"), "note": "his note"},
              {"id": "upgrade-nowhere", "cat": "mine", "kind": "review", "title": "No country", "status": "seen", "links": {}},
              {"id": "new-itinerary", "cat": "mine", "kind": "review", "title": "New itinerary", "status": "new", "country": "Serbia", "links": {}},
              {"id": "fix-links", "cat": "mine", "kind": "review", "title": "8 dead links", "status": "new", "links": {"preview": ".tmp/previews/x.html"}}]
    TODO.write_text(json.dumps({"categories": [{"id": i, "name": n} for i, n in (("rounds", "Review"), ("maps", "Review: maps"), ("feedback", "Feedback for Claude"),
                                                                                    ("social", "Social"), ("mine", "My own to-dos"))], "items": items,
                           # which review countries are Upcoming is pinned here (his drags' record), not read from the
                           # Drafts/Upcoming folders, which a fresh clone (the cloud's push checks) does not have
                           "upcoming_override": {"greece": True, "serbia": False, "croatia": False, "albania": False}}, indent=1), encoding="utf-8")
    for s in ("athens", "naxos", "belgrade", "split", "tirana"):
        d = RL / f"{s}-r1"
        d.mkdir(exist_ok=True)
        c = {"athens": "greece", "naxos": "greece", "belgrade": "serbia", "split": "croatia", "tirana": "albania"}[s]
        (d / "proposal.json").write_text(json.dumps({"slug": f"{s}-r1", "title": f"{s.title()}, round 1", "article_dir": f"Drafts/Full Articles/{c}", "article": f"{s}.html", "changes": [{"id": "g1"}, {"id": "g2"}]}), encoding="utf-8")
    for f in PP.glob("*.json"):
        f.unlink()
    (PP / "shots").mkdir(exist_ok=True)                 # the package's check wants the file a shot names
    (PP / "shots" / "x.png").write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082"))
    tier = [{"kind": "desk", "label": "Desktop", "w": 1440, "before": None, "before_note": "Not live yet", "after": {"src": "shots/x.png", "w": 10, "h": 10}}]
    (PP / "package.json").write_text(json.dumps({"format": 1, "id": "push-test", "title": "Push package", "built": "2026-11-15T10:00:00", "verdict": "Hand-written line.",
        "calls": [{"id": f"call-{k}", "num": k, "title": f"Call {k}", "note": "", "diff": [], "list": [], "shots": [], "options": [{"id": "a", "label": "Do A", "recommended": True}, {"id": "b", "label": "Do B"}]} for k in (1, 2, 3)],
        "sections": [{"id": "s1", "title": "Section", "intro": "", "changes": [{"id": "chg-1", "title": "Change one", "page": "greece/athens.html", "note": "", "list": [], "shots": tier}]}],
        "summary": [], "checks": [], "push_steps": [], "unreviewed_pages": [], "shots_dir": "shots"}), encoding="utf-8")


def call(path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(URL + path, data=data, headers={"Content-Type": "application/json"} if data else {}, method="POST" if data else "GET")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode("utf-8"))
            except Exception:
                return e.code, {}
        except (ConnectionResetError, ConnectionAbortedError, urllib.error.URLError):
            if body is not None or attempt == 2:        # a write is never sent twice: the second would read as stale
                raise
            time.sleep(0.4)


disk = lambda: json.loads(TODO.read_text(encoding="utf-8"))
ditem = lambda iid: next((i for i in disk()["items"] if i["id"] == iid), None)
order = lambda cat: [i["id"] for i in disk()["items"] if i["cat"] == cat and i["status"] != "done"]
answers = lambda: json.loads((PP / "answers.json").read_text(encoding="utf-8"))["answers"] if (PP / "answers.json").is_file() else {}
seed()
ENV = dict(os.environ, QUEUE_TAB_DIR=str(SCRATCH), QUEUE_TAB_REDLINE=str(RL), PYTHONIOENCODING="utf-8")
srv = subprocess.Popen([sys.executable, str(ROOT / "tools" / "queue_tab.py"), "--serve", str(PORT)], env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=0x08000000 if sys.platform == "win32" else 0)
try:
    end = time.time() + 30
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.5).close(); break
        except OSError:
            time.sleep(0.15)

    # ------------------------------------------------------------------------------------------------ CAT
    st, j = call("/api/todo", {"op": "add", "id": "upgrade-athens", "cat": "upgrades", "kind": "review", "title": "Athens rewrite", "links": {"editor": "Drafts/Full Articles/greece/athens.html"}})
    R = [i["id"] for i in j["items"] if i["cat"] == "rounds"]
    ok("CAT1 cat 'upgrades' lands in Review, right after its article's round, no hint", st == 200 and R.index("upgrade-athens") == R.index("round-athens-r1") + 1 and not j.get("hint"), (R, j.get("hint")))
    st, j = call("/api/todo", {"op": "add", "id": "zz-1", "cat": "Rounds", "title": "case"})
    st, j = call("/api/todo", {"op": "add", "id": "zz-2", "cat": "feedback for claude", "title": "name"})
    ok("CAT2 another case and the category's name are matched", ditem("zz-1")["cat"] == "rounds" and ditem("zz-2")["cat"] == "feedback" and not j.get("hint"), (ditem("zz-1")["cat"], ditem("zz-2")["cat"]))
    st, j = call("/api/todo", {"op": "add", "id": "zz-3", "cat": "nonsense", "title": "x"})
    ok("CAT3 an unknown category lands in mine and the answer says so (hint)", st == 200 and ditem("zz-3")["cat"] == "mine" and "nonsense" in (j.get("hint") or ""), j.get("hint"))
    st, j = call("/api/todo", {"op": "update", "id": "zz-3", "cat": "upgrades"})
    st2, j2 = call("/api/todo", {"op": "update", "id": "zz-3", "cat": "nope"})
    ok("CAT4 update moves it (upgrades -> rounds); an unknown target leaves it, with a hint", ditem("zz-3")["cat"] == "rounds" and not j.get("hint") and st2 == 200 and "nope" in (j2.get("hint") or ""), (ditem("zz-3")["cat"], j2.get("hint")))
    before = TODO.read_bytes()
    r = subprocess.run([sys.executable, "tools/queue_tab.py", "--repair-cats", "--dry-run"], env=ENV, capture_output=True)
    dry = r.stdout.decode("utf-8")
    ok("CAT5 --repair-cats --dry-run lists what would move and writes nothing (no lock file either)", "3 items would move" in dry and all(x in dry for x in ("upgrade-split", "upgrade-nowhere", "new-itinerary")) and "fix-links" not in dry
       and TODO.read_bytes() == before and not (SCRATCH / "kevin_todo.json.lock").exists(), dry)
    was = {i["id"]: i for i in disk()["items"]}
    subprocess.run([sys.executable, "tools/queue_tab.py", "--repair-cats"], env=ENV, capture_output=True)
    now = {i["id"]: i for i in disk()["items"]}
    moved = sorted(k for k in was if was[k]["cat"] != now[k]["cat"])
    strip = lambda d: {k: v for k, v in d.items() if k not in ("cat", "moved_from")}
    R = [i["id"] for i in disk()["items"] if i["cat"] == "rounds"]
    ok("CAT6 the repair moves exactly those to Review (beside their article), keeps every other field, and leaves his own to-dos",
       moved == ["new-itinerary", "upgrade-nowhere", "upgrade-split"] and all(strip(was[k]) == strip(now[k]) for k in was) and len(was) == len(now)
       and R.index("upgrade-split") == R.index("round-split-r1") + 1 and now["fix-links"]["cat"] == "mine" and now["upgrade-split"]["note"] == "his note" and order("mine")[:8] == [f"m-{k}" for k in range(1, 9)], (moved, R))
    r = subprocess.run([sys.executable, "tools/queue_tab.py", "--repair-cats"], env=ENV, capture_output=True)
    ok("CAT7 a second run moves nothing", "0 items moved" in r.stdout.decode("utf-8"), r.stdout.decode("utf-8")[:200])

    # ------------------------------------------------------------------------------------------------ VALID
    before = TODO.read_bytes()
    bad = [{"op": "reorder", "cat": "mine", "order": ["a", 1]}, {"op": "reorder_cats", "order": [1, "mine"]}, {"op": "add", "title": "x", "links": ["a"]}, {"op": "add", "title": "x", "due": "2026-13-45"},
           {"op": "add", "title": "x", "due": "2026-02-30"}, {"op": "add", "title": "x", "id": "a b <c>"}, {"op": "add", "title": {"a": 1}}, {"op": "toggle", "id": "m-1", "done": "false"},
           {"op": "update", "id": "m-1", "due": "2026-13-45"}, {"op": "update", "id": "m-1", "note": {"a": 1}}, {"op": "update", "id": {"a": 1}, "title": "x"}, {"op": "rename_cat", "id": "mine", "name": ""},
           {"op": "set_upcoming", "key": "greece", "upcoming": "yes"}, {"op": "batch", "ops": [{"op": "toggle", "id": "m-1"}, {"op": "toggle", "id": "nope"}]}]
    got = [call("/api/todo", b) for b in bad]
    ok("VALID1 every bad to-do request is a 400 with a plain sentence, and none writes", all(s == 400 and j.get("error") and "Error" not in j["error"] for s, j in got) and TODO.read_bytes() == before, [(s, j.get("error")) for s, j in got if s != 400 or "Error" in j.get("error", "Error")])
    st, q = call("/api/queue")
    md0 = MD.read_bytes()
    got = [call("/api/queue", dict(b, version=q["version"])) for b in ({"op": "add", "title": {"a": 1}}, {"op": "add", "title": 5}, {"op": "add", "title": "x", "details": {"a": 1}}, {"op": "add", "title": "x", "date": "2026-02-31"},
                                                                     {"op": "add", "title": "x", "position": 5}, {"op": "hold", "id": 2, "hold": "yes"}, {"op": "move", "id": "3", "before": 0})]
    ok("VALID2 the same for Claude's queue", all(s == 400 and j.get("error") and "Error" not in j["error"] for s, j in got) and MD.read_bytes() == md0, [(s, j.get("error")) for s, j in got])

    st, j = call("/api/queue", {"version": q["version"], "op": "add", "title": "**bold** title"})
    ok("VALID3 a title with ** of its own is written once in bold, not as ****bold** title**", st == 200 and any(l.startswith("- [ ] **bold title** (added by Kevin") for l in MD.read_text(encoding="utf-8").splitlines()), [l for l in MD.read_text(encoding="utf-8").splitlines() if "bold" in l])
    MD.write_bytes(md0)
    whole = (PP / "package.json").read_bytes()
    got = []
    for raw in (whole[:60], b"[]"):
        (PP / "package.json").write_bytes(raw); got.append(call("/api/push")); got.append(call("/api/queue/status"))
    (PP / "package.json").write_bytes(whole)
    ok("VALID4 a half-written or wrong-shaped package.json is a 423 with a sentence (no raw exception), and the strip still answers", all(s == 423 and "package.json is" in j.get("error", "") and "Error" not in j["error"] for s, j in got[0::2]) and all(s == 200 for s, j in got[1::2]), [(s, j.get("error")) for s, j in got])

    # ------------------------------------------------------------------------------------------------ RUN
    st2, s2 = call("/api/queue/status")
    ok("RUN1 the running count is the marks only (a pending line that says 'running' is pending), as in the strip", q["counts"]["running"] == 1 == len(s2["running"])
       and next(i for i in q["queue"] if i["title"] == "Refresh menus")["state"] == "pending", q["counts"])
    st, j = call("/api/queue", {"version": q["version"], "op": "hold", "id": 0, "hold": True})
    ok("RUN2 Hold on a running item is refused with a sentence; the file is untouched", st == 400 and "running" in j.get("error", "") and MD.read_bytes() == md0, (st, j.get("error")))

    # ------------------------------------------------------------------------------------------------ BYTES
    odd = md0.replace(b"**Item C.**", b"**Item C \x97 dash.**")
    MD.write_bytes(odd)
    st, q2 = call("/api/queue")
    c = next((i for i in q2.get("queue", []) if i["title"].startswith("Item C")), None)
    st3, s3 = call("/api/queue/status")
    ok("BYTES1 a queue file with a cp1252 byte opens (and the strip), the character shown", st == 200 and st3 == 200 and c and "—" in c["title"], (st, st3, c))
    st, j = call("/api/queue", {"version": q2["version"], "op": "hold", "id": c["id"], "hold": True})
    nowb = MD.read_bytes()
    ok("BYTES2 a write to it changes one byte and keeps the odd one", st == 200 and len(nowb) == len(odd) and sum(a != b for a, b in zip(nowb, odd)) == 1 and b"\x97" in nowb, st)
    MD.write_bytes(md0)
    good = TODO.read_bytes()
    TODO.write_bytes(good.replace(b"Mine 1", b"Mine \xe9 \x97 1", 1))
    st, j = call("/api/todo?sync=0")
    ok("BYTES3 a to-do store with cp1252 bytes opens", st == 200 and any(i["title"] == "Mine é — 1" for i in j["items"]), (st, str(j)[:200]))
    TODO.write_bytes(good)

    # ------------------------------------------------------------------------------------------------ WATCH
    call("/api/queue/status", {"op": "watchdog", "on": False})
    st, j = call("/api/queue/status", {"op": "watchdog", "on": True})
    ok("WATCH1 Off then On: the flag and the stale stop file are both gone", not (SCRATCH / "watchdog_off").exists() and not (SCRATCH / "sleep_watchdog.stop").exists() and j["system"]["watchdog"]["stop_pending"] is False, "")
    for _ in range(2):
        call("/api/queue/status", {"op": "emails", "on": False})
    call("/api/queue/status", {"op": "emails", "on": True})
    log = (SCRATCH / "system_toggles.log").read_text(encoding="utf-8")
    ok("WATCH2 a repeated toggle is logged once", log.count("emails OFF") == 1 and log.count("emails ON") == 1, log)
    code = ("import os, sys, pathlib\nos.environ['QUEUE_TAB_DIR'] = sys.argv[1]; os.environ['QUEUE_STATUS_PROBE'] = '1'\nsys.path.insert(0, 'tools')\nimport queue_status as qs\nT = pathlib.Path(sys.argv[1]); out = []\n"
            "for running in (True, None, False):\n    (T / 'watchdog_off').write_text('x'); (T / 'sleep_watchdog.stop').write_text('x')\n    qs.watchdog_running = lambda fresh=False, r=running: r\n"
            "    qs.set_flag('watchdog', True)\n    out.append((running, (T / 'watchdog_off').exists(), (T / 'sleep_watchdog.stop').exists()))\n(T / 'sleep_watchdog.stop').unlink(missing_ok=True)\nprint(out)\n")
    r = subprocess.run([sys.executable, "-c", code, str(SCRATCH)], capture_output=True, text=True, cwd=str(ROOT))
    ok("WATCH3 On keeps the stop file while a watchdog is still running (or unknown), removes it when none is", r.stdout.strip() == "[(True, False, True), (None, False, True), (False, False, False)]", r.stdout + r.stderr[-300:])

    # ------------------------------------------------------------------------------------------------ SYNC
    (RL / "_comments" / "greece__athens.json").write_text(json.dumps({"threads": [{"id": "sr-1", "author": "Shadow reviewer", "replies": []}]}), encoding="utf-8")
    (RL / "_comments" / "serbia__athens.json").write_text(json.dumps({"threads": [{"id": "sr-1", "author": "Shadow reviewer", "replies": []}, {"id": "sr-2", "author": "Shadow reviewer", "replies": []}]}), encoding="utf-8")
    call("/api/todo?sync=1"); b1 = TODO.read_bytes(); time.sleep(1.1); call("/api/todo?sync=1")
    ok("SYNC1 a read that finds nothing new does not rewrite the store (two comment files feeding one item used to)", TODO.read_bytes() == b1 and ditem("shadow-athens") is not None, "")
    for f in (RL / "_comments").glob("*.json"):
        f.unlink()

    # ------------------------------------------------------------------------------------------------ VERDICT
    import push_package as pp
    os.environ["PUSH_PACKAGE_DIR"] = str(PP)
    pkg, _v = pp.load_package()
    pkg["auto"] = {"files_changed": 12, "pages_changed": 4, "images_to_add": 3, "base": "origin/main"}
    v1 = pp.refresh_verdict(dict(pkg))
    ok("VERDICT1 a line with no record of what it was about is written again from the package's numbers", v1 != "Hand-written line." and "12 files" in v1 and "3 calls" in v1 and "1 change" in v1, v1)
    frag = SCRATCH / "frag.json"
    frag.write_text(json.dumps({"verdict": "Ready when you are."}), encoding="utf-8")
    p2 = pp.merge_fragment(frag)
    frag.write_text(json.dumps({"footer": "x"}), encoding="utf-8")
    p3 = pp.merge_fragment(frag)
    frag.write_text(json.dumps({"calls": [{"id": "call-9", "title": "A new call", "options": [{"id": "a", "label": "A", "recommended": True}, {"id": "b", "label": "B"}]}]}), encoding="utf-8")
    p4 = pp.merge_fragment(frag)
    ok("VERDICT2 a merged verdict stands while the package stands, and is refreshed once a merge adds a call", p2["verdict"] == p3["verdict"] == "Ready when you are." and p4["verdict"] != "Ready when you are." and "4 calls" in p4["verdict"], (p3["verdict"], p4["verdict"]))
    ok("VERDICT3 nothing changed and nothing written up reads as nothing waiting", pp.auto_verdict({"id": "p", "base_sha": "abc", "auto": {"files_changed": 0, "base": "origin/main"}, "calls": [], "sections": []}).startswith("Nothing waiting to push"), "")
    seed()

    # ------------------------------------------------------------------------------------------------ UI
    with sync_playwright() as p:
        br = p.chromium.launch()

        def page(w=1440, h=900, init=""):
            ctx = br.new_context(viewport={"width": w, "height": h}, has_touch=w < 500)
            ctx.add_init_script(f"window.QUEUE_LAYOUT = 'classic'; window.QUEUE_API = '{URL}'; try {{ localStorage.clear(); {init} }} catch (e) {{}}")
            pg = ctx.new_page(); errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
            pg.on("dialog", lambda d: d.dismiss())
            pg.goto(EDITOR + "#queue"); pg.wait_for_selector("#app-queue:not([hidden]) .qt-cols", timeout=30000); pg.wait_for_timeout(700)
            return ctx, pg, errs
        ctx, pg, errs = page()
        Q = pg.evaluate
        openc = lambda *cats: Q("(cs) => { for (const c of cs) { const b = document.querySelector('.qt-cat[data-cat=\"' + c + '\"]'); if (b && !b.classList.contains('open')) b.querySelector('.qt-catb').click(); } }", list(cats))
        bad_toast = lambda: Q("(() => { const t = document.querySelector('.qt-toast'); return !!t && !t.hidden && t.classList.contains('bad'); })()")
        openc("feedback", "maps", "mine"); pg.wait_for_timeout(300)
        pg.fill("#qt-ta-text", "half typed"); pg.fill("#qt-qa-title", "for Claude"); pg.select_option("#qt-ta-cat", "social"); pg.fill("#qt-rp-f-2", "half a reply")
        vals = lambda: Q("['qt-ta-text', 'qt-qa-title', 'qt-ta-cat', 'qt-rp-f-2'].map(i => (document.getElementById(i) || {}).value)")
        want = ["half typed", "for Claude", "social", "half a reply"]
        pg.click('[data-act="qa-details"]'); pg.wait_for_timeout(300)
        ok("UI0 'Details' keeps the title just typed in 'Add for Claude'", Q("document.getElementById('qt-qa-title').value") == "for Claude" and Q("!!document.getElementById('qt-qa-details')"), Q("document.getElementById('qt-qa-title').value"))
        Q("window.__queueReload()"); pg.wait_for_timeout(3200); a = vals()
        openc("social"); pg.wait_for_timeout(300); b = vals()
        Q("(() => { const s = document.querySelector('.qt-todo[data-id=\"map-b\"] .qt-stsel'); s.value = 'needs-changes'; s.dispatchEvent(new Event('change', { bubbles: true })); })()"); pg.wait_for_timeout(900)
        until(lambda: ditem("map-b")["status"] == "needs-changes", page=pg); pg.wait_for_timeout(300)     # and its redraw
        ok("UI1 typed text survives the quiet refresh, a plain redraw and a status change on another row", a == b == vals() == want and ditem("map-b")["status"] == "needs-changes", (a, b, vals()))
        Q("window.__queue.loadedAt = Date.now() - 70000"); la = Q("window.__queue.loadedAt"); pg.wait_for_timeout(11000)
        ok("UI2 the minute refresh waits while text is unsent", Q("window.__queue.loadedAt") == la and vals() == want, vals())
        pg.click('.qt-todo[data-id="map-a"] [data-act="todo-edit"]'); pg.fill("#qt-te-note", "note in progress")
        Q("(() => { const s = document.querySelector('.qt-todo[data-id=\"map-b\"] .qt-stsel'); s.value = 'seen'; s.dispatchEvent(new Event('change', { bubbles: true })); })()"); pg.wait_for_timeout(900)
        until(lambda: ditem("map-b")["status"] == "seen", page=pg); pg.wait_for_timeout(300)
        ok("UI3 an edit form's typed note survives it too", Q("(document.getElementById('qt-te-note') || {}).value") == "note in progress", "")
        opts = Q("[...document.querySelectorAll('#qt-te-cat option')].map(o => o.value)")
        pg.select_option("#qt-te-cat", "social"); pg.click(".qt-edit button[type=submit]"); pg.wait_for_timeout(1200)
        until(lambda: ditem("map-a")["cat"] == "social" and Q("!!document.querySelector('.qt-cat[data-cat=\"social\"] .qt-todo[data-id=\"map-a\"]')"), page=pg)
        ok("UI4 the edit form's category picker moves the item, with its note", "social" in opts and ditem("map-a")["cat"] == "social" and ditem("map-a")["note"] == "note in progress" and Q("!!document.querySelector('.qt-cat[data-cat=\"social\"] .qt-todo[data-id=\"map-a\"]')"), (opts, ditem("map-a")))
        pg.focus("#qt-ta-text"); pg.keyboard.press("Enter"); pg.wait_for_timeout(1200)
        until(lambda: any(i["title"] == "half typed" for i in disk()["items"]) and Q("document.getElementById('qt-ta-text').value") == "", page=pg)
        ok("UI5 Add sends it and empties its own box only", Q("document.getElementById('qt-ta-text').value") == "" and any(i["title"] == "half typed" and i["cat"] == "social" for i in disk()["items"]) and vals()[1] == "for Claude" and vals()[3] == "half a reply", vals())
        # replies
        posts = []
        pg.on("request", lambda r: posts.append(r.post_data) if r.method == "POST" and "/api/todo" in r.url else None)
        pg.focus("#qt-rp-f-2"); pg.keyboard.press("Control+Enter"); pg.wait_for_timeout(1200)
        until(lambda: ditem("f-2").get("reply") == "half a reply" and Q("!!document.querySelector('.qt-todo[data-id=\"f-2\"] [data-act=\"reply-edit\"]')"), page=pg); n0 = len(posts)
        pg.click('.qt-todo[data-id="f-2"] [data-act="reply-edit"]'); pg.wait_for_timeout(400)
        ok("UI6 'edit' on a saved reply opens it in the box and writes nothing", Q("(document.getElementById('qt-rp-f-2') || {}).value") == "half a reply" and ditem("f-2")["reply"] == "half a reply" and len(posts) == n0, (ditem("f-2")["reply"], posts[n0:]))
        pg.fill("#qt-rp-f-2", "edited"); pg.click('.qt-todo[data-id="f-2"] [data-act="reply-cancel"]'); pg.wait_for_timeout(300)
        r1 = ditem("f-2")["reply"]
        pg.click('.qt-todo[data-id="f-2"] [data-act="reply-edit"]'); pg.fill("#qt-rp-f-2", "second reply"); pg.click('.qt-todo[data-id="f-2"] .qt-reply button[type=submit]'); pg.wait_for_timeout(1200)
        until(lambda: ditem("f-2")["reply"] == "second reply", page=pg); pg.wait_for_timeout(300)
        ok("UI7 Cancel keeps the saved reply; Send saves the new one", r1 == "half a reply" and ditem("f-2")["reply"] == "second reply", (r1, ditem("f-2")["reply"]))
        pg.route("**/api/todo", lambda r: r.abort() if r.request.method == "POST" else r.fallback())
        pg.fill("#qt-rp-map-b", "this send fails"); pg.keyboard.press("Control+Enter"); pg.wait_for_timeout(2200)
        ok("UI8 a reply whose write fails is still in its box", Q("(document.getElementById('qt-rp-map-b') || {}).value") == "this send fails", "")
        pg.unroute("**/api/todo"); pg.fill("#qt-rp-map-b", ""); pg.wait_for_timeout(7200)          # the red toast goes
        # quick clicks
        res = []
        for n in (2, 3):
            Q("document.querySelector('.qt-todo[data-id=\"m-8\"]').scrollIntoView({ block: 'center' })"); pg.wait_for_timeout(150)
            bx = pg.locator('.qt-todo[data-id="m-8"] input[type=checkbox]').bounding_box()
            for _ in range(n):
                pg.mouse.click(bx["x"] + bx["width"] / 2, bx["y"] + bx["height"] / 2); pg.wait_for_timeout(15)
            pg.wait_for_timeout(2200)
            until(lambda: ditem("m-8")["status"] == "done" and Q("!document.querySelector('.qt-cat[data-cat=\"mine\"] .qt-todo[data-id=\"m-8\"]')"), page=pg); pg.wait_for_timeout(400)
            res.append((ditem("m-8")["status"] == "done", Q("(() => { const r = document.querySelector('.qt-cat[data-cat=\"mine\"] .qt-todo[data-id=\"m-8\"]'); return !r; })()"), bad_toast()))
            call("/api/todo", {"op": "toggle", "id": "m-8", "done": False}); Q("window.__queueReload()"); pg.wait_for_timeout(2500)
            until(lambda: Q("(() => { const b = document.querySelector('.qt-cat[data-cat=\"mine\"] .qt-todo[data-id=\"m-8\"] input[type=checkbox]'); return !!b && !b.checked; })()"), page=pg)
        others = [i["id"] for i in disk()["items"] if i["cat"] == "mine" and i["status"] == "done"]
        ok("UI9 2 or 3 quick clicks on a checkbox are one press: that item is done, no neighbor is ticked, the page agrees with the file, no error", res == [(True, True, False), (True, True, False)] and not others, (res, others))
        Q("document.querySelector('.qt-todo[data-id=\"m-8\"]').scrollIntoView({ block: 'center' })"); pg.wait_for_timeout(150)
        pg.click('.qt-todo[data-id="m-8"] input[type=checkbox]'); pg.wait_for_timeout(1200)
        until(lambda: ditem("m-8")["status"] == "done" and Q("!!document.querySelector('details[data-fold=\"done:todo\"] .qt-todo[data-id=\"m-8\"]')"), page=pg)
        Q("document.querySelector('details[data-fold=\"done:todo\"]').open = true"); pg.wait_for_timeout(300)
        pg.click('details[data-fold="done:todo"] .qt-todo[data-id="m-8"] input[type=checkbox]'); pg.wait_for_timeout(1200)
        until(lambda: ditem("m-8")["status"] == "seen" and Q("!!document.querySelector('.qt-cat[data-cat=\"mine\"] .qt-todo[data-id=\"m-8\"]')"), page=pg)
        ok("UI9b a tick, then an un-tick a second later, both count", ditem("m-8")["status"] == "seen", ditem("m-8")["status"])
        Q("(() => { for (let k = 0; k < 6; k++) document.querySelector('.qt-todo[data-id=\"m-1\"] [data-act=\"todo-move\"][data-dir=\"1\"]').click(); })()"); pg.wait_for_timeout(3000)
        PAGEO = "[...document.querySelectorAll('.qt-cat[data-cat=\"mine\"] [data-list=\"todo\"] .qt-todo')].map(r => r.dataset.id)"
        for _ in range(48):                             # six writes in a row: up to 12 s more on a slow machine (2026-12-06)
            if order("mine").index("m-1") == 6 and Q(PAGEO) == order("mine"):
                break
            pg.wait_for_timeout(250)
        pageo = Q(PAGEO)
        ok("UI10 six fast Move-downs move the item six places; page order is the file's", order("mine").index("m-1") == 6 and pageo == order("mine"), (order("mine"), pageo))
        # each Enter waits for its write and the redraw before the next one (on a slow loopback the second Enter came
        # while the first was still in flight); the focus must still be on the arrow after the redraw for it to count
        pg.focus('.qt-todo[data-id="m-1"] [data-act="todo-move"][data-dir="-1"]'); pg.keyboard.press("Enter"); pg.wait_for_timeout(1000)
        until(lambda: order("mine").index("m-1") == 5 and Q(PAGEO) == order("mine"), page=pg); pg.wait_for_timeout(200)
        pg.keyboard.press("Enter"); pg.wait_for_timeout(1000)
        until(lambda: order("mine").index("m-1") == 4 and Q(PAGEO) == order("mine"), page=pg)
        ok("UI11 the arrow keeps the focus after the redraw: Enter, Enter moves two places", order("mine").index("m-1") == 4, order("mine"))
        call("/api/todo", {"op": "add", "title": "added in tab B", "cat": "mine", "id": "zz-tabb"})
        Q("document.querySelector('.qt-todo[data-id=\"m-2\"] [data-act=\"todo-move\"][data-dir=\"1\"]').click()"); pg.wait_for_timeout(2200)
        until(lambda: order("mine").index("m-2") == 1 and Q(PAGEO) == order("mine"), page=pg)
        ok("UI12 a stale tab's move after another tab added an item lands, keeps that item, no error", order("mine").index("m-2") == 1 and "zz-tabb" in order("mine") and not bad_toast(), (order("mine"), Q("(document.querySelector('.qt-toast') || {}).textContent")))

        def drag(src, dst, esc=False):
            Q("(s) => document.querySelector(s).scrollIntoView({ block: 'center' })", src); pg.wait_for_timeout(150)
            a, b = pg.locator(src + " .qt-grip").first.bounding_box(), pg.locator(dst).first.bounding_box()
            pg.mouse.move(a["x"] + 8, a["y"] + 10); pg.mouse.down(); pg.mouse.move(a["x"] + 8, a["y"] + 2, steps=3); pg.mouse.move(b["x"] + 60, b["y"] + 4, steps=8); pg.wait_for_timeout(120)
            if esc:
                pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
            s = Q("({ drag: !!window.__queue.drag, cls: document.body.classList.contains('qt-dragging'), line: document.querySelectorAll('.drop-before,.drop-after').length })")
            pg.mouse.up(); pg.wait_for_timeout(1300)
            return s
        o0 = order("mine")
        s = drag(f'.qt-todo[data-id="{o0[3]}"]', f'.qt-todo[data-id="{o0[0]}"]', esc=True)
        ok("UI13 Escape mid-drag lets go and the release moves nothing", not s["drag"] and not s["cls"] and not s["line"] and order("mine") == o0, s)
        drag(f'.qt-todo[data-id="{o0[3]}"]', f'.qt-todo[data-id="{o0[0]}"]')
        until(lambda: order("mine")[0] == o0[3] and Q(PAGEO) == order("mine"), page=pg)
        ok("UI14 a drag still reorders", order("mine")[0] == o0[3] and sorted(order("mine")) == sorted(o0), order("mine"))
        # Review: a new to-do is in sight; country rows move with their arrows
        Q("localStorage.setItem('qt:cgsec:shut', JSON.stringify(['rounds/back']))"); pg.reload(); pg.wait_for_selector("#app-queue:not([hidden]) .qt-cols"); pg.wait_for_timeout(700)
        pg.fill("#qt-ta-text", "review thing with no country"); pg.select_option("#qt-ta-cat", "rounds"); pg.keyboard.press("Enter"); pg.wait_for_timeout(1300)
        VIS = "(() => { const r = [...document.querySelectorAll('.qt-todo')].find(x => x.textContent.includes('review thing with no country')); return r ? r.getBoundingClientRect().height : 0; })()"
        until(lambda: Q(VIS) > 0, page=pg)
        vis = Q("(() => { const r = [...document.querySelectorAll('.qt-todo')].find(x => x.textContent.includes('review thing with no country')); return r ? r.getBoundingClientRect().height : 0; })()")
        ok("UI15 a to-do added to Review is in sight right after Add (its part was folded, its group closed)", vis > 0, vis)
        keys = lambda: Q("[...document.querySelectorAll('.qt-cat[data-cat=\"rounds\"] .qt-cgs[data-part=\"back\"] .qt-cg')].map(g => g.dataset.cg)")
        k0 = keys()
        # the fixture pins the parts (upcoming_override): Greece is Upcoming; Serbia, Croatia, Albania and Other are Backlog
        ok("UI16a the Review parts follow the store's Upcoming record, not the Drafts folders: Greece in Upcoming, the rest and Other in Backlog",
           sorted(k0) == ["_other", "albania", "croatia", "serbia"] and k0[-1] == "_other", k0)
        if k0:
            pg.focus(f'.qt-cg[data-cg="{k0[0]}"] [data-act="cg-move"][data-dir="1"]'); pg.keyboard.press("Enter"); pg.wait_for_timeout(1100)
            until(lambda: keys()[1:2] == k0[:1], page=pg); pg.wait_for_timeout(200)          # the first write and its redraw
            pg.keyboard.press("Enter"); pg.wait_for_timeout(1100)
            until(lambda: keys()[2:3] == k0[:1], page=pg)
        k1 = keys()
        movable = len([k for k in k0 if k != "_other"])
        ok("UI16 a country row moves with its arrow from the keyboard (focus kept, never past Other); Other has no arrows; nothing lost", movable >= 2 and k1.index(k0[0]) == min(2, movable - 1) and sorted(k1) == sorted(k0) and k1[-1:] == ["_other"]
           and Q("document.querySelectorAll('.qt-cg[data-cg=\"_other\"] [data-act=\"cg-move\"]').length") == 0 and len(order("rounds")) == 6, (k0, k1))
        ups = lambda: Q("[...document.querySelectorAll('.qt-cat[data-cat=\"rounds\"] .qt-cgs[data-part=\"up\"] .qt-cg')].map(g => g.dataset.cg)")
        u0 = ups()
        ok("UI16c ...and Upcoming holds Greece", u0 == ["greece"], u0)
        if u0:
            pg.focus(f'.qt-cg[data-cg="{u0[-1]}"] [data-act="cg-move"][data-dir="1"]'); pg.keyboard.press("Enter"); pg.wait_for_timeout(1800)
            until(lambda: ups() == u0[:-1] and keys()[:1] == u0[-1:], page=pg)
            mid = (ups(), keys())
            pg.focus(f'.qt-cg[data-cg="{u0[-1]}"] [data-act="cg-move"][data-dir="-1"]'); pg.keyboard.press("Enter"); pg.wait_for_timeout(1800)
            until(lambda: ups() == u0 and keys() == k1, page=pg)
            ok("UI16b Down on the last Upcoming country moves it to the top of Backlog, and Up brings it back to the end of Upcoming", mid[0] == u0[:-1] and mid[1][0] == u0[-1] and ups() == u0 and keys() == k1, (u0, mid, ups(), keys()))
        # Claude's column
        hdr = Q("document.querySelector('[data-col=\"claude\"] h2 span').textContent")
        hb = Q("(() => { const r = document.querySelector('[data-list=\"queue\"] .qt-item.st-running .qt-hold'); return r ? r.disabled && /Running/.test(r.title) : null; })()")
        ok("UI17 the header's running count is the strip's (1), and Hold is not offered on the running item", "(1 running" in hdr and Q("document.querySelector('#qs-run .qs-h .n').textContent") == "1" and hb is True, (hdr, hb))
        qo = lambda: [i["title"] for i in call("/api/queue")[1]["queue"] if i["state"] != "done"]
        Q("(() => { const b = document.querySelectorAll('[data-list=\"queue\"] .qt-item')[1].querySelector('[data-act=\"move\"][data-dir=\"1\"]'); for (let k = 0; k < 4; k++) b.click(); })()"); pg.wait_for_timeout(3500)
        until(lambda: qo().index("Refresh menus") == 5, t=15, page=pg); pg.wait_for_timeout(500)      # four writes in a row
        ok("UI18 four instant Move-downs on one queue row move it four places", qo().index("Refresh menus") == 5, qo())
        pg.fill("#qt-qa-title", "A new item"); ext = MD.read_bytes() + b"\n"; MD.write_bytes(ext); pg.focus("#qt-qa-title"); pg.keyboard.press("Enter"); pg.wait_for_timeout(1800)
        until(lambda: Q("(() => { const t = document.querySelector('.qt-toast'); return !!t && !t.hidden && /changed/.test(t.textContent); })()"), page=pg)   # the refusal is back
        ok("UI19 an Add refused because the file changed keeps the title in its box and writes nothing", Q("document.getElementById('qt-qa-title').value") == "A new item" and MD.read_bytes() == ext, Q("(document.querySelector('.qt-toast') || {}).textContent"))
        # the viewer
        foc = lambda: Q("(() => { const a = document.activeElement; return a ? (a.id || a.dataset.act || a.tagName) : null; })()")
        inv = lambda: Q("document.getElementById('qt-viewer').contains(document.activeElement)")
        Q("window.__queueOpenViewer('round-athens-r1', 'rounds')"); pg.wait_for_timeout(1500)
        until(lambda: ditem("round-athens-r1")["status"] == "seen" and foc() == "close", page=pg)     # the seen-write, then the focus
        v1 = (foc(), ditem("round-athens-r1")["status"])
        out = 0
        for k in range(16):
            pg.keyboard.press("Tab" if k < 11 else "Shift+Tab"); out += 0 if inv() else 1
        Q("document.getElementById('qt-ta-text').focus()"); back = inv()
        ok("UI20 the viewer: focus on Close after the seen-write, Tab never leaves it, focus sent outside comes back", v1 == ("close", "seen") and out == 0 and back, (v1, out, back))
        pg.focus("#qv-note"); pg.keyboard.type("typed then Escape"); pg.keyboard.press("Escape"); pg.wait_for_timeout(1300)
        until(lambda: ditem("round-athens-r1").get("note") == "typed then Escape", page=pg)
        ok("UI21 Escape closes the viewer and saves the note being typed", Q("document.getElementById('qt-viewer').hidden") and ditem("round-athens-r1")["note"] == "typed then Escape", ditem("round-athens-r1")["note"])
        # the Push package
        if Q("!document.querySelector('#qt-push').classList.contains('open')"):
            pg.click("#qt-push .pp-fold"); pg.wait_for_timeout(300)
        ctxB, pgB, _e = page()
        if pgB.evaluate("!document.querySelector('#qt-push').classList.contains('open')"):
            pgB.click("#qt-push .pp-fold"); pgB.wait_for_timeout(300)
        pg.fill("#pp-rp-call-2", "A wrote this first"); pg.keyboard.press("Enter"); pg.wait_for_timeout(1300)
        until(lambda: answers().get("call-2", {}).get("reply") == "A wrote this first", page=pg)
        pgB.fill("#pp-rp-call-2", "B typed this second"); pgB.keyboard.press("Enter"); pgB.wait_for_timeout(1800)
        until(lambda: pgB.evaluate("(() => { const t = document.querySelector('.qt-toast'); return !!t && !t.hidden && !!t.textContent.trim(); })()"), page=pgB)   # B's refusal is back
        ok("UI22 a push reply refused because another tab wrote first is still in its box; the other reply stands", pgB.evaluate("(document.getElementById('pp-rp-call-2') || {}).value") == "B typed this second" and answers()["call-2"]["reply"] == "A wrote this first", pgB.inner_text(".qt-toast"))
        ctxB.close()
        whole = (PP / "answers.json").read_bytes()
        (PP / "answers.json").write_bytes(whole[:40])
        Q("window.__push.load()"); pg.wait_for_timeout(1300)
        until(lambda: "could not be read" in pg.inner_text("#pp-head"), page=pg)
        head = pg.inner_text("#pp-head")
        ctxC, pgC, _e = page(); pgC.wait_for_timeout(1200)
        until(lambda: "could not be read" in pgC.evaluate("document.getElementById('qt-push').innerText"), page=pgC)
        st = pgC.evaluate("({ hidden: document.getElementById('qt-push').hidden, text: document.getElementById('qt-push').innerText })")
        reads = []
        pgC.on("request", lambda r: reads.append(time.time()) if r.method == "GET" and r.url.endswith("/api/push") else None)
        pgC.wait_for_timeout(21000)
        ok("UI23 an unreadable answers.json: the open tab and a fresh tab both say the push package could not be read, with the reason", "could not be read" in head and "unreadable" in head
           and not st["hidden"] and "could not be read" in st["text"] and "unreadable" in st["text"], (head[-160:], st))
        ok("UI24 the retries back off (at most 3 reads in 21 s, not one every 4 s)", len(reads) <= 3, len(reads))
        (PP / "answers.json").write_bytes(whole)
        pgC.click("#qt-push [data-act='pp-retry']"); pgC.wait_for_timeout(2200)
        until(lambda: "could not be read" not in pgC.inner_text("#pp-head") and "need" in pgC.inner_text("#pp-head"), page=pgC)
        ok("UI25 Try again brings the section back", "could not be read" not in pgC.inner_text("#pp-head") and "need" in pgC.inner_text("#pp-head"), pgC.inner_text("#pp-head")[:120])
        ctxC.close()
        ok("UI26 no page errors", not errs, errs[:3])
        ctx.close()
        for raw in ('{"a":1}', "7", "not json"):
            init = "".join(f"localStorage.setItem('qt:{k}', {json.dumps(raw)});" for k in ("cgsec:shut", "cg:open", "cats:open", "cats:hidden", "push:secs"))
            try:
                c2, p2, e2 = page(init=init); c2.close(); drew = True
            except Exception as ex:
                drew, e2 = False, [str(ex)[:200]]
            ok(f"UI27 stored state {raw}: the tab still draws", drew and not e2, e2)
        ctx, pg, errs = page(393, 852)
        pg.evaluate("(() => { for (const c of ['rounds', 'maps', 'feedback', 'mine']) { const b = document.querySelector('.qt-cat[data-cat=\"' + c + '\"]'); if (b && !b.classList.contains('open')) b.querySelector('.qt-catb').click(); } })()"); pg.wait_for_timeout(300)
        pg.evaluate("(() => { const g = document.querySelector('.qt-cg:not(.open) .qt-cgb'); if (g) g.click(); })()"); pg.wait_for_timeout(300)
        small = pg.evaluate("""(() => { const out = {}; for (const el of document.querySelectorAll('#queue-root .qt-col input[type=checkbox], #queue-root .qt-col .qt-grip, #queue-root .qt-col button, #queue-root .qt-col a.qt-chip, #queue-root .qt-col select')) {
            const r = el.getBoundingClientRect(); if (r.width && r.height && (r.width < 23.5 || r.height < 23.5)) { const k = (el.dataset.act || el.className) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height); out[k] = (out[k] || 0) + 1; } } return out; })()""")
        ok("UI28 at 393 px nothing he taps in the lists is under 24 px, and nothing scrolls sideways", not small and pg.evaluate("document.documentElement.scrollWidth <= 393 && document.getElementById('queue-root').scrollWidth <= 393"), small)
        ctx.close()
        ok(*GUARD.check())
        br.close()
finally:
    srv.kill()
    shutil.rmtree(SCRATCH, ignore_errors=True)

n = sum(1 for _, c, _ in checks if c)
print(f"\n{n}/{len(checks)} passed")
sys.exit(0 if n == len(checks) else 1)

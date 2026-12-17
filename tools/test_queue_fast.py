"""Fast Queue-tab writes (Fable's stress test 2026-11-23, O9 / idea 9; Kevin picked it 2026-11-30). A write to My to-do used
to answer with the whole store (~480 KB, 120-420 ms on this machine), so every move waited for it. Now the tab asks for
`delta: true`: the server answers with the new version and only the items that changed (plus the order when it moved), the
tab moves the row at once and lays the answer over its list, and the full list is read only on the quiet refresh. The
version check is unchanged: a stale version is refused (409) with the full list, and the tab redoes the move on it.

Scratch only: a COPY of the real .tmp/kevin_todo.json and away_queue.md in a temp QUEUE_TAB_DIR with an empty fake redline
folder, served by the standalone `python tools/queue_tab.py --serve <port>`; the editor is opened from disk with
window.QUEUE_API pointed at it. The real store and the live servers are never touched (the real store is checked byte for
byte at the end).

  API   OLD   a write without `delta` answers exactly what GET answers (every caller that reads the full list still gets it)
        D1-D4 delta answers: base = the version written on, version = the file's, the order only when it moved, the items
              that changed and the ids that left; a hint rides along; a reply is a few KB, not the store
        EQ    80 random writes (reorders, category order, status/note/title/due/links/cat edits, toggles, adds at the end,
              at the top and beside an article, deletes, Upcoming drags, renames, batches) each laid over the client's copy
              equal a fresh GET every time (items, order, categories, counts, upcoming, version)
        STALE a stale version with delta is still refused (409, stale, the full list) and writes nothing; a bad op is a 400
              and writes nothing; read-only is a 403
        FN    save_todo hands back the bytes it wrote, and their version is load_todo's (blog_inbox, answers_watch and the
              --replies tools call the functions directly)
  UI    U1    a move-down arrow moves the row in the page before the server answers (the answer held back 1.5 s)
        U2    four quick move-downs on a slow server: the row only ever moves down (no jump back as answers land), all four
              count, and the page equals the store at the end
        U3    the write asked for delta and its answer was small; no full read followed the write
        U4    a refused write (400) puts the row back where the store has it, with a message
        U5    a lost answer (the request dropped) puts the row back to what is saved after the re-read
        U6    another tab wrote first: the tab's move is redone on the fresh list (both changes in the store)
        U7    a category moved with its arrow moves at once; a country row moved with its arrow moves at once
        U10   a move's answer that lands in the middle of the next drag waits for the drop; both moves are saved
        U8    the quiet refresh reads the full list 30 s after the last read
        U9    no script errors

    python tools/test_queue_fast.py            (API + UI)
    python tools/test_queue_fast.py --api      (API only, no browser)
"""
import json
import os
import pathlib
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "tools"))
EDITOR = (ROOT / "editor.html").as_uri()
checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:900]), flush=True)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait_port(port, t=30):
    end = time.time() + t
    while time.time() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.15)
    return False


class Api:
    def __init__(self, port):
        self.base = f"http://127.0.0.1:{port}"
        self.last_size = 0

    def call(self, path, body=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"} if body is not None else {}, method="POST" if body is not None else "GET")
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    raw = r.read(); self.last_size = len(raw)
                    return r.status, json.loads(raw.decode("utf-8"))
            except urllib.error.HTTPError as e:
                try:
                    raw = e.read(); self.last_size = len(raw)
                    return e.code, json.loads(raw.decode("utf-8"))
                except Exception:
                    return e.code, {}
            except (ConnectionResetError, ConnectionAbortedError, urllib.error.URLError):
                if attempt == 2 or body is not None:
                    raise
                time.sleep(0.3)


def start_server(port, env):
    e = dict(os.environ, **env, PYTHONIOENCODING="utf-8")
    p = subprocess.Popen([sys.executable, str(ROOT / "tools" / "queue_tab.py"), "--serve", str(port)], env=e,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000 if sys.platform == "win32" else 0)
    if not wait_port(port):
        p.kill(); raise RuntimeError("queue_tab server did not start")
    return p


DELTA_KEYS = ("delta", "base", "changed", "removed", "order")


def merge(base, j):
    """what queue.js mergeDelta does, in Python: the answer laid over the list the client holds"""
    if not j.get("delta"):
        return j
    if j["base"] != base["version"]:
        return None
    by = {x["id"]: x for x in base["items"]}
    for i in j.get("removed") or []:
        by.pop(i, None)
    for it in j.get("changed") or []:
        by[it["id"]] = it
    if "order" in j:
        if any(i not in by for i in j["order"]):
            return None
        lst = [by[i] for i in j["order"]]
    else:
        lst = [by[x["id"]] for x in base["items"] if x["id"] in by]
        if len(lst) != len(by):
            return None
    out = {k: v for k, v in j.items() if k not in DELTA_KEYS}
    out["items"] = lst
    return out


def same(a, b):
    """the client's merged list vs a fresh GET (a write's hint is not part of the list)"""
    strip = lambda d: {k: v for k, v in d.items() if k != "hint"}
    return json.dumps(strip(a), sort_keys=True, ensure_ascii=False) == json.dumps(strip(b), sort_keys=True, ensure_ascii=False)


def diff_hint(a, b):
    ka = {x["id"]: x for x in a["items"]}; kb = {x["id"]: x for x in b["items"]}
    return {"version": (a.get("version"), b.get("version")), "order_same": [x["id"] for x in a["items"]] == [x["id"] for x in b["items"]],
            "only_a": sorted(set(ka) - set(kb))[:5], "only_b": sorted(set(kb) - set(ka))[:5],
            "differ": [i for i in ka if i in kb and ka[i] != kb[i]][:5],
            "keys": [k for k in set(a) | set(b) if k != "items" and a.get(k) != b.get(k)]}


# ----------------------------------------------------------------------------- fixtures: a copy of the REAL store
REAL_TODO = ROOT / ".tmp" / "kevin_todo.json"
REAL_MD = ROOT / ".tmp" / "away_queue.md"
real_todo_before = REAL_TODO.read_bytes()
real_md_before = REAL_MD.read_bytes()
SCRATCH = pathlib.Path(tempfile.mkdtemp(prefix="queue_fast_test_"))
TODO = SCRATCH / "kevin_todo.json"
RL = SCRATCH / "redline"
shutil.copyfile(REAL_TODO, TODO)
shutil.copyfile(REAL_MD, SCRATCH / "away_queue.md")
RL.mkdir(); (RL / "_comments").mkdir()
ENV = {"QUEUE_TAB_DIR": str(SCRATCH), "QUEUE_TAB_REDLINE": str(RL)}
os.environ.update(ENV)                                  # the in-process functions below read the scratch store too
import queue_tab as qt   # noqa: E402

PORT = free_port()
srv = start_server(PORT, ENV)
api = Api(PORT)
rnd = random.Random(1130)
try:
    st, full = api.call("/api/todo?sync=1")             # the first read folds in the (empty) live rounds and migrates, once
    st, full = api.call("/api/todo?sync=0")
    full_size = api.last_size
    print(f"store copy: {len(full['items'])} items, full answer {full_size / 1024:.0f} KB")

    # ---- OLD: no delta flag -> the full payload, exactly what GET gives
    mine = [x for x in full["items"] if x["cat"] == "mine"]
    st, r = api.call("/api/todo", {"version": full["version"], "op": "update", "id": mine[0]["id"], "note": "old path check"})
    st2, g = api.call("/api/todo?sync=0")
    ok("OLD a write without delta answers the whole list, the same as a GET", st == 200 and "delta" not in r and same(r, g) and len(r["items"]) == len(full["items"]), (st, r.get("error"), diff_hint(r, g) if st == 200 else ""))
    st, r = api.call("/api/todo", {"op": "update", "id": mine[0]["id"], "note": None})     # an agent's write: no version, no delta
    st2, g = api.call("/api/todo?sync=0")
    ok("OLD2 an agent's write (no version, no delta) still answers the whole list", st == 200 and "items" in r and same(r, g), (st, r.get("error")))
    client = g

    # ---- D: the delta answer
    v0 = client["version"]
    st, r = api.call("/api/todo", {"version": v0, "op": "update", "id": mine[1]["id"], "status": "seen", "delta": True})
    size_status = api.last_size
    on_disk = qt.version_of(TODO.read_bytes())
    ok("D1 a delta answer names the version it was written on (base) and the file's new version", st == 200 and r.get("delta") is True and r.get("base") == v0 and r.get("version") == on_disk and v0 != on_disk, (st, r.get("base"), v0, r.get("version"), on_disk))
    ok("D2 a status change sends only that item, no order, nothing removed, and no items list",
       [x["id"] for x in r.get("changed", [])] == [mine[1]["id"]] and "order" not in r and r.get("removed") == [] and "items" not in r
       and r["changed"][0]["status"] == "seen" and "group" in r["changed"][0], {k: r.get(k) for k in ("removed", "order")} | {"changed": [x["id"] for x in r.get("changed", [])]})
    m = merge(client, r); st2, g = api.call("/api/todo?sync=0")
    ok("D2b laid over the client's list it equals a fresh GET", m is not None and same(m, g), diff_hint(m, g) if m else "base mismatch")
    client = m or g
    cat_rounds = [x["id"] for x in client["items"] if x["cat"] == "rounds"]
    cur = [x["id"] for x in client["items"] if x["cat"] == "mine"]
    order = cur[1:2] + cur[:1] + cur[2:]
    st, r = api.call("/api/todo", {"version": client["version"], "op": "reorder", "cat": "mine", "order": order, "delta": True})
    size_reorder = api.last_size
    ok("D3 a reorder sends the new order (every id, once) and no item, since none changed but the order",
       st == 200 and isinstance(r.get("order"), list) and len(r["order"]) == len(client["items"]) and r.get("changed") == [] and r.get("removed") == [], (st, r.get("error"), len(r.get("changed") or [])))
    m = merge(client, r); st2, g = api.call("/api/todo?sync=0")
    ok("D3b laid over the client's list it equals a fresh GET", m is not None and same(m, g), diff_hint(m, g) if m else "base mismatch")
    client = m or g
    st, r = api.call("/api/todo", {"version": client["version"], "op": "add", "id": "qf-hint", "title": "hint check", "cat": "nosuchcat", "delta": True})
    ok("D4 a hint rides along on a delta answer (an unknown category -> mine)", st == 200 and "nosuchcat" in (r.get("hint") or "") and [x["id"] for x in r.get("changed", [])] == ["qf-hint"], (st, r.get("hint")))
    m = merge(client, r); st2, g = api.call("/api/todo?sync=0"); client = m if m and same(m, g) else g
    ok("D5 the answers are small: a status change and a reorder are a few KB, not the store",
       size_status < 8000 and size_reorder < 30000 and size_status * 20 < full_size, (size_status, size_reorder, full_size))
    print(f"   sizes: status {size_status / 1024:.1f} KB, reorder {size_reorder / 1024:.1f} KB, full {full_size / 1024:.0f} KB")

    # ---- EQ: random writes, each laid over the client's copy, equal a fresh GET
    countries = list(qt.COUNTRIES)
    n_add = 0

    def rand_op(c):
        global n_add
        its = c["items"]
        cats = [x["id"] for x in c["categories"]]
        k = rnd.choice(["reorder", "reorder", "reorder_all", "reorder_cats", "status", "note", "title", "due", "links", "cat", "toggle", "toggle",
                        "add", "add_top", "add_review", "delete", "upcoming", "rename", "batch"])
        pick = lambda: rnd.choice(its)["id"]
        if k == "reorder":
            cat = rnd.choice([x for x in cats if any(i["cat"] == x for i in its)])
            ids = [i["id"] for i in its if i["cat"] == cat]
            a, b = rnd.randrange(len(ids)), rnd.randrange(len(ids)); x = ids.pop(a); ids.insert(b, x)
            return {"op": "reorder", "cat": cat, "order": ids}
        if k == "reorder_all":
            ids = [i["id"] for i in its]; a, b = rnd.randrange(len(ids)), rnd.randrange(len(ids)); x = ids.pop(a); ids.insert(b, x)
            return {"op": "reorder", "order": ids}
        if k == "reorder_cats":
            cs = cats[:]; rnd.shuffle(cs); return {"op": "reorder_cats", "order": cs}
        if k == "status":
            return {"op": "update", "id": pick(), "status": rnd.choice(["new", "seen", "done", "needs-changes"])}
        if k == "note":
            return {"op": "update", "id": pick(), "note": rnd.choice([None, "", "a note\nwith two lines", "über café"])}
        if k == "title":
            return {"op": "update", "id": pick(), "title": "renamed " + str(rnd.randrange(1000))}
        if k == "due":
            return {"op": "update", "id": pick(), "due": rnd.choice(["", "2026-12-0" + str(rnd.randrange(1, 9))])}
        if k == "links":
            return {"op": "update", "id": pick(), "links": {"editor": f"Drafts/Full Articles/{rnd.choice(countries)}/x.html"}}
        if k == "cat":
            return {"op": "update", "id": pick(), "cat": rnd.choice(cats)}
        if k == "toggle":
            return {"op": "toggle", "id": pick()}
        if k.startswith("add"):
            n_add += 1
            b = {"op": "add", "id": f"qf-add-{n_add}", "title": f"added {n_add}", "cat": rnd.choice(cats)}
            if k == "add_top":
                b["position"] = "top"
            if k == "add_review":
                b.update(cat="rounds", kind="review", links={"editor": f"Drafts/Full Articles/{rnd.choice(countries)}/a{n_add}.html"})
            return b
        if k == "delete":
            return {"op": "delete", "id": pick()}
        if k == "upcoming":
            return {"op": "set_upcoming", "key": rnd.choice(countries), "upcoming": rnd.random() < 0.5}
        if k == "rename":
            return {"op": "rename_cat", "id": rnd.choice(cats), "name": "Cat " + str(rnd.randrange(100))}
        return {"op": "batch", "ops": [rand_op(c) for _ in range(rnd.randrange(2, 4))]}

    bad = []
    kinds = {}
    for n in range(80):
        body = rand_op(client)
        if body["op"] == "batch" and any(o["op"] in ("batch",) for o in body["ops"]):
            body["ops"] = [o for o in body["ops"] if o["op"] != "batch"]
        if body["op"] == "batch":       # ops in a batch run one after another: a reorder built on the list before an add would miss the new id
            body["ops"] = [o for o in body["ops"] if o["op"] not in ("reorder", "reorder_cats")] or [{"op": "toggle", "id": client["items"][0]["id"]}]
        st, r = api.call("/api/todo", dict(body, version=client["version"], delta=True))
        st2, g = api.call("/api/todo?sync=0")
        kinds[body["op"]] = kinds.get(body["op"], 0) + 1
        if st != 200:
            if st == 400 and g["version"] == client["version"]:
                client = g; continue          # a random op the store refuses (a dropped id in a batch): refused, nothing written
            bad.append((n, body["op"], st, r.get("error"))); client = g; continue
        m = merge(client, r)
        if m is None or not same(m, g):
            bad.append((n, body["op"], diff_hint(m, g) if m else "base mismatch"))
            client = g
        else:
            client = m
    ok(f"EQ 80 random writes laid over the client's copy equal a fresh GET every time ({', '.join(f'{k} {v}' for k, v in sorted(kinds.items()))})", not bad, bad[:4])

    # ---- STALE / bad / read-only
    before = TODO.read_bytes()
    st, r = api.call("/api/todo", {"version": "0000000000000000", "op": "toggle", "id": client["items"][0]["id"], "delta": True})
    ok("STALE a stale version with delta is refused (409, stale) with the full list, and nothing is written",
       st == 409 and r.get("stale") is True and len(r.get("items") or []) == len(client["items"]) and "delta" not in r and TODO.read_bytes() == before, (st, r.get("stale"), len(r.get("items") or [])))
    st, r = api.call("/api/todo", {"version": client["version"], "op": "reorder", "cat": "mine", "order": ["nope"], "delta": True})
    ok("BAD a bad op with delta is a 400 with a sentence and writes nothing", st == 400 and r.get("error") and TODO.read_bytes() == before, (st, r.get("error")))
    st, r = api.call("/api/todo", {"version": client["version"], "op": "frobnicate", "id": client["items"][0]["id"], "delta": True})
    ok("BAD2 an unknown op with delta is a 400 and writes nothing", st == 400 and TODO.read_bytes() == before, (st, r.get("error")))
    ro_port = free_port(); ro = start_server(ro_port, dict(ENV, QUEUE_TAB_READONLY="1"))
    try:
        st, r = Api(ro_port).call("/api/todo", {"version": client["version"], "op": "toggle", "id": client["items"][0]["id"], "delta": True})
        ok("RO a read-only server refuses a delta write (403) and writes nothing", st == 403 and TODO.read_bytes() == before, st)
    finally:
        ro.kill()

    # ---- FN: the functions other tools call directly
    obj, v = qt.load_todo()
    data = qt.save_todo(obj)
    obj2, v2 = qt.load_todo()
    ok("FN save_todo hands back the bytes it wrote; their version is load_todo's; the store reads back the same",
       isinstance(data, bytes) and qt.version_of(data) == v2 == qt.version_of(TODO.read_bytes()) and obj2["items"] == obj["items"], (type(data), v2))

    if "--api" not in sys.argv:
        from playwright.sync_api import sync_playwright
        st, base_list = api.call("/api/todo?sync=0")
        with sync_playwright() as p:
            b = p.chromium.launch()
            ctx = b.new_context(viewport={"width": 1440, "height": 900})
            ctx.add_init_script(f"window.QUEUE_LAYOUT = 'classic'; window.QUEUE_API = 'http://127.0.0.1:{PORT}'; try {{ if (!sessionStorage.getItem('qft')) {{ localStorage.clear(); sessionStorage.setItem('qft', '1'); }} }} catch (e) {{}}")
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            log = []                                    # every /api/todo request and its answer size
            pg.on("requestfinished", lambda rq: log.append((rq.method, rq.url, rq.post_data or "", (rq.sizes() or {}).get("responseBodySize", 0))) if "/api/todo" in rq.url else None)
            ctl = {"delay": 0, "fail": None}            # what the route does to the next POST /api/todo

            def route(rt):
                rq = rt.request
                if rq.method != "POST":
                    return rt.continue_()
                if ctl["fail"] == "abort":
                    ctl["fail"] = None; return rt.abort()
                if ctl["fail"] == "400":
                    ctl["fail"] = None
                    return rt.fulfill(status=400, content_type="application/json", headers={"Access-Control-Allow-Origin": "*"}, body=json.dumps({"ok": False, "error": "refused by the test"}))
                d = ctl["delay"]
                if d:
                    resp = rt.fetch()                   # the server writes now; its answer is held back
                    time.sleep(d)
                    return rt.fulfill(response=resp)
                return rt.continue_()
            pg.route("**/api/todo", route)
            pg.goto(EDITOR + "#queue"); pg.wait_for_selector("#app-queue:not([hidden]) .qt-cat", timeout=20000); pg.wait_for_timeout(400)
            Q = lambda js: pg.evaluate(js)
            stored = lambda cat: [i["id"] for i in api.call("/api/todo?sync=0")[1]["items"] if i["cat"] == cat]
            page_list = lambda: Q("window.__queue.todo.items")
            store_now = lambda: api.call("/api/todo?sync=0")[1]
            idle = lambda: pg.wait_for_function("() => { const q = window.__queue; return q && !(q.tpend && q.tpend.length) && !q.tinflight; }", timeout=20000)

            # a category with at least five open items to move in (not a grouped one: one list on screen)
            cat = next(c["id"] for c in base_list["categories"] if c["id"] not in base_list.get("grouped", []) and sum(1 for i in base_list["items"] if i["cat"] == c["id"] and i["status"] != "done") >= 5)
            Q(f"(() => {{ const b = document.querySelector('.qt-cat[data-cat=\"{cat}\"] [data-act=\"cat-toggle\"]'); if (b && !document.querySelector('.qt-cat[data-cat=\"{cat}\"].open')) b.click(); }})()")
            pg.wait_for_timeout(300)
            rows = lambda: Q(f"[...document.querySelectorAll('.qt-cat[data-cat=\"{cat}\"] [data-list=\"todo\"] > .qt-todo')].map(r => r.dataset.id)")
            r0 = rows()
            ok("U0 the category is open with its rows drawn", len(r0) >= 5, (cat, len(r0)))

            # U1: one move, the answer held back 1.5 s
            ctl["delay"] = 1.5; log.clear()
            t0 = time.time()
            pg.locator(f".qt-cat[data-cat='{cat}'] .qt-todo[data-id='{r0[0]}'] [data-act='todo-move'][data-dir='1']").click()
            try:
                pg.wait_for_function(f"(f) => {{ const r = document.querySelector('.qt-cat[data-cat=\"{cat}\"] [data-list=\"todo\"] > .qt-todo'); return r && r.dataset.id !== f; }}", arg=r0[0], timeout=1400)
            except Exception:
                pass                                    # judged below: still in place means the page waited for the answer
            t_move = time.time() - t0
            print(f"   the row moved after {t_move * 1000:.0f} ms (the answer was held 1500 ms)")
            r1 = rows()
            ok("U1 the row moves in the page before the server answers (answer held 1.5 s)", r1[:2] == [r0[1], r0[0]] and t_move < 1.0, (round(t_move, 3), r1[:3], r0[:3]))
            idle(); ctl["delay"] = 0
            st_ids = [x for x in stored(cat)]
            ok("U1b once answered the store has it, and the page equals the store", st_ids[:2] == [r0[1], r0[0]] and same(dict(Q("window.__queue.todo"), items=page_list()), store_now()), st_ids[:3])
            posts = [x for x in log if x[0] == "POST"]
            gets = [x for x in log if x[0] == "GET"]
            ok("U3 the write asked for delta, its answer was small, and no full read followed it",
               len(posts) == 1 and '"delta":true' in posts[0][2].replace(" ", "") and 0 < posts[0][3] < 40000 and not gets, [(m, len(d), s) for m, _u, d, s in log])

            # U2: four quick move-downs, the answers held back 0.6 s each: the row only moves down
            ctl["delay"] = 0.6
            me = rows()[0]
            seen = []
            for _ in range(4):
                pg.locator(f".qt-cat[data-cat='{cat}'] .qt-todo[data-id='{me}'] [data-act='todo-move'][data-dir='1']").click()
                pg.wait_for_timeout(60)
            end = time.time() + 15
            while time.time() < end:
                seen.append(rows().index(me) if me in rows() else -1)
                if not Q("window.__queue.tpend.length") and not Q("window.__queue.tinflight"):
                    break
                pg.wait_for_timeout(50)
            ctl["delay"] = 0
            idle(); pg.wait_for_timeout(200)
            seen.append(rows().index(me))
            mono = all(b2 >= a2 for a2, b2 in zip(seen, seen[1:]))
            ok("U2 four quick move-downs on a slow server: the row only ever moves down and ends four places down",
               mono and seen[-1] == 4 and stored(cat).index(me) == [i for i in stored(cat)].index(me) and rows()[4] == me, (seen[:12], seen[-3:]))
            ok("U2b the page equals the store after the burst", same(dict(Q("window.__queue.todo"), items=page_list()), store_now()), "")

            # U4: a refused write puts the row back
            r4 = rows(); ctl["fail"] = "400"
            pg.locator(f".qt-cat[data-cat='{cat}'] .qt-todo[data-id='{r4[0]}'] [data-act='todo-move'][data-dir='1']").click()
            idle(); pg.wait_for_timeout(300)
            toast = Q("(() => { const t = document.querySelector('.qt-toast'); return t && !t.hidden ? t.textContent : ''; })()")
            ok("U4 a refused write (400) puts the row back where the store has it, with a message", rows() == r4 and stored(cat)[:len(r4)] == [x for x in stored(cat) if x in set(r4)][:len(r4)] and "refused" in toast, (rows()[:3], r4[:3], toast))

            # U5: a lost answer: the row goes back to what is saved after the re-read
            ctl["fail"] = "abort"
            pg.locator(f".qt-cat[data-cat='{cat}'] .qt-todo[data-id='{r4[0]}'] [data-act='todo-move'][data-dir='1']").click()
            pg.wait_for_timeout(2500); idle()
            ok("U5 a lost write: after the re-read the page shows what is saved (the move never reached the server)", rows() == r4 and [x for x in stored(cat) if x in set(r4)] == r4, (rows()[:3], r4[:3]))

            # U6: another tab writes first; this tab's move is redone on the fresh list
            other = store_now()
            oid = next(i["id"] for i in other["items"] if i["cat"] == cat and i["id"] not in r4[:2] and i["status"] != "done")
            api.call("/api/todo", {"version": other["version"], "op": "update", "id": oid, "note": "written by another tab"})
            pg.locator(f".qt-cat[data-cat='{cat}'] .qt-todo[data-id='{r4[0]}'] [data-act='todo-move'][data-dir='1']").click()
            idle(); pg.wait_for_timeout(300)
            now = store_now()
            mv = [x for x in [i["id"] for i in now["items"] if i["cat"] == cat] if x in set(r4)]
            ok("U6 another tab wrote first: the move is redone on the fresh list; the store has both, and so does the page",
               mv[:2] == [r4[1], r4[0]] and next(i for i in now["items"] if i["id"] == oid)["note"] == "written by another tab"
               and same(dict(Q("window.__queue.todo"), items=page_list()), now), (mv[:3], r4[:3]))

            # U7: a category with its arrow, and a country row with its arrow, both at once
            ctl["delay"] = 1.2
            vis = Q("[...document.querySelectorAll('[data-list=\"cats\"] > .qt-cat')].map(c => c.dataset.cat)")
            pg.locator(f".qt-cat[data-cat='{vis[0]}'] [data-act='cat-move'][data-dir='1']").first.click()
            pg.wait_for_timeout(250)
            vis2 = Q("[...document.querySelectorAll('[data-list=\"cats\"] > .qt-cat')].map(c => c.dataset.cat)")
            ok("U7 a category moved with its arrow moves at once (answer held 1.2 s)", vis2[:2] == [vis[1], vis[0]], (vis[:3], vis2[:3]))
            idle()
            ok("U7b the category order is saved", [c["id"] for c in store_now()["categories"] if c["id"] in set(vis)][:2] == [vis[1], vis[0]], "")
            Q("(() => { const b = document.querySelector('.qt-cat[data-cat=\"rounds\"] [data-act=\"cat-toggle\"]'); if (b && !document.querySelector('.qt-cat[data-cat=\"rounds\"].open')) b.click(); })()")
            pg.wait_for_timeout(300)
            Q("document.querySelectorAll('.qt-cgsec.shut .qt-cgsecb').forEach(b => b.click())")
            pg.wait_for_timeout(300)
            parts = Q("[...document.querySelectorAll('.qt-cat[data-cat=\"rounds\"] .qt-cgs')].map(s => [s.dataset.part, [...s.querySelectorAll(':scope > .qt-cg')].map(g => g.dataset.cg)])")
            part, ks = next(((pt, k) for pt, k in parts if len([x for x in k if x != "_other"]) >= 2), (None, []))
            if part:
                pg.locator(f".qt-cgs[data-part='{part}'] .qt-cg[data-cg='{ks[1]}'] [data-act='cg-move'][data-dir='-1']").first.click()
                pg.wait_for_timeout(250)
                ks2 = Q(f"[...document.querySelectorAll('.qt-cgs[data-part=\"{part}\"] > .qt-cg')].map(g => g.dataset.cg)")
                ok("U7c a country row moved up with its arrow moves at once (answer held 1.2 s)", ks2[:2] == [ks[1], ks[0]], (ks[:3], ks2[:3]))
                idle()
                ok("U7d and the page equals the store", same(dict(Q("window.__queue.todo"), items=page_list()), store_now()), "")
            else:
                ok("U7c a part with two countries to move", False, parts)
            ctl["delay"] = 0

            # U10: a move's answer landing in the middle of the next drag (moves show at once now, so he can start that drag
            # before the answer is back): the redraw waits for the drop, and both moves are saved
            Q(f"(() => {{ const b = document.querySelector('.qt-cat[data-cat=\"{cat}\"] [data-act=\"cat-toggle\"]'); if (b && !document.querySelector('.qt-cat[data-cat=\"{cat}\"].open')) b.click(); }})()")
            pg.wait_for_timeout(300)
            ra = rows()
            Q(f"document.querySelector('.qt-cat[data-cat=\"{cat}\"] .qt-todo[data-id=\"{ra[2]}\"]').scrollIntoView({{block: 'center'}})")
            pg.wait_for_timeout(150)
            ctl["delay"] = 1.0
            pg.locator(f".qt-cat[data-cat='{cat}'] .qt-todo[data-id='{ra[0]}'] [data-act='todo-move'][data-dir='1']").click()   # A goes below B
            pg.wait_for_timeout(80)
            src = pg.locator(f".qt-cat[data-cat='{cat}'] .qt-todo[data-id='{ra[4]}'] .qt-grip").bounding_box()
            dst = pg.locator(f".qt-cat[data-cat='{cat}'] .qt-todo[data-id='{ra[2]}']").bounding_box()
            pg.mouse.move(src["x"] + src["width"] / 2, src["y"] + src["height"] / 2); pg.mouse.down()
            pg.mouse.move(src["x"] + src["width"] / 2, src["y"] - 10, steps=3); pg.mouse.move(dst["x"] + 30, dst["y"] + 3, steps=6)
            held = Q("!!window.__queue.drag")
            pg.wait_for_timeout(1500)                   # the first move's answer lands while the drag is held
            dst = pg.locator(f".qt-cat[data-cat='{cat}'] .qt-todo[data-id='{ra[2]}']").bounding_box()
            pg.mouse.move(dst["x"] + 30, dst["y"] + 2, steps=2); pg.mouse.up()
            ctl["delay"] = 0
            idle(); pg.wait_for_timeout(300)
            want = [ra[1], ra[0], ra[4], ra[2], ra[3]] + ra[5:]
            got_page, got_store = rows(), [x for x in stored(cat) if x in set(ra)]
            ok("U10 a move's answer landing mid-drag does not cost the drop: both moves are on the page and saved",
               held and got_page[:6] == want[:6] and got_store[:6] == want[:6], (held, got_page[:6], got_store[:6], want[:6]))

            # U8: the quiet refresh reads the full list 30 s after the last read
            log.clear()
            Q("window.__queue.loadedAt = Date.now() - 31000; document.activeElement && document.activeElement.blur && document.activeElement.blur()")
            pg.wait_for_timeout(11500)
            gets = [x for x in log if x[0] == "GET"]
            ok("U8 the quiet refresh reads the full list once the last read is 30 s old", len(gets) >= 1 and gets[0][3] > 100000, [(m, s) for m, _u, _d, s in log])
            ok("U9 no script errors", not errs, errs[:3])
            b.close()
finally:
    srv.kill()
    ok("REAL the real store and queue file are byte-identical (never written)", REAL_TODO.read_bytes() == real_todo_before and REAL_MD.read_bytes() == real_md_before, "")
    shutil.rmtree(SCRATCH, ignore_errors=True)

n_fail = sum(1 for _n, c, _i in checks if not c)
print(f"\n{len(checks) - n_fail}/{len(checks)} passed")
sys.exit(1 if n_fail else 0)

"""The Queue tab's board and the categories and statuses it shares with the editor's Open page (queue.js renderBoard,
tools/queue_tab.py /api/plan; Kevin, 2026-12-17: "can you mock up a similar design for the queue tab? Tunisia should be
only working on now, Turkey & Greece up next then everything else is later with a see more button to hide the rest and
keep the design minimal", "let me be able to set category and article status by clicking pill + drop down menu (draft,
in progress, finished, live)", "set same categories for open page, they should match when I change them", "build queue
page").

Scratch only: a temp QUEUE_TAB_DIR (away_queue.md, kevin_todo.json, plan.json) and a fake redline folder, served by the
standalone `python tools/queue_tab.py --serve <port>`; /api/articles (the photo server's) is answered by the test. The
editor is opened from disk with window.QUEUE_API pointed at the scratch server. Nothing real is read or written.

  P1  GET /api/plan with no file: the seed (Tunisia now, Türkiye and Greece next), the three categories, the four statuses
  P2  POST sets a country's category and an article's status; status null clears it; the file holds only what was set
  P3  a bad category, a bad status, a path with .., or neither field: 400, nothing written
  B1  the board is the default: Working on now = Tunisia, Up next = Greece and Türkiye, Later shows four and
      "See more · 3 countries"; Tunisia's drawer is open
  B2  See more shows the rest, See less hides them again (the open one stays shown)
  B3  the category pill is a menu: Greece -> Later moves it in the rail and writes plan.json; the focus stays on the menu
  B4  the status pill is a menu: a change writes plan.json and survives a reload; the default reads off the folder
  B5  the Open page's event (tb-plan) redraws the board; the board's own change sends one
  B6  My to-dos holds the items with no country, Someday the roadmap, Claude's queue the md's items, Push its section
  B7  Classic view and back, remembered across a reload
  B8  393 px: no sideways scroll; no script errors

    python tools/test_queue_board.py
"""
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:600]), flush=True)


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


SCRATCH = pathlib.Path(tempfile.mkdtemp(prefix="queue_board_"))
RL = SCRATCH / "redline"
PLAN = SCRATCH / "plan.json"
assert not str(SCRATCH.resolve()).startswith(str(ROOT.resolve())), "not a scratch folder"

LATER = ["albania", "argentina", "australia", "belgium", "brazil", "chile", "colombia"]


def item(iid, cat, country=None, title=None):
    it = {"id": iid, "cat": cat, "kind": "todo", "title": title or iid, "status": "new"}
    if country:
        it["links"] = {"editor": f"Drafts/Upcoming/{country}/page-{iid}.html"}
    return it


def art(country, name, status="draft", folder="Upcoming", **kw):
    rel = f"{country}/{name}.html" if status == "live" else f"Drafts/{folder}/{country}/{name}.html"
    return dict({"rel": rel, "title": f"{country} {name}", "country": country, "kind": "guide", "status": status, "flag": "",
                 "round": None, "comments": 0, "shadow": 0, "words": 100, "modified": 0, "opened": 0}, **kw)


ARTICLES = [art("tunisia", "djerba", round={"slug": "dj-r1", "changes": 4, "title": "r1"}, shadow=2, comments=3),
            art("tunisia", "sousse"), art("greece", "athens", status="live"), art("greece", "naxos", folder="Full Articles")]


def post(port, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/plan", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main():
    RL.mkdir()
    (RL / "_comments").mkdir()
    (SCRATCH / "away_queue.md").write_text("# Away queue: test\n\n## Queue (in order)\n- [ ] **One for Claude.** Something.\n", encoding="utf-8")
    items = [item("tn1", "rounds", "tunisia"), item("tn2", "rounds", "tunisia"), item("gr1", "rounds", "greece"), item("tr1", "rounds", "turkiye"),
             item("mine1", "mine", title="Buy a new lens"), item("road1", "roadmap", title="Someday: a newsletter")]
    items += [item("l-" + c, "rounds", c) for c in LATER]
    (SCRATCH / "kevin_todo.json").write_text(json.dumps({"categories": [{"id": "rounds", "name": "Review"}, {"id": "mine", "name": "My own to-dos"},
                                                                        {"id": "roadmap", "name": "Someday (roadmap and social)"}], "items": items}, indent=1), encoding="utf-8")
    port = free_port()
    env = dict(os.environ, QUEUE_TAB_DIR=str(SCRATCH), QUEUE_TAB_REDLINE=str(RL), PYTHONIOENCODING="utf-8")
    env.pop("QUEUE_TAB_STATE", None)
    srv = subprocess.Popen([sys.executable, str(ROOT / "tools" / "queue_tab.py"), "--serve", str(port)], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000 if sys.platform == "win32" else 0)
    try:
        if not wait_port(port):
            ok("the scratch queue server started", False)
            return 1
        # ---- the store
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/plan", timeout=10) as r:
            j = json.loads(r.read())
        ok("P1 the seed: Tunisia now, Türkiye and Greece next", j.get("countries") == {"tunisia": "now", "turkiye": "next", "greece": "next"}, j)
        ok("P1 the categories and the four statuses", [c[0] for c in j.get("cats", [])] == ["now", "next", "later"]
           and j.get("statuses") == ["draft", "in progress", "finished", "live"], j)
        ok("P1 nothing is written by a read", not PLAN.exists())
        st, j = post(port, {"country": "chile", "cat": "next"})
        ok("P2 a country's category is set", st == 200 and j["countries"].get("chile") == "next" and j["countries"].get("tunisia") == "now", (st, j))
        st, j = post(port, {"rel": "Drafts/Upcoming/tunisia/sousse.html", "status": "finished"})
        ok("P2 an article's status is set", st == 200 and j["articles"] == {"Drafts/Upcoming/tunisia/sousse.html": "finished"}, (st, j))
        st, j = post(port, {"rel": "Drafts/Upcoming/tunisia/sousse.html", "status": None})
        ok("P2 status null takes it back to the folder's default", st == 200 and j["articles"] == {}, (st, j))
        saved = json.loads(PLAN.read_text(encoding="utf-8"))
        ok("P2 the file holds the categories and the statuses set", saved == {"countries": {"tunisia": "now", "turkiye": "next", "greece": "next", "chile": "next"}, "articles": {}}, saved)
        before = PLAN.read_bytes()
        bad = [post(port, {"country": "chile", "cat": "soon"})[0], post(port, {"rel": "Drafts/x.html", "status": "done"})[0],
               post(port, {"rel": "../secret.html", "status": "live"})[0], post(port, {"country": "Chile!", "cat": "now"})[0], post(port, {})[0]]
        ok("P3 bad values are refused with 400", bad == [400] * 5, bad)
        ok("P3 nothing written by a refusal", PLAN.read_bytes() == before)
        post(port, {"country": "chile", "cat": "later"})

        # ---- the board
        with sync_playwright() as p:
            b = p.chromium.launch()
            ctx = b.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
            ctx.add_init_script(f"window.QUEUE_API = 'http://127.0.0.1:{port}'; try {{ if (!sessionStorage.getItem('qt-test')) {{ localStorage.clear(); sessionStorage.setItem('qt-test', '1'); }} localStorage.setItem('editorAutosave', 'off'); }} catch (e) {{}}")
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)[:200]) if "loadAlbums" not in str(getattr(e, "stack", "")) else None)
            pg.route("http://127.0.0.1:5003/**", lambda r: r.fulfill(status=200, json={}, headers={"Access-Control-Allow-Origin": "*"}))
            pg.route(f"http://127.0.0.1:{port}/api/articles", lambda r: r.fulfill(status=200, json={"articles": ARTICLES}, headers={"Access-Control-Allow-Origin": "*"}))

            def open_tab():
                pg.goto((ROOT / "editor.html").as_uri())
                pg.wait_for_timeout(600)
                pg.evaluate("showView('queue')")
                pg.wait_for_selector(".qd-board .qd-ri.on", timeout=20000)
                pg.wait_for_function("() => window.__queue && window.__queue.arts", timeout=20000)
                pg.wait_for_timeout(600)

            def rail():
                return pg.evaluate("""() => { const out = {}; let h = '';
                  for (const e of document.querySelectorAll('.qd-rail > *')) {
                    if (e.classList.contains('qd-rh')) { h = e.textContent; out[h] = []; }
                    else if (e.classList.contains('qd-ri') && e.offsetParent) out[h].push(e.dataset.sel);
                    else if (e.classList.contains('qd-more')) out[h].push('[' + e.textContent + ']'); }
                  return out; }""")

            def pick(sel):
                loc = pg.locator(f'.qd-ri[data-sel="{sel}"]')
                if not loc.is_visible():
                    print("  (rail before the click on " + sel + ": " + json.dumps(rail()) + ")", flush=True)
                loc.click(timeout=5000)

            open_tab()
            r = rail()
            ok("B1 the board is the default view", pg.locator(".qt-cols").count() == 0 and pg.locator(".qd-board").count() == 1)
            ok("B1 Working on now holds Tunisia alone", r.get("Working on now") == ["tunisia"], r)
            ok("B1 Up next holds Greece and Türkiye", sorted(r.get("Up next", [])) == ["greece", "turkiye"], r)
            ok("B1 Later shows four, then See more · 3 countries", len(r.get("Later", [])) == 5 and r["Later"][-1] == "[See more · 3 countries]", r)
            ok("B1 the Türkiye row is named with its ü", "Türkiye" in pg.inner_text(".qd-rail"))
            ok("B1 Tunisia's drawer is open, with its articles and its to-dos",
               pg.locator('.qd-ri.on[data-sel="tunisia"]').count() == 1 and pg.locator(".qd-banin h2").inner_text() == "Tunisia"
               and pg.locator(".qd-art").count() == 2 and pg.locator('.qt-todo[data-id="tn1"]').count() == 1, pg.inner_text(".qd-panel")[:300])
            ok("B1 the round pill, and ONE pill for Shadow's questions and the comments (2 + 3)", "Round · 4 changes" in pg.inner_text(".qd-arts")
               and "5 comments" in pg.inner_text(".qd-arts") and "Shadow" not in pg.inner_text(".qd-arts")
               and pg.get_attribute('.qd-art .qd-pill.sq', 'title') == "2 Shadow questions and 3 comments", pg.inner_text(".qd-arts"))

            pg.click(".qd-more"); pg.wait_for_timeout(250)
            r = rail()
            ok("B2 See more shows all seven, and says See less", len(r.get("Later", [])) == 8 and r["Later"][-1] == "[See less]", r)
            pg.click('.qd-ri[data-sel="colombia"]'); pg.wait_for_timeout(250)
            pg.click(".qd-more"); pg.wait_for_timeout(250)
            r = rail()
            ok("B2 See less hides the rest, but the open one stays", "colombia" in r.get("Later", []) and len(r["Later"]) == 6, r)

            pick("greece"); pg.wait_for_timeout(300)
            ok("B4 the statuses default off the folder (live, Full Articles = finished)",
               pg.eval_on_selector('#qd-st-greece_athens_html', "s => s.value") == "live"
               and pg.eval_on_selector('#qd-st-Drafts_Full_Articles_greece_naxos_html', "s => s.value") == "finished")
            sent = pg.evaluate("() => { window.__sent = []; window.addEventListener('tb-plan', e => window.__sent.push(e.detail)); return true; }")
            pg.focus("#qd-cat-greece"); pg.select_option("#qd-cat-greece", "later"); pg.wait_for_timeout(900)
            r = rail()
            ok("B3 Greece -> Later moves it in the rail", "greece" in r.get("Later", []) and "greece" not in r.get("Up next", []), r)
            ok("B3 plan.json says greece: later", json.loads(PLAN.read_text(encoding="utf-8"))["countries"].get("greece") == "later")
            ok("B3 the focus stays on the menu", pg.evaluate("document.activeElement && document.activeElement.id") == "qd-cat-greece",
               pg.evaluate("document.activeElement && document.activeElement.id"))
            ev = pg.evaluate("window.__sent")
            ok("B5 the board's change is sent to the Open page (tb-plan)", sent and len(ev) == 1 and ev[0].get("from") == "queue" and ev[0]["countries"].get("greece") == "later", ev)
            pg.select_option("#qd-st-Drafts_Full_Articles_greece_naxos_html", "in progress"); pg.wait_for_timeout(900)
            ok("B4 a status change writes plan.json", json.loads(PLAN.read_text(encoding="utf-8"))["articles"] == {"Drafts/Full Articles/greece/naxos.html": "in progress"})
            ok("B4 the pill takes the status's color", "s-in-progress" in pg.eval_on_selector("#qd-st-Drafts_Full_Articles_greece_naxos_html", "s => s.className"))

            pg.evaluate("""() => window.dispatchEvent(new CustomEvent('tb-plan', { detail: { ok: true, from: 'start',
                countries: { tunisia: 'now', turkiye: 'next', greece: 'later', albania: 'now' }, articles: {} } }))""")
            pg.wait_for_timeout(300)
            r = rail()
            ok("B5 the Open page's change redraws the board", sorted(r.get("Working on now", [])) == ["albania", "tunisia"], r)
            post(port, {"country": "albania", "cat": "now"})

            open_tab()
            pick("greece"); pg.wait_for_timeout(300)
            ok("B4 the status survives a reload", pg.eval_on_selector("#qd-st-Drafts_Full_Articles_greece_naxos_html", "s => s.value") == "in progress")
            r = rail()
            ok("B4 so does the category (and the drawer that was open)", "greece" in r.get("Later", []) and "albania" in r.get("Working on now", [])
               and pg.locator('.qd-ri.on[data-sel="greece"]').count() == 1, r)

            pg.click('.qd-ri[data-sel="mine"]'); pg.wait_for_timeout(300)
            ok("B6 My to-dos: the item with no country, not the reviews", pg.locator('.qd-panel .qt-todo[data-id="mine1"]').count() == 1
               and pg.locator('.qd-panel .qt-todo[data-id="tn1"]').count() == 0 and pg.locator('.qd-panel .qt-todo[data-id="road1"]').count() == 0)
            pg.click('.qd-ri[data-sel="someday"]'); pg.wait_for_timeout(300)
            ok("B6 Someday: the roadmap", pg.locator('.qd-panel .qt-todo[data-id="road1"]').count() == 1 and pg.locator('.qd-panel .qt-todo').count() == 1)
            pg.click('.qd-ri[data-sel="claude"]'); pg.wait_for_timeout(300)
            ok("B6 Claude's queue: the md's item", "One for Claude" in pg.inner_text(".qd-panel") and pg.locator(".qd-panel .qt-item").count() == 1)
            pg.click('.qd-ri[data-sel="push"]'); pg.wait_for_timeout(300)
            ok("B6 Push and checks: the push section, and with no package a note that says so", pg.locator(".qd-panel #qt-push").count() == 1
               and pg.locator(".qd-panel .qd-pnone").is_visible() and "No push package" in pg.inner_text(".qd-panel"), pg.inner_text(".qd-panel")[:200])
            pg.click('.qd-ri[data-sel="tunisia"]'); pg.wait_for_timeout(300)
            pg.click('.qt-todo[data-id="tn1"] input[data-act="todo-toggle"]'); pg.wait_for_timeout(900)
            done = [x for x in json.loads((SCRATCH / "kevin_todo.json").read_text(encoding="utf-8"))["items"] if x["id"] == "tn1"][0]
            ok("B6 a to-do in a country's drawer still works (ticked done)", done["status"] == "done", done)

            pg.click('.qt-gear'); pg.click('[data-act="qd-layout"][data-to="classic"]'); pg.wait_for_timeout(300)
            ok("B7 Classic view: the two columns", pg.locator(".qt-cols").count() == 1 and pg.locator(".qd-board").count() == 0)
            pg.reload(); pg.wait_for_timeout(600); pg.evaluate("showView('queue')"); pg.wait_for_selector(".qt-cols", timeout=20000)
            ok("B7 remembered across a reload", pg.locator(".qd-board").count() == 0)
            pg.click('.qt-gear'); pg.click('[data-act="qd-layout"][data-to="board"]'); pg.wait_for_timeout(300)
            ok("B7 and back to the board", pg.locator(".qd-board").count() == 1)

            pg.set_viewport_size({"width": 393, "height": 850}); pg.wait_for_timeout(400)
            sw = pg.evaluate("() => { const r = document.getElementById('queue-root'); return [r.scrollWidth, r.clientWidth]; }")
            ok("B8 393 px: no sideways scroll", sw[0] <= sw[1] + 1, sw)
            pg.screenshot(path=str(SCRATCH / "board-phone.png"), full_page=False)
            ok("B8 no script errors", not errs, errs[:3])
            b.close()
    finally:
        srv.kill()
        srv.wait(timeout=10)
    bad = [c for c in checks if not c[1]]
    print(f"\n{len(checks) - len(bad)}/{len(checks)} passed  (scratch: {SCRATCH})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

"""The Open page and the Queue tab follow Kevin's writing order, and the field notes have a group of their own (Kevin,
2026-12-25: "can you reorder the open page in the editor to match this? keep the field notes pages separate").

The order lives in _state/queue/order.json beside plan.json ({countries: [...], field_notes: [...]}, rank order), served
with the plan by /api/plan (tools/queue_tab.py load_order). Scratch only: the editor and its tools are copied to a temp
folder with a made-up Drafts tree, and the photo server runs there (PHOTO_EDITOR_NO_WORKER=1, BLOG_STATE=drafts), so
nothing real is read or written. The pages' times are set the opposite way to the rank, so a recency sort would fail.

  O1  GET /api/plan with no order.json: an empty order; with one: its lists, bad keys and repeats dropped
  O2  a POST answers the order too, and plan.json still holds only countries and articles
  R1  Up next follows the rank (Greece, Tanzania, Mexico, Denmark), not the most recent
  R2  Later: the ranked ones first (Chile, Georgia), then the unranked by recency (Bosnia, then Albania)
  R3  Field notes is a group of its own, after Later and before Completed: Nicaragua, Japan, Italy (rank), then Cuba
      (field notes only, unranked: by name)
  R4  a country with field notes AND other drafts (New Zealand) stays in its category
  R5  without order.json the page sorts by recency again, and the field-notes-only countries still have their group
  Q1  the Queue tab's Up next follows the same rank
  R6  no page errors

    python tools/test_open_order.py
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

sys.stdout.reconfigure(encoding="utf-8")
SRC = pathlib.Path(__file__).resolve().parent.parent
checks = []

ORDER = {"countries": ["tunisia", "greece", "tanzania", "mexico", "denmark", "chile", "georgia", "Bad Key!", "chile"],
         "field_notes": ["nicaragua", "japan", "italy"]}


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:600]), flush=True)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait_http(url, t=60):
    end = time.time() + t
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=2):
                return True
        except Exception:
            time.sleep(0.3)
    return False


def page(title):
    return (f"<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\"><title>{title}</title></head><body>\n"
            f"<section class=\"article-hero\"><h1>{title}</h1></section>\n<div class=\"article-body\">\n"
            "<p>A paragraph of text for the test page, long enough to be a real paragraph.</p>\n</div>\n</body></html>\n")


def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=20) as r:
        return json.loads(r.read())


def post(port, path, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


# rel, and its age rank: 0 is the newest. Every ranked country is OLDER than the ones below it in the rank
PAGES = [
    ("Drafts/Upcoming/tunisia/sousse.html", 30),
    ("Drafts/Full Articles/greece/naxos.html", 29),
    ("Drafts/Upcoming/tanzania/zanzibar.html", 28),
    ("Drafts/Upcoming/mexico/oaxaca.html", 27),
    ("Drafts/Upcoming/denmark/copenhagen.html", 26),
    ("Drafts/Upcoming/chile/santiago.html", 25),
    ("Drafts/Upcoming/georgia/tbilisi.html", 24),
    ("Drafts/Upcoming/albania/tirana.html", 23),          # unranked, older
    ("Drafts/Upcoming/bosnia/sarajevo.html", 22),         # unranked, newer
    ("Drafts/Upcoming/new-zealand/auckland.html", 2),     # field notes AND a guide: stays in Later
    ("Drafts/Field Notes/new-zealand/field-notes.html", 1),
    ("Drafts/Upcoming/nicaragua/field-notes.html", 12),   # field notes only, in Upcoming
    ("Drafts/Field Notes/japan/field-notes.html", 11),
    ("Drafts/Field Notes/italy/field-notes.html", 3),     # the newest field notes, ranked last of the three
    ("Drafts/Field Notes/cuba/field-notes.html", 0),      # field notes only, unranked
]


def build(root):
    for f in SRC.iterdir():
        if f.is_file() and f.suffix in (".html", ".js", ".css", ".json", ".ico"):
            shutil.copy2(f, root / f.name)
    for d in ("tools", "assets", "fonts"):
        if (SRC / d).is_dir():
            shutil.copytree(SRC / d, root / d, ignore=shutil.ignore_patterns("__pycache__", ".tmp"))
    for f in root.glob("*.html"):
        if f.name not in ("editor.html", "index.html"):
            f.unlink()
    (root / "index.html").write_text(page("Home"), encoding="utf-8")
    now = time.time()
    for rel, age in PAGES:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(page(p.parent.name.title() + " " + p.stem), encoding="utf-8")
        os.utime(p, (now - 3600 * (age + 1), now - 3600 * (age + 1)))
    (root / "Drafts" / "_state" / "queue").mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(SRC / "tools")); import state_paths
    (root / "Drafts" / "_state" / "STATE_ROOT.json").write_text(json.dumps({"by": "test_open_order.py", "layout": state_paths.LAYOUT}), encoding="utf-8")
    # the Queue tab needs its two stores; one item for Denmark so a count sort would put it first
    (root / "Drafts" / "_state" / "queue" / "away_queue.md").write_text("# Away queue: test\n\n## Queue (in order)\n- [ ] **One for Claude.** Something.\n", encoding="utf-8")
    (root / "Drafts" / "_state" / "queue" / "kevin_todo.json").write_text(json.dumps({"categories": [{"id": "rounds", "name": "Review"}], "items": [
        {"id": "dk1", "cat": "rounds", "kind": "todo", "title": "Copenhagen round", "status": "new", "links": {"editor": "Drafts/Upcoming/denmark/copenhagen.html"}}]}, indent=1), encoding="utf-8")
    (root / "Drafts" / "_state" / "queue" / "plan.json").write_text(json.dumps(
        {"countries": {"tunisia": "now", "greece": "next", "tanzania": "next", "mexico": "next", "denmark": "next"}, "articles": {}}), encoding="utf-8")


def main():
    scratch = pathlib.Path(tempfile.mkdtemp(prefix="open_order_"))
    root = scratch / "site"; root.mkdir()
    assert not str(root.resolve()).startswith(str(SRC.resolve())), "not a scratch folder"
    build(root)
    qd = root / "Drafts" / "_state" / "queue"
    port = free_port()
    env = dict(os.environ, BLOG_STATE="drafts", PHOTO_EDITOR_PORT=str(port), PHOTO_EDITOR_NO_WORKER="1", PYTHONIOENCODING="utf-8")
    for k in ("QUEUE_TAB_DIR", "QUEUE_TAB_STATE", "QUEUE_TAB_REDLINE"):
        env.pop(k, None)
    log = open(scratch / "server.log", "w")
    srv = subprocess.Popen([sys.executable, str(root / "tools" / "photo_editor.py")], cwd=str(root), env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        if not wait_http(f"http://127.0.0.1:{port}/api/articles"):
            ok("the scratch photo server started", False, (scratch / "server.log").read_text()[-800:])
            return
        j = get(port, "/api/plan")
        ok("O1 no order.json: an empty order", j.get("order") == {"countries": [], "field_notes": []}, j.get("order"))
        (qd / "order.json").write_text(json.dumps(ORDER), encoding="utf-8")
        j = get(port, "/api/plan")
        ok("O1 with order.json: its lists, a bad key and a repeat dropped",
           j.get("order") == {"countries": ["tunisia", "greece", "tanzania", "mexico", "denmark", "chile", "georgia"],
                              "field_notes": ["nicaragua", "japan", "italy"]}, j.get("order"))
        st, j = post(port, "/api/plan", {"country": "chile", "cat": "later"})
        saved = json.loads((qd / "plan.json").read_text(encoding="utf-8"))
        ok("O2 a POST answers the order too", st == 200 and j.get("order", {}).get("field_notes") == ["nicaragua", "japan", "italy"], (st, j))
        ok("O2 plan.json still holds only countries and articles", sorted(saved) == ["articles", "countries"], saved)

        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(viewport={"width": 1400, "height": 1100})
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
            pg.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")

            def load():
                pg.goto(f"http://127.0.0.1:{port}/editor/")
                pg.wait_for_selector(".st-rl .st-ci[data-drawer]", timeout=40000); pg.wait_for_timeout(1500)
                for m in pg.locator('.st-more[data-g="later"]').all():
                    if m.is_visible() and m.get_attribute("aria-expanded") != "true":
                        m.click(); pg.wait_for_timeout(200)

            groups = lambda: pg.eval_on_selector_all(".st-rl .st-cg", "gs => gs.map(g => g.dataset.g)")
            vis = lambda g: pg.eval_on_selector_all(f'.st-cg[data-g="{g}"] .st-ci', "xs => xs.filter(x => !x.hidden).map(x => x.dataset.drawer)")
            load()
            ok("R1 Up next follows the rank, not the most recent", vis("next") == ["greece", "tanzania", "mexico", "denmark"], vis("next"))
            ok("R2 Later: the ranked first, then the unranked by recency", vis("later") == ["chile", "georgia", "new-zealand", "bosnia", "albania"], vis("later"))
            ok("R3 Field notes holds the field-notes-only countries: ranked, then by name", vis("fn") == ["nicaragua", "japan", "italy", "cuba"], vis("fn"))
            gs = groups()
            ok("R3 ...after Later, before the live and completed groups", "fn" in gs and gs.index("fn") == gs.index("later") + 1, gs)
            ok("R3 ...under its own heading", pg.inner_text('.st-cg[data-g="fn"] .st-cgh').strip() == "Field notes")
            ok("R4 New Zealand (field notes and a guide) stays in Later", "new-zealand" in vis("later") and "new-zealand" not in vis("fn"))

            # the Queue tab: its Up next in the same rank
            pg.evaluate("showView('queue')")
            try:
                pg.wait_for_selector(".qd-board .qd-ri", timeout=20000)
            except Exception:
                print("DEBUG", pg.evaluate("() => (document.querySelector('#view-queue, .qt-wrap, [data-view=queue]') || document.body).innerText.slice(0, 1500)"))
                raise
            pg.wait_for_timeout(1200)
            qn = pg.evaluate("""() => { let h = '', out = [];
              for (const e of document.querySelectorAll('.qd-rail > *')) {
                if (e.classList.contains('qd-rh')) h = e.textContent;
                else if (h === 'Up next' && e.classList.contains('qd-ri')) out.push(e.dataset.sel); }
              return out; }""")
            ok("Q1 the Queue tab's Up next follows the same rank", qn == ["greece", "tanzania", "mexico", "denmark"], qn)

            (qd / "order.json").unlink()
            pg.close()
            ctx2 = b.new_context(viewport={"width": 1400, "height": 1100}, device_scale_factor=1)
            ctx2.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
            pg = ctx2.new_page()
            pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
            load()
            ok("R5 no order: Up next by recency again", vis("next") == ["denmark", "mexico", "tanzania", "greece"], vis("next"))
            ok("R5 ...and the field-notes-only countries keep their group (by name)", vis("fn") == ["cuba", "italy", "japan", "nicaragua"], vis("fn"))
            ok("R6 no page errors", not errs, errs)
            b.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
        log.close()
        shutil.rmtree(scratch, ignore_errors=True)
    n = sum(1 for c in checks if c[1])
    print(f"\n{n}/{len(checks)} passed")
    sys.exit(0 if n == len(checks) else 1)


if __name__ == "__main__":
    main()

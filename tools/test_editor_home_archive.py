"""The editor's way home, its Archive option, the Archived drawer and the Completed group (Kevin, 2026-12-24):

  "clicking the logo in the upper left hand corner should bring me back to the home page and save the changes of the
   page I am working on so I can navigate between pages as I work"
  "Can we archive the star wars article and add a section under 'other pages' for archived articles? Add icons for the
   media kit and site map. The drop downs for the article statuses should have an Archive option"
  "Let's add a section for completed countries on the home page"
  "for article status, only sahara should be in progress. Everything else that isn't live or finished should be a draft"

Scratch only: the editor and its tools are copied to a temp folder with a made-up Drafts tree, and the photo server runs
there (PHOTO_EDITOR_NO_WORKER=1, BLOG_STATE=drafts), so nothing real is read or written.

  A1  /api/articles lists the archived pages apart (`archived`), with their folder (a dated one as it is) and country
  A2  POST /api/archive (the move itself is H5): a live page, a page that
      is already in the archive, a path with .. : refused, nothing moved
  A3  the same name with {"replace": true} (Archive again, stress test 2026-12-25 part 2): moved, the older copy kept
  H1  the rail: Completed holds the country with live pages and no Upcoming / Full Articles left, folded shut ("Show")
  H2  Other pages: Media kit and Site map drawn with icons, then Archived (icon, count)
  H3  an Upcoming page nobody set reads Draft; a Full Articles one Finished
  H4  a draft's status menu ends with Archive…; a live page's has none
  H5  Archive… asks, moves the file and opens the Archived drawer with it
  H6  an archived page opens read-only: typing does nothing, Save is off, Ctrl+S writes nothing, a gray note says so
  H7  the logo from an open article saves it with the normal save and shows the start screen; no page errors

    python tools/test_editor_home_archive.py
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


def page(title, body="<p>A paragraph of text for the test page, long enough to be a real paragraph.</p>"):
    return (f"<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\"><title>{title}</title></head><body>\n"
            f"<section class=\"article-hero\"><h1>{title}</h1></section>\n<div class=\"article-body\">\n{body}\n</div>\n</body></html>\n")


def post(port, path, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def build(root):
    """the editor, its siblings and its tools, then a made-up site and Drafts tree"""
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
    w = lambda rel, t: ((root / rel).parent.mkdir(parents=True, exist_ok=True), (root / rel).write_text(page(t), encoding="utf-8"))
    w("armenia/index.html", "Armenia"); w("armenia/yerevan.html", "Yerevan")                       # live, nothing left: Completed
    w("greece/athens.html", "Athens"); w("Drafts/Full Articles/greece/naxos.html", "Naxos")        # live + a waiting set: not
    w("Drafts/Upcoming/tunisia/sousse.html", "Sousse"); w("Drafts/Upcoming/tunisia/bizerte.html", "Bizerte")
    w("Drafts/Upcoming/tunisia/star-wars.html", "Star Wars")
    w("Drafts/.Archive/tunisia-2026-11-21/djerba.html", "Old Djerba"); w("Drafts/.Archive/serbia/field-notes.html", "Old Serbia")
    w("media-kit/index.html", "Media Kit"); w("site-map/index.html", "Site Map")
    (root / "Drafts" / "_state" / "queue").mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(SRC / "tools")); import state_paths
    (root / "Drafts" / "_state" / "STATE_ROOT.json").write_text(json.dumps({"by": "test_editor_home_archive.py", "layout": state_paths.LAYOUT}), encoding="utf-8")
    (root / "Drafts" / "_state" / "queue" / "plan.json").write_text(json.dumps(
        {"countries": {"tunisia": "now", "greece": "next"}, "articles": {"Drafts/Upcoming/tunisia/star-wars.html": "in progress"}}), encoding="utf-8")


def main():
    scratch = pathlib.Path(tempfile.mkdtemp(prefix="home_archive_"))
    root = scratch / "site"; root.mkdir()
    assert not str(root.resolve()).startswith(str(SRC.resolve())), "not a scratch folder"
    build(root)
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
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/articles", timeout=20) as r:
            d = json.loads(r.read())
        arch = {a["rel"]: a for a in d.get("archived", [])}
        ok("A1 the archived pages are listed apart, with folder and country",
           set(arch) == {"Drafts/.Archive/tunisia-2026-11-21/djerba.html", "Drafts/.Archive/serbia/field-notes.html"}
           and arch["Drafts/.Archive/tunisia-2026-11-21/djerba.html"]["folder"] == "tunisia-2026-11-21"
           and arch["Drafts/.Archive/tunisia-2026-11-21/djerba.html"]["country"] == "tunisia"
           and not any(a["rel"].startswith("Drafts/.Archive/") for a in d["articles"]), d.get("archived"))
        st, j = post(port, "/api/archive", {"rel": "greece/athens.html"})
        ok("A2 a live page is refused", st == 400 and (root / "greece/athens.html").is_file(), (st, j))
        st, j = post(port, "/api/archive", {"rel": "Drafts/Upcoming/../Upcoming/tunisia/sousse.html"})
        ok("A2 a path with .. is refused", st == 400 and (root / "Drafts/Upcoming/tunisia/sousse.html").is_file(), (st, j))
        (root / "Drafts/.Archive/tunisia/bizerte.html").parent.mkdir(parents=True, exist_ok=True)
        (root / "Drafts/.Archive/tunisia/bizerte.html").write_text(page("Older Bizerte"), encoding="utf-8")
        st, j = post(port, "/api/archive", {"rel": "Drafts/Upcoming/tunisia/bizerte.html"})
        ok("A2 a name already in the archive is refused, nothing moved", st == 409 and (root / "Drafts/Upcoming/tunisia/bizerte.html").is_file()
           and "Older Bizerte" in (root / "Drafts/.Archive/tunisia/bizerte.html").read_text(encoding="utf-8"), (st, j))
        ok("A2 ...and the answer says so (exists), for the editor to ask", j.get("exists") is True, j)
        # archive again (stress test 2026-12-25 part 2, E4): with replace the draft takes the archive's place and the older
        # archived copy is kept under .tmp/editor_conflicts/, word for word
        bz = (root / "Drafts/Upcoming/tunisia/bizerte.html").read_text(encoding="utf-8")
        st, j = post(port, "/api/archive", {"rel": "Drafts/Upcoming/tunisia/bizerte.html", "replace": True})
        kept = sorted((root / ".tmp" / "editor_conflicts").glob("bizerte-*-archived-before.html")) if (root / ".tmp" / "editor_conflicts").is_dir() else []
        ok("A3 archive again with replace: moved, the older archived copy kept", st == 200 and j.get("ok")
           and not (root / "Drafts/Upcoming/tunisia/bizerte.html").exists()
           and (root / "Drafts/.Archive/tunisia/bizerte.html").read_text(encoding="utf-8") == bz
           and len(kept) == 1 and "Older Bizerte" in kept[0].read_text(encoding="utf-8"), (st, j, [k.name for k in kept]))
        # put Bizerte back where the rest of the test expects it
        (root / "Drafts/Upcoming/tunisia/bizerte.html").write_text(bz, encoding="utf-8")
        for k in kept:
            k.unlink()
        (root / "Drafts/.Archive/tunisia/bizerte.html").unlink(); (root / "Drafts/.Archive/tunisia").rmdir()

        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(viewport={"width": 1400, "height": 950})
            errs, dialogs = [], []
            pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
            pg.on("dialog", lambda dlg: (dialogs.append(dlg.message), dlg.accept()))
            pg.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
            pg.goto(f"http://127.0.0.1:{port}/editor/")
            pg.wait_for_selector(".st-rl .st-ci[data-drawer]", timeout=40000); pg.wait_for_timeout(1200)
            vis = lambda g: pg.eval_on_selector_all(f'.st-cg[data-g="{g}"] .st-ci', "xs => xs.filter(x => !x.hidden && x.offsetParent).map(x => x.dataset.drawer)")
            ok("H1 Completed is folded shut, with its Show button", vis("done") == [] and pg.locator('.st-more[data-g="done"]').is_visible()
               and pg.inner_text('.st-more[data-g="done"]').startswith("Show"), pg.inner_text(".st-rl"))
            pg.click('.st-more[data-g="done"]'); pg.wait_for_timeout(250)
            ok("H1 ...and holds Armenia alone (Greece still has a waiting set)", vis("done") == ["armenia"] and "greece" not in vis("done"), vis("done"))
            icons = pg.eval_on_selector_all(".st-cg[data-g=\"other\"] .st-ci", "xs => xs.map(x => x.dataset.drawer + ':' + !!x.querySelector('svg.st-cic'))")
            ok("H2 Other pages: Media kit, Site map and Archived, each with an icon", icons == ["media-kit:true", "site-map:true", "archived:true"], icons)
            ok("H2 Archived counts 2", pg.inner_text('.st-ci[data-drawer="archived"] .st-cn').strip() == "2")
            pg.click('.st-ci[data-drawer="tunisia"]'); pg.wait_for_timeout(300)
            val = lambda rel: pg.eval_on_selector(f'.st-panel select[data-key="{rel}"]', "s => s.value")
            ok("H3 an Upcoming page nobody set is a Draft; one he set keeps In progress",
               val("Drafts/Upcoming/tunisia/sousse.html") == "draft" and val("Drafts/Upcoming/tunisia/star-wars.html") == "in progress")
            opts = pg.eval_on_selector('.st-panel select[data-key="Drafts/Upcoming/tunisia/sousse.html"]', "s => [...s.options].map(o => o.value)")
            ok("H4 a draft's menu ends with Archive…", opts[-1] == "archive", opts)
            pg.click('.st-ci[data-drawer="greece"]'); pg.wait_for_timeout(300)
            ok("H3 a Full Articles page is Finished", val("Drafts/Full Articles/greece/naxos.html") == "finished")
            lo = pg.eval_on_selector('.st-panel select[data-key="greece/athens.html"]', "s => [...s.options].map(o => o.value)")
            ok("H4 a live page's menu has no Archive", "archive" not in lo, lo)
            pg.click('.st-ci[data-drawer="tunisia"]'); pg.wait_for_timeout(300)
            pg.select_option('.st-panel select[data-key="Drafts/Upcoming/tunisia/sousse.html"]', "archive"); pg.wait_for_timeout(2500)
            ok("H5 Archive… asks first", any(m.startswith('Archive "Sousse"?') for m in dialogs), dialogs)
            ok("H5 ...moves the file to Drafts/.Archive/tunisia/", not (root / "Drafts/Upcoming/tunisia/sousse.html").exists()
               and (root / "Drafts/.Archive/tunisia/sousse.html").is_file())
            ok("H5 ...and opens the Archived drawer with it", pg.eval_on_selector(".st-ci.on", "x => x.dataset.drawer") == "archived"
               and pg.locator('.st-panel .st-li[data-rel="Drafts/.Archive/tunisia/sousse.html"]').count() == 1)
            f = root / "Drafts/.Archive/tunisia/sousse.html"; before = f.read_bytes()
            pg.click('.st-panel .st-li[data-rel="Drafts/.Archive/tunisia/sousse.html"]')
            pg.wait_for_selector('#editor[contenteditable="true"]', timeout=30000); pg.wait_for_timeout(1200)
            pg.click("#editor .article-body p, #editor p"); pg.keyboard.type("XYZZY"); pg.keyboard.press("Control+s"); pg.wait_for_timeout(900)
            ok("H6 an archived page is read-only: nothing typed, Save off, nothing written, a note says so",
               "XYZZY" not in pg.inner_text("#editor") and pg.eval_on_selector("#btn-save", "b => b.disabled") and f.read_bytes() == before
               and "read-only" in (pg.text_content("#notice-archived") or ""))
            pg.click(".suite-mark"); pg.wait_for_timeout(3000); pg.wait_for_selector(".st-rl", timeout=30000)
            rel = "Drafts/Upcoming/tunisia/bizerte.html"
            pg.fill("#st-q", "bizerte"); pg.wait_for_timeout(500)
            pg.click(f'.st-row[data-rel="{rel}"]'); pg.wait_for_selector('#editor[contenteditable="true"]', timeout=30000); pg.wait_for_timeout(1500)
            ok("H6 the next article opens editable", pg.evaluate("() => window.__archivedOpen") is False and pg.locator("#notice-archived").count() == 0)
            pg.click("#editor .article-body p, #editor p"); pg.keyboard.press("End"); pg.keyboard.type(" HOMEWORD"); pg.wait_for_timeout(300)
            pg.click(".suite-mark"); pg.wait_for_timeout(4000); pg.wait_for_selector(".st-rl", timeout=30000)
            ok("H7 the logo saves the article and shows the start screen", "HOMEWORD" in (root / rel).read_text(encoding="utf-8")
               and pg.eval_on_selector("#empty-state", "e => e.style.display !== 'none'"))
            ok("H7 no page errors", not errs, errs)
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

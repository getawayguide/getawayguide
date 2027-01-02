"""Publishing a field-notes country from the Launch tab and the start screen (Kevin, 2027-01-02, in the cloud editor: "Fix
the editor first"). The Launch tab showed only "Check the page" for Nicaragua, whose only page is a field-notes draft, and the
start screen had no Publish either: the editor's Publish dialog (editor.html publishDialog) was reachable only from the Ctrl+O
Articles panel.

editor.html is opened from disk and every request to a local server is answered by a stub here, so no server is needed and
nothing on disk is read or written. No publish is ever sent for real: the stub answers the dry run and records the calls.

  P1  the Launch tab on a country whose only page is a field-notes draft: Publish… in the top bar and in the field notes'
      "At launch" card; a country with a live page or other drafts (a guide launch) and a live field-notes page: none
  P2  Publish… opens the Publish dialog for that country (name, code and continent filled in), its dry run posts
      /api/publish {slug, dry: true}, and Publish is enabled only after a clean dry run
  P3  a publish that landed (the dialog's tb-published event) makes the Launch tab read its country list again
  P4  the start screen: the country's drawer lists the field-notes draft with a Publish… button that opens the same dialog;
      a guide draft and a live field-notes page have none
  P5  the Ctrl+O Articles panel still has its Publish… badge on the draft (as before)

    python tools/test_launch_publish.py            (screenshots to .tmp/qa/launch_publish/)
"""
import json
import os
import pathlib
import re
import sys
import time

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
SHOTS = ROOT / ".tmp" / "qa" / "launch_publish"
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Access-Control-Allow-Methods": "*"}
checks = []

NI = "Drafts/Upcoming/nicaragua/field-notes.html"
COUNTRIES = [
    {"country": "nicaragua", "label": "Nicaragua", "flag": "ni",
     "articles": [{"rel": NI, "kind": "field-notes", "live": False, "title": "Nicaragua Travel Guide"}]},
    {"country": "slovenia", "label": "Slovenia", "flag": "si",
     "articles": [{"rel": "Drafts/Upcoming/slovenia/index.html", "kind": "country", "live": False, "title": "Slovenia"},
                  {"rel": "slovenia/field-notes.html", "kind": "field-notes", "live": True, "title": "Slovenia Field Notes"}]},
    {"country": "albania", "label": "Albania", "flag": "al",
     "articles": [{"rel": "albania/field-notes.html", "kind": "field-notes", "live": True, "title": "Albania Field Notes"}]},
]
ARTICLES = [
    {"rel": NI, "title": "Nicaragua Travel Guide", "country": "nicaragua", "kind": "field notes", "status": "draft", "words": 5787, "modified": 1767300000},
    {"rel": "Drafts/Upcoming/slovenia/index.html", "title": "Slovenia", "country": "slovenia", "kind": "country page", "status": "draft", "words": 900, "modified": 1767200000},
    {"rel": "slovenia/field-notes.html", "title": "Slovenia Field Notes", "country": "slovenia", "kind": "field notes", "status": "live", "words": 2500, "modified": 1767100000},
    {"rel": "albania/field-notes.html", "title": "Albania Field Notes", "country": "albania", "kind": "field notes", "status": "live", "words": 3000, "modified": 1767000000},
]
DEFS = {"claude": [], "kevin": [], "pass_text": {}}


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:500]), flush=True)


def main():
    SHOTS.mkdir(parents=True, exist_ok=True)
    calls = []

    def stub(route):
        req = route.request
        path = re.sub(r"^https?://[^/]+", "", req.url).split("?")[0]
        body = None
        if req.method == "POST":
            try:
                body = json.loads(req.post_data or "{}")
            except ValueError:
                body = None
        calls.append((req.method, path, body))
        if path == "/api/launch/checks":
            return route.fulfill(status=200, json=DEFS, headers=CORS)
        if path == "/api/launch/articles":
            return route.fulfill(status=200, json={"countries": COUNTRIES}, headers=CORS)
        if path.startswith("/api/launch/plan"):
            return route.fulfill(status=200, json={"ok": True, "field_notes": "keep"}, headers=CORS)
        if path.startswith("/api/launch/"):
            return route.fulfill(status=200, json={"ok": True, "results": {}, "hints": {}, "ticks": {}}, headers=CORS)
        if path == "/api/articles":
            return route.fulfill(status=200, json={"articles": ARTICLES, "root": "stub"}, headers=CORS)
        if path == "/api/plan":
            return route.fulfill(status=200, json={"ok": True, "countries": {}, "articles": {}, "order": {"countries": [], "field_notes": ["nicaragua"]}}, headers=CORS)
        if path == "/api/publish":
            dry = bool((body or {}).get("dry", True))
            return route.fulfill(status=200, json={"ok": True, "dry": dry, "log": "[dry-run] - card: your Covers card pick ..." if dry else "published"}, headers=CORS)
        return route.fulfill(status=200, json={}, headers=CORS)

    with sync_playwright() as p:
        b = p.chromium.launch(**({"executable_path": os.environ["PW_CHROME"]} if os.environ.get("PW_CHROME") else {}))
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); sessionStorage.setItem('tb:view', 'editor'); } catch (e) {}")
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:200]) if "loadAlbums" not in str(getattr(e, "stack", "")) else None)
        pg.on("dialog", lambda d: d.dismiss())                         # a confirm() for the real publish is always refused
        pg.route(re.compile(r"^http://(127\.0\.0\.1|localhost):\d+/.*"), stub)
        pg.goto((ROOT / "editor.html").as_uri())
        pg.wait_for_function("typeof window.publishDialog === 'function' && typeof window.__launchShow === 'function'", timeout=30000)

        # ---- P1 the Launch tab
        pg.evaluate("showView('launch')")
        pg.wait_for_selector("#ln-country", timeout=20000)
        pick = "c => { const s = document.getElementById('ln-country'); s.value = c; s.dispatchEvent(new Event('change', { bubbles: true })); }"
        pg.evaluate(pick, "nicaragua")
        pg.wait_for_timeout(600)
        top = pg.locator("#ln-publish")
        ok("P1 Nicaragua (a field-notes draft only): Publish… in the Launch tab's top bar",
           top.count() == 1 and top.is_visible() and top.get_attribute("data-publish") == "nicaragua", top.count())
        pg.screenshot(path=str(SHOTS / "launch_nicaragua.png"), clip={"x": 0, "y": 0, "width": 1440, "height": 200})
        pg.locator("[role=tab]", has_text="Field notes").first.click()
        pg.wait_for_timeout(300)
        card = pg.locator(".ln-plan-body [data-publish]")
        ok("P1 ... and in the field notes' At launch card", card.count() == 1 and card.get_attribute("data-publish") == "nicaragua", card.count())
        for c in ("slovenia", "albania"):
            pg.evaluate(pick, c)
            pg.wait_for_timeout(500)
            ok("P1 %s (%s): no Publish" % (c, "a guide launch" if c == "slovenia" else "field notes already live"),
               pg.locator("#ln-publish").count() == 0 and pg.locator("[data-publish]").count() == 0, pg.locator("[data-publish]").count())

        # ---- P2 the dialog and its dry run
        pg.evaluate(pick, "nicaragua")
        pg.wait_for_selector("#ln-publish")
        pg.click("#ln-publish")
        pg.wait_for_selector("#pub-modal #pub-dry", timeout=5000)
        vals = [pg.input_value("#pub-name"), pg.input_value("#pub-iso"), pg.input_value("#pub-cont")]
        ok("P2 Publish… opens the Publish dialog for Nicaragua, filled in", vals == ["Nicaragua", "ni", "americas"], vals)
        ok("P2 Publish stays off until a dry run", not pg.is_enabled("#pub-go"))
        pg.click("#pub-dry")
        pg.wait_for_function("/Dry run clean/.test((document.querySelector('#pub-st') || {}).textContent || '')", timeout=10000)
        pub = [c for c in calls if c[1] == "/api/publish"]
        ok("P2 the dry run posts /api/publish {slug: nicaragua, dry: true}",
           len(pub) == 1 and pub[0][2].get("slug") == "nicaragua" and pub[0][2].get("dry") is True and pub[0][2].get("iso2") == "ni", pub)
        ok("P2 Publish is enabled after a clean dry run", pg.is_enabled("#pub-go"))
        pg.screenshot(path=str(SHOTS / "publish_dialog.png"))
        pg.click("#pub-go")                                          # its confirm() is dismissed: nothing is published
        pg.wait_for_timeout(300)
        ok("P2 the real publish asks first (refused here: nothing sent)", len([c for c in calls if c[1] == "/api/publish"]) == 1)
        pg.click("#pub-modal .px")

        # ---- P3 after a publish the Launch tab reads its list again
        n0 = len([c for c in calls if c[1] == "/api/launch/articles"])
        pg.evaluate("window.dispatchEvent(new CustomEvent('tb-published', { detail: { slug: 'nicaragua' } }))")
        pg.wait_for_timeout(800)
        n1 = len([c for c in calls if c[1] == "/api/launch/articles"])
        ok("P3 a publish that landed: the Launch tab reads its country list again", n1 == n0 + 1, (n0, n1))
        ok("P3 ... and no Articles panel pops up over it", not pg.evaluate("AP.open"))

        # ---- P4 the start screen's country drawer
        pg.evaluate("showView('editor')")
        pg.wait_for_selector("#ed-start .st-ci", timeout=20000)
        pg.locator("#ed-start .st-ci", has_text="Nicaragua").first.click()
        pg.wait_for_timeout(500)
        sb = pg.locator("#ed-start .st-liw .ap-pub")
        ok("P4 the start screen: Nicaragua's field-notes draft has Publish…", sb.count() == 1 and sb.get_attribute("data-slug") == "nicaragua", sb.count())
        pg.screenshot(path=str(SHOTS / "start_nicaragua.png"))
        sb.first.click()
        pg.wait_for_selector("#pub-modal #pub-dry", timeout=5000)
        ok("P4 ... which opens the same dialog, and not the article", pg.input_value("#pub-name") == "Nicaragua" and pg.locator("#pub-modal").count() == 1)
        pg.click("#pub-modal .px")
        pg.locator("#ed-start .st-ci", has_text="Slovenia").first.click()       # a guide draft and its live field notes
        pg.wait_for_timeout(500)
        ok("P4 a guide draft and a live field-notes page have no Publish…",
           pg.locator("#ed-start .st-liw").count() >= 1 and pg.locator("#ed-start .st-liw .ap-pub").count() == 0, pg.locator("#ed-start .st-liw").count())

        # ---- P5 the Articles panel keeps its badge
        pg.evaluate("openArticles()")
        pg.wait_for_selector("#ap-list .ap-row", timeout=10000)
        ab = pg.locator('#ap-list .ap-row[data-rel="%s"] .ap-pub' % NI)
        ok("P5 the Articles panel still has Publish… on the draft", ab.count() >= 1 and ab.first.get_attribute("data-slug") == "nicaragua", ab.count())
        ok("no page errors", not errs, errs)
        b.close()
    bad = [c for c in checks if not c[1]]
    print("\n%d passed, %d failed" % (len(checks) - len(bad), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

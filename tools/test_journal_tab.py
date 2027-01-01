"""The editor's Journal tab (journal.js + tools/journal_tab.py; Kevin, 2027-01-01: "journal tab since they're already up").

Everything runs against a SCRATCH journal written by this test (made-up trips and days, in the export's own markup) and a
scratch photo index (JOURNAL_TAB_FILE, JOURNAL_TAB_INDEX), served by the standalone `python tools/journal_tab.py --serve
<port>`; the editor is loaded from that server's /site/editor.html with window.JOURNAL_API pointed at it. The real journals
(Drafts/_state/journals) and the real photo index are never read.

  P  parse: trips newest first, legs, month headings, "Day N" labels, a two-day range ("Fri 13 – Sat 14 Nov 2026"),
     the body sanitized (no script, no attributes, span.note kept), word counts
  F  photos per day from the index: per album count + the place most photos carry; a range day counts both days
  A  routes: /api/journal (no text in the index), /trip/<id>, /search (every word, accents and case ignored, the phrase
     first, <mark> in the snippet), /day?date=, 404 with no file, Cache-Control no-store, a re-parse once the file changes
  U  the tab: Ctrl+Alt+8 opens it, the trip list and the shelf, a day opens the reading view in the serif and lands on the
     day, search lists hits and marks the words in the reading view, the photo button opens the Library on the album and
     place (__libOpen), 390 px: list first, the day full width with a back button, no sideways scroll

    python tools/test_journal_tab.py
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + str(detail)[:400]), flush=True)
    if not ok:
        fails.append(name)


JOURNAL = """<!DOCTYPE html><html><head><title>Travel Journals</title></head><body><nav class="sidebar">
<a class="day" href="#x">index only, not an entry: Mon 1 Jan 2001</a></nav>
<main><div class="measure"><section class="view active" id="cover"><h1>Travel Journals</h1></section>
<section class="view" id="t0"><h2 class="trip-h" id="t0">Testland</h2><div class="trip-w">March 2019 · 2 days</div>
<h4 class="mon-h" id="t0l0m0"><span>March 2019</span><span class="sc">Alpha…</span></h4>
<div class="entry" id="t0l0m0e0"><div class="when">Sat 9 Mar 2019</div><div class="where">Alpha Town</div><ul><li>Walked to the Floating Market</li><ul><li>very <b>crowded</b></li></ul></ul><script>alert(1)</script></div>
<div class="entry" id="t0l0m0e1"><div class="when">Sun 10 Mar 2019</div><div class="where">Beta Bay</div><p onclick="x()">Swam at the bay <span class="note">(written 3/12)</span></p></div>
</section>
<section class="view" id="t1"><h2 class="trip-h" id="t1">The Long Year</h2><div class="trip-w">May 2023 – June 2023 · 3 days</div>
<h3 class="leg-h" id="t1l0">First Leg</h3><h4 class="mon-h" id="t1l0m0"><span>May 2023</span></h4>
<div class="entry" id="t1l0m0e0"><div class="when"><b>Day 1</b> · Tue 23 May 2023</div><div class="where">Gamma</div><p>A market, then a floating dock. Café crème.</p></div>
<h3 class="leg-h" id="t1l1">Second Leg</h3><h4 class="mon-h" id="t1l1m0"><span>June 2023</span></h4>
<div class="entry" id="t1l1m0e0"><div class="when"><b>Day 12</b> · Sun 4 Jun 2023</div><div class="where">Delta</div><p>Rain all day.</p></div>
<div class="entry" id="t1l1m0e1"><div class="when"><b>Day 13</b> · Mon 5 Jun 2023</div><div class="where">Delta</div><p>More rain; a floating market at last.</p></div>
</section>
<section class="view" id="t2"><h2 class="trip-h" id="t2">Range Trip</h2><div class="trip-w">November 2026 · 2 days</div>
<div class="entry" id="t2l0m0e0"><div class="when">Fri 13 – Sat 14 Nov 2026</div><div class="where">SF</div><p>Flights.</p></div>
<div class="entry" id="t2l0m0e1"><div class="when">Sun 15 Nov 2026</div><div class="where">Epsilon</div><p>Arrived.</p></div>
</section>
<section class="view" id="results"><h2 class="res-h" id="res-h"></h2><div id="res-body"></div></section></div></main></body></html>
"""


def write_index(d: Path):
    rows_a = [{"name": "a%d.jpg" % i, "time": "2019:03:09 1%d:00:00" % (i % 10), "place": "Old Town" if i < 4 else "Harbor",
               "city": "", "w": 10, "h": 10} for i in range(6)]
    rows_a.append({"name": "none.jpg", "time": "", "place": "", "city": "", "w": 1, "h": 1})
    rows_b = [{"name": "b%d.jpg" % i, "time": t, "place": "", "city": "", "w": 1, "h": 1}
              for i, t in enumerate(["2026:11:13 08:00:00", "2026:11:14 09:00:00", "2026:11:14 10:00:00", "2026:11:15 10:00:00"])]
    (d / "A_2019.json").write_text(json.dumps({"v": 1, "album": "Testland (2019)", "rows": rows_a}), encoding="utf-8")
    (d / "B_2026.json").write_text(json.dumps({"v": 1, "album": "Range (2026)", "rows": rows_b}), encoding="utf-8")
    (d / "albums.json").write_text(json.dumps({"v": 1, "albums": ["Testland (2019)", "Range (2026)"],
                                               "files": {"Testland (2019)": "A_2019.json", "Range (2026)": "B_2026.json"}}), encoding="utf-8")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, dict(r.headers), json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), json.loads(e.read().decode("utf-8") or "{}")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="journal_tab_test_"))
    jf, idx = tmp / "Travel Journals.html", tmp / "index"
    idx.mkdir()
    jf.write_text(JOURNAL, encoding="utf-8")
    write_index(idx)
    os.environ["JOURNAL_TAB_FILE"], os.environ["JOURNAL_TAB_INDEX"] = str(jf), str(idx)
    sys.path.insert(0, str(TOOLS))
    import journal_tab as jt

    # ---- P
    d = jt.load()
    ids = [t["id"] for t in d["trips"]]
    check("P1 trips newest first", ids == ["t2", "t1", "t0"], ids)
    t0 = next(t for t in d["trips"] if t["id"] == "t0")
    e0 = t0["entries"][0]
    check("P2 the nav's index line is not an entry", sum(t["days"] for t in d["trips"]) == 7)
    check("P3 dates and places", (e0["date"], e0["place"], e0["month"]) == ("2019-03-09", "Alpha Town", "March 2019"), e0)
    check("P4 body sanitized", "<script" not in e0["html"] and "alert" not in e0["html"] and "<b>crowded</b>" in e0["html"], e0["html"])
    e1 = t0["entries"][1]
    check("P5 attributes dropped, span.note kept", 'onclick' not in e1["html"] and '<span class="note">(written 3/12)</span>' in e1["html"], e1["html"])
    t1 = next(t for t in d["trips"] if t["id"] == "t1")
    check("P6 legs and Day N", [l["name"] for l in t1["legs"]] == ["First Leg", "Second Leg"] and
          [e["day"] for e in t1["entries"]] == [1, 12, 13] and t1["entries"][1]["leg"] == "t1l1", t1["legs"])
    t2 = next(t for t in d["trips"] if t["id"] == "t2")
    r0 = t2["entries"][0]
    check("P7 a two-day range", (r0["date"], r0["date2"], t2["start"], t2["end"]) == ("2026-11-13", "2026-11-14", "2026-11-13", "2026-11-15"), r0)
    check("P8 word count", e0["words"] == 7, e0["words"])

    # ---- F
    p = jt.index_payload(d)
    pe = {e["id"]: e for t in p["trips"] for e in t["entries"]}
    ph = pe["t0l0m0e0"]["photos"]
    check("F1 photos that day, the main place", ph == [{"album": "Testland (2019)", "n": 6, "place": "Old Town"}], ph)
    check("F2 a range day counts both days", pe["t2l0m0e0"]["photos"] == [{"album": "Range (2026)", "n": 3, "place": ""}], pe["t2l0m0e0"]["photos"])
    check("F3 no photos -> empty", pe["t0l0m0e1"]["photos"] == [])
    check("F4 no text in the index", all("html" not in e and "text" not in e for e in pe.values()))

    # ---- A (standalone server)
    port = free_port()
    env = dict(os.environ)
    srv = subprocess.Popen([sys.executable, str(TOOLS / "journal_tab.py"), "--serve", str(port)], cwd=str(ROOT), env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:%d" % port
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(base + "/api/journal", timeout=1)
                break
            except Exception:
                time.sleep(0.2)
        st, hd, j = get(base + "/api/journal")
        check("A1 /api/journal", st == 200 and j["ok"] and [t["id"] for t in j["trips"]] == ["t2", "t1", "t0"], (st, j)[:2])
        check("A2 never cached", "no-store" in (hd.get("Cache-Control") or ""), hd.get("Cache-Control"))
        st, _, j = get(base + "/api/journal/trip/t0")
        check("A3 /trip", st == 200 and [e["id"] for e in j["entries"]] == ["t0l0m0e0", "t0l0m0e1"] and "Floating Market" in j["entries"][0]["html"], j)
        st, _, j = get(base + "/api/journal/trip/t9")
        check("A4 /trip unknown -> 404", st == 404)
        st, _, j = get(base + "/api/journal/search?q=" + urllib.parse.quote("floating MARKET"))
        order = [h["id"] for h in j["hits"]]
        check("A5 search: every word, the phrase first", j["total"] == 3 and order[0] in ("t1l1m0e1", "t0l0m0e0") and order[-1] == "t1l0m0e0" and
              j["hits"][0]["exact"] and not j["hits"][-1]["exact"], j)
        check("A6 snippet marks the phrase", "<mark>" in j["hits"][0]["snippet"].lower() and "floating market" in j["hits"][0]["snippet"].lower(), j["hits"][0]["snippet"])
        st, _, j = get(base + "/api/journal/search?q=cafe")
        check("A7 accents ignored", j["total"] == 1 and j["hits"][0]["id"] == "t1l0m0e0", j)
        st, _, j = get(base + "/api/journal/day?date=2026-11-14")
        check("A8 /day inside a range", [h["id"] for h in j["hits"]] == ["t2l0m0e0"], j)
        st, _, j = get(base + "/api/journal/day?date=nope")
        check("A9 /day bad date -> 400", st == 400)
        # changed file -> parsed again
        jf.write_text(JOURNAL.replace("Alpha Town", "Alpha City"), encoding="utf-8")
        os.utime(jf, (time.time() + 5, time.time() + 5))
        st, _, j = get(base + "/api/journal")
        places = [e["place"] for t in j["trips"] for e in t["entries"]]
        check("A10 a changed file is read again", "Alpha City" in places and "Alpha Town" not in places, places)

        # ---- U
        ui(base)
    finally:
        srv.terminate()
        srv.wait(5)
    # no file
    os.environ["JOURNAL_TAB_FILE"] = str(tmp / "missing.html")
    app = jt.make_app().test_client()
    r = app.get("/api/journal")
    check("A11 no file -> 404 with a reason", r.status_code == 404 and r.get_json()["error"] == "no journal file", r.get_json())
    print("\n%d failed" % len(fails) if fails else "\nall passed")
    return 1 if fails else 0


def ui(base):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.add_init_script("window.JOURNAL_API = %s; window.__libCalls = [];" % json.dumps(base))
        pg.goto((ROOT / "editor.html").as_uri() + "#editor", wait_until="load")
        pg.wait_for_function("!!(window.__journalShow && window.showView)")
        pg.evaluate("window.__libOpen = (a, p) => window.__libCalls.push([a, p])")
        pg.keyboard.press("Control+Alt+8")
        pg.wait_for_selector("#app-journal:not([hidden]) .jn-card", timeout=10000)
        check("U1 Ctrl+Alt+8 opens the Journal tab", pg.evaluate("location.hash") == "#journal")
        tabs = pg.evaluate("[...document.querySelectorAll('#app-journal .app-tabs a')].map(a => a.dataset.view)")
        check("U2 the tab sits in the row after Queue", "queue" in tabs and tabs.index("journal") == tabs.index("queue") + 1, tabs)
        check("U3 trips listed newest first", pg.evaluate("[...document.querySelectorAll('.jn-trip')].map(d => d.dataset.trip).join()") == "t2,t1,t0")
        pg.click(".jn-card[data-trip-open='t0']")
        pg.wait_for_selector("#jn-t0l0m0e1 .jn-body p")
        pg.click(".jn-trip[data-trip='t0'] .jn-day >> nth=1")
        pg.wait_for_timeout(300)
        top = pg.evaluate("[document.getElementById('jn-t0l0m0e1').getBoundingClientRect().top, (m => m.scrollHeight - m.clientHeight - m.scrollTop)(document.getElementById('jn-main'))]")
        check("U4 a day lands at the top of the reading view (or as far as a short trip scrolls)", 40 < top[0] < 140 or abs(top[1]) <= 1, top)
        fam = pg.evaluate("getComputedStyle(document.querySelector('.jn-body')).fontFamily")
        check("U5 reading in the serif", "Newsreader" in fam, fam)
        check("U6 sanitized body drawn", pg.evaluate("!document.querySelector('.jn-body script') && !!document.querySelector('.jn-body .note')"))
        pg.fill("#jn-q", "floating market")
        pg.wait_for_function("window.__journal.hits && window.__journal.hits.length === 3")
        check("U7 search lists every matching day", pg.evaluate("document.querySelectorAll('.jn-hit').length") == 3)
        pg.click(".jn-hit >> nth=0")
        pg.wait_for_timeout(500)
        marks = pg.evaluate("[...document.querySelectorAll('.jn-body mark')].map(m => m.textContent.toLowerCase())")
        check("U8 the words are marked in the reading view", "floating" in marks and "market" in marks, marks)
        pg.click("[data-act='clear']")
        pg.click(".jn-card[data-trip-open='t0']") if pg.query_selector(".jn-card") else None
        pg.evaluate("window.__journalOpen('t0l0m0e0')")
        pg.wait_for_selector("#jn-t0l0m0e0 .lib")
        pg.click("#jn-t0l0m0e0 .lib")
        pg.wait_for_timeout(300)
        check("U9 the photo button opens the Library on that album + place", pg.evaluate("window.__libCalls.slice(-1)") == [["Testland (2019)", "Old Town"]] and
              pg.evaluate("location.hash") == "#library", pg.evaluate("window.__libCalls"))
        check("U10 no page errors (desktop)", not errs, errs)
        ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        m = ctx.new_page()
        m.add_init_script("window.JOURNAL_API = %s;" % json.dumps(base))
        m.goto((ROOT / "editor.html").as_uri() + "#journal", wait_until="load")
        m.wait_for_selector(".jn-trip", timeout=10000)
        check("U11 390 px: the list first", m.evaluate("getComputedStyle(document.getElementById('jn-main')).display") == "none")
        m.evaluate("document.querySelector(\".jn-trip[data-trip='t1']\").open = true")
        m.wait_for_timeout(200)
        m.click(".jn-trip[data-trip='t1'] .jn-day >> nth=2")
        m.wait_for_selector("#jn-t1l1m0e1 .jn-body p")
        check("U12 390 px: the day full width with a back button", m.evaluate("getComputedStyle(document.getElementById('jn-side')).display") == "none" and
              m.is_visible(".jn-back"))
        check("U13 390 px: no sideways scroll", m.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
        m.click(".jn-back")
        check("U14 back to the list", m.evaluate("getComputedStyle(document.getElementById('jn-side')).display") != "none")
        b.close()


if __name__ == "__main__":
    import urllib.parse  # noqa: F401
    sys.exit(main())

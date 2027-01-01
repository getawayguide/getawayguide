"""The editor's Trips tab (trips.js + tools/trips_tab.py; Kevin, 2027-01-01: "planned trip tab (3 trips a year + pin showing
for planned trips and I can choose years to look at past trips) + wishlist + PTO counter with map like destinations page
+ Philippines planned artifact goes in here"; "my pto is 21 days a year and include US holidays on top for savings").

Everything runs against SCRATCH data written by this test: a made-up journal and photo index (JOURNAL_TAB_FILE,
JOURNAL_TAB_INDEX) for the seed, and a scratch store folder (TRIPS_TAB_DIR). The real Drafts/_state/trips, journals and
photo index are never read or written. The numbers below are made up too.

  H  US federal holidays: fixed and nth-weekday dates, observed Fri/Mon, Juneteenth from 2021, New Year observed Dec 31
  S  the seed: journal trips with their albums' countries, an album no journal covers, a year clash left out as unclear,
     every seeded trip inferred and taking no leave; a deleted seeded trip doesn't come back
  M  the math: PTO on weekdays only, holidays free (and counted as saved), WFA days, the balance before and after a trip,
     monthly and yearly accrual, the year-end balance, today's balance worked back from a later snapshot, WFA periods
     resetting May 1 with prior use
  O  ops and the API: add/update/delete, set_days, wishlist add/move/plan, resolve, settings validation, https-only links,
     compare-and-swap 409, no-store, --merge
  U  the tab: Ctrl+Alt+9 opens it, year chips, the goal meter, a trip card with its days, a day toggles PTO -> WFA,
     the link opens in a new tab, the wishlist add/move/plan, settings save, the map pins (when cdn.amcharts.com loads),
     390 px: no sideways scroll

    python tools/test_trips_tab.py
"""
import datetime as dt
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + str(detail)[:400]), flush=True)
    if not ok:
        fails.append(name)


JOURNAL = """<!DOCTYPE html><html><body><main>
<section class="view" id="t0"><h2 class="trip-h" id="t0">Testland &amp; Otherland</h2><div class="trip-w">March 2019</div>
<div class="entry" id="t0e0"><div class="when">Sat 9 Mar 2019</div><div class="where">Lisbon</div><p>Day one.</p></div>
<div class="entry" id="t0e1"><div class="when">Mon 18 Mar 2019</div><div class="where">Porto</div><p>Day ten.</p></div></section>
<section class="view" id="t1"><h2 class="trip-h" id="t1">Northern Autumn</h2><div class="trip-w">October 2020</div>
<div class="entry" id="t1e0"><div class="when">Fri 2 Oct 2020</div><div class="where">Copenhagen</div><p>Hej.</p></div>
<div class="entry" id="t1e1"><div class="when">Sat 10 Oct 2020</div><div class="where">Amsterdam</div><p>Bikes.</p></div></section>
</main></body></html>"""


def rows(start, n):
    x = dt.date.fromisoformat(start)
    return [{"name": "p%d.jpg" % i, "time": (x + dt.timedelta(days=i)).strftime("%Y:%m:%d 10:00:00"), "place": "", "w": 1, "h": 1}
            for i in range(n)]


def write_fixture(tmp):
    j = tmp / "journal.html"
    j.write_text(JOURNAL, encoding="utf-8")
    idx = tmp / "index"
    idx.mkdir()
    albums = {"Portugal (2019)": rows("2019-03-09", 10),            # matches the 2019 journal trip
              "Cuba (2018)": rows("2018-02-01", 6),                 # no journal: its own trip
              "Copenhagen & Amsterdam (2021)": rows("2021-10-04", 6)}  # the journal says 2020: unclear
    files = {}
    for i, (name, r) in enumerate(albums.items()):
        fn = "a%d.json" % i
        (idx / fn).write_text(json.dumps({"rows": r}), encoding="utf-8")
        files[name] = fn
    (idx / "albums.json").write_text(json.dumps({"albums": list(albums), "files": files}), encoding="utf-8")
    return j, idx


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    tmp = Path(tempfile.mkdtemp(prefix="trips-test-"))
    jfile, idx = write_fixture(tmp)
    store = tmp / "store"
    os.environ.update(TRIPS_TAB_DIR=str(store), JOURNAL_TAB_FILE=str(jfile), JOURNAL_TAB_INDEX=str(idx))
    sys.path.insert(0, str(TOOLS))
    import trips_tab as T

    # ------------------------------------------------------------------ H
    h26, h27 = T.us_holidays(2026), T.us_holidays(2027)
    check("H1 2027 fixed + nth-weekday holidays", h27.get(dt.date(2027, 1, 18)) and h27.get(dt.date(2027, 5, 31))
          and h27.get(dt.date(2027, 11, 25)) and h27.get(dt.date(2027, 9, 6)), sorted(h27))
    check("H2 observed: Juneteenth Sat -> Fri Jun 18, July 4 Sun -> Mon Jul 5, Christmas Sat -> Fri Dec 24",
          dt.date(2027, 6, 18) in h27 and dt.date(2027, 7, 5) in h27 and dt.date(2027, 12, 24) in h27, sorted(h27))
    check("H3 New Year 2028 (a Saturday) observed Fri Dec 31 2027", dt.date(2027, 12, 31) in h27 or T.is_holiday(dt.date(2027, 12, 31)))
    check("H4 no Juneteenth before 2021", not any("Juneteenth" in v for v in T.us_holidays(2019).values()))
    check("H5 2026 has 11 holidays", len(h26) == 11, len(h26))

    # ------------------------------------------------------------------ S
    obj, ver = T.load()
    trips = {t["title"]: t for t in obj["trips"]}
    check("S1 store created in the scratch folder", (store / "trips.json").exists() and T.store_path().parent == store)
    check("S2 journal trip 2019 with the album's country", "Testland & Otherland" in trips and "PT" in trips["Testland & Otherland"]["countries"], list(trips))
    check("S3 an album without a journal becomes a trip", "Cuba" in trips and trips["Cuba"]["countries"] == ["CU"], list(trips))
    unc = obj["unclear"]
    check("S4 the 2020 journal vs 2021 photos clash is left out and listed", len(unc) == 1 and len(unc[0]["options"]) == 2
          and "Northern Autumn" not in trips, unc)
    check("S5 seeded trips are inferred, past, take no leave, say why",
          all(t["inferred"] and t["status"] == "past" and t.get("leave") is False and t.get("why") for t in obj["trips"]))
    c = T.compute(obj, today=dt.date(2027, 1, 1))
    check("S6 seeded trips cost no PTO", all(c["trips"][t["id"]]["counts"]["pto"] == 0 for t in obj["trips"]))
    check("S7 visited countries", set(c["visited"]) >= {"PT", "CU"}, c["visited"])

    # ------------------------------------------------------------------ M
    def mk(**kw):
        o = T.empty_store()
        o["settings"]["pto"].update(annual=21, accrual="monthly", snapshot={"date": "2027-03-12", "balance": 18})
        o["settings"]["wfa"].update(days=20)
        for t in kw.get("trips", []):
            T.apply_op(o, {"op": "add_trip", "trip": t})
        return o
    ph = {"title": "Island trip", "status": "planned", "start": "2027-03-12", "end": "2027-03-28", "countries": ["PH"],
          "days": {"2027-03-%d" % d: "wfa" for d in range(22, 27)}}
    o = mk(trips=[ph])
    c = T.compute(o, today=dt.date(2027, 1, 1))
    t0 = c["trips"][o["trips"][0]["id"]]
    check("M1 17 days: 6 PTO, 5 WFA, 6 weekend, 0 holidays", t0["counts"]["pto"] == 6 and t0["counts"]["wfa"] == 5
          and t0["counts"]["weekend"] == 6 and t0["counts"]["holiday"] == 0 and len(t0["days"]) == 17, t0["counts"])
    check("M2 balance 18 -> 12", t0["balance_before"] == 18 and t0["balance_after"] == 12, (t0.get("balance_before"), t0.get("balance_after")))
    Y = c["years"]["2027"]
    check("M3 2027: 6 PTO planned, 5 WFA planned; year end 12 + 9 x 1.75 = 27.75", Y["pto_planned"] == 6 and Y["wfa_planned"] == 5
          and Y["balance_end"] == 27.75 and Y["accrued"] == 15.75, Y)
    check("M4 today's balance worked back: 18 - 2 x 1.75 = 14.5 (estimated)", c["balance"]["today"] == 14.5 and c["balance"]["today_estimated"], c["balance"])
    per = {p["start"]: p for p in c["wfa_periods"]}
    check("M5 WFA: 5 planned in the May 2026 year, 15 of 20 left; the May 2027 year untouched",
          per["2026-05-01"]["planned"] == 5 and per["2026-05-01"]["left"] == 15 and per["2027-05-01"]["left"] == 20, per.get("2026-05-01"))
    # a trip over July 4th weekend 2027 (Mon Jul 5 observed) and Juneteenth (Fri Jun 18)
    o = mk(trips=[ph, {"title": "Summer", "status": "planned", "start": "2027-07-01", "end": "2027-07-07", "countries": ["NO"]},
                  {"title": "June", "status": "planned", "start": "2027-06-18", "end": "2027-06-21", "countries": ["IS"]}])
    c = T.compute(o, today=dt.date(2027, 1, 1))
    su = c["trips"][o["trips"][1]["id"]]
    check("M6 Jul 1-7: Mon Jul 5 is a holiday (free), 4 PTO", su["counts"]["holiday"] == 1 and su["counts"]["pto"] == 4, su["counts"])
    check("M7 holidays saved per year with names", c["years"]["2027"]["holidays_saved"] == 2
          and set(c["years"]["2027"]["holiday_names"]) == {"Independence Day", "Juneteenth"}, c["years"]["2027"])
    check("M8 balance before the July trip: after March (12) + Apr..Jul accruals 7 - June PTO 1", su["balance_before"] == 18.0, su.get("balance_before"))
    o["settings"]["pto"]["holidays_free"] = False
    c2 = T.compute(o, today=dt.date(2027, 1, 1))
    check("M9 with holidays off they cost PTO", c2["trips"][o["trips"][1]["id"]]["counts"]["pto"] == 5)
    o["settings"]["pto"].update(holidays_free=True, accrual="yearly")
    c3 = T.compute(o, today=dt.date(2027, 1, 1))
    check("M10 yearly accrual: nothing added in 2027 after Mar 12; 2028 gets 21 on Jan 1",
          c3["years"]["2027"]["balance_end"] == 18 - 6 - 4 - 1 and T.accrued(dt.date(2027, 3, 12), dt.date(2028, 1, 1), o["settings"]) == 21,
          c3["years"]["2027"].get("balance_end"))
    o["settings"]["wfa"]["prior"] = {"2026": 3}
    c4 = T.compute(o, today=dt.date(2027, 1, 1))
    p4 = {p["start"]: p for p in c4["wfa_periods"]}["2026-05-01"]
    check("M11 WFA used outside trips counts against that year", p4["used"] == 3 and p4["left"] == 12, p4)
    o2 = mk(trips=[dict(ph, days={"2027-03-15": "work"})])
    k = T.compute(o2, today=dt.date(2027, 1, 1))["trips"][o2["trips"][0]["id"]]["counts"]
    check("M12 a day marked working costs nothing", k["pto"] == 10 and k["work"] == 1 and k["wfa"] == 0, k)
    o3 = mk(trips=[dict(ph, leave=False)])
    k = T.compute(o3, today=dt.date(2027, 1, 1))["trips"][o3["trips"][0]["id"]]["counts"]
    check("M13 a trip without leave: weekdays off, nothing counted", k["pto"] == 0 and k["off"] == 11, k)
    c5 = T.compute(mk(trips=[ph]), today=dt.date(2027, 3, 20))
    Y5 = c5["years"]["2027"]
    check("M14 mid-trip: past days used, the rest planned", Y5["pto_used"] == 6 and Y5["pto_planned"] == 0 and Y5["wfa_planned"] == 5, Y5)

    # ------------------------------------------------------------------ O
    port = free_port()
    env = dict(os.environ)
    srv = subprocess.Popen([sys.executable, str(TOOLS / "trips_tab.py"), "--serve", str(port)], cwd=str(ROOT), env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:%d" % port

    def get():
        with urllib.request.urlopen(base + "/api/trips") as r:
            return json.loads(r.read()), r.headers

    def post(body):
        req = urllib.request.Request(base + "/api/trips", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    try:
        for _ in range(100):
            try:
                j, hd = get()
                break
            except OSError:
                time.sleep(0.1)
        check("O1 GET no-store", "no-store" in (hd.get("Cache-Control") or ""), hd.get("Cache-Control"))
        st, j = post({"op": "add_trip", "trip": {"title": "Plan A", "status": "planned", "start": "2027-10-08", "end": "2027-10-17",
                                                "countries": ["JP"], "link": {"url": "https://example.com/plan", "label": "Plan"}}})
        tid = j.get("result", {}).get("id")
        check("O2 add a planned trip", st == 200 and tid and any(t["id"] == tid for t in j["data"]["trips"]), j)
        check("O3 Columbus Day 2027 (Oct 11) is free on it", j["computed"]["trips"][tid]["counts"]["holiday"] == 1, j["computed"]["trips"].get(tid, {}).get("counts"))
        st, j2 = post({"op": "add_trip", "trip": {"title": "Bad", "link": {"url": "javascript:alert(1)"}}})
        check("O4 a non-https link is refused", st == 400, j2)
        st, j2 = post({"op": "add_trip", "trip": {"title": "Bad", "countries": ["Japan"]}})
        check("O5 a country that isn't ISO-2 is refused", st == 400, j2)
        st, j = post({"op": "set_days", "id": tid, "from": "2027-10-12", "to": "2027-10-14", "mark": "wfa"})
        k = j["computed"]["trips"][tid]["counts"]
        check("O6 set_days Tue-Thu to WFA: 3 WFA, 2 PTO (Fri 8, Fri 15), Columbus Day free", st == 200 and k["wfa"] == 3 and k["pto"] == 2 and k["holiday"] == 1, k)
        st, j = post({"op": "set_days", "id": tid, "from": "2027-10-13", "mark": "pto"})
        check("O7 one day back to PTO", j["computed"]["trips"][tid]["counts"]["wfa"] == 2)
        old = j["version"]
        post({"op": "update_trip", "id": tid, "trip": {"title": "Plan A+", "status": "planned", "start": "2027-10-08", "end": "2027-10-17", "countries": ["JP", "KR"]}})
        st, j = post({"op": "update_trip", "id": tid, "version": old, "trip": {"title": "stale"}})
        check("O8 a stale version gets 409 and the fresh data", st == 409 and j.get("stale") and
              any(t["title"] == "Plan A+" for t in j["data"]["trips"]), (st, j.get("error")))
        for cc, yr in (("NO", 2027), ("JP", None), ("PE", 2028)):
            st, j = post({"op": "add_wish", "wish": {"country": cc, "note": "n " + cc, "year": yr}})
        w = j["data"]["wishlist"]
        check("O9 three wishes in order", [x["country"] for x in w] == ["NO", "JP", "PE"], w)
        st, j = post({"op": "move_wish", "id": w[2]["id"], "to": 0})
        check("O10 move a wish to the top", [x["country"] for x in j["data"]["wishlist"]] == ["PE", "NO", "JP"])
        st, j = post({"op": "wish_to_trip", "id": w[0]["id"], "start": "2027-12-20", "end": "2027-12-30", "title": "Lofoten"})
        nt = [t for t in j["data"]["trips"] if t["title"] == "Lofoten"]
        check("O11 a wish becomes a planned trip and leaves the list", nt and nt[0]["status"] == "planned" and nt[0]["countries"] == ["NO"]
              and all(x["country"] != "NO" for x in j["data"]["wishlist"]), j["data"]["wishlist"])
        st, j = post({"op": "settings", "settings": {"pto": {"annual": -3}}})
        check("O12 a negative allowance is refused", st == 400, j)
        st, j = post({"op": "settings", "settings": {"pto": {"annual": 21, "snapshot": {"date": "2027-03-12", "balance": 18}}, "wfa": {"days": 20}}})
        check("O13 settings saved", st == 200 and j["data"]["settings"]["pto"]["annual"] == 21 and j["data"]["settings"]["wfa"]["days"] == 20)
        u = j["data"]["unclear"][0]
        st, j = post({"op": "resolve", "id": u["id"], "option": 1})
        ad = [t for t in j["data"]["trips"] if (t.get("start") or "").startswith("2021-10")]
        check("O14 resolving the clash adds the trip with the photos' dates, no leave", not j["data"]["unclear"] and ad and ad[0].get("leave") is False, j["data"]["unclear"])
        cuba = next(t for t in j["data"]["trips"] if t["title"] == "Cuba")
        st, j = post({"op": "delete_trip", "id": cuba["id"]})
        st, j = post({"op": "reseed"}) if True else (None, None)
        check("O15 a deleted seeded trip doesn't come back on a reseed", not any(t["title"] == "Cuba" for t in j["data"]["trips"]), st)
        mf = tmp / "merge.json"
        mf.write_text(json.dumps({"trips": [{"title": "Merged", "status": "planned", "start": "2028-02-01", "end": "2028-02-05", "countries": ["MX"]}],
                                  "settings": {"goal": 4}}), encoding="utf-8")
        r = subprocess.run([sys.executable, str(TOOLS / "trips_tab.py"), "--merge", str(mf)], cwd=str(ROOT), env=env, capture_output=True, text=True)
        j, _ = get()
        check("O16 --merge adds trips and settings", r.returncode == 0 and any(t["title"] == "Merged" for t in j["data"]["trips"])
              and j["data"]["settings"]["goal"] == 4, r.stderr[-300:])
        subprocess.run([sys.executable, str(TOOLS / "trips_tab.py"), "--merge", str(mf)], cwd=str(ROOT), env=env, capture_output=True)
        j, _ = get()
        check("O17 --merge twice doesn't duplicate", sum(t["title"] == "Merged" for t in j["data"]["trips"]) == 1)
        check("O18 the store file is valid JSON, written atomically (no temp files left)",
              json.loads((store / "trips.json").read_text()) and not [p for p in store.iterdir() if p.name not in ("trips.json", "trips.json.lock")],
              [p.name for p in store.iterdir()])

        ui(base, tid, fails)
    finally:
        srv.terminate()
        srv.wait(5)


def ui(base, tid, fails_):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("SKIP U: playwright not installed")
        return
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1400, "height": 900})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.add_init_script("window.TRIPS_API = %s; try { localStorage.clear(); } catch (e) {}" % json.dumps(base))
        pg.goto((ROOT / "editor.html").as_uri())
        pg.wait_for_function("!!(window.__tripsShow && window.showView)", timeout=20000)
        pg.keyboard.press("Control+Alt+9")
        pg.wait_for_selector("#app-trips:not([hidden]) .tr-card", timeout=15000)
        check("U1 Ctrl+Alt+9 opens the Trips tab", pg.is_visible("#app-trips") and not pg.is_visible("#editor-root") if pg.query_selector("#editor-root") else pg.is_visible("#app-trips"))
        yr = pg.evaluate("window.__trips.year")
        check("U2 opens on the year of the next planned trip", yr == 2027, yr)
        check("U3 year chips 2017 .. next year, 2027 marked as planned", pg.query_selector('[data-year="2017"]') is not None
              and pg.query_selector('[data-year="2027"] .dot') is not None)
        goal = pg.inner_text(".tr-goal")
        check("U4 the goal meter: 2 planned trips start in 2027, goal 4 (merged)", "2 of 4 trips" in goal and pg.eval_on_selector_all(".tr-goal .pip.planned", "e => e.length") == 2
          and pg.eval_on_selector_all(".tr-goal .pip", "e => e.length") == 4, goal)
        card = '#tr-card-' + tid
        pg.click(card + ' [data-act="days"]')
        pg.wait_for_selector(card + " .tr-dc")
        cls = pg.get_attribute(card + ' [data-day="2027-10-11"]', "class")
        check("U5 the day strip: Columbus Day is a holiday, not clickable", "holiday" in cls and pg.is_disabled(card + ' [data-day="2027-10-11"]'), cls)
        pg.click(card + ' [data-day="2027-10-08"]')
        pg.wait_for_function("document.querySelector('%s [data-day=\"2027-10-08\"]').classList.contains('wfa')" % card, timeout=5000)
        check("U6 a click turns a PTO day into WFA (saved)", True)
        link = pg.query_selector(card + " a.tr-link")
        check("U7 the trip's link opens in a new tab", link is None or (link.get_attribute("target") == "_blank" and "noopener" in link.get_attribute("rel")))
        pg.fill('form[data-form="wish"] [name="country"]', "Peru")
        pg.fill('form[data-form="wish"] [name="note"]', "Machu Picchu")
        pg.click('form[data-form="wish"] button[type="submit"]')
        pg.wait_for_function("window.__trips.data.wishlist.some(w => w.note === 'Machu Picchu')", timeout=5000)
        check("U8 add a wish by country name", True)
        n0 = pg.evaluate("window.__trips.data.wishlist.map(w => w.id)")
        pg.click('[data-wid="%s"] [data-wmove="-1"]' % n0[-1])
        pg.wait_for_function("window.__trips.data.wishlist.map(w => w.id).indexOf(%s) === %d" % (json.dumps(n0[-1]), len(n0) - 2), timeout=5000)
        check("U9 move a wish up", True)
        pg.fill('#tr-pto [name="annual"]', "22")
        pg.click('#tr-pto button[type="submit"]')
        pg.wait_for_function("window.__trips.data.settings.pto.annual === 22", timeout=5000)
        check("U10 PTO settings save", "22" in pg.inner_text("#tr-pto .tr-stat"))
        pg.click('[data-year="2019"]')
        titles = pg.eval_on_selector_all(".tr-card .nm", "e => e.map(x => x.textContent)")
        check("U11 a past year lists its trips, inferred", titles == ["Testland & Otherland"] and pg.query_selector(".tr-tag.inferred"), titles)
        try:
            pg.wait_for_function("window.__trips.mapState === 'ready' || window.__trips.mapState === 'failed'", timeout=30000)
            pg.wait_for_timeout(1500)
            ms, pins = pg.evaluate("[window.__trips.mapState, window.__trips.pinCount]")
            if ms == "ready":
                check("U12 the map draws a pin per visited country and wish", pins >= 3, pins)
            else:
                print("SKIP U12: cdn.amcharts.com unreachable (the tab says so on the map)")
        except Exception as e:
            check("U12 map state", False, e)
        check("U13 no page errors", not errs, errs)
        m = b.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        m.add_init_script("window.TRIPS_API = %s;" % json.dumps(base))
        m.goto((ROOT / "editor.html").as_uri() + "#trips")
        m.wait_for_selector("#app-trips:not([hidden]) .tr-card", timeout=15000)
        sw = m.evaluate("[document.documentElement.scrollWidth, document.getElementById('trips-root').scrollWidth]")
        check("U14 390 px: no sideways scroll", sw[0] <= 390 and sw[1] <= 390, sw)
        b.close()


if __name__ == "__main__":
    main()
    print("all passed" if not fails else "%d failed: %s" % (len(fails), ", ".join(fails)))
    sys.exit(1 if fails else 0)

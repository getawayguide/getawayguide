"""The editor efficiency fixes of 2026-11-21 (editor-perf agent) change how fast things happen, never what happens.
Each check runs the code as it was before the fix beside the code as it is now, on scratch copies, and asserts
the same result. Nothing outside .tmp/ is written.

  W1  photo_editor._task_watch_pass: the comment stores are parsed again only when a file changed, yet every tick
      hands _answer_tasks the same threads, in the same order, as the old re-parse of every store every 2 s did
      (malformed stores, non-dict threads, missing ids, threads in flight, files changed, added, deleted)
  W2  the same pass over a copy of the real stores: identical dispatches, and how much faster a tick is

    python tools/test_editor_perf.py
"""
import json
import os
import pathlib
import shutil
import sys
import threading
import time

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
os.environ.pop("PHOTO_EDITOR_NO_WORKER", None)          # the pass returns early on a test server; here it must run
import photo_editor as pe  # noqa: E402

SCR = ROOT / ".tmp" / "editor_perf" / "test_scratch"
checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:600]), flush=True)


# ---------------------------------------------------------------- the loop body as it was before the fix (2026-11-21)
def old_pass(comments_dir):
    for f in (comments_dir.glob("*.json") if comments_dir.exists() else []):
        if f.stem.startswith("test__") or f.stem == "x" or ".before-" in f.name or ".corrupt-" in f.name:
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("threads"), list):
                continue
            pe._answer_tasks(f.stem, data)
        except Exception:
            continue


class Recorder:
    """stands in for the two ways _answer_tasks starts an answer (a thread, or claude_answer.py with an API key)"""
    def __init__(self):
        self.calls = []

    def __call__(self, key, tid):
        self.calls.append((key, tid))


def run(pass_fn, ticks, api_key=False):
    """ticks: list of callables that change the scratch stores before each tick. Returns the dispatches per tick."""
    rec = Recorder()
    saved = (pe._answer_safely, pe._env_key, pe.subprocess.Popen, pe._redline.COMMENTS)
    pe._answering.clear()
    pe._answer_safely = rec
    pe._env_key = lambda k: "sk-test" if api_key else ""

    class FakePopen:
        def __init__(self, cmd, **kw):
            rec.calls.append((cmd[2], cmd[3]))
    pe.subprocess.Popen = FakePopen
    pe._redline.COMMENTS = SCR
    orig_thread = pe.threading.Thread

    class SyncThread:                                  # run the answer at once, so the order is deterministic
        def __init__(self, target=None, args=(), daemon=None, **kw):
            self.t, self.a = target, args

        def start(self):
            self.t(*self.a)
    pe.threading.Thread = SyncThread
    out = []
    try:
        for change in ticks:
            change()
            n = len(rec.calls)
            pass_fn()
            out.append(rec.calls[n:])
    finally:
        pe._answer_safely, pe._env_key, pe.subprocess.Popen, pe._redline.COMMENTS = saved
        pe.threading.Thread = orig_thread
        pe._answering.clear()
    return out


def write(name, obj, raw=None):
    p = SCR / (name + ".json")
    p.write_text(raw if raw is not None else json.dumps(obj), encoding="utf-8")
    return p


def thread(tid, kind="task", status="sent", edit=None):
    d = {"id": tid, "kind": kind, "status": status}
    if edit is not None:
        d["edit"] = edit
    return d


def fresh():
    shutil.rmtree(SCR, ignore_errors=True)
    SCR.mkdir(parents=True)


def scenario():
    """a list of changes, one per tick; the same list is replayed for the old and the new pass"""
    def t0():
        fresh()
        write("a", {"threads": [thread("a1"), thread("a2", kind="comment"), thread("a3", status="done"), thread("a4", edit="x"),
                                thread("a5", kind="rewrite")]})
        write("b", {"threads": [thread("b1"), "not a dict", thread("b2")]})          # the old loop stops at the string
        write("c", {"threads": [thread("c1"), {"kind": "task", "status": "sent"}, thread("c2")]})   # no id: stops there
        write("d", ["a list, not a store"])
        write("e", None, raw="{ not json")
        write("f", {"threads": "nope"})
        write("test__g", {"threads": [thread("g1")]})
        write("h.before-1", {"threads": [thread("h1")]})
        write("x", {"threads": [thread("x1")]})
        write("i", {"threads": [thread("i1", kind="task", status="sent"), thread(["unhashable"]), thread("i2")]})
        write("j", {"threads": []})
    def t1():
        pass                                           # nothing changed: the in-flight set keeps them from going twice
    def t2():
        pe._answering.discard("a1")                    # an answer finished but wrote nothing: the old loop sends it again
    def t3():
        write("b", {"threads": [thread("b1"), thread("b2"), thread("b3")]})   # a store rewritten
        pe._answering.discard("b1")
    def t4():
        write("e", {"threads": [thread("e1")]})        # the broken store repaired
        (SCR / "j.json").unlink()                      # a store deleted
        write("k", {"threads": [thread("k1", kind="rewrite")]})   # one added
    def t5():
        pe._answering.clear()                          # everything finished: each candidate goes again
    def t6():
        p = SCR / "a.json"                             # same size, new content, mtime moved on
        before = p.stat().st_size
        txt = p.read_text(encoding="utf-8").replace('"done"', '"sent"')       # a3 becomes a task waiting for an answer
        p.write_text(txt, encoding="utf-8")
        assert p.stat().st_size == before
        pe._answering.clear()
    return [t0, t1, t2, t3, t4, t5, t6]


def main():
    have = hasattr(pe, "_task_watch_pass")
    ok("W1 (setup) photo_editor has _task_watch_pass", have)
    if not have:
        return
    for api in (False, True):
        old = run(lambda: old_pass(SCR), scenario(), api_key=api)
        pe._tw_cache.clear()
        new = run(pe._task_watch_pass, scenario(), api_key=api)
        ok(f"W1 the new pass dispatches exactly what the old one did, tick by tick ({'API key' if api else 'worker'})", old == new, (old, new))
        ok(f"W1 (sanity) the scenario dispatches something on several ticks ({'API key' if api else 'worker'})",
           sum(1 for t in old if t) >= 4 and any(t == [] for t in old), old)

    # W2: a copy of the real stores, three ticks, then one store touched
    real = pe._redline.COMMENTS
    fresh()
    n = 0
    for f in real.glob("*.json"):
        shutil.copy2(f, SCR / f.name); n += 1
    ticks = [lambda: None] * 3
    old = run(lambda: old_pass(SCR), ticks)
    pe._tw_cache.clear()
    new = run(pe._task_watch_pass, ticks)
    ok(f"W2 {n} copied stores: the same dispatches as before", old == new, (old, new))

    def timed(fn, reps=10):
        best = []
        for _ in range(reps):
            t = time.perf_counter(); fn(); best.append(time.perf_counter() - t)
        return sorted(best)[len(best) // 2] * 1000
    saved = pe._answer_tasks, pe._redline.COMMENTS
    pe._answer_tasks = lambda k, d: None
    pe._redline.COMMENTS = SCR
    try:
        t_old = timed(lambda: old_pass(SCR))
        pe._tw_cache.clear(); pe._task_watch_pass()
        t_new = timed(pe._task_watch_pass)
    finally:
        pe._answer_tasks, pe._redline.COMMENTS = saved
    print(f"     one tick over {n} stores: before {t_old:.1f} ms, after {t_new:.1f} ms", flush=True)
    ok("W2 an unchanged tick is at least 3x cheaper than re-parsing every store", t_new * 3 < t_old, (t_old, t_new))



# ---------------------------------------------------------------- G: photo_geo's place index (editor-perf 2026-11-21)
def old_build(g):
    """photo_geo._build as it was before 2026-11-21, word for word, its helpers taken from the module"""
    ROOT, _clean_name, _norm, _hav, _radius = g.ROOT, g._clean_name, g._norm, g._hav, g._radius
    import glob, json, re
    from pathlib import Path
    places, cities = [], []
    # 1. city maps: curated POI names, and the city itself
    for f in glob.glob(str(ROOT / "tools" / "city_maps" / "*.json")):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        city = d.get("city") or Path(f).stem.title()
        c = d.get("center") or {}
        if "lat" in c and "lon" in c:
            cities.append({"name": city, "lat": c["lat"], "lon": c["lon"], "r": 7000})
        for p in d.get("pois", []) + d.get("day_trips", []):
            if "lat" in p and "lon" in p and p.get("name"):
                places.append({"name": _clean_name(p["name"]), "lat": p["lat"], "lon": p["lon"], "src": 0})
    # 2. itinerary stops: cities/towns with coordinates
    for f in glob.glob(str(ROOT / "tools" / "itinerary_maps" / "*.json")):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        for s in d.get("stops", []):
            if "lat" in s and "lon" in s and s.get("name"):
                cities.append({"name": _clean_name(s["name"]), "lat": s["lat"], "lon": s["lon"], "r": 9000})
    # 3. every Google Maps place link on the site: the pin is the LAST !3d!4d in
    #    the URL (an earlier pair is the map's previous context)
    # greedy [^"]* so the LAST !3d!4d pair in the URL is captured: a Maps URL
    # often carries an earlier pair for the previous place the map was showing
    link = re.compile(r'<a href="https://www\.google\.com/maps/place/[^"]*?!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)(?![^"]*!3d)[^"]*"[^>]*>(.*?)</a>', re.S)
    for f in (glob.glob(str(ROOT / "*" / "*.html")) + [str(p) for p in __import__("draft_paths").draft_pages()]):
        try:
            s = Path(f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in link.finditer(s):
            name = _clean_name(m.group(3))
            if 2 <= len(name) <= 60 and not name.lower().startswith(("http", "more in", "link")):
                places.append({"name": name, "lat": float(m.group(1)), "lon": float(m.group(2)), "src": 1})
    # dedupe: same spot within 80 m is one place; curated names win, then the
    # first (usually the field-notes bold lead) — and drop a leading "the"
    places.sort(key=lambda p: (p["src"], len(p["name"])))
    # a link whose text IS a city name ("Antigua", "Yerevan") is the city's pin,
    # not a place to photograph: it becomes a city entry, never a POI, so it
    # cannot be folded into whatever POI happens to sit nearest that pin
    city_names = {_norm(c["name"]) for c in cities}
    merged = []
    for p in places:
        nm = re.sub(r"^(the|el|la|los|las)\s+", "", p["name"], flags=re.I) or p["name"]
        nn = _norm(nm)
        if nn in city_names:
            if not any(_hav(c["lat"], c["lon"], p["lat"], p["lon"]) < 3000 for c in cities):
                cities.append({"name": nm, "lat": p["lat"], "lon": p["lon"], "r": 7000})
            continue
        for q in merged:
            if abs(q["lat"] - p["lat"]) > 0.01 or abs(q["lon"] - p["lon"]) > 0.013:
                continue
            d = _hav(q["lat"], q["lon"], p["lat"], p["lon"])
            qn = _norm(q["name"])
            # the same pin linked twice, or "Cascade" next to "Cascade Complex":
            # one place, however many names the articles used for it
            # 25 m is the same pin linked twice; anything wider merged neighbours
            # (a cafe 60 m from a bar became an alias of it, so photos of one
            # filtered under the other's name)
            if d < 25 or (d < 700 and nn and qn and (nn in qn or qn in nn)):
                q["aliases"].add(nn)
                break
        else:
            merged.append({"name": nm, "lat": p["lat"], "lon": p["lon"], "r": _radius(nm),
                           "aliases": {_norm(nm)}})
    cmerged = []
    for c in sorted(cities, key=lambda c: -c["r"]):
        if not any(_hav(q["lat"], q["lon"], c["lat"], c["lon"]) < 3000 for q in cmerged):
            cmerged.append(c)
    # each place remembers its group: the nearest city within 60 km, else itself
    for p in merged:
        best = min(((_hav(p["lat"], p["lon"], c["lat"], c["lon"]), c["name"]) for c in cmerged),
                   default=(None, None))
        p["city"] = best[1] if best[0] is not None and best[0] < 60000 else "Other"
        p["aliases"] = sorted(p["aliases"])
    return merged, cmerged


def geo_checks():
    import math
    import photo_geo as g
    import draft_paths
    t_old = t_new = 9e9
    for _ in range(2):                               # each twice, alternating, the faster of each: the disk cache is warm for both
        t = time.perf_counter(); want = old_build(g); t_old = min(t_old, time.perf_counter() - t)
        t = time.perf_counter(); got = g._build(); t_new = min(t_new, time.perf_counter() - t)
    ok(f"G1 the place index of the real site is the same, place for place and in order ({len(got[0])} places, {len(got[1])} cities)",
       got == want, next(((i, a, b) for i, (a, b) in enumerate(zip(got[0], want[0])) if a != b), (len(got[0]), len(want[0]))))
    print(f"     building it: before {t_old:.2f} s, after {t_new:.2f} s", flush=True)
    ok("G1 building it is at least 3x faster", t_new * 3 < t_old, (t_old, t_new))

    # G2: made-up sources with the awkward cases: cell edges, duplicates 20 m apart, names inside names, the poles, the
    # date line, a coordinate that is NaN or infinite, a city that is also a link, places with no city within 60 km
    import random
    rnd = random.Random(1121)
    base = SCR / "geo"
    shutil.rmtree(base, ignore_errors=True)
    (base / "tools" / "city_maps").mkdir(parents=True); (base / "tools" / "itinerary_maps").mkdir(parents=True); (base / "zz").mkdir()
    pois, stops, links = [], [], []
    names = ["Cascade", "Cascade Complex", "The Old Bazaar", "Old Bazaar", "Lake View", "Mirador Alto", "Cafe Uno", "Bar Dos",
             "Fortress Hill", "Hill", "Temple of Dawn", "Dawn", "Main Square", "Zz City"]
    for i in range(1400):
        lat = rnd.choice([0.0, 0.01, -0.01, 0.0099999, 0.0100001, 45.03, 45.0300001, -33.92, 89.99, -89.99, 12.345678]) + rnd.uniform(-0.02, 0.02)
        lon = rnd.choice([0.0, 0.013, -0.013, 0.0129999, 179.995, -179.995, 19.85, -70.6]) + rnd.uniform(-0.03, 0.03)
        nm = rnd.choice(names) + ("" if rnd.random() < 0.6 else " " + str(rnd.randint(1, 40)))
        (pois if i % 3 == 0 else links).append((nm, lat, lon))
    for i in range(60):
        stops.append(("Town " + str(i), rnd.uniform(-60, 60), rnd.uniform(-170, 170)))
    stops += [("Zz City", 45.03, 19.85), ("Polar", 89.5, 0.0), ("Edge", -0.3, 179.9)]
    def cm(extra):
        (base / "tools" / "city_maps" / "zz.json").write_text(json.dumps({"city": "Zz City", "center": {"lat": 45.03, "lon": 19.85},
            "pois": [{"name": n, "lat": a, "lon": b} for n, a, b in pois] + extra, "day_trips": []}), encoding="utf-8")
    cm([])
    (base / "tools" / "itinerary_maps" / "zz.json").write_text(json.dumps({"stops": [{"name": n, "lat": a, "lon": b} for n, a, b in stops]}), encoding="utf-8")
    html = "".join(f'<a href="https://www.google.com/maps/place/x/@1,2,3z/data=!3d{a:.7f}!4d{b:.7f}">{n}</a>\n' for n, a, b in links)
    (base / "zz" / "page.html").write_text(html, encoding="utf-8")
    saved = g.ROOT, draft_paths.draft_pages
    g.ROOT = base
    draft_paths.draft_pages = lambda *a, **k: []
    try:
        ok("G2 made-up places with cell edges, poles and the date line: the same index", g._build() == old_build(g))
        def outcome(fn):
            try:
                return json.dumps(fn(), default=str)                     # NaN != NaN, so compare the text
            except Exception as e:
                return "raised %s: %s" % (type(e).__name__, e)
        cm([{"name": "Nowhere", "lat": float("nan"), "lon": 1.0}, {"name": "Cascade 99", "lat": 0.004, "lon": float("nan")}])
        a, b = outcome(g._build), outcome(lambda: old_build(g))
        ok("G2 with NaN coordinates among them: the same index", a == b and not a.startswith("raised"), (a[:200], b[:200]))
        cm([{"name": "Far", "lat": float("inf"), "lon": 2.0}])
        a2, b2 = outcome(g._build), outcome(lambda: old_build(g))
        ok("G2 with an infinite coordinate: the same outcome (both raise the same error)", a2 == b2, (a2[:200], b2[:200]))
        cm([{"name": "Strange", "lat": "12.5", "lon": 3.0}])
        a3, b3 = outcome(g._build), outcome(lambda: old_build(g))
        ok("G2 with a coordinate written as text: the same outcome", a3 == b3, (a3[:200], b3[:200]))
        cm([])
        a = g._build()
        n = sum(1 for p in a[0] if p["city"] != "Other")
        ok("G2 (sanity) the made-up index has merges, aliases and places both with and without a city",
           len(a[0]) < len(pois) + len(links) and any(len(p["aliases"]) > 1 for p in a[0]) and 0 < n < len(a[0]), (len(a[0]), n))
    finally:
        g.ROOT, draft_paths.draft_pages = saved
        shutil.rmtree(base, ignore_errors=True)


def geo_names_check():
    """G3: folder_geo's list of the place names its groups use (the alias table it sends)"""
    import random
    import photo_geo as g
    places, _ = g.places_index()
    rnd = random.Random(7)
    for n in (0, 1, 40, 900):
        groups = {}
        for pl in rnd.sample(places, min(n, len(places))):
            place, city = g.assign(pl["lat"] + rnd.uniform(-0.001, 0.001), pl["lon"] + rnd.uniform(-0.001, 0.001))
            groups.setdefault(city, {}); groups[city][place] = groups[city].get(place, 0) + 1
        out_groups = [{"city": c, "n": sum(pl.values()), "places": [{"name": k, "n": v} for k, v in pl.items()]} for c, pl in groups.items()]
        t = time.perf_counter()
        old = sorted({p["name"] for p in places if any(p["name"] == x["name"] for gg in out_groups for x in gg["places"])})
        t_old = time.perf_counter() - t
        t = time.perf_counter(); new = g._names_in(places, out_groups); t_new = time.perf_counter() - t
        ok(f"G3 {n} photos' places: the same names as before ({len(new)} names; {t_old * 1000:.0f} ms before, {t_new * 1000:.1f} ms after)", old == new, (old[:5], new[:5]))

def fetch(port, path, headers=None):
    import urllib.request, urllib.error
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, dict(r.headers), r.read(), time.perf_counter() - t
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read(), time.perf_counter() - t


def site_files():
    """S1: /site/ answers the same bytes and headers as before, in 64 KB pieces, and much sooner"""
    import socket, subprocess, urllib.parse
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    env = dict(os.environ, PHOTO_EDITOR_PORT=str(port), PHOTO_EDITOR_NO_WORKER="1", PYTHONIOENCODING="utf-8")
    srv = subprocess.Popen([sys.executable, str(ROOT / "tools" / "photo_editor.py")], cwd=str(ROOT), env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for _ in range(120):
            try:
                fetch(port, "/api/build"); break
            except Exception:
                time.sleep(0.5)
        big = "/site/editor.html"
        photo = next((p for p in sorted((ROOT / "Images" / "web" / "Greece").rglob("*-3x.jpg"))), None)
        paths = [big, "/site/styles.css", "/site/" + urllib.parse.quote(str(photo.relative_to(ROOT)).replace("\\", "/")) if photo else big,
                 "/site/no/such/file.html"]
        client = pe.app.test_client()
        drop = {"Date", "Server", "Connection", "Keep-Alive"}
        for p in paths:
            st, hd, body, _ = fetch(port, p)
            ref = client.get(p)
            same = st == ref.status_code and body == ref.data and {k: v for k, v in hd.items() if k not in drop} == {k: v for k, v in ref.headers.items() if k not in drop}
            ok(f"S1 {p[:60]}: the served answer equals the app's own (status {st}, {len(body)} bytes)", same,
               (st, ref.status_code, len(body), len(ref.data), hd, dict(ref.headers)))
            if p == big:
                ok("S1 the editor page arrives byte for byte as it is on disk", body == (ROOT / "editor.html").read_bytes())
                etag = hd.get("ETag")
                st2, _h, b2, _ = fetch(port, p, {"If-None-Match": etag} if etag else {})
                ok("S1 a revalidation still answers 304 with no body", (st2, b2) == (304, b""), (st2, len(b2)))
                st3, h3, b3, _ = fetch(port, p, {"Range": "bytes=70000-200099"})
                ok("S1 a Range request still answers 206 with exactly those bytes", st3 == 206 and b3 == (ROOT / "editor.html").read_bytes()[70000:200100], (st3, len(b3)))
        times = sorted(fetch(port, big)[3] for _ in range(5))
        print(f"     {big}: median {times[2] * 1000:.0f} ms over 5", flush=True)
        ok("S1 the editor page (about 1 MB) is served in under 1.2 s (8 KB pieces took 1.6-2.3 s)", times[2] < 1.2, times)
        old = os.environ.get("OLD_PORT")             # a server still running the code from before the fix: compare with it too
        if old:
            for p in paths:
                a, b = fetch(int(old), p), fetch(port, p)
                ok(f"S1 the same as the pre-fix server: {p[:60]}", a[0] == b[0] and a[2] == b[2] and
                   {k: v for k, v in a[1].items() if k not in drop} == {k: v for k, v in b[1].items() if k not in drop}, (a[:2], b[:2]))
            to = sorted(fetch(int(old), big)[3] for _ in range(5))
            print(f"     pre-fix server: median {to[2] * 1000:.0f} ms", flush=True)
    finally:
        srv.terminate()


try:
    main()
    geo_checks()
    geo_names_check()
    site_files()
finally:
    shutil.rmtree(SCR, ignore_errors=True)
bad = [c for c in checks if not c[1]]
print(f"\n{len(checks) - len(bad)}/{len(checks)} checks passed")
sys.exit(1 if bad else 0)

"""Tests for the late stores (2026-12-04, get apps/.tmp/cloud_editor_v2/box_state): Covers' records, the straighten
records and the Launch tab's plan and ticks moved under Drafts/_state/ like the phase 2 stores, the files that travel
between the laptop, the cloud's D1 and the editor box (state_paths.CARRIED), their merge (state_merge "store"), and
`state_migrate.py --add`.

    python tools/test_state_paths_box.py

  L  state_paths: the tmp position is byte for byte the old paths; the drafts position uses a late store only once
     STATE_ROOT.json lists it (before that, the old file), switches at the next use when the marker changes (no restart),
     and a real checkout with no marker is still an error; CARRIED names map to the right file in both positions, and a
     scratch copy's stars file is never the real ~/Backup/_meta one
  T  the tools ask state_paths at each use: hero_picker, photo_editor's straighten records, prelaunch's plan and ticks,
     fit_backgrounds, sync_guides and photo_editor's card crops (a test's own Path still wins where a test sets one)
  M  state_merge "store": keys and fields merge, a shortlist merges as a set, the same field set differently is a clash,
     the file keeps its writer's format; the git driver on a scratch repo
  A  state_migrate --add on a scratch copy: copies only what is missing, never over a file already in _state/, lists the
     stores, carries a write made to the old file meanwhile (copied or merged), refuses a folder that was never migrated

Scratch only: a temp folder, removed at the end. The real stores are hashed before and after and must not move.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
NOWIN = 0x08000000 if sys.platform == "win32" else 0
PASS, FAIL = [], []


def ok(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  -> " + str(detail)[:600]), flush=True)


def real_files():
    meta = Path.home() / "Backup" / "_meta"
    fs = [meta / "ratings.json", meta / "picks.json"] + [ROOT / ".tmp" / n for n in ("hero_picks.json", "hero_stars.json",
                                                                                     "thumb_picks.json", "straighten.json")]
    fs += [ROOT / ".tmp" / "prelaunch" / n for n in ("plan.json", "ticks.json")]
    st = ROOT / "Drafts" / "_state"                 # the stores this code could reach (the queue and Shadow move on their own)
    for sub in ("picks", "covers", "photos", "launch"):
        if (st / sub).is_dir():
            fs += [p for p in (st / sub).rglob("*") if p.is_file()]
    fs.append(st / "STATE_ROOT.json")
    out = {}
    for f in fs:
        try:
            out[str(f)] = (f.stat().st_mtime_ns, hashlib.sha256(f.read_bytes()).hexdigest())
        except OSError:
            pass
    return out


BEFORE = real_files()
SCR = Path(tempfile.mkdtemp(prefix="statebox-"))
print("scratch:", SCR, flush=True)
# every setting from this test, none from the real .env (BLOG_STATE=drafts on the XPS)
for k in ("BLOG_STATE", "BLOG_STATE_DIR", "BLOG_META_DIR"):
    os.environ.pop(k, None)
os.environ["BLOG_STATE_DOTENV"] = "none"
os.environ["BLOG_META_DIR"] = str(SCR / "meta")

import state_paths as sp  # noqa: E402
import state_merge as sm  # noqa: E402
import state_migrate as smig  # noqa: E402


def setmode(m, state_dir=None):
    os.environ["BLOG_STATE"] = m
    if state_dir is None:
        os.environ.pop("BLOG_STATE_DIR", None)
    else:
        os.environ["BLOG_STATE_DIR"] = str(state_dir)


def marker(d, stores):
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    (d / sp.MARKER).write_text(json.dumps({"layout": {s: sp.LAYOUT[s] for s in stores}}), encoding="utf-8")
    sp._LAYOUT_SEEN.clear()


R = ROOT
try:
    # ====================================================================================== L: the helper
    setmode("tmp")
    want = {"covers": R / ".tmp" / "hero_picks.json", "stars": R / ".tmp" / "hero_stars.json", "thumbs": R / ".tmp" / "thumb_picks.json",
            "straighten": R / ".tmp" / "straighten.json", "plan": R / ".tmp" / "prelaunch" / "plan.json",
            "ticks": R / ".tmp" / "prelaunch" / "ticks.json"}
    got = {"covers": sp.covers_file("hero_picks.json"), "stars": sp.covers_file("hero_stars.json"), "thumbs": sp.covers_file("thumb_picks.json"),
           "straighten": sp.straighten_file(), "plan": sp.launch_file("plan.json"), "ticks": sp.launch_file("ticks.json")}
    ok("L1 tmp position: every late store is exactly its old path", got == want, {k: (str(got[k]), str(want[k])) for k in got if got[k] != want[k]})
    ok("L2 tmp position: the cloud's names map to the old files (the stars file to ~/Backup/_meta, here BLOG_META_DIR)",
       sp.disk(".tmp/hero_picks.json") == want["covers"] and sp.disk(".tmp/prelaunch/ticks.json") == want["ticks"]
       and sp.disk(".tmp/_meta/ratings.json") == SCR / "meta" / "ratings.json", (sp.disk(".tmp/_meta/ratings.json"),))
    ok("L3 tmp position: a scratch copy's stars file is its own, never ~/Backup/_meta",
       sp.disk(".tmp/_meta/ratings.json", root=SCR / "blog") == SCR / "blog" / ".tmp" / "_meta" / "ratings.json")
    try:
        sp.covers_file("other.json")
        ok("L4 a name that is not a Covers store is refused", False)
    except ValueError:
        ok("L4 a name that is not a Covers store is refused", True)

    st = SCR / "state_real"                 # stands in for the real checkout's Drafts/_state (BLOG_STATE_DIR)
    setmode("drafts", st)
    try:
        sp.covers_file("hero_picks.json")
        ok("L5 drafts position, no migrated folder: an error, never the old file quietly", False)
    except sp.StateNotReady:
        ok("L5 drafts position, no migrated folder: an error, never the old file quietly", True)
    marker(st, ["redline", "queue", "push", "picks", "social", "shadow"])
    got = {"covers": sp.covers_file("hero_picks.json"), "straighten": sp.straighten_file(), "plan": sp.launch_file("plan.json")}
    ok("L6 drafts position, a folder migrated before 2026-12-04: the late stores stay the old files",
       got == {"covers": want["covers"], "straighten": want["straighten"], "plan": want["plan"]}, got)
    ok("L7 ... and the phase 2 stores are under it as before", sp.ratings_file() == st / "picks" / "ratings.json"
       and sp.disk(".tmp/_meta/ratings.json") == st / "picks" / "ratings.json", sp.ratings_file())
    marker(st, ["redline", "queue", "push", "picks", "social", "shadow", "covers", "photos", "launch"])
    got = {"covers": sp.covers_file("hero_picks.json"), "straighten": sp.straighten_file(), "plan": sp.launch_file("plan.json"),
           "ticks": sp.disk(".tmp/prelaunch/ticks.json")}
    ok("L8 the marker lists them: the next use is under _state/ (no reload of anything)",
       got == {"covers": st / "covers" / "hero_picks.json", "straighten": st / "photos" / "straighten.json",
               "plan": st / "launch" / "plan.json", "ticks": st / "launch" / "ticks.json"}, got)
    ok("L9 every CARRIED name maps under the state folder, at its carried_layout path",
       all(sp.disk(rel) == st / sp.carried_layout(rel)[len("_state/"):] for rel in sp.CARRIED), [(r, str(sp.disk(r))) for r in sp.CARRIED])
    ok("L10 carried(): the seven names, nothing else", [r for r in sp.CARRIED if sp.carried(r)] == list(sp.CARRIED)
       and not sp.carried(".tmp/redline/_comments/x.json") and not sp.carried("Drafts/Upcoming/a/b.html") and not sp.carried(".tmp/hero_picks.json.tmp"))
    scr_root = SCR / "blog"
    ok("L11 a scratch copy with no marker lays its late stores out itself", sp.covers_file("hero_stars.json", root=scr_root)
       == scr_root / "Drafts" / "_state" / "covers" / "hero_stars.json")
    marker(scr_root / "Drafts" / "_state", ["picks"])
    ok("L12 a scratch copy whose marker does not list them keeps the old files",
       sp.straighten_file(root=scr_root) == scr_root / ".tmp" / "straighten.json")
    shutil.rmtree(scr_root / "Drafts")
    rows = dict(sp.describe())
    ok("L13 `state_paths.py` lists the late stores", all(k in rows for k in ("covers", "straighten", "launch")), rows)
    setmode("tmp")

    # ====================================================================================== T: the tools
    code = r"""
import json, os, sys
sys.path.insert(0, '.')
os.environ.setdefault('PHOTO_EDITOR_NO_WORKER', '1')
import hero_picker as hp, prelaunch as pl, fit_backgrounds as fb, sync_guides as sg
out = {'hp.picks': str(hp._store('hero_picks.json')), 'hp.stars': str(hp._store('hero_stars.json')),
       'hp.thumbs': str(hp._store('thumb_picks.json')), 'pl.plan': str(pl._plan_path()), 'pl.ticks': str(pl._ticks_path())}
hp.PICKS = os.path.join(os.environ['T_SCR'], 'mine.json')
out['hp.override'] = str(hp._store('hero_picks.json'))
pl.PLAN = os.path.join(os.environ['T_SCR'], 'plan.json')
out['pl.override'] = str(pl._plan_path())
if os.environ.get('WITH_PE'):
    import photo_editor as pe
    out['pe.straighten'] = str(pe._straighten_path())
    pe.SOURCES[:] = [{'label': 'Images/ (repo archive)', 'path': 'x'}, {'label': 'Backup (blog picks)', 'path': 'y'}]
    out['pe.label'] = pe._straighten_here({'angle': 1.5, 'src': {'root': 5, 'path': 'A/IMG.HEIC', 'label': 'Backup (blog picks)'}})['src']['root']
    out['pe.nolabel'] = pe._straighten_here({'angle': 1.5, 'src': {'root': 5, 'path': 'A/IMG.HEIC'}})['src']['root']
print(json.dumps(out))
"""
    def tools(mode, state_dir=None, pe=False):
        env = {k: v for k, v in os.environ.items() if k not in ("BLOG_STATE", "BLOG_STATE_DIR")}
        env.update(BLOG_STATE=mode, T_SCR=str(SCR), PYTHONIOENCODING="utf-8")
        if state_dir:
            env["BLOG_STATE_DIR"] = str(state_dir)
        if pe:
            env["WITH_PE"] = "1"
        r = subprocess.run([sys.executable, "-c", code], cwd=str(HERE), env=env, capture_output=True, text=True, encoding="utf-8",
                           timeout=300, creationflags=NOWIN)
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            return {"error": (r.stderr or r.stdout)[-800:]}

    t = tools("tmp", pe=True)
    old = {"hp.picks": want["covers"], "hp.stars": want["stars"], "hp.thumbs": want["thumbs"], "pl.plan": want["plan"],
           "pl.ticks": want["ticks"], "pe.straighten": want["straighten"]}
    ok("T1 tmp position: hero_picker, prelaunch and the photo server name exactly the old files",
       all(Path(t.get(k, "")) == v for k, v in old.items()), t)
    ok("T1b a straighten record made on another computer (the box) finds its source here by its label; an old one is as it was",
       t.get("pe.label") == 1 and t.get("pe.nolabel") == 5, t)
    ok("T2 a test's own Path still wins (hero_picker.PICKS, prelaunch.PLAN)", t.get("hp.override") == str(SCR / "mine.json")
       and t.get("pl.override") == str(SCR / "plan.json"), t)
    t = tools("drafts", st)
    ok("T3 drafts position, stores listed: the tools name the _state/ files", Path(t.get("hp.picks", "")) == st / "covers" / "hero_picks.json"
       and Path(t.get("pl.ticks", "")) == st / "launch" / "ticks.json", t)
    marker(st, ["redline", "queue", "push", "picks", "social", "shadow"])
    t = tools("drafts", st)
    ok("T4 drafts position, not migrated yet: the tools keep the old files", Path(t.get("hp.thumbs", "")) == want["thumbs"]
       and Path(t.get("pl.plan", "")) == want["plan"], t)
    src = {f: (HERE / f).read_text(encoding="utf-8") for f in ("fit_backgrounds.py", "sync_guides.py", "photo_editor.py", "hero_picker.py", "prelaunch.py")}
    inline = [f for f, s in src.items() for pat in ('".tmp" / "hero_picks.json"', '".tmp" / "thumb_picks.json"', '".tmp" / "hero_stars.json"',
                                                    '".tmp" / "straighten.json"', 'STATE / "plan.json"', 'STATE / "ticks.json"')
              if pat in s and "default=" not in s.split(pat)[0].rsplit("\n", 1)[-1]]
    ok("T5 no tool names a late store's path inline any more (each asks state_paths, its old path only as the default)", not inline, inline)

    # ====================================================================================== M: the merge
    d1 = lambda o: json.dumps(o, indent=1, ensure_ascii=False)
    base = {"Albania": {"path": "A/1.jpg", "angle": 0, "crops": {"desktop": 30}}, "Armenia": {"path": "B/1.jpg", "angle": 0}}
    ours = json.loads(json.dumps(base)); ours["Albania"]["angle"] = 1.5; ours["Chile"] = {"path": "C/9.jpg"}
    theirs = json.loads(json.dumps(base)); theirs["Albania"]["crops"]["desktop"] = 42; theirs["Armenia"]["sharpen"] = 30
    m = json.loads(sm.merge("store", d1(base), d1(ours), d1(theirs)))
    ok("M1 hero picks: new keys and different fields of one key merge", m["Albania"] == {"path": "A/1.jpg", "angle": 1.5, "crops": {"desktop": 42}}
       and m["Armenia"].get("sharpen") == 30 and "Chile" in m, m)
    bad = json.loads(json.dumps(base)); bad["Albania"]["angle"] = -2
    try:
        sm.merge("store", d1(base), d1(ours), d1(bad))
        ok("M2 the same field set differently on both sides is a clash", False)
    except sm.Clash as e:
        ok("M2 the same field set differently on both sides is a clash", "Albania/angle" in str(e), e)
    sb = {"Albania": ["a1", "a2"], "Chile": ["c1"]}
    so = {"Albania": ["a1", "a2", "a3"], "Chile": ["c1"]}
    stt = {"Albania": ["a2", "a4"], "Chile": ["c1"], "Peru": ["p1"]}
    m = json.loads(sm.merge("store", d1(sb), d1(so), d1(stt)))
    ok("M3 stars: a shortlist merges as a set (added on either side kept, removed on either side gone)",
       m == {"Albania": ["a2", "a3", "a4"], "Chile": ["c1"], "Peru": ["p1"]}, m)
    gone = dict(base); gone.pop("Armenia")
    chg = json.loads(json.dumps(base)); chg["Armenia"]["angle"] = 3
    try:
        sm.merge("store", d1(base), d1(gone), d1(chg))
        ok("M4 removed on one side, changed on the other: a clash", False)
    except sm.Clash:
        ok("M4 removed on one side, changed on the other: a clash", True)
    m = sm.merge("store", "", d1({"a": {"x": 1}}), d1({"b": {"y": 2}}))
    ok("M5 two first copies (no common one) merge key by key, in our format", json.loads(m) == {"a": {"x": 1}, "b": {"y": 2}}
       and m == d1({"a": {"x": 1}, "b": {"y": 2}}), m)
    plan_b = {"armenia": {"home_tile": "none", "at": "2026-12-01T10:00:00"}}
    plan_o = {"armenia": {"home_tile": "none", "at": "2026-12-03T10:00:00"}}
    plan_t = {"armenia": {"home_tile": "none", "at": "2026-12-04T09:00:00"}, "greece": {"at": "2026-12-04T09:00:00"}}
    m = json.loads(sm.merge("store", d1(plan_b), d1(plan_o), d1(plan_t)))
    ok("M6 launch plan: the later timestamp wins (MAX_KEYS)", m["armenia"]["at"] == "2026-12-04T09:00:00" and "greece" in m, m)
    asc = lambda o: json.dumps(o, indent=1)
    rb = {"Images/a.jpg": {"angle": 1.0, "src": {"root": 4, "path": "x"}}}
    ro = dict(rb, **{"Images/b.jpg": {"angle": -2.0, "src": {"root": 5, "path": "Türkiye/y"}}})
    rt = dict(rb, **{"Images/c.jpg": {"angle": 0.5, "src": {"root": 5, "path": "z"}}})
    m = sm.merge("store", asc(rb), asc(ro), asc(rt))
    ok("M7 straighten records keep their writer's format (indent 1, ASCII escapes)", m == asc(dict(ro, **{"Images/c.jpg": rt["Images/c.jpg"]})), m[:200])
    ok("M8 kind_for: the late stores are 'store', the stars file stays 'keys'",
       [sm.kind_for_logical(r) for r in sp.CARRIED] == ["store"] * 6 + ["keys"], [sm.kind_for_logical(r) for r in sp.CARRIED])
    # the git driver in a scratch repo
    g = SCR / "gitrepo"
    g.mkdir()
    def git(*a):
        return subprocess.run(["git", *a], cwd=str(g), capture_output=True, text=True, creationflags=NOWIN)
    git("init", "-q")
    files = {n: g / n for n in ("base", "ours", "theirs")}
    for n, o in (("base", sb), ("ours", so), ("theirs", stt)):
        files[n].write_text(d1(o), encoding="utf-8")
    r = subprocess.run([sys.executable, str(HERE / "state_merge.py"), str(files["base"]), str(files["ours"]), str(files["theirs"]),
                        "_state/covers/hero_stars.json"], cwd=str(g), capture_output=True, text=True, creationflags=NOWIN)
    ok("M9 the git driver merges _state/covers/hero_stars.json (exit 0, the result over ours)", r.returncode == 0
       and json.loads(files["ours"].read_text(encoding="utf-8"))["Albania"] == ["a2", "a3", "a4"], (r.returncode, r.stderr))
    for n, o in (("base", base), ("ours", ours), ("theirs", bad)):
        files[n].write_text(d1(o), encoding="utf-8")
    r = subprocess.run([sys.executable, str(HERE / "state_merge.py"), str(files["base"]), str(files["ours"]), str(files["theirs"]),
                        "_state/covers/hero_picks.json"], cwd=str(g), capture_output=True, text=True, creationflags=NOWIN)
    ok("M10 ... and a clash exits 1 with both copies kept in _state/conflicts/", r.returncode == 1
       and len(list((g / "_state" / "conflicts").glob("*hero_picks.json*"))) == 3, (r.returncode, r.stderr))

    # ====================================================================================== A: --add
    blog = SCR / "addblog"
    meta = SCR / "addmeta"
    (blog / ".tmp" / "prelaunch").mkdir(parents=True)
    meta.mkdir()
    (meta / "ratings.json").write_text('{"A/1.jpg": 4}', encoding="utf-8")
    (meta / "picks.json").write_text('{}', encoding="utf-8")
    hp_text = d1(base)
    (blog / ".tmp" / "hero_picks.json").write_text(hp_text, encoding="utf-8")
    (blog / ".tmp" / "hero_stars.json").write_text(d1(sb), encoding="utf-8")
    (blog / ".tmp" / "straighten.json").write_text(asc(rb), encoding="utf-8")
    (blog / ".tmp" / "prelaunch" / "plan.json").write_text(d1(plan_b), encoding="utf-8")
    target = blog / "Drafts" / "_state"
    target.mkdir(parents=True)
    (target / sp.MARKER).write_text(json.dumps({"made": "2026-12-01", "layout": {k: sp.LAYOUT[k] for k in ("redline", "queue", "push", "picks", "social", "shadow")},
                                                "stores": {"picks": {"files": 2, "bytes": 30}}}, indent=1), encoding="utf-8")
    (target / "covers").mkdir()
    (target / "covers" / "hero_stars.json").write_text(d1(so), encoding="utf-8")       # already there and different: kept
    sp._LAYOUT_SEEN.clear()
    setmode("tmp")
    lines = []
    res = smig.add_late(target, root=blog, log=lines.append)
    mk = json.loads((target / sp.MARKER).read_text(encoding="utf-8"))
    ok("A1 --add copies the missing late files byte for byte", (target / "covers" / "hero_picks.json").read_text(encoding="utf-8") == hp_text
       and (target / "photos" / "straighten.json").read_bytes() == (blog / ".tmp" / "straighten.json").read_bytes()
       and (target / "launch" / "plan.json").is_file(), res)
    ok("A2 ... never over a file already in _state/ (kept, reported)", json.loads((target / "covers" / "hero_stars.json").read_text(encoding="utf-8")) == so
       and res["covers"]["kept"] == ["covers/hero_stars.json"], res["covers"])
    ok("A3 ... counts a store file that has no old copy as absent (ticks.json, thumb_picks.json)", res["launch"]["absent"] == 1
       and res["covers"]["absent"] == 1, res)
    ok("A4 ... and lists the late stores in STATE_ROOT.json, keeping what was there",
       all(k in mk["layout"] for k in sp.LATE + ("redline", "picks")) and mk["made"] == "2026-12-01" and mk.get("added"), mk)
    ok("A5 the old files are left where they were (the rollback)", (blog / ".tmp" / "hero_picks.json").read_text(encoding="utf-8") == hp_text)
    # a write to the old place while --add runs: carried over (copied, or merged when _state/ moved too)
    shutil.rmtree(target / "covers"); shutil.rmtree(target / "photos"); shutil.rmtree(target / "launch")
    (target / sp.MARKER).write_text(json.dumps({"layout": {"picks": "picks"}}), encoding="utf-8")
    real_merge = sm.merge
    def late_write():
        late = json.loads(json.dumps(base)); late["Peru"] = {"path": "P/1.jpg"}
        (blog / ".tmp" / "hero_picks.json").write_text(d1(late), encoding="utf-8")
        pl_late = dict(plan_b, greece={"home_tile": "none", "at": "2026-12-04T11:00:00"})
        (blog / ".tmp" / "prelaunch" / "plan.json").write_text(d1(pl_late), encoding="utf-8")
        mine = dict(plan_b, serbia={"at": "2026-12-04T11:01:00"})          # the new place written too (a tool already switched)
        (target / "launch" / "plan.json").write_text(d1(mine), encoding="utf-8")
    orig_loads = json.loads
    calls = {"n": 0}
    def hooked(*a, **k):                     # the marker is read once, after the copies: the moment to write "meanwhile"
        calls["n"] += 1
        if calls["n"] == 1:
            late_write()
        return orig_loads(*a, **k)
    smig.json.loads = hooked
    try:
        res = smig.add_late(target, root=blog, log=lines.append)
    finally:
        smig.json.loads = orig_loads
    hpk = json.loads((target / "covers" / "hero_picks.json").read_text(encoding="utf-8"))
    pln = json.loads((target / "launch" / "plan.json").read_text(encoding="utf-8"))
    ok("A6 a write to the old file during --add is copied over when _state/'s copy was untouched", "Peru" in hpk and res["covers"]["late_copy"] == 1, res["covers"])
    ok("A7 ... and merged when _state/'s copy moved too (both writes kept)", "greece" in pln and "serbia" in pln and res["launch"]["merged"] == 1,
       (pln, res["launch"]))
    empty = SCR / "never"
    empty.mkdir()
    try:
        smig.add_late(empty, root=blog, log=lines.append)
        ok("A8 --add refuses a folder that was never migrated", False)
    except SystemExit:
        ok("A8 --add refuses a folder that was never migrated", True)
    r = subprocess.run([sys.executable, str(HERE / "state_migrate.py"), "--add", "--target", str(ROOT / "Drafts" / "_state")],
                       cwd=str(ROOT), capture_output=True, text=True, creationflags=NOWIN, env=dict(os.environ, BLOG_STATE="tmp"))
    ok("A9 --add on the real Drafts/_state without --real is refused (nothing written)", r.returncode != 0 and "REAL" in (r.stdout + r.stderr), r.stdout + r.stderr)
finally:
    shutil.rmtree(SCR, ignore_errors=True)
    after = real_files()
    moved = [f for f in set(BEFORE) | set(after) if BEFORE.get(f) != after.get(f)]
    ok("Z the real stores did not move (%d files hashed before and after)" % len(BEFORE), not moved, moved[:8])
    print("\n%s: %d passed, %d failed" % ("ok" if not FAIL else "FAILED", len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)

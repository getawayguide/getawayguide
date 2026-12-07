#!/usr/bin/env python3
"""push_package.py landing (third laptop-off launch test, B2, 2026-12-06): a package whose commits a push already took live is
landed BEFORE a rebuild gives it a new id, exactly as `archive` and the Worker's landing (get apps worker/blog_push_pkg.mjs
landPackage) do. Scratch stores only (PUSH_PACKAGE_DIR in a temp folder, CLOUD_SHOTS=0): the real package, answers, shots and
R2 are never read or written (checked at the end).

The ancestry is the repo's own public history, the very case of the test: push-c50f6dc was built on c50f6dc at head 03434534,
and the public main moved to 0f6df1f4, which holds 03434534.

  L1 land         answers.json -> answers-<id>-<stamp>.json (same bytes), package.json kept byte for byte as
                  package-<id>-<stamp>.json, package.json afresh: no calls, only the held-back change in its section, no
                  undescribed pages or checks, the landed mark {package, sha, at, by, kept}
  L2 shots        the pushed items' shots deleted here, the held item's kept, a file no item names left alone
  L3 not landed   the base is the commit it was built on (the next package); its head is not in the base; its head was at its
                  base (nothing committed went live); no head recorded; landed already (a second land changes nothing)
  L4 rebuild      `rebuild --base 0f6df1f4` lands first (the line says so), then builds push-0f6df1f with no old item and
                  no answers carried over; `check --cloud` passes on it
  L5 an older store  answers.json for another package is left where it is (the first answer to the next one keeps it aside)
  L6 validate     cloud mode: a missing shot of an item with no shoot spec is a note, not a problem; with a spec it is still
                  a problem; outside cloud mode both are problems; `check --cloud` prints the note and exits 0
  L7 the routes   GET /api/push on a landed package answers package null with the mark; an answer to it is refused (409)

    python tools/test_push_land.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TMP = Path(tempfile.mkdtemp(prefix="push_land_"))
PKGDIR = TMP / "push"
os.environ["PUSH_PACKAGE_DIR"] = str(PKGDIR)
os.environ["CLOUD_SHOTS"] = "0"
os.environ["PUSH_SHOTS_CLOUD"] = "0"                # never ask the Worker which shots R2 holds
os.environ.pop("QUEUE_TAB_READONLY", None)
sys.path.insert(0, str(HERE))
import push_package as pp  # noqa: E402

passed = failed = 0
REAL = ROOT / "Drafts" / "_state" / "push_package"


def check(name, ok, detail=""):
    global passed, failed
    print("  %s  %s%s" % ("ok  " if ok else "FAIL", name, ("\n        " + str(detail)[:1500]) if (detail and not ok) else ""), flush=True)
    passed, failed = passed + bool(ok), failed + (not ok)


def full(ref):
    r = subprocess.run(["git", "rev-parse", "--verify", "-q", ref + "^{commit}"], cwd=ROOT, capture_output=True, text=True)
    return r.stdout.strip()


BASE_OLD, HEAD_OLD, MAIN_NEW = full("c50f6dc"), full("03434534"), full("0f6df1f434c6b00027790ab56c6e6c446178b6d0")


def fingerprint(d):
    """name -> (size, mtime) of every file under the real package folder (it must not change)"""
    if not d.is_dir():
        return {}
    return {str(p.relative_to(d)): (p.stat().st_size, p.stat().st_mtime_ns) for p in d.rglob("*") if p.is_file()}


def tier(sid, w=1440):
    return {"kind": "desk", "label": f"Desktop {w}", "w": w, "before": None, "after": {"src": f"shots/{sid}-{w}-after.jpg", "w": 10, "h": 10}}


def fixture(base_sha="c50f6dc", head_sha="03434534"):
    """a Dec-1-like package: one call, two sections (a held change and two plain ones), two undescribed pages"""
    return {"format": 1, "title": "Push package", "id": "push-" + base_sha, "base": "origin/main", "base_sha": base_sha,
            "head_sha": head_sha, "built": "2026-12-01T15:51:06", "shots_dir": "shots", "verdict": "x",
            "calls": [{"id": "call-1", "num": 1, "title": "A call", "options": [{"id": "a", "label": "A", "recommended": True}],
                       "shots_id": "call-1", "shots": [tier("call-1")], "shoot": {"kind": "top", "h": 300, "page": "index.html"}}],
            "sections": [{"id": "fixes", "title": "Fixes", "intro": "", "changes": [
                             {"id": "fix-held", "title": "Held fix", "page": "a.html", "shots_id": "fix-held", "shots": [tier("fix-held")]},
                             {"id": "fix-live", "title": "Live fix", "page": "b.html", "shots_id": "fix-live", "shots": [tier("fix-live")]}]},
                         {"id": "shot-tool", "title": "Tool", "intro": "", "changes": [
                             {"id": "shot-tool-homecards", "title": "Home cards", "page": "", "shots_id": None,
                              "shots": [tier("shot-tool-homecards")]}]}],
            "unreviewed_pages": [{"id": "page:index.html", "page": "index.html", "status": "changed", "note": ""}],
            "checks": [{"state": "ok", "label": "x", "text": "y"}]}


ANSWERS = {"package": "push-c50f6dc", "rev": 3, "updated": "2026-12-02T10:00:00", "answers": {
    "call-1": {"kind": "call", "choice": "a", "rev": {"choice": 1}},
    "fix-held": {"kind": "change", "hold": True, "rev": {"hold": 2}},
    "page:index.html": {"kind": "page", "hold": True, "rev": {"hold": 3}}}}


def seed(pkg=None, answers=ANSWERS, shots=True):
    if PKGDIR.exists():
        shutil.rmtree(PKGDIR)                           # our own temp folder only
    PKGDIR.mkdir(parents=True)
    (PKGDIR / "package.json").write_text(json.dumps(pkg or fixture(), indent=1), encoding="utf-8")
    if answers is not None:
        (PKGDIR / "answers.json").write_text(json.dumps(answers, indent=1), encoding="utf-8")
    if shots:
        (PKGDIR / "shots").mkdir()
        for sid in ("call-1", "fix-held", "fix-live", "shot-tool-homecards", "orphan"):
            Image.new("RGB", (10, 10)).save(PKGDIR / "shots" / f"{sid}-1440-after.jpg", quality=50)


def run(*args):
    r = subprocess.run([sys.executable, str(HERE / "push_package.py"), *args], cwd=ROOT, capture_output=True,
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"), timeout=600)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def main():
    real_before = fingerprint(REAL)
    print("ancestry from the repo's history: c50f6dc=%s 03434534=%s 0f6df1f4=%s" % (BASE_OLD[:12], HEAD_OLD[:12], MAIN_NEW[:12]))
    if not (BASE_OLD and HEAD_OLD and MAIN_NEW):
        check("the history this test reads is in this checkout", False, "a clone without c50f6dc/03434534/0f6df1f4")
        return 1

    # ---------------------------------------------------------------- L1 + L2
    print("L1/L2 land")
    seed()
    raw_pkg = (PKGDIR / "package.json").read_bytes()
    raw_ans = (PKGDIR / "answers.json").read_bytes()
    code, out = run("land", "--base", MAIN_NEW)
    check("land exits 0 and says it landed", code == 0 and out.startswith("landed push-c50f6dc"), out)
    arch = sorted(PKGDIR.glob("answers-push-c50f6dc-*.json"))
    kept = sorted(PKGDIR.glob("package-push-c50f6dc-*.json"))
    check("answers archived under the laptop's name, same bytes", len(arch) == 1 and arch[0].read_bytes() == raw_ans, [p.name for p in arch])
    check("answers.json gone", not (PKGDIR / "answers.json").exists())
    check("package kept byte for byte", len(kept) == 1 and kept[0].read_bytes() == raw_pkg, [p.name for p in kept])
    p = json.loads((PKGDIR / "package.json").read_text(encoding="utf-8"))
    check("package.json keeps its id", p.get("id") == "push-c50f6dc", p.get("id"))
    check("no calls left", p.get("calls") == [], p.get("calls"))
    check("only the held change stays, in its section", [(s["id"], [c["id"] for c in s["changes"]]) for s in p["sections"]] == [("fixes", ["fix-held"])],
          p["sections"])
    check("no undescribed pages or checks", p.get("unreviewed_pages") == [] and p.get("checks") == [])
    lm = p.get("landed") or {}
    check("the landed mark", lm.get("package") == "push-c50f6dc" and lm.get("sha") == MAIN_NEW and lm.get("by") == "land"
          and kept and lm.get("kept") == kept[0].name and lm.get("at"), lm)
    check("is_landed", pp.is_landed(p))
    left = sorted(f.name for f in (PKGDIR / "shots").iterdir())
    check("shots: the held item's and the orphan stay, the pushed items' go",
          left == ["fix-held-1440-after.jpg", "orphan-1440-after.jpg"], left)

    # ---------------------------------------------------------------- L3
    print("L3 not landed")
    code, out = run("land", "--base", MAIN_NEW)
    check("a second land: landed already, nothing new", "landed already" in out and len(list(PKGDIR.glob("package-push-*.json"))) == 1, out)
    for name, pkg, base, why in [
            ("built on this base", fixture(MAIN_NEW[:7], HEAD_OLD[:8]), MAIN_NEW, "built on this base"),
            ("head not in the base", fixture("c50f6dc", full("HEAD")[:8]), MAIN_NEW, "is not in"),
            ("head at its base", fixture("c50f6dc", "c50f6dc"), MAIN_NEW, "was at its base"),
            ("no head", dict(fixture(), head_sha=""), MAIN_NEW, "no head commit")]:
        seed(pkg)
        before = {f.name: f.read_bytes() for f in PKGDIR.glob("*.json")}
        code, out = run("land", "--base", base)
        after = {f.name: f.read_bytes() for f in PKGDIR.glob("*.json")}
        check(f"{name}: not landed, nothing written", code == 0 and why in out and before == after and len(list((PKGDIR / "shots").iterdir())) == 5, out)

    # ---------------------------------------------------------------- L4 rebuild lands first
    print("L4 rebuild")
    seed()
    code, out = run("rebuild", "--base", MAIN_NEW)
    p = json.loads((PKGDIR / "package.json").read_text(encoding="utf-8"))
    check("rebuild exits 0 and says it landed first", code == 0 and "landed push-c50f6dc" in out.splitlines()[0], out[:600])
    check("the new package: push-0f6df1f", p.get("id") == "push-0f6df1f" and p.get("base_sha") == "0f6df1f", p.get("id"))
    ids = [e["id"] for _k, e in pp.all_entries(p)]
    check("no old item reopened (only the held change)", ids == ["fix-held"], ids)
    check("the landed mark no longer applies (new id)", not pp.is_landed(p))
    check("no answers carried over", not (PKGDIR / "answers.json").exists() and len(list(PKGDIR.glob("answers-push-c50f6dc-*.json"))) == 1)
    check("the auto block records the landing", "landed push-c50f6dc" in (p.get("auto") or {}).get("landed_first", ""))
    code, out = run("check", "--cloud")
    check("check --cloud passes on the rebuilt package", code == 0 and "package.json is consistent" in out, out)
    code, out = run("rebuild", "--base", MAIN_NEW)
    check("a second rebuild lands nothing (built on this base)", code == 0 and "landed" not in out.splitlines()[0]
          and len(list(PKGDIR.glob("package-push-*.json"))) == 1, out[:400])

    # ---------------------------------------------------------------- L5 older answers left alone
    print("L5 an older answers store")
    seed(answers=dict(ANSWERS, package="push-c0e4e07"))
    raw_ans = (PKGDIR / "answers.json").read_bytes()
    code, out = run("land", "--base", MAIN_NEW)
    check("landed, answers none for it", code == 0 and "answers none for it" in out, out)
    check("the older store stays in answers.json untouched", (PKGDIR / "answers.json").read_bytes() == raw_ans)
    p = json.loads((PKGDIR / "package.json").read_text(encoding="utf-8"))
    check("nothing held (its holds were for another package)", p["sections"] == [], p["sections"])

    # ---------------------------------------------------------------- L6 validate in cloud mode
    print("L6 validate")
    seed(answers=None, shots=False)                    # nothing answered: no item is settled
    pkg = json.loads((PKGDIR / "package.json").read_text(encoding="utf-8"))
    cloud = (set(), "test")                             # R2 answered and holds nothing
    notes = []
    probs = pp.validate(pkg, cloud=cloud, notes=notes, cloud_mode=True)
    check("cloud mode: no-spec items are notes", sorted(n.split(":")[0] for n in notes) == ["fix-held", "fix-live", "shot-tool-homecards"], notes)
    check("cloud mode: the item with a shoot spec is still a problem", len(probs) == 1 and probs[0].startswith("call-1: missing"), probs)
    probs = pp.validate(pkg, cloud=cloud)
    check("laptop mode: all four are problems", len(probs) == 4, probs)
    pkg["calls"] = []
    (PKGDIR / "package.json").write_text(json.dumps(pkg, indent=1), encoding="utf-8")
    code, out = run("check", "--cloud")
    check("check --cloud: notes, exit 0 (the cloud could not be asked here either way)",
          code == 0 and out.count("note: ") == 3 and "shot-tool-homecards" in out, out)
    code, out = run("check")
    check("check without --cloud still fails on them", code == 1 and "shot-tool-homecards: missing" in out, out)

    # ---------------------------------------------------------------- L7 the routes
    print("L7 routes")
    try:
        from flask import Flask
    except ImportError:
        check("flask is installed", False)
    else:
        seed()
        run("land", "--base", MAIN_NEW)
        app = Flask(__name__)
        pp.register(app)
        c = app.test_client()
        j = c.get("/api/push").get_json()
        check("GET: package null with the landed mark", j.get("ok") and j.get("package") is None and (j.get("landed") or {}).get("package") == "push-c50f6dc", j)
        r = c.post("/api/push", json={"op": "answer", "id": "fix-held", "package": "push-c50f6dc", "set": {"note": "x"}, "seen": {}})
        check("POST an answer: 409, nothing written", r.status_code == 409 and not (PKGDIR / "answers.json").exists(), r.get_json())

    check("the real push package folder was not touched", fingerprint(REAL) == real_before)
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

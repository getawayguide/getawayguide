#!/usr/bin/env python3
"""The pre-push checks in the cloud (cloud editor plan C, 2026-12-05), on scratch repositories only (a temp folder outside
every real repo):

  - a scratch "twin": a bare repo with main and work, work one commit ahead (a page and a tools/ change)
  - a plain clone of it, detached at work (no local `work` branch: the routine's clone), carrying this checkout's
    push_package.py, cloud_push.py, push_gate.py and state_paths.py

  K1  push_package.py checks --cloud: pull OK when work has main, FIX (exit 1) when main has a commit work lacks
  K2  editor: pack = work -> OK; an older pack with other tools/ -> FIX; a tree sha -> OK; no pack / a pack not in the
      clone -> "unknown", reported but exit 0; a PACK.json with uncommitted tools/ files -> FIX
  K3  --head work resolves to origin/work in a clone with no local work branch
  K4  the result stays under 12 KB however long a check's text is; --json writes the same thing
  K5  cloud_push.py prepare --base origin/main --head work --json: runs in the clone, the package check is listed as skipped
      (no push package in a clone), the guard runs, and the report stays under 15,000 bytes (fit_report) even with
      thousands of pages and long tails
  K6  the laptop mode is untouched: run_checks still stages and writes checks.json (source check)

    python tools/test_cloud_checks.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOWIN = 0x08000000 if sys.platform == "win32" else 0
ID = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    print("  %s  %s%s" % ("ok  " if ok else "FAIL", name, ("\n        " + str(detail)[:1500]) if (detail and not ok) else ""))
    passed, failed = passed + bool(ok), failed + (not ok)


def git(cwd, *a):
    r = subprocess.run(["git", "-C", str(cwd)] + list(a), capture_output=True, creationflags=NOWIN)
    if r.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(a), r.stderr.decode("utf-8", "replace")))
    return r.stdout.decode("utf-8", "replace").strip()


def py(cwd, *a, env=None):
    r = subprocess.run([sys.executable] + list(a), cwd=str(cwd), capture_output=True, creationflags=NOWIN,
                       env=dict(os.environ, PYTHONIOENCODING="utf-8", **(env or {})))
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def build(tmp):
    src = tmp / "src"
    (src / "tools").mkdir(parents=True)
    for f in ("push_package.py", "cloud_push.py", "push_gate.py", "state_paths.py"):
        shutil.copy(HERE / f, src / "tools" / f)
    (src / "index.html").write_text("<html><body><p>Home.</p></body></html>\n", encoding="utf-8")
    (src / ".gitignore").write_text(".tmp/\n.env\n", encoding="utf-8")
    git(src, "init", "-q", "-b", "main")
    git(src, "add", "-A")
    git(src, *ID, "commit", "-q", "-m", "main")
    git(src, "checkout", "-q", "-b", "work")
    (src / "page.html").write_text("<html><body><p>A new page.</p></body></html>\n", encoding="utf-8")
    (src / "tools" / "extra_tool.py").write_text("print('x')\n", encoding="utf-8")
    git(src, "add", "-A")
    git(src, *ID, "commit", "-q", "-m", "work: a page and a tool")
    bare = tmp / "twin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(bare)], check=True, capture_output=True, creationflags=NOWIN)
    clone = tmp / "clone"
    subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True, capture_output=True, creationflags=NOWIN)
    git(clone, "checkout", "-q", "--detach", "origin/work")
    # a value the guard scans for (stands in for the Worker's prints a cloud session gets)
    (clone / ".env").write_text("TEST_ONLY_KEY=zq8TESTONLYvalue0123456789\n", encoding="utf-8")
    return src, bare, clone


def cloud(clone, *extra):
    out_f = clone.parent / "checks.json"
    if out_f.exists():
        out_f.unlink()
    code, out = py(clone, "tools/push_package.py", "checks", "--cloud", *extra, "--json", str(out_f))
    res = json.loads(out_f.read_text(encoding="utf-8")) if out_f.exists() else {}
    return code, out, res


def item(res, cid):
    return next((c for c in res.get("items", []) if c["id"] == cid), {})


def main():
    tmp = Path(tempfile.mkdtemp(prefix="cloud_checks_"))
    try:
        src, bare, clone = build(tmp)
        work = git(clone, "rev-parse", "origin/work")
        main_sha = git(clone, "rev-parse", "origin/main")

        # K1 + K3: pull, and --head work with no local work branch
        code, out, res = cloud(clone, "--base", "origin/main", "--head", "work", "--only", "pull")
        check("K1 pull: work has everything on main -> OK, exit 0", code == 0 and item(res, "pull").get("ok") is True, out)
        check("K3 --head work resolves to origin/work in a plain clone", res.get("sha") == work, res)
        git(src, "checkout", "-q", "main")
        (src / "rates.txt").write_text("1\n", encoding="utf-8")
        git(src, "add", "-A")
        git(src, *ID, "commit", "-q", "-m", "main moves (the monthly rates)")
        git(src, "push", "-q", str(bare), "main")
        git(clone, "fetch", "-q", "origin")
        code, out, res = cloud(clone, "--base", "origin/main", "--head", "work", "--only", "pull")
        check("K1 pull: a commit on main that work lacks -> FIX, exit 1",
              code == 1 and item(res, "pull").get("ok") is False and "1 commit on origin/main is not in work" in item(res, "pull").get("text", ""), out)

        # K2: editor
        code, out, res = cloud(clone, "--only", "editor", "--pack", work)
        check("K2 editor: the pack is work's commit -> OK", code == 0 and item(res, "editor").get("ok") is True, out)
        code, out, res = cloud(clone, "--only", "editor", "--pack", main_sha)
        check("K2 editor: an older pack with other tools/ -> FIX, exit 1", code == 1 and item(res, "editor").get("ok") is False
              and "rebuild the box pack" in item(res, "editor").get("text", ""), out)
        tree = git(clone, "rev-parse", work + ":tools")
        code, out, res = cloud(clone, "--only", "editor", "--pack", tree)
        check("K2 editor: the pack's tools/ tree sha -> OK", item(res, "editor").get("ok") is True, out)
        code, out, res = cloud(clone, "--only", "editor")
        e = item(res, "editor")
        check("K2 editor: no pack given -> unknown, reported, exit 0", code == 0 and e.get("unknown") and "no box pack commit" in e.get("text", ""), out)
        code, out, res = cloud(clone, "--only", "editor", "--pack", "ab" * 20)
        check("K2 editor: a pack not in this clone -> unknown", code == 0 and item(res, "editor").get("unknown") and "not in this clone" in item(res, "editor").get("text", ""), out)
        pj = tmp / "PACK.json"
        pj.write_text(json.dumps({"blog_commit": work, "dirty": ["tools/social_tab.py", "index.html"]}), encoding="utf-8")
        code, out, res = cloud(clone, "--only", "editor", "--pack", str(pj))
        check("K2 editor: PACK.json with an uncommitted tools/ file -> FIX", item(res, "editor").get("ok") is False
              and "1 uncommitted tools/ file" in item(res, "editor").get("text", ""), out)
        pj.write_text(json.dumps({"blog_commit": work, "dirty": ["index.html"]}), encoding="utf-8")
        code, out, res = cloud(clone, "--only", "editor", "--pack", str(pj))
        check("K2 editor: PACK.json of work, nothing dirty in tools/ -> OK", item(res, "editor").get("ok") is True, out)

        # K4: the size cap (in-process, on the clone's copy)
        sys.path.insert(0, str(clone / "tools"))
        import push_package as pp
        res = {"items": [{"id": "x%d" % i, "label": "x", "ok": False, "text": "y" * 9000} for i in range(4)]}
        n = len(json.dumps(pp._fit(res), ensure_ascii=False).encode("utf-8"))
        check("K4 a result with long texts is cut under 12,000 bytes", n <= pp.CLOUD_RESULT_MAX and pp.CLOUD_RESULT_MAX <= 12000, n)

        # K5: cloud_push prepare in the plain clone
        rj = tmp / "r.json"
        code, out = py(clone, "tools/cloud_push.py", "prepare", "--base", "origin/main", "--head", "work", "--skip",
                       "spelling,prose,lint", "--json", str(rj))
        r = json.loads(rj.read_text(encoding="utf-8")) if rj.exists() else {}
        check("K5 prepare runs in a plain clone: --head work = origin/work", r.get("sha") == work, out)
        check("K5 prepare: no push package in a clone -> the package check is skipped, not failed",
              any(s.startswith("package (no push package") for s in r.get("skipped", [])) and not any(c["name"] == "package" for c in r.get("checks", [])), r)
        g = next((c for c in r.get("checks", []) if c["name"] == "guard"), {})
        check("K5 prepare: the guard ran", "guard" in [c["name"] for c in r.get("checks", [])] and "no secret list" not in g.get("tail", ""), g)
        import cloud_push as cp
        big = {"sha": "a" * 40, "base": "b" * 40, "files": 5000, "pages": ["country-%04d/some-long-article-name.html" % i for i in range(3000)],
               "checks": [{"name": n, "ok": False, "secs": 1.0, "tail": "z" * 1500} for n in cp.CHECKS], "protected": ["tools/x%d.py" % i for i in range(50)],
               "skipped": [], "ok": False}
        cp.fit_report(big)
        n = len(json.dumps(big, indent=1).encode("utf-8"))
        check("K5 fit_report: 3,000 pages and six long tails fit under 15,000 bytes", n <= cp.REPORT_MAX, n)
        check("K5 fit_report: pages_total keeps the real count", big.get("pages_total") == 3000 and 10 <= len(big["pages"]) < 3000, big.get("pages_total"))

        # K6: laptop mode untouched
        s = (HERE / "push_package.py").read_text(encoding="utf-8")
        lap = s[s.index("def run_checks(only=None):"):s.index("# ---", s.index("def run_checks(only=None):"))]
        check("K6 laptop run_checks still stages the add list, fetches and writes checks.json",
              "stage_add_list()" in lap and '"fetch", "--quiet", "origin"' in lap and "write_json_atomic(checks_path(), res)" in lap)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d passed, %d failed" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

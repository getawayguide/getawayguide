#!/usr/bin/env python3
"""The Launch tab's site preview (tools/launch_preview.py, Kevin 2027-01-01), on a scratch preview folder only: BASE is
pointed at a temp folder, and the real site and drafts are only read (memory feedback_test_cleanup_never_in_real_folders).

  rels       only the country's own drafts are accepted, in one spelling; anything else is dropped
  serving    the copy's pages; never tools/, .git, Drafts/, a dotfile, a .py or a path that climbs out; a photo stand-in
             (empty file) is never sent, the real photo is when this disk has it
  build      (needs a country with drafts and live field notes; SLOVENIA by default, LAUNCH_PREVIEW_COUNTRY overrides)
             the drafts land at their live addresses with ../../../ made ../; the nav on the copy's pages lists the
             country as an In-Depth Guide; the posts page gets its articles (the FULL_GUIDES fix in retire_field_notes);
             the real site's and drafts' git status are the same before and after; the routes answer through Flask
  no history the same build where the site root has no git history (the cloud editor's box): the copy gets one commit of
             its own, the launch tool still runs, the manifest says history: false

    python tools/test_launch_preview.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import launch_preview as lp  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    print("  %s  %s%s" % ("ok  " if ok else "FAIL", name, ("\n        " + str(detail)) if (detail and not ok) else ""))
    passed, failed = passed + bool(ok), failed + (not ok)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="launch_preview_test_"))
    lp.BASE = tmp
    country = os.environ.get("LAUNCH_PREVIEW_COUNTRY", "slovenia")
    drafts = sorted(p.relative_to(lp.ROOT).as_posix() for p in lp.dp.draft_pages(country))
    try:
        print("rels")
        got = lp.valid_rels(country, drafts + ["../../etc/passwd", "index.html", "Drafts/Upcoming/zzz/index.html", 5])
        check("the country's drafts are kept, the rest dropped", got == sorted(drafts), got)
        check("not a list: nothing", lp.valid_rels(country, "x") == [])

        print("serving (no build yet)")
        key = lp.key_of(country, drafts)
        site = lp.site_dir(key)
        (site / "tools").mkdir(parents=True)
        (site / "tools" / "x.py").write_text("secret = 1")
        (site / "index.html").write_text("<h1>home</h1>")
        (site / ".env").write_text("K=1")
        (site / "Images" / "web" / "flags").mkdir(parents=True)
        real_flag = next(iter(sorted((lp.ROOT / "Images" / "web" / "flags").glob("*.png"))), None)
        standin = site / "Images" / "web" / "flags" / (real_flag.name if real_flag else "zz.png")
        standin.touch()
        (site / "Images" / "web" / "nothere.jpg").touch()
        check("a page of the copy", lp.resolve(key, "index.html") == (site / "index.html").resolve())
        check("a folder means its index.html", lp.resolve(key, "") == (site / "index.html").resolve())
        for bad in ("tools/x.py", ".env", "../../tools/prelaunch.py", "Drafts/README.md", ".git/config", "a/../../x"):
            check("refused: %s" % bad, lp.resolve(key, bad) is None)
        check("a bad key is refused", lp.resolve("../etc", "index.html") is None and lp.resolve("Slovenia-abc", "index.html") is None)
        if real_flag:
            check("a stand-in photo is served from the real Images/", lp.resolve(key, "Images/web/flags/" + real_flag.name) == real_flag.resolve())
        check("a stand-in with no real photo: 404, never the empty file", lp.resolve(key, "Images/web/nothere.jpg") is None)
        shutil.rmtree(tmp / key)

        print("build (%s)" % country)
        if not drafts or not ((lp.ROOT / country / "field-notes.html").is_file() or (lp.ROOT / country / "index.html").is_file()):
            print("  skip: %s has no drafts with a live page beside them" % country)
        else:
            before = lp.repo_status()
            man = lp.build(country, drafts, keep=True)
            after = lp.repo_status()
            check("the real site and drafts are untouched (git status)", before == after and man["repo_unchanged"])
            check("the launch tool ran in the copy", man["wired"], man["log"][-8:])
            site = lp.site_dir(man["key"])
            for rel in drafts:
                live = lp.dp.live_rel(rel)
                h = (site / live).read_text(encoding="utf-8", errors="replace")
                check("%s is at its live address with ../ paths" % live, "../../../" not in h and "../styles.css" in h)
            listed = [p["path"] for p in man["pages"]]
            check("the page list starts with the launched pages", listed[:len(drafts)] == [lp.dp.live_rel(r) for r in drafts], listed)
            check("home, posts and destinations are listed", all(x in listed for x in ("index.html", "posts.html", "destinations.html")))
            posts = (site / "posts.html").read_text(encoding="utf-8", errors="replace")
            arts = [lp.dp.live_rel(r) for r in drafts if not r.endswith(("/index.html", "field-notes.html"))]
            check("the posts page lists the launched articles", all(('href="%s"' % a) in posts for a in arts),
                  [a for a in arts if ('href="%s"' % a) not in posts])
            dest = (site / "destinations.html").read_text(encoding="utf-8", errors="replace")
            check("destinations: the card opens the country page", "location.href='%s/index.html'" % country in dest)
            check("nothing secret or private was copied", not any(site.rglob(".env*")) and not (site / "Drafts" / "_state").exists()
                  and not (site / "Drafts" / "Journals").exists())
            real_home = (lp.ROOT / "index.html").read_bytes()
            check("the real home page is not the copy's", real_home != (site / "index.html").read_bytes() or not man["wired"])
            print("routes")
            from flask import Flask
            import prelaunch
            app = Flask(__name__)
            prelaunch.register(app)
            c = app.test_client()
            r = c.get("/launch-preview/%s/%s" % (man["key"], lp.dp.live_rel(drafts[0])))
            check("the preview page answers 200, not cached", r.status_code == 200 and "no-store" in r.headers.get("Cache-Control", ""))
            check("tools/ is not served", c.get("/launch-preview/%s/tools/prelaunch.py" % man["key"]).status_code == 404)
            r = c.post("/api/launch/preview", json={"country": country, "rels": drafts, "cached": True})
            check("the cached manifest comes back", r.status_code == 200 and (r.get_json() or {}).get("manifest", {}).get("key") == man["key"])
            r = c.post("/api/launch/preview", json={"country": country, "rels": ["index.html"]})
            check("a request with none of the country's drafts is refused", r.status_code == 400)
            r = c.post("/api/launch/preview", json={"country": "../x", "rels": drafts})
            check("an unknown country is refused", r.status_code == 400)

            # the cloud editor's box has no .git at the site root (Kevin, 2027-01-02: "the site preview doesn't load
            # anything": the build stopped at `git rev-parse HEAD`). The same build, with the root's history hidden
            print("no site history (the cloud box)")
            check("this checkout has its history", lp._has_history() and man.get("history") is True)
            head0 = lp._git(lp.ROOT, "rev-parse", "HEAD").stdout.strip()
            real_has = lp._has_history
            lp._has_history = lambda: False
            try:
                before = lp.repo_status()
                man2 = lp.build(country, drafts, keep=True)
                after = lp.repo_status()
            finally:
                lp._has_history = real_has
            site2 = lp.site_dir(man2["key"])
            check("it builds, and says it had no history", man2.get("history") is False and any("no git history" in x for x in man2["log"]), man2["log"][:6])
            check("the launch tool ran in the copy without the site's history", man2["wired"], man2["log"][-8:])
            n = lp._git(site2, "rev-list", "--count", "HEAD").stdout.strip()
            check("the copy's own repository: one commit, no remote", n == "1" and not lp._git(site2, "remote").stdout.strip(), n)
            check("the real site and drafts are untouched (git status)", before == after and man2["repo_unchanged"])
            check("the same pages are listed", [p["path"] for p in man2["pages"]] == [p["path"] for p in man["pages"]])
            check("the real repository got no commit", lp._git(lp.ROOT, "rev-parse", "HEAD").stdout.strip() == head0)
            check("no .git file is copied (a worktree's link to the real repository)", not [x for x in site2.rglob(".git") if x.is_file()])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d passed, %d failed" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

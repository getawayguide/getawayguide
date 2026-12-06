#!/usr/bin/env python3
"""The launch tools made ready for the cloud box (cloud editor plan A, 2026-12-05), on scratch folders only
(never a real folder: memory feedback_test_cleanup_never_in_real_folders).

  git history    every date tool stops with an explicit error when there is no git history (no .git, no commits,
                 a shallow clone), instead of writing today's date or nothing
  remove_draft   publishing deletes field-notes.html only, and its folder only when that leaves it empty
  full guides    FULL_GUIDES lives in _content/full_guides.json; publish_country reads it, retire_field_notes adds to it
  seo/           the SEO generators are tracked under tools/seo/ and publish_country calls them there
  no rates       PUBLISH_NO_RATES=1 drops --refresh-rates from both launch tools

    python tools/test_launch_cloud_ready.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import git_history

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    print("  %s  %s%s" % ("ok  " if ok else "FAIL", name, ("\n        " + str(detail)) if (detail and not ok) else ""))
    passed, failed = passed + bool(ok), failed + (not ok)


def git(root, *args):
    return subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, text=True)


def raises_no_history(fn):
    try:
        fn()
    except git_history.NoGitHistory as e:
        return str(e)
    return None


def make_repo(root):
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.invalid")
    git(root, "config", "user.name", "test")
    git(root, "config", "commit.gpgsign", "false")
    (root / "a.html").write_text("<html></html>", encoding="utf-8")
    git(root, "add", "a.html")
    git(root, "commit", "-q", "-m", "one")
    (root / "a.html").write_text("<html>2</html>", encoding="utf-8")
    git(root, "commit", "-q", "-am", "two")


def test_git_history(tmp):
    bare = tmp / "nogit"
    bare.mkdir()
    check("problem: no repository", "no git repository" in (git_history.problem(bare) or ""), git_history.problem(bare))
    empty = tmp / "empty"
    empty.mkdir()
    git(empty, "init", "-q")
    check("problem: a repository with no commits", "no commits" in (git_history.problem(empty) or ""), git_history.problem(empty))
    full = tmp / "full"
    make_repo(full)
    check("problem: a full repository is fine", git_history.problem(full) is None, git_history.problem(full))
    sub = full / "sub"
    sub.mkdir()
    check("problem: a folder inside a repository is not its top", "not the top" in (git_history.problem(sub) or ""))
    shallow = tmp / "shallow"
    r = subprocess.run(["git", "clone", "-q", "--depth", "1", "file://" + full.as_posix(), str(shallow)], capture_output=True, text=True)
    if r.returncode == 0:
        check("problem: a shallow clone", "shallow" in (git_history.problem(shallow) or ""), git_history.problem(shallow))
    else:
        check("shallow clone could be made", False, r.stderr)
    msg = raises_no_history(lambda: git_history.require(bare, "x.py"))
    check("require: raises NoGitHistory naming the tool", bool(msg) and "x.py needs git history" in msg, msg)
    check("require: NoGitHistory is not swallowed by `except Exception`", not issubclass(git_history.NoGitHistory, Exception))
    check("require: a full repository passes", raises_no_history(lambda: git_history.require(full, "x.py")) is None)
    return bare, full


def test_date_tools(bare, full):
    import gen_sitemap
    import updated_line
    import sync_guides
    import article_dates
    old = gen_sitemap.ROOT, updated_line.ROOT, sync_guides.ROOT
    try:
        gen_sitemap.ROOT = str(bare)
        msg = raises_no_history(lambda: gen_sitemap.git_lastmod(os.path.join(str(bare), "a.html")))
        check("gen_sitemap: <lastmod> without history stops", bool(msg) and "gen_sitemap.py" in msg, msg)
        gen_sitemap.ROOT = str(full)
        d = gen_sitemap.git_lastmod(os.path.join(str(full), "a.html"))
        check("gen_sitemap: <lastmod> with history is the commit date", len(d) == 10 and d[4] == "-", d)

        updated_line.ROOT = bare
        msg = raises_no_history(lambda: updated_line.git_date("a.html"))
        check("updated_line: git date without history stops", bool(msg) and "updated_line.py" in msg, msg)
        updated_line.ROOT = full
        check("updated_line: git date with history", updated_line.git_date("a.html") is not None)

        sync_guides.ROOT = bare
        msg = raises_no_history(lambda: sync_guides.guides())
        check("sync_guides: launch order without history stops", bool(msg) and "sync_guides.py" in msg, msg)
        got = sync_guides.guides(dated=False)
        check("sync_guides: the set of guides (live_articles) needs no history", len(got) >= 1, got)

        (bare / "d.html").write_text("x", encoding="utf-8")
        msg = raises_no_history(lambda: article_dates.prose_date(str(bare / "d.html"), str(bare)))
        check("article_dates: draft date without history stops", bool(msg) and "article_dates.py" in msg, msg)
        d = article_dates.prose_date(str(full / "a.html"), str(full))
        check("article_dates: draft date with history", bool(d), d)
    finally:
        gen_sitemap.ROOT, updated_line.ROOT, sync_guides.ROOT = old


def test_seo_generators(tmp):
    """the tracked generators stop without history and write no dates file"""
    site = tmp / "seo_site"
    (site / "tools" / "seo").mkdir(parents=True)
    for f in ("seo_content_dates.py", "seo_proposals.py"):
        shutil.copy(HERE / "seo" / f, site / "tools" / "seo" / f)
    for f in ("git_history.py", "americanize.py", "prose_rules.py"):
        shutil.copy(HERE / f, site / "tools" / f)
    for f in ("seo_content_dates.py", "seo_proposals.py"):
        r = subprocess.run([sys.executable, str(site / "tools" / "seo" / f)], capture_output=True, text=True, cwd=str(tmp))
        check("seo/%s: exits 1 without history" % f, r.returncode == 1 and "needs git history" in r.stderr, (r.returncode, r.stderr[-300:]))
    check("seo: no dates file written without history", not (site / ".tmp" / "seo_dates.json").exists())
    pc = (HERE / "publish_country.py").read_text(encoding="utf-8")
    check("publish_country calls tools/seo/", all('os.path.join("tools", "seo", "%s")' % f in pc
                                                 for f in ("seo_content_dates.py", "seo_proposals.py", "seo_descriptions.py")))
    check("publish_country no longer calls .tmp/ generators", 'os.path.join(".tmp", "seo_' not in pc)
    r = subprocess.run(["git", "-C", str(HERE.parent), "check-ignore", "-q", "tools/seo/seo_content_dates.py"])
    check("tools/seo/ is not gitignored (the box pack carries tracked files)", r.returncode == 1)


def test_remove_draft(tmp):
    import publish_country as pc
    real_root = pc.ROOT
    pc.ROOT = str(tmp)
    try:
        a = tmp / "Drafts" / "Field Notes" / "aland"
        a.mkdir(parents=True)
        (a / "field-notes.html").write_text("x", encoding="utf-8")
        (a / "itinerary.html").write_text("y", encoding="utf-8")
        log = pc.remove_draft(str(a / "field-notes.html"), dry=True)
        check("remove_draft dry: nothing deleted", (a / "field-notes.html").exists() and "kept" in log[0], log)
        log = pc.remove_draft(str(a / "field-notes.html"))
        check("remove_draft: field-notes.html deleted", not (a / "field-notes.html").exists(), log)
        check("remove_draft: the sibling draft and its folder stay", (a / "itinerary.html").exists() and "kept (1 other" in log[0], log)
        b = tmp / "Drafts" / "Upcoming" / "bland"
        b.mkdir(parents=True)
        (b / "field-notes.html").write_text("x", encoding="utf-8")
        log = pc.remove_draft(str(b / "field-notes.html"), dry=True)
        check("remove_draft dry: an only file says the folder goes", "(empty)" in log[0] and b.exists(), log)
        log = pc.remove_draft(str(b / "field-notes.html"))
        check("remove_draft: an emptied folder is removed", not b.exists() and "(empty)" in log[0], log)
        check("remove_draft: the parent folder stays", (tmp / "Drafts" / "Upcoming").is_dir())
    finally:
        pc.ROOT = real_root
    src = (HERE / "publish_country.py").read_text(encoding="utf-8")
    check("publish_country: no rmtree of the draft folder", "rmtree(src_dir)" not in src and "rm -rf" not in src)


def test_full_guides(tmp):
    import publish_country as pc
    import json
    real = HERE.parent / "_content" / "full_guides.json"
    rows = json.loads(real.read_text(encoding="utf-8"))
    check("full_guides.json: name/iso2/continent/href rows", rows and all(set(r) == {"name", "iso2", "continent", "href"} for r in rows))
    check("FULL_GUIDES is read from the file", pc.FULL_GUIDES == [(r["name"], r["iso2"], r["continent"], r["href"]) for r in rows])
    check("FULL_GUIDES is alphabetical", pc.FULL_GUIDES == sorted(pc.FULL_GUIDES, key=lambda g: g[0].lower()))
    p = tmp / "fg.json"
    pc.save_full_guides(pc.FULL_GUIDES + [("Åland", "ax", "europe", "aland/index.html"), ("Albania", "al", "europe", "albania/index.html")], p)
    got = pc.load_full_guides(p)
    check("save/load round trip keeps every guide, sorted", got == sorted(got, key=lambda g: g[0].lower())
          and len(got) == len(pc.FULL_GUIDES) + 2 and ("Åland", "ax", "europe", "aland/index.html") in got)
    check("save writes UTF-8 without a BOM", not p.read_bytes().startswith(b"\xef\xbb\xbf") and "Åland".encode("utf-8") in p.read_bytes())
    src = (HERE / "publish_country.py").read_text(encoding="utf-8")
    check("publish_country.py no longer holds the list in its source", "\nFULL_GUIDES = [" not in src)
    rf = (HERE / "retire_field_notes.py").read_text(encoding="utf-8")
    check("retire_field_notes writes the JSON, not publish_country.py",
          "save_full_guides(guides, gf)" in rf and 'r"^FULL_GUIDES = ' not in rf and 'write(src[:m.start()] + line' not in rf)


def test_no_rates():
    for f in ("publish_country.py", "retire_field_notes.py"):
        s = (HERE / f).read_text(encoding="utf-8")
        check("%s: PUBLISH_NO_RATES drops --refresh-rates" % f,
              'rates = [] if os.environ.get("PUBLISH_NO_RATES", "") not in ("", "0") else ["--refresh-rates"]' in s
              and '"--refresh-rates", "--apply"' not in s)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="launch_cloud_ready_"))
    try:
        bare, full = test_git_history(tmp)
        test_date_tools(bare, full)
        test_seo_generators(tmp)
        test_remove_draft(tmp)
        test_full_guides(tmp)
        test_no_rates()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d passed, %d failed" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

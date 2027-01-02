#!/usr/bin/env python3
"""The launch tools made ready for the cloud box (cloud editor plan A, 2026-12-05), on scratch folders only
(never a real folder: memory feedback_test_cleanup_never_in_real_folders).

  git history    every date tool stops with an explicit error when there is no git history (no .git, no commits,
                 a shallow clone), instead of writing today's date or nothing; only publish_country's DRY RUN goes on
                 without it (git_history.allow_dry_run: the cloud box's Publish dialog needs a clean dry run)
  remove_draft   publishing deletes field-notes.html only, and its folder only when that leaves it empty
  full guides    FULL_GUIDES lives in _content/full_guides.json; publish_country reads it, retire_field_notes adds to it
  seo/           the SEO generators are tracked under tools/seo/ and publish_country calls them there
  no rates       PUBLISH_NO_RATES=1 drops --refresh-rates from both launch tools
  card pick      publish_country's destinations card is Kevin's Covers card pick (thumb_picks.json): the original when it is
                 on the disk (framed as Covers framed it), else Covers' web card copy (the cloud box's R2), at positions.card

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
    # a dry run of a launch goes on without history (the cloud box has none until a launch clones it; Kevin, 2027-01-02)
    dry = tmp / "dryonly"
    dry.mkdir()
    why = git_history.allow_dry_run(dry)
    check("allow_dry_run: says what is missing", "no git repository" in (why or ""), why)
    check("allow_dry_run: require() no longer raises for that root, in this process", raises_no_history(lambda: git_history.require(dry, "x.py")) is None)
    check("allow_dry_run: other roots are checked as before", bool(raises_no_history(lambda: git_history.require(bare, "x.py"))))
    check("allow_dry_run: a root with its history changes nothing", git_history.allow_dry_run(full) is None)
    pc = (HERE / "publish_country.py").read_text(encoding="utf-8")
    check("publish_country: only a dry run goes on without history",
          "git_history.allow_dry_run(ROOT) if DRY else None" in pc and 'git_history.require(ROOT, "publish_country.py")' in pc)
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


def test_card_pick(tmp):
    """Kevin, 2027-01-02: a launch from the cloud editor ignored his Covers card pick (/api/publish passes no --thumb/--pos, so
    it looked for Images/dest-cards/<Name>_1.JPG and logged "thumbnail source not found")"""
    import json
    import publish_country as pc
    from PIL import Image, ImageOps
    import gen_card_variants as gcv
    real_root, real_backup = pc.ROOT, pc.BACKUP
    root, backup = tmp / "pick_site", tmp / "pick_backup"
    pc.ROOT, pc.BACKUP = str(root), str(backup)
    draft = "Drafts/Upcoming/zland/field-notes.html"
    picks = tmp / "thumb_picks.json"
    entry = {"article": draft, "country": "Zland", "path": "Zland (2025)/IMG_1.jpg", "slug": "field-notes", "angle": 0, "flip": "",
             "positions": {"card": "35.9% 50%", "list": "50% 66.9%", "phone": "50% 66.8%", "og": "50% 62.1%"}}

    def put(d):
        picks.write_text(json.dumps(d), encoding="utf-8")
    try:
        check("no picks file: no pick", pc.card_pick("zland", draft, picks) is None)
        put({draft: entry})
        got = pc.card_pick("zland", draft, picks)
        check("a pick whose photo is on no disk: no source, its position still read", got and got["src"] is None and got["pos"] == "35.9% 50%", got)
        web = root / "Images" / "web" / "Zland" / "card-field-notes.jpg"
        web.parent.mkdir(parents=True)
        web.write_bytes(b"")
        check("an empty stand-in is not a photo", pc.card_pick("zland", draft, picks)["src"] is None)
        Image.new("RGB", (2100, 1400), (10, 20, 30)).save(web)
        got = pc.card_pick("zland", draft, picks)
        check("the original not on this disk: Covers' web card copy (the cloud box's R2)",
              got["src"] == str(web) and got["pos"] == "35.9% 50%" and got["angle"] == 0 and "web card copy" in got["what"], got)
        orig = backup / "Zland (2025)" / "IMG_1.jpg"
        orig.parent.mkdir(parents=True)
        Image.new("RGB", (4200, 2800), (200, 20, 30)).save(orig)
        put({draft: dict(entry, angle=2.5, flip="h")})
        got = pc.card_pick("zland", draft, picks)
        check("the original on this disk wins, with Covers' angle and mirror", got["src"] == str(orig) and got["angle"] == 2.5 and got["flip"] == "h", got)
        put({"zland/field-notes.html": entry})
        check("a pick saved under the live address is found", (pc.card_pick("zland", draft, picks) or {}).get("src") == str(orig))
        put({"Drafts/Upcoming/other/field-notes.html": entry})
        check("another draft's pick is never used", pc.card_pick("zland", draft, picks) is None)
        put({draft: dict(entry, positions={"card": "left; background:url(x)"})})
        check("a position that is not two percentages: the center", pc.card_pick("zland", draft, picks)["pos"] == "50% 50%")
        put({draft: dict(entry, path="../../etc/passwd", country="../x")})
        check("a photo path that climbs out is never read", pc.card_pick("zland", draft, picks)["src"] is None)
        put({draft: dict(entry, path="site:Images/Zland/IMG_2.jpg")})
        (root / "Images" / "Zland").mkdir(parents=True)
        Image.new("RGB", (300, 200)).save(root / "Images" / "Zland" / "IMG_2.jpg")
        check("a site: original is read from the site's Images/", pc.card_pick("zland", draft, picks)["src"] == str(root / "Images" / "Zland" / "IMG_2.jpg"))
        # the frame: the web card copy Covers cut is gen_card_variants.frame of the original, so the positions mean the same
        im = Image.new("RGB", (400, 300), (0, 0, 0))
        im.paste((255, 255, 255), (0, 0, 40, 300))
        check("frame() with no angle or mirror is the photo itself", gcv.frame(im, 0, "").tobytes() == im.tobytes())
        check("frame() mirrors first (the white band moves right)", gcv.frame(im, 0, "h").getpixel((399, 150)) == (255, 255, 255))
        f = gcv.frame(im, 3, "")
        check("frame() straightens and crops inside the photo", f.size[0] < 400 and f.size[1] < 300 and abs(f.size[0] / f.size[1] - 4 / 3) < 0.02, f.size)
    finally:
        pc.ROOT, pc.BACKUP = real_root, real_backup
    src = (HERE / "publish_country.py").read_text(encoding="utf-8")
    check("publish_country: --thumb/--pos override the pick; no pick keeps the old default",
          "None if a.thumb else card_pick(" in src and "if a.pos is None:" in src and '"Images/dest-cards/%s_1.JPG" % name' in src)
    check("publish_country: the destinations card's position is the pick's (step 4 reads a.pos after the pick)",
          src.index("card_pick(slug, rel(src))") < src.index("background-position:%s"))
    pe = (HERE / "photo_editor.py").read_text(encoding="utf-8")
    check("/api/publish still runs publish_country.py without --thumb/--pos (so the pick decides, laptop and box alike)",
          '"publish_country.py"), slug, "--name", name, "--iso2", iso2, "--continent", cont]' in pe)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="launch_cloud_ready_"))
    try:
        bare, full = test_git_history(tmp)
        test_date_tools(bare, full)
        test_seo_generators(tmp)
        test_remove_draft(tmp)
        test_full_guides(tmp)
        test_no_rates()
        test_card_pick(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d passed, %d failed" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

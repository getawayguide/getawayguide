#!/usr/bin/env python3
"""tools/social_migrate.py on a scratch copy of two slugs against r2_photos' MemoryBackend (the R2 stand-in), and the
~/Backup originals in social_tab.py / ig_post.py. Scratch folders only (memory feedback_test_cleanup_never_in_real_folders):
nothing here reads or writes the real .tmp/ig, previews, ledger or bucket.

  M1 --plan     objects and bytes per part, left-behind files listed, every original HEADed once per key: a missing
                Images/ original and a missing album photo reported, present ones not; absolute originals counted
  M2 --rewrite  C:/.../Backup/<album>/<file> -> ~/Backup/<album>/<file>, the manifest's own layout (CRLF) kept byte for
                byte apart from that, a backup copy first; a second run changes nothing
  M3 --upload   every file at social/ig/<slug>/... and social/previews/...; a rerun does no network at all (done list);
                without the done list it HEADs and puts nothing (same size); a changed file goes up again; a busy
                r2_web_pull holds the puts; the soft daily cap stops before any put
  M4 originals  social_tab.original_file / library_original and ig_post.original_path resolve ~/Backup (SOCIAL_BACKUP_DIR);
                a render in the box (BOX_ROOT) skips the Pictures copy

    python tools/test_social_migrate.py
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="social_migrate_test_"))
os.environ["R2_PHOTOS_WORK"] = str(TMP / "r2work")              # before r2_photos is imported: its ledger lives here
os.environ["SOCIAL_MIGRATE_IG"] = str(TMP / "ig")
os.environ["SOCIAL_MIGRATE_PREVIEWS"] = str(TMP / "previews")
os.environ["SOCIAL_MIGRATE_WORK"] = str(TMP / "work")
os.environ["SOCIAL_BACKUP_DIR"] = str(TMP / "Backup")
sys.path.insert(0, str(HERE))
import r2_photos as r2  # noqa: E402
import social_migrate as sm  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    print("  %s  %s%s" % ("ok  " if ok else "FAIL", name, ("\n        " + str(detail)[:1500]) if (detail and not ok) else ""))
    passed, failed = passed + bool(ok), failed + (not ok)


def wr(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def build():
    ig, pv, bk = TMP / "ig", TMP / "previews", TMP / "Backup"
    wr(bk / "Kosovo (2025)" / "IMG_1.jpg", b"album photo one")
    wr(bk / "Kosovo (2025)" / "IMG_2.jpg", b"album photo two, not in R2")
    abs_orig = (bk / "Kosovo (2025)" / "IMG_1.jpg").as_posix()
    man_a = {"country": "Aland", "slug": "aland", "photos": [
        {"id": "a1", "original": "Images/Aland/One.jpg", "web": ".tmp/ig/aland/web/a1.jpg"},
        {"id": "a2", "original": "Images/Aland/Missing.jpg"},
        {"id": "lib-1", "original": abs_orig, "source": "library"},
        {"id": "lib-2", "original": "~/Backup/Kosovo (2025)/IMG_2.jpg", "source": "library"},
        {"id": "o1", "original": ".tmp/ig/aland/originals/IMG_9.jpg"}]}
    raw = json.dumps(man_a, ensure_ascii=False, indent=1).replace("\n", "\r\n")     # the real manifests are CRLF
    wr(ig / "aland" / "manifest.json", raw)
    wr(ig / "aland" / "web" / "a1.jpg", b"web copy a1")
    wr(ig / "aland" / "carousel" / "01-cover.png", b"slide")
    wr(ig / "aland" / "out" / "01-a1.jpg", b"render")
    wr(ig / "aland" / "originals" / "IMG_9.jpg", b"kept original")
    wr(ig / "aland" / "state" / "post" / "main.json", "{}")
    wr(ig / "aland" / "collect.log", "log")
    man_b = {"country": "Bland", "slug": "bland", "photos": [{"id": "b1", "original": "Images/Aland/One.jpg"}]}
    wr(ig / "bland" / "manifest.json", json.dumps(man_b, indent=1))
    wr(ig / "bland" / "stories" / "free" / "01.png", b"story")
    wr(pv / "aland" / "01-cover.png", b"preview slide")
    wr(pv / "pins" / "aland-x.png", b"pin")
    return abs_orig


def main():
    abs_orig = build()
    cfg = dict(r2.load_cfg(), puts_per_sec=1000)
    ledger = r2.Ledger(r2.WORK / "ledger.sqlite")
    be = r2.MemoryBackend()
    try:
        sha1 = r2.hash_file(TMP / "Backup" / "Kosovo (2025)" / "IMG_1.jpg")[0]
        k_lib1 = r2.keys_for("Kosovo (2025)", "IMG_1.jpg", sha1)["orig"]
        be.objects["site/Images/Aland/One.jpg"] = b"x"
        be.objects[k_lib1] = b"album photo one"
        logs = []
        rep = sm.cmd_plan(cfg, ledger, be, log=logs.append, workers=2)
        miss = {(m["slug"], m["id"]) for m in rep["missing"]}
        check("M1 plan: 2 slugs", rep["slugs"] == 2, rep)
        files, left = sm.upload_files()
        keys = {k for _f, k in files}
        want = {"social/ig/aland/manifest.json", "social/ig/aland/web/a1.jpg", "social/ig/aland/carousel/01-cover.png",
                "social/ig/aland/out/01-a1.jpg", "social/ig/aland/originals/IMG_9.jpg", "social/ig/bland/manifest.json",
                "social/ig/bland/stories/free/01.png", "social/previews/aland/01-cover.png", "social/previews/pins/aland-x.png"}
        check("M1 plan: the objects to put (state/ and logs left out, a manifest-named .tmp/ig original included)", keys == want, sorted(keys ^ want))
        check("M1 plan: counts and bytes", rep["objects"] == len(want) and rep["bytes"] == sum(f.stat().st_size for f, _k in files), rep)
        check("M1 plan: left-behind files listed", left.get("aland") == ["collect.log"], left)
        check("M1 plan: a missing Images/ original is reported", ("aland", "a2") in miss, miss)
        check("M1 plan: a missing album photo (orig/ key) is reported", ("aland", "lib-2") in miss, miss)
        check("M1 plan: present originals are not reported (site/ and the absolute album path's orig/ key)",
              ("aland", "a1") not in miss and ("aland", "lib-1") not in miss and ("bland", "b1") not in miss, miss)
        check("M1 plan: one HEAD per distinct key", rep["originals_checked"] == 4 and be.heads == 4, (rep["originals_checked"], be.heads))
        check("M1 plan: absolute originals counted", rep["absolute_originals"] == 1, rep)
        check("M1 plan: report written", (TMP / "work" / "plan.json").is_file())

        # M2 rewrite
        mf = TMP / "ig" / "aland" / "manifest.json"
        before = mf.read_bytes()
        n = sm.cmd_rewrite(log=lambda *_: None)
        after = mf.read_bytes()
        expect = before.replace(json.dumps(abs_orig).encode(), b'"~/Backup/Kosovo (2025)/IMG_1.jpg"')
        check("M2 rewrite: one manifest changed", n == 1)
        check("M2 rewrite: only the original changed, CRLF kept", after == expect and b"\r\n" in after, after[:300])
        bks = list((TMP / "work" / "manifest_backup").rglob("manifest.json"))
        check("M2 rewrite: a backup copy of the old manifest", len(bks) == 1 and bks[0].read_bytes() == before, bks)
        check("M2 rewrite: a second run changes nothing", sm.cmd_rewrite(log=lambda *_: None) == 0 and mf.read_bytes() == after)
        rep2 = sm.cmd_plan(cfg, ledger, be, log=lambda *_: None, workers=2)
        check("M2 rewrite: the plan still finds the rewritten original's key", ("aland", "lib-1") not in {(m["slug"], m["id"]) for m in rep2["missing"]})

        # M3 upload
        gate = sm.Gate(probe=lambda: False, every=0, log=lambda *_: None)
        be.heads, be.puts = 0, 0
        st = sm.cmd_upload(cfg, ledger, be, log=lambda *_: None, workers=2, gate=gate)
        check("M3 upload: every object put", st["uploaded"] == len(want) and not st["failed"] and all(k in be.objects for k in want), st)
        check("M3 upload: bytes match the files", all(be.objects[k] == f.read_bytes() for f, k in sm.upload_files()[0]))
        be.heads, be.puts = 0, 0
        st = sm.cmd_upload(cfg, ledger, be, log=lambda *_: None, workers=2, gate=gate)
        check("M3 rerun: everything skipped from the done list, no network", st["skipped_done"] == len(want) and be.heads == 0 and be.puts == 0, st)
        (TMP / "work" / "done.tsv").unlink()
        st = sm.cmd_upload(cfg, ledger, be, log=lambda *_: None, workers=2, gate=gate)
        check("M3 no done list: HEAD finds them at the same size, nothing put", st["skipped_present"] == len(want) and be.puts == 0, st)
        wr(TMP / "ig" / "aland" / "web" / "a1.jpg", b"web copy a1, re-cut larger")
        be.puts = 0
        st = sm.cmd_upload(cfg, ledger, be, log=lambda *_: None, workers=2, gate=gate)
        check("M3 a changed file goes up again, alone", st["uploaded"] == 1 and be.objects["social/ig/aland/web/a1.jpg"].endswith(b"larger"), st)
        wr(TMP / "previews" / "aland" / "02-new.png", b"new slide")
        answers = iter([True, False])
        busy = sm.Gate(probe=lambda: next(answers, False), every=0, log=lambda *_: None)
        st = sm.cmd_upload(cfg, ledger, be, log=lambda *_: None, workers=1, gate=busy)
        check("M3 a busy r2_web_pull holds the put until it is done", st["uploaded"] == 1 and next(answers, "spent") == "spent", st)
        wr(TMP / "previews" / "aland" / "03-new.png", b"another slide")
        be.puts = 0
        st = sm.cmd_upload(cfg, ledger, be, log=lambda *_: None, workers=1, gate=gate, soft_day_a=0)
        check("M3 the soft daily cap stops before any put", st["stopped"] and be.puts == 0 and "soft daily cap" in st["stopped"], st)
        check("M3 content type and cache: a put through S3 uses private, no-cache", sm.CACHE == "private, no-cache")

        # M4 originals in the Social tab and the renderers
        import social_tab as stb
        import ig_post
        o = "~/Backup/Kosovo (2025)/IMG_1.jpg"
        check("M4 social_tab.original_file resolves ~/Backup", stb.original_file(o) == TMP / "Backup" / "Kosovo (2025)" / "IMG_1.jpg")
        check("M4 social_tab.original_file keeps repo-relative and absolute paths",
              stb.original_file("Images/A/b.jpg") == stb.ROOT / "Images" / "A" / "b.jpg" and stb.original_file(abs_orig) == Path(abs_orig))
        check("M4 a library pick is stored as ~/Backup/<album>/<file>",
              stb.library_original(TMP / "Backup" / "Kosovo (2025)" / "IMG_1.jpg") == o)
        check("M4 ig_post.original_path resolves ~/Backup the same way", ig_post.original_path(o) == stb.original_file(o))
        src = (HERE / "social_tab.py").read_text(encoding="utf-8")
        check("M4 the box (BOX_ROOT) skips the Pictures copy", src.count('os.environ.get("BOX_ROOT")') >= 2)
        for f in ("ig_carousel.py", "ig_story.py", "ig_post.py"):
            check("M4 %s opens originals through original_path" % f, 'ROOT / p["original"]' not in (HERE / f).read_text(encoding="utf-8"))
    finally:
        ledger.close()
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n%d passed, %d failed" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

"""Tests for tools/offline_backup.py (2026-12-01).

    python tools/test_offline_backup.py

EVERYTHING happens in one temp folder: a pretend repo, get apps, ~/.claude, journals, ~/Backup and a pretend drive.
No real folder is read for content or written, and nothing outside that temp folder is ever deleted (a test harness
once emptied a real Images folder; every cleanup here asserts it is inside the temp folder first). The tests never
print the contents of a secret file.
"""
import datetime as dt
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline_backup as ob  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="offline_backup_test_")).resolve()
SECRET = b"SECRET-VALUE-do-not-print"


def safe_rmtree(p):
    p = Path(p).resolve()
    assert ob.inside(p, TMP) and p != TMP.parent, "refusing to delete outside the test folder: %s" % p
    if p.exists():
        ob.rmtree(p)


def write(p, data=b"x"):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return p


def git(repo, *a):
    return subprocess.run(["git", "-C", str(repo)] + list(a), capture_output=True, text=True, check=True)


def make_repo(path):
    git(path, "init", "-q")
    git(path, "config", "user.email", "test@example.invalid")
    git(path, "config", "user.name", "test")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "init")


class Env:
    """A fresh pretend world under TMP/<name>."""

    def __init__(self, name, now=None):
        self.base = TMP / name
        safe_rmtree(self.base)
        b = self.base
        self.site, self.apps, self.claude = b / "Travel Blog", b / "get apps", b / "dot-claude"
        self.journals, self.photos, self.dest = b / "Journals", b / "Backup", b / "Drive" / "Projects"
        for i in range(30):
            write(self.site / "pages" / ("p%02d.html" % i), "page %d" % i)
        write(self.site / "tools" / "a.py", "print(1)")
        write(self.site / "tools" / "__pycache__" / "a.cpython-314.pyc", "junk")
        write(self.site / ".tmp" / "keep_me.json", "{}")
        write(self.site / ".tmp" / "screenshots" / "big.png", "png")
        write(self.site / ".tmp" / "hero_picker_cache" / "c.jpg", "c")
        write(self.site / ".tmp" / "craft" / "x.txt", "c")
        write(self.site / "Drafts" / "albania" / "tirana.html", "draft")
        write(self.site / ".env", SECRET)
        write(self.site / ".claude" / "skills" / "s" / "SKILL.md", "skill")
        write(self.apps / "apps" / "index.html", "app")
        write(self.apps / "node_modules" / "pkg" / "i.js", "nm")
        write(self.apps / ".wrangler" / "state" / "x", "w")
        write(self.apps / ".env", SECRET)
        write(self.apps / ".tmp" / "deploy" / "built.js", "built")
        write(self.claude / "projects" / "proj-a" / "memory" / "MEMORY.md", "memory index")
        write(self.claude / "projects" / "proj-a" / "session.jsonl", "transcript")
        write(self.claude / "projects" / "proj-a" / "memory" / "odd.jsonl", "transcript")
        write(self.claude / "settings.json", "{}")
        write(self.claude / ".credentials.json", SECRET)
        write(self.claude / "skills" / "k" / "SKILL.md", "user skill")
        write(self.claude / "file-history" / "h.txt", "history")
        write(self.claude / "plugins" / "known_marketplaces.json", "{}")
        write(self.claude / "plugins" / "marketplaces" / "big" / "m.txt", "m")
        write(self.journals / "Travel Journals.html", "journal")
        write(self.photos / "Album (2024)" / "a.jpg", "jpg")
        write(self.photos / "Album (2024)" / "clip.MOV", "video on the PC")
        write(self.photos / "_meta" / "picks.json", "{}")
        self.dest.mkdir(parents=True)
        self.video_dir = self.dest / "Photo Library"
        self.cfg_kw = dict(dest=self.dest, site_root=self.site, getapps_root=self.apps, claude_home=self.claude,
                           journals_dir=self.journals, photos_dir=self.photos, video_dir=self.video_dir,
                           local_dir=self.base / "local", snapshot=False, anki_dir=b / "Anki2")
        self.now = now or dt.datetime(2026, 12, 1, 10, 0, 0)

    def cfg(self, now=None):
        return ob.Config(now=now or self.now, **self.cfg_kw)

    def run(self, sets=("site", "claude", "getapps", "journals", "photos"), now=None, **kw):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rep = ob.run_backup(self.cfg(now), list(sets), **kw)
        self.out = buf.getvalue()
        return rep


class FirstRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = Env("first")
        cls.rep = cls.e.run()

    def test_ok(self):
        self.assertEqual(self.rep["exit_code"], 0, json.dumps(self.rep["sets"], default=str)[:2000])

    def test_site_copied_and_exclusions(self):
        d = self.e.dest / "Travel Blog"
        self.assertTrue((d / "pages" / "p00.html").is_file())
        self.assertTrue((d / "Drafts" / "albania" / "tirana.html").is_file())
        self.assertTrue((d / ".tmp" / "keep_me.json").is_file())
        self.assertTrue((d / ".claude" / "skills" / "s" / "SKILL.md").is_file())
        for gone in ("tools/__pycache__", ".tmp/screenshots", ".tmp/hero_picker_cache", ".tmp/craft"):
            self.assertFalse((d / gone).exists(), gone)

    def test_secrets_go_to_their_own_folder(self):
        self.assertFalse((self.e.dest / "Travel Blog" / ".env").exists())
        self.assertEqual((self.e.dest / "_secrets" / "Travel Blog" / ".env").read_bytes(), SECRET)
        self.assertEqual((self.e.dest / "_secrets" / "get apps" / ".env").read_bytes(), SECRET)

    def test_secret_values_never_logged_or_printed(self):
        logs = list((self.e.dest / "_offline_backup" / "logs").glob("*")) + list((self.e.base / "local").rglob("*.*"))
        self.assertTrue(logs)
        for f in logs + [self.e.dest / "RESTORE.md"]:
            self.assertNotIn(SECRET, f.read_bytes(), f)
        self.assertNotIn(SECRET.decode(), self.e.out)

    def test_getapps_exclusions(self):
        d = self.e.dest / "get apps"
        self.assertTrue((d / "apps" / "index.html").is_file())
        for gone in ("node_modules", ".wrangler", ".tmp/deploy"):
            self.assertFalse((d / gone).exists(), gone)

    def test_claude_memory_without_transcripts_or_login(self):
        c = self.e.dest / "Claude"
        self.assertTrue((c / "projects" / "proj-a" / "memory" / "MEMORY.md").is_file())
        self.assertFalse(list(c.rglob("*.jsonl")))
        self.assertTrue((c / "user" / "settings.json").is_file())
        self.assertTrue((c / "user" / "skills" / "k" / "SKILL.md").is_file())
        self.assertTrue((c / "user" / "plugins" / "known_marketplaces.json").is_file())
        self.assertFalse((c / "user" / "plugins" / "marketplaces").exists())
        self.assertFalse((c / "user" / ".credentials.json").exists())
        self.assertFalse((c / "user" / "file-history").exists())

    def test_photos_skip_videos(self):
        p = self.e.dest / "Photo Library"
        self.assertTrue((p / "Album (2024)" / "a.jpg").is_file())
        self.assertTrue((p / "_meta" / "picks.json").is_file())
        self.assertFalse((p / "Album (2024)" / "clip.MOV").exists())
        self.assertEqual(self.rep["sets"]["photos"]["videos"], 1)

    def test_verification_counts(self):
        s = self.rep["sets"]["site"]
        self.assertEqual(s["size_checked"], s["files"])
        self.assertEqual(s["hashed"], s["copied_new"])
        self.assertGreater(s["files"], 30)

    def test_logs_state_restore_no_bom(self):
        meta = self.e.dest / "_offline_backup"
        files = list((meta / "logs").glob("*.json")) + list((meta / "logs").glob("*.txt")) + \
            [meta / "state.json", self.e.dest / "RESTORE.md"]
        self.assertTrue(len(files) >= 4)
        for f in files:
            self.assertFalse(f.read_bytes().startswith(b"\xef\xbb\xbf"), f)
        st = json.loads((meta / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(st["sets"]["site"]["result"], "ok")
        self.assertTrue(list((self.e.base / "local" / "logs").glob("*.json")))
        r = (self.e.dest / "RESTORE.md").read_text(encoding="utf-8")
        for must in ("Mac", "Windows", "git clone", "pip-freeze", "Editor Suite", "_secrets/Travel Blog/.env"):
            self.assertIn(must, r)


class MirrorAndKeep(unittest.TestCase):
    def setUp(self):
        self.e = Env("mirror")
        self.assertEqual(self.e.run()["exit_code"], 0)

    def test_changed_and_deleted_go_to_superseded(self):
        e = self.e
        write(e.site / "tools" / "a.py", "print(2)  # changed, different size")
        os.remove(e.site / "pages" / "p01.html")
        rep = e.run(sets=["site"], now=e.now + dt.timedelta(hours=1))
        self.assertEqual(rep["exit_code"], 0)
        self.assertEqual((e.dest / "Travel Blog" / "tools" / "a.py").read_text(), "print(2)  # changed, different size")
        self.assertFalse((e.dest / "Travel Blog" / "pages" / "p01.html").exists())
        sup = e.dest / "_superseded" / "2026-12-01" / "Travel Blog"
        self.assertEqual((sup / "tools" / "a.py").read_text(), "print(1)")
        self.assertEqual((sup / "pages" / "p01.html").read_text(), "page 1")
        self.assertEqual(rep["sets"]["site"]["removed"], 1)
        self.assertEqual(rep["sets"]["site"]["copied_changed"], 1)

    def test_photo_originals_are_keep_always_inside_the_mirror(self):
        e = self.e
        orig = write(e.site / "Images" / "Peru" / "IMG_1.jpg", "original")
        write(e.site / "Images" / "Peru" / "IMG_2.jpg", "original two")
        tier = write(e.site / "Images" / "web" / "Peru" / "IMG_1-1x.jpg", "tier")
        e.run(sets=["site"])
        d = e.dest / "Travel Blog" / "Images"
        # deleted on the PC: the original stays on the drive, the web tier mirrors away
        os.remove(orig)
        os.remove(tier)
        write(e.site / "Images" / "Peru" / "IMG_2.jpg", "original two, edited")   # changed on the PC
        rep = e.run(sets=["site"], now=e.now + dt.timedelta(hours=1))
        self.assertEqual(rep["exit_code"], 0, rep["sets"]["site"]["failures"])
        self.assertEqual((d / "Peru" / "IMG_1.jpg").read_text(), "original")
        self.assertEqual(rep["sets"]["site"]["kept_only_on_drive"], 1)
        self.assertEqual(rep["sets"]["site"]["removals_planned"], 1)              # only the tier
        self.assertFalse((d / "web" / "Peru" / "IMG_1-1x.jpg").exists())
        self.assertTrue((e.dest / "_superseded" / "2026-12-01" / "Travel Blog" / "Images" / "web" / "Peru" /
                         "IMG_1-1x.jpg").is_file())
        # changed original: updated, the old copy kept in _replaced_originals (never in _superseded)
        self.assertEqual((d / "Peru" / "IMG_2.jpg").read_text(), "original two, edited")
        self.assertEqual((e.dest / "_replaced_originals" / "2026-12-01" / "Travel Blog" / "Images" / "Peru" /
                          "IMG_2.jpg").read_text(), "original two")
        self.assertFalse(list((e.dest / "_superseded").rglob("IMG_2.jpg")))
        self.assertFalse(list((e.dest / "_superseded").rglob("IMG_1.jpg")))
        # pruning never touches _replaced_originals, even long after
        ob.prune_superseded(e.cfg(now=e.now + dt.timedelta(days=400)))
        self.assertTrue((e.dest / "_replaced_originals" / "2026-12-01").is_dir())
        # a mass deletion of originals never trips the guard or removes anything
        safe_rmtree(e.site / "Images" / "Peru")
        rep = e.run(sets=["site"], now=e.now + dt.timedelta(hours=2))
        self.assertEqual(rep["exit_code"], 0)
        self.assertTrue((d / "Peru" / "IMG_2.jpg").is_file())

    def test_deleted_folder_is_tidied(self):
        e = self.e
        write(e.site / "old" / "x.txt", "x")
        e.run(sets=["site"])
        safe_rmtree(e.site / "old")
        e.run(sets=["site"], now=e.now + dt.timedelta(hours=1))
        self.assertFalse((e.dest / "Travel Blog" / "old").exists())

    def test_keep_sets_never_remove(self):
        e = self.e
        os.remove(e.journals / "Travel Journals.html")
        write(e.journals / "Other.html", "j2")
        os.remove(e.photos / "Album (2024)" / "a.jpg")
        rep = e.run(sets=["journals", "photos"], now=e.now + dt.timedelta(hours=1))
        self.assertEqual(rep["exit_code"], 0)
        self.assertTrue((e.dest / "Travel Journals" / "Travel Journals.html").is_file())
        self.assertTrue((e.dest / "Travel Journals" / "Other.html").is_file())
        self.assertTrue((e.dest / "Photo Library" / "Album (2024)" / "a.jpg").is_file())

    def test_videos_on_the_drive_are_never_touched(self):
        e = self.e
        v = write(e.dest / "Photo Library" / "Album (2024)" / "only-on-drive.mov", "the only copy")
        write(e.photos / "Album (2024)" / "only-on-drive.mov", "a different PC copy")
        rep = e.run(sets=["photos"], now=e.now + dt.timedelta(hours=1))
        self.assertEqual(rep["exit_code"], 0)
        self.assertEqual(v.read_text(), "the only copy")
        self.assertFalse((e.dest / "_superseded").exists())

    def test_secrets_mirror_and_no_secrets(self):
        e = self.e
        write(e.apps / ".dev.vars", SECRET)
        e.run(sets=["getapps"], now=e.now + dt.timedelta(hours=1))
        self.assertTrue((e.dest / "_secrets" / "get apps" / ".dev.vars").is_file())
        os.remove(e.apps / ".dev.vars")
        rep = e.run(sets=["getapps"], now=e.now + dt.timedelta(hours=2))   # 1 of a tiny set's 3 files: over 5%
        self.assertEqual(rep["exit_code"], 3)
        self.assertTrue((e.dest / "_secrets" / "get apps" / ".dev.vars").exists())
        e.run(sets=["getapps"], now=e.now + dt.timedelta(hours=2), allow_removals=True)
        self.assertFalse((e.dest / "_secrets" / "get apps" / ".dev.vars").exists())
        self.assertTrue((e.dest / "_superseded" / "2026-12-01" / "_secrets" / "get apps" / ".dev.vars").is_file())
        e2 = Env("nosecrets")
        rep = e2.run(sets=["site"], secrets=False)
        self.assertEqual(rep["exit_code"], 0)
        self.assertFalse((e2.dest / "_secrets").exists())
        self.assertFalse((e2.dest / "Travel Blog" / ".env").exists())

    def test_corrupt_drive_copy_is_repaired_in_full_hash_sets(self):
        e = self.e
        f = e.dest / "Travel Blog" / "Drafts" / "albania" / "tirana.html"
        st = f.stat()
        f.write_bytes(b"DRAFT")                                       # same size, bit rot
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
        rep = e.run(sets=["site"], now=e.now + dt.timedelta(hours=1))
        self.assertEqual(rep["sets"]["site"]["repaired"], 1)
        self.assertEqual(f.read_text(), "draft")

    def test_case_only_rename(self):
        e = self.e
        os.rename(e.site / "pages" / "p02.html", e.site / "pages" / "tmpname")
        os.rename(e.site / "pages" / "tmpname", e.site / "pages" / "P02.html")
        rep = e.run(sets=["site"], now=e.now + dt.timedelta(hours=1))
        self.assertEqual(rep["exit_code"], 0, rep["sets"]["site"]["failures"])
        names = os.listdir(e.dest / "Travel Blog" / "pages")
        self.assertIn("P02.html", names)
        self.assertEqual((e.dest / "Travel Blog" / "pages" / "P02.html").read_text(), "page 2")

    def test_live_log_growing_during_run_is_not_a_failure(self):
        e = self.e
        log = e.photos / "_meta" / "editor.err"
        write(log, "line 1\n")
        real_copy = ob.Run.copy_file

        def copy_then_grow(run, src, dst, old=None, keep=False):
            r = real_copy(run, src, dst, old, keep)
            if Path(src).name == "editor.err":
                with open(src, "a") as f:
                    f.write("line 2, written after the copy\n")
            return r
        ob.Run.copy_file = copy_then_grow
        try:
            rep = e.run(sets=["photos"], now=e.now + dt.timedelta(hours=1))
        finally:
            ob.Run.copy_file = real_copy
        self.assertEqual(rep["exit_code"], 0, rep["sets"]["photos"]["failures"])

    def test_unchanged_second_run_copies_nothing(self):
        rep = self.e.run(now=self.e.now + dt.timedelta(hours=1))
        for name, r in rep["sets"].items():
            self.assertEqual(r["copied_new"] + r["copied_changed"] + r["removed"], 0, name)


class ExFatAppleDouble(unittest.TestCase):
    """2026-12-12 (the drive became exFAT): macOS writes a ._name beside every file with extended attributes. They are
    out of scope on both sides: never counted as extra on the drive (so never moved away, never HELD), never copied."""

    def test_appledouble_files_are_ignored(self):
        e = Env("exfat")
        self.assertEqual(e.run(sets=["site"])["exit_code"], 0)
        d = e.dest / "Travel Blog" / "pages"
        for i in range(30):                                          # beside every page: far over the removal limit
            write(d / ("._p%02d.html" % i), b"\x00\x05\x16\x07AppleDouble")
        write(e.site / "pages" / "._new.html", "an AppleDouble file on the source side")
        rep = e.run(sets=["site"], now=e.now + dt.timedelta(hours=1))
        self.assertEqual(rep["exit_code"], 0, e.out[-1500:])
        self.assertFalse(rep["sets"]["site"].get("held"))
        self.assertEqual(rep["sets"]["site"]["removed"], 0)
        self.assertEqual(rep["sets"]["site"]["copied_new"], 0)
        self.assertTrue((d / "._p00.html").is_file())
        self.assertFalse((d / "._new.html").exists())
        self.assertFalse((e.dest / "_superseded").exists())


class Guards(unittest.TestCase):
    def test_mass_removal_is_held(self):
        e = Env("guard")
        e.run(sets=["site"])
        for i in range(10, 20):                                      # 10 of ~37 files: over 5%
            os.remove(e.site / "pages" / ("p%02d.html" % i))
        rep = e.run(sets=["site"], now=e.now + dt.timedelta(hours=1))
        self.assertEqual(rep["exit_code"], 3)
        self.assertTrue(rep["sets"]["site"]["held"])
        self.assertEqual(len(rep["sets"]["site"]["held_list"]), 10)
        self.assertTrue((e.dest / "Travel Blog" / "pages" / "p10.html").exists())
        self.assertIn("HELD", e.out)
        rep = e.run(sets=["site"], now=e.now + dt.timedelta(hours=2), allow_removals=True)
        self.assertEqual(rep["exit_code"], 0)
        self.assertFalse((e.dest / "Travel Blog" / "pages" / "p10.html").exists())

    def test_empty_source_never_mirrored(self):
        e = Env("empty")
        e.run(sets=["getapps"])
        safe_rmtree(e.apps)
        e.apps.mkdir()
        rep = e.run(sets=["getapps"], now=e.now + dt.timedelta(hours=1), allow_removals=True)
        self.assertEqual(rep["exit_code"], 1)
        self.assertTrue((e.dest / "get apps" / "apps" / "index.html").exists())

    def test_empty_source_with_no_drive_copy_is_fine(self):
        # a folder that has never held a file (2026-12-28: the get apps Claude memory folder) is not a failure
        e = Env("emptyboth")
        safe_rmtree(e.apps)
        e.apps.mkdir()
        rep = e.run(sets=["getapps"])
        self.assertEqual(rep["exit_code"], 0)
        self.assertEqual(rep["sets"]["getapps"]["result"], "ok")
        self.assertTrue(any("both empty" in s["reason"] for s in rep["sets"]["getapps"]["skipped"]))

    def test_drive_missing_is_refused(self):
        e = Env("nodrive")
        letters = [c for c in "QRSTUVWXYZ" if not Path(c + ":\\").exists()]
        dest = (letters[0] + r":\Projects") if ob.xplat.IS_WIN and letters else "/Volumes/No Such Drive 123/Projects"
        cfg = ob.Config(**dict(e.cfg_kw, dest=dest))
        with self.assertRaises(ob.Refused) as cm:
            ob.check_dest(cfg)
        self.assertIn("not connected", str(cm.exception))
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ob.main(["--sets", "site"], cfg=cfg)
        self.assertEqual(code, 2)
        self.assertIn("REFUSED", buf.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(ob.main(["--if-due", "7"], cfg=cfg), 0)

    def test_dest_folder_missing_is_refused(self):
        e = Env("nofolder")
        cfg = ob.Config(**dict(e.cfg_kw, dest=e.base / "Drive" / "NotThere"))
        with self.assertRaises(ob.Refused):
            ob.check_dest(cfg)

    def test_mirror_never_targets_video_store(self):
        e = Env("videostore")
        cfg = ob.Config(**dict(e.cfg_kw, video_dir=e.dest / "Travel Blog" / "videos"))
        with self.assertRaises(ob.Refused):
            ob.run_backup(cfg, ["site"])
        self.assertFalse((e.dest / "Travel Blog").exists())

    def test_dry_run_writes_nothing_to_the_drive(self):
        e = Env("dry")
        rep = e.run(dry=True)
        self.assertEqual(rep["exit_code"], 0)
        self.assertEqual(list(e.dest.iterdir()), [])
        self.assertGreater(rep["sets"]["site"]["new"], 30)
        self.assertTrue(list((e.base / "local" / "logs").glob("*-dry.json")))

    def test_prune_superseded(self):
        e = Env("prune")
        old = write(e.dest / "_superseded" / "2026-10-01" / "x.txt", "old")
        recent = write(e.dest / "_superseded" / "2026-11-20" / "y.txt", "recent")
        other = write(e.dest / "_superseded" / "keep-me" / "z.txt", "not a date folder")
        os.chmod(old, 0o444)                                         # read-only files are pruned too
        pruned = ob.prune_superseded(e.cfg())
        self.assertEqual(pruned, ["2026-10-01"])
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists() and other.exists())

    def test_status_and_if_due(self):
        e = Env("status")
        e.run(sets=["journals"])
        buf = io.StringIO()
        due = ob.status(e.cfg(), check=True, out=lambda s: buf.write(s + "\n"))
        self.assertNotIn("journals", due)
        self.assertIn("site", due)
        later = e.now + dt.timedelta(days=8)
        due = ob.status(e.cfg(now=later), check=True, out=lambda s: None)
        self.assertIn("journals", due)
        with redirect_stdout(io.StringIO()) as out:
            code = ob.main(["--if-due", "7", "--sets", "journals"], cfg=e.cfg(now=e.now + dt.timedelta(days=1)))
        self.assertEqual(code, 0)
        self.assertIn("nothing to do", out.getvalue())


class Bundles(unittest.TestCase):
    def test_bundle_create_verify_keep_latest(self):
        e = Env("bundles")
        make_repo(e.site)
        make_repo(e.site / "Drafts")
        rep = e.run(sets=["git"])
        self.assertEqual(rep["exit_code"], 0, rep["sets"]["git"])
        b = {x["repo"]: x for x in rep["sets"]["git"]["bundles"]}
        self.assertEqual(b["travel-blog"]["action"], "created and verified")
        self.assertEqual(b["drafts"]["action"], "created and verified")
        self.assertNotIn("get-apps", b)                              # not a repo in this test
        g = e.dest / "_git"
        first = sorted(g.glob("drafts-*.bundle"))
        self.assertEqual(len(first), 1)
        meta = json.loads(first[0].with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(meta["sha256"], ob.sha256_file(first[0]))
        # unchanged repo: re-verified, not rebuilt
        rep = e.run(sets=["git"], now=e.now + dt.timedelta(hours=1))
        b = {x["repo"]: x for x in rep["sets"]["git"]["bundles"]}
        self.assertEqual(b["drafts"]["action"], "unchanged, re-verified")
        # a new commit: a new bundle, the old one moved to _superseded, one left
        write(e.site / "Drafts" / "new.html", "new")
        git(e.site / "Drafts", "add", "-A")
        git(e.site / "Drafts", "commit", "-q", "-m", "two")
        rep = e.run(sets=["git"], now=e.now + dt.timedelta(hours=2))
        self.assertEqual(rep["exit_code"], 0)
        now_b = sorted(g.glob("drafts-*.bundle"))
        self.assertEqual(len(now_b), 1)
        self.assertNotEqual(now_b[0].name, first[0].name)
        self.assertTrue((e.dest / "_superseded" / "2026-12-01" / "_git" / first[0].name).is_file())
        # the bundle restores
        clone = e.base / "restored"
        subprocess.run(["git", "clone", "-q", str(now_b[0]), str(clone)], check=True, capture_output=True)
        self.assertTrue((clone / "new.html").is_file())

    def test_bit_rot_in_bundle_rebuilds(self):
        e = Env("bundlerot")
        make_repo(e.site)
        e.run(sets=["git"])
        f = next((e.dest / "_git").glob("travel-blog-*.bundle"))
        with open(f, "r+b") as h:
            h.seek(-1, 2)
            last = h.read(1)
            h.seek(-1, 2)
            h.write(bytes([last[0] ^ 1]))
        rep = e.run(sets=["git"], now=e.now + dt.timedelta(hours=1))
        b = rep["sets"]["git"]["bundles"][0]
        self.assertEqual(b["action"], "created and verified")
        self.assertEqual(len(list((e.dest / "_git").glob("travel-blog-*.bundle"))), 1)


def make_anki(root):
    """A pretend Anki2 folder: a profile with a real SQLite collection (an index on a unicase-collated column, as
    Anki's has), media, Anki's own backups, prefs21.db, and the add-ons and logs the set leaves out."""
    prof = root / "User 1"
    prof.mkdir(parents=True)
    c = sqlite3.connect(str(prof / "collection.anki2"))
    c.create_collation("unicase", lambda a, b: (a.casefold() > b.casefold()) - (a.casefold() < b.casefold()))
    c.execute("create table decks (id integer primary key, name text not null collate unicase)")
    c.execute("create index ix_name on decks (name)")
    c.executemany("insert into decks (name) values (?)", [("Spanish",), ("dutch",), ("Russian",)])
    c.commit()
    c.close()
    for name in ("collection.media.db2",):
        d = sqlite3.connect(str(prof / name))
        d.execute("create table media (fname text)")
        d.commit()
        d.close()
    p = sqlite3.connect(str(root / "prefs21.db"))
    p.execute("create table profiles (name text)")
    p.commit()
    p.close()
    write(prof / "collection.media" / "pronunciation_es_hola.mp3", b"mp3")
    write(prof / "backups" / "backup-2026-08-16.colpkg", b"colpkg")
    write(root / "addons21" / "123" / "__init__.py", "addon")
    write(root / "logs" / "anki.log", "log")
    return prof


class Anki(unittest.TestCase):
    def setUp(self):
        self.e = Env("anki")
        self.prof = make_anki(self.e.base / "Anki2")

    def deck_names(self, path):
        c = sqlite3.connect(str(path))
        c.create_collation("unicase", lambda a, b: (a.casefold() > b.casefold()) - (a.casefold() < b.casefold()))
        try:
            return sorted(r[0] for r in c.execute("select name from decks"))
        finally:
            c.close()

    def test_backup_api_copy_integrity_and_scope(self):
        rep = self.e.run(sets=["anki"])
        self.assertEqual(rep["exit_code"], 0, rep["sets"]["anki"]["failures"])
        d = self.e.dest / "Anki2"
        self.assertEqual(ob.sqlite_integrity(d / "User 1" / "collection.anki2"), "ok")
        self.assertEqual(self.deck_names(d / "User 1" / "collection.anki2"), ["Russian", "Spanish", "dutch"])
        self.assertTrue((d / "User 1" / "collection.media" / "pronunciation_es_hola.mp3").is_file())
        self.assertTrue((d / "User 1" / "backups" / "backup-2026-08-16.colpkg").is_file())
        self.assertTrue((d / "prefs21.db").is_file())
        self.assertFalse((d / "addons21").exists() or (d / "logs").exists())
        self.assertEqual(rep["sets"]["anki"]["db_checked"], 3)
        # unchanged: nothing copied, the databases re-checked, the rest SHA-256'd
        rep = self.e.run(sets=["anki"], now=self.e.now + dt.timedelta(hours=1))
        r = rep["sets"]["anki"]
        self.assertEqual((r["copied_new"], r["copied_changed"], rep["exit_code"]), (0, 0, 0))
        self.assertEqual(r["db_checked"], 3)
        self.assertEqual(r["hashed"], 2)

    def test_wal_mode_collection_left_without_sidecars(self):
        col = self.prof / "collection.anki2"
        c = sqlite3.connect(str(col))
        c.execute("pragma journal_mode=wal")                # Anki leaves its collection in WAL mode
        c.close()
        self.assertFalse(Path(str(col) + "-wal").exists())
        before = col.stat().st_mtime_ns
        rep = self.e.run(sets=["anki"])
        self.assertEqual(rep["exit_code"], 0, rep["sets"]["anki"]["failures"])
        self.assertFalse(Path(str(col) + "-wal").exists())   # the read-only backup cleaned up after itself
        self.assertFalse(Path(str(col) + "-shm").exists())
        self.assertEqual(col.stat().st_mtime_ns, before)     # and never wrote to the collection

    def test_open_collection_with_uncheckpointed_wal(self):
        col = self.prof / "collection.anki2"
        live = sqlite3.connect(str(col))                    # Anki "open": WAL mode, a write not yet checkpointed
        live.create_collation("unicase", lambda a, b: (a.casefold() > b.casefold()) - (a.casefold() < b.casefold()))
        live.execute("pragma journal_mode=wal")
        live.execute("pragma wal_autocheckpoint=0")
        live.execute("insert into decks (name) values ('Added while open')")
        live.commit()
        try:
            self.assertTrue(Path(str(col) + "-wal").exists())
            rep = self.e.run(sets=["anki"])
            self.assertEqual(rep["exit_code"], 0, rep["sets"]["anki"]["failures"])
            copy = self.e.dest / "Anki2" / "User 1" / "collection.anki2"
            self.assertIn("Added while open", self.deck_names(copy))
            self.assertFalse(list((self.e.dest / "Anki2").rglob("*-wal")))
            self.assertEqual(ob.sqlite_integrity(copy), "ok")
        finally:
            live.close()

    def test_exclusive_lock_fails_clearly_and_is_retried(self):
        live = sqlite3.connect(str(self.prof / "collection.anki2"))
        live.execute("pragma locking_mode=exclusive")
        live.execute("begin exclusive")
        try:
            rep = self.e.run(sets=["anki"])
        finally:
            live.rollback()
            live.close()
        self.assertEqual(rep["exit_code"], 1)
        errs = " ".join(f["error"] for f in rep["sets"]["anki"]["failures"])
        self.assertIn("Anki open", errs)
        self.assertFalse(list((self.e.dest / "Anki2").rglob("*" + ob.PART)))
        self.assertEqual(ob.due_sets(self.e.cfg(), ["anki"], 7), ["anki"])     # a failure is retried next time


class IfDue(unittest.TestCase):
    def test_held_set_waits_for_kevin_failed_set_retries(self):
        e = Env("ifdue")
        st = {"sets": {
            "site": {"last_run": "2026-12-01T09:00:00", "result": "held"},
            "getapps": {"last_run": "2026-11-20T09:00:00", "result": "held"},
            "claude": {"last_run": "2026-12-01T09:00:00", "result": "ok", "last_ok": "2026-12-01T09:00:00"},
            "anki": {"last_run": "2026-12-01T09:00:00", "result": "failed", "last_ok": "2026-11-01T09:00:00"}}}
        ob.write_text(e.dest / "_offline_backup" / "state.json", json.dumps(st))
        self.assertEqual(ob.due_sets(e.cfg(), ["site", "getapps", "claude", "anki", "photos"], 7),
                         ["getapps", "anki", "photos"])
        # nothing due: exits at once and logs one line
        st["sets"] = {n: {"last_run": "2026-12-01T09:00:00", "result": "ok", "last_ok": "2026-12-01T09:00:00"}
                      for n in ob.SET_ORDER}
        st["sets"]["site"] = {"last_run": "2026-12-01T09:00:00", "result": "held"}
        ob.write_text(e.dest / "_offline_backup" / "state.json", json.dumps(st))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(ob.main(["--if-due", "7"], cfg=e.cfg()), 0)
        self.assertIn("nothing due", (e.base / "local" / "auto.log").read_text(encoding="utf-8"))
        self.assertFalse((e.dest / "_offline_backup" / "logs").exists())    # no backup ran


def tearDownModule():
    assert TMP.name.startswith("offline_backup_test_")
    ob.rmtree(TMP)


if __name__ == "__main__":
    unittest.main(verbosity=1)

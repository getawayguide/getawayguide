"""Tests for videos living on the backup drive: tools/video_store.py, tools/move_videos.py, and the video-location
fallback in ingest_icloud_download.py, content_match.py and photo_editor's album cards (2026-11-30).

    python tools/test_video_store.py

Everything happens in a temp folder (a pretend ~/Backup and a pretend drive); ~/Backup and D: are never touched.
"""
import csv
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="video_store_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("PHOTO_EDITOR_NO_WORKER", "1")
import paths  # noqa: E402
import video_store as vs  # noqa: E402
import move_videos as mv  # noqa: E402


def write(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=TMP))
        self.backup = self.root / "Backup"
        self.drive = self.root / "Drive"
        self.backup.mkdir()
        self.drive.mkdir()
        self._vd = paths.VIDEO_DIR
        paths.VIDEO_DIR = self.drive
        vs._online.clear()
        self.alb = self.backup / "Testland (2026)"
        self.photo = write(self.alb / "IMG_0001.HEIC", b"photo")
        self.poster = write(self.alb / "abc.jpgthumb_00001.jpg", b"poster")
        self.v1 = write(self.alb / "videos" / "IMG_0002.MOV", b"video-two" * 1000)
        self.v2 = write(self.alb / "_live" / "IMG_0001.MOV", b"live-one" * 500)
        write(self.alb / "videos" / "_manifest.json",
              json.dumps({"IMG_0002": {"file": "IMG_0002.MOV", "full": True, "size": self.v1.stat().st_size}}).encode())
        write(self.alb / "_manifest.json", json.dumps({"files": {}, "entries": {}}).encode())

    def tearDown(self):
        paths.VIDEO_DIR = self._vd
        vs._online.clear()

    def unplug(self):
        self.drive.rename(self.root / "Drive-unplugged")
        vs._online.clear()

    def run_move(self, apply=True, names=None):
        return mv.move(mv.albums(self.backup, names), self.drive, self.backup, apply,
                       manifest=self.root / "manifest.csv", log=lambda *a: None)


class TestStore(Base):
    def test_resolve_pc_then_drive_then_none(self):
        self.assertEqual(vs.resolve(self.alb, "videos/IMG_0002.MOV"), self.v1)
        self.run_move()
        self.assertFalse(self.v1.exists())
        self.assertEqual(vs.resolve(self.alb, "videos/IMG_0002.MOV"), self.drive / self.alb.name / "videos" / "IMG_0002.MOV")
        self.unplug()
        self.assertIsNone(vs.resolve(self.alb, "videos/IMG_0002.MOV"))
        self.assertTrue(vs.exists(self.alb, "videos/IMG_0002.MOV"), "a moved video is not missing")
        with self.assertRaises(vs.VideoOffline) as cm:
            vs.require(self.alb, "videos/IMG_0002.MOV")
        self.assertIn("not plugged in", str(cm.exception))
        self.assertIsNone(vs.require(self.alb, "videos/NEVER.MOV"), "a never-moved missing video is just missing")

    def test_album_videos_counts_wherever(self):
        self.assertEqual([v["where"] for v in vs.album_videos(self.alb)], ["pc"])
        self.run_move()
        vids = vs.album_videos(self.alb)
        self.assertEqual([(v["name"], v["where"], v["size"]) for v in vids],
                         [("IMG_0002.MOV", "drive", 9000)])
        self.assertEqual(len(vs.album_videos(self.alb, "_live")), 1)
        self.unplug()
        self.assertEqual([v["where"] for v in vs.album_videos(self.alb)], ["offline"])

    def test_record_has_no_bom(self):
        self.run_move()
        raw = (self.alb / vs.MOVED).read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn("videos/IMG_0002.MOV", json.loads(raw)["files"])


class TestMove(Base):
    def test_dry_run_changes_nothing(self):
        t = self.run_move(apply=False)
        self.assertTrue(self.v1.exists() and self.v2.exists())
        self.assertEqual(t["moved"], 0)
        self.assertFalse((self.drive / self.alb.name).exists())

    def test_move_copies_verifies_deletes_keeps_photos_and_posters(self):
        t = self.run_move()
        self.assertEqual(t["moved"], 2)
        self.assertFalse(t["failed"])
        self.assertFalse(self.v1.exists() or self.v2.exists())
        self.assertTrue(self.photo.exists() and self.poster.exists(), "photos and posters stay on the PC")
        self.assertTrue((self.alb / "videos" / "_manifest.json").exists(), "the video manifest stays")
        self.assertEqual((self.drive / self.alb.name / "_live" / "IMG_0001.MOV").read_bytes(), b"live-one" * 500)
        with open(self.root / "manifest.csv", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(sorted(r["rel"] for r in rows), ["_live/IMG_0001.MOV", "videos/IMG_0002.MOV"])
        self.assertTrue(all(len(r["sha256"]) == 64 for r in rows))

    def test_existing_identical_copy_is_not_recopied(self):
        dst = write(self.drive / self.alb.name / "videos" / "IMG_0002.MOV", self.v1.read_bytes())
        os.utime(dst, (1, 1))
        t = self.run_move()
        self.assertEqual(t["copied"], 1, "only the _live clip needed copying")
        self.assertEqual(dst.stat().st_mtime, 1)

    def test_same_size_different_bytes_is_recopied_then_moved(self):
        data = self.v1.read_bytes()
        write(self.drive / self.alb.name / "videos" / "IMG_0002.MOV", b"X" + data[1:])
        t = self.run_move()
        self.assertFalse(t["failed"])
        self.assertEqual((self.drive / self.alb.name / "videos" / "IMG_0002.MOV").read_bytes(), data)

    def test_mismatch_that_will_not_fix_is_kept(self):
        orig = mv.sha256
        calls = {"n": 0}

        def bad(p, buf=8 << 20):
            calls["n"] += 1
            return orig(p) if "Backup" in str(p) else "0" * 64          # the drive copy never matches
        mv.sha256 = bad
        try:
            t = self.run_move()
        finally:
            mv.sha256 = orig
        self.assertEqual(t["moved"], 0)
        self.assertEqual(len(t["failed"]), 2)
        self.assertTrue(self.v1.exists() and self.v2.exists(), "nothing deleted on doubt")
        self.assertEqual(vs.moved_record(self.alb), {})

    def test_drive_unplugged_refuses(self):
        self.unplug()
        with self.assertRaises(SystemExit):
            self.run_move()
        self.assertTrue(self.v1.exists())

    def test_never_outside_backup(self):
        self.assertFalse(mv._safe_target(mv.ROOT / "Images" / "x.mov", self.backup))
        self.assertFalse(mv._safe_target(self.photo, self.backup), "not a video")
        self.assertTrue(mv._safe_target(self.v1, self.backup))

    def test_check_rehashes(self):
        self.run_move()
        self.assertEqual(mv.check([self.alb], self.drive), 0)
        write(self.drive / self.alb.name / "videos" / "IMG_0002.MOV", b"corrupt")
        self.assertEqual(mv.check([self.alb], self.drive), 1)


class TestIngest(Base):
    """ingest_icloud_download.upgrade_existing must not see moved videos as missing."""

    def setUp(self):
        super().setUp()
        import backup_lib as pb
        import content_match as cm
        import ingest_icloud_download as ing
        self.pb, self.cm, self.ing = pb, cm, ing
        self._b, self._sig, self._dist = pb.BACKUP, cm.video_sig, cm.vdist
        pb.BACKUP = self.backup
        # fake fingerprints: a video "matches" another with the same bytes
        cm.video_sig = lambda p: {"dur": 1.0, "b": Path(p).read_bytes()} if p and Path(p).is_file() else None
        cm.vdist = lambda a, b: 0 if a["b"] == b["b"] else 999
        self.dl = self.root / "download"
        self.dlv = write(self.dl / "IMG_0002.MOV", self.v1.read_bytes())
        self.items = {"img_0002": {"video": self.dlv, "video_edit": None}}

    def tearDown(self):
        self.pb.BACKUP, self.cm.video_sig, self.cm.vdist = self._b, self._sig, self._dist
        super().tearDown()

    def vfiles(self):
        return sorted(p.name for p in (self.alb / "videos").iterdir() if vs.is_video(p))

    def test_moved_video_counts_as_backed_up(self):
        self.run_move()
        self.ing.upgrade_existing(self.alb.name, self.items, apply=True)
        self.assertEqual(self.vfiles(), [], "the moved video was not imported again")
        vman = json.loads((self.alb / "videos" / "_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(list(vman), ["IMG_0002"])

    def test_drive_unplugged_skips_videos(self):
        self.run_move()
        self.unplug()
        self.ing.upgrade_existing(self.alb.name, self.items, apply=True)
        self.assertEqual(self.vfiles(), [], "drive out: nothing imported again")
        self.assertTrue((self.root / "Drive-unplugged" / self.alb.name / "videos" / "IMG_0002.MOV").is_file())

    def test_a_really_new_video_is_still_added(self):
        self.run_move()
        nv = write(self.dl / "IMG_0099.MOV", b"brand new clip")
        self.items["img_0099"] = {"video": nv, "video_edit": None}
        self.ing.upgrade_existing(self.alb.name, self.items, apply=True)
        self.assertEqual(self.vfiles(), ["IMG_0099.MOV"])

    def test_replace_notes_moved_videos_and_leaves_drive(self):
        self.run_move()
        on_drive = self.drive / self.alb.name / "videos" / "IMG_0002.MOV"
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        items = dict(self.items, img_0001={"orig": write(self.dl / "IMG_0001.HEIC", b"photo")})
        (self.backup / "_meta").mkdir(exist_ok=True)
        old_size = self.ing.size_of
        self.ing.size_of = lambda p: (None, None)
        try:
            with redirect_stdout(buf):
                self.ing.replace_album(self.alb.name, items, apply=True)
        finally:
            self.ing.size_of = old_size
        self.assertIn("move_videos.py", buf.getvalue())
        self.assertTrue(on_drive.is_file(), "the drive copy is never deleted")
        self.assertEqual(self.vfiles(), ["IMG_0002.MOV"])


class TestEditorCards(Base):
    def test_cards_count_moved_videos(self):
        import photo_editor as pe
        old = pe.BACKUP
        pe.BACKUP = self.backup
        try:
            before = {a["name"]: a for a in pe._compute_albums()["albums"]}[self.alb.name]
            self.run_move()
            after = {a["name"]: a for a in pe._compute_albums()["albums"]}[self.alb.name]
            self.unplug()
            off = {a["name"]: a for a in pe._compute_albums()["albums"]}[self.alb.name]
        finally:
            pe.BACKUP = old
        self.assertEqual(before["videos"], 1)
        self.assertEqual(before["videosOnDrive"], 0)
        self.assertEqual((after["videos"], after["videosOnDrive"], after["driveOnline"]), (1, 1, True))
        self.assertEqual(after["videosMb"], before["videosMb"])
        self.assertEqual((off["videos"], off["driveOnline"]), (1, False))
        self.assertEqual(after["onDisk"], 1, "the poster is not a photo")


class TestRoutine(Base):
    """The routine after every album download: album -> drive (checked), then the verified video move; with the
    drive out the album waits in pending.json and nothing is deleted."""

    def setUp(self):
        super().setUp()
        self._pl = (mv.PENDING, mv.LOCK)
        mv.PENDING, mv.LOCK = self.root / "pending.json", self.root / "move.lock"
        self.logs = []

    def tearDown(self):
        mv.PENDING, mv.LOCK = self._pl
        super().tearDown()

    def after(self):
        return mv.after_ingest(self.alb.name, self.backup, self.drive, log=self.logs.append,
                               manifest=self.root / "manifest.csv")

    def test_drive_present_album_backed_up_and_videos_moved(self):
        r = self.after()
        self.assertEqual(r["done"], [self.alb.name])
        self.assertEqual(r["moved"], 2)
        on = self.drive / self.alb.name
        self.assertEqual((on / "IMG_0001.HEIC").read_bytes(), b"photo", "the photos are backed up too")
        self.assertTrue((on / "abc.jpgthumb_00001.jpg").is_file() and (on / "_manifest.json").is_file())
        self.assertFalse(self.v1.exists() or self.v2.exists())
        self.assertTrue(self.photo.exists() and self.poster.exists())
        self.assertEqual(mv.load_pending(), {})

    def test_drive_absent_goes_pending_nothing_deleted(self):
        self.unplug()
        r = self.after()
        self.assertEqual(r["waiting"], [self.alb.name])
        self.assertTrue(self.v1.exists() and self.v2.exists())
        self.assertIn(self.alb.name, mv.load_pending())
        self.assertTrue(any("not plugged in" in s and "Nothing was deleted" in s for s in self.logs))
        self.assertFalse(mv.PENDING.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_pending_cleared_once_the_drive_is_back(self):
        self.unplug()
        self.after()
        (self.root / "Drive-unplugged").rename(self.drive)
        vs._online.clear()
        self.assertTrue(mv.pending_due(self.drive))
        r = mv.process_pending(self.backup, self.drive, log=self.logs.append, manifest=self.root / "manifest.csv")
        self.assertEqual(r["done"], [self.alb.name])
        self.assertFalse(self.v1.exists())
        self.assertEqual(mv.load_pending(), {})
        self.assertFalse(mv.pending_due(self.drive))

    def test_verify_failure_keeps_files_and_stays_pending(self):
        orig = mv.sha256
        mv.sha256 = lambda p, buf=0: orig(p) if "Backup" in str(p) else "0" * 64
        try:
            r = self.after()
        finally:
            mv.sha256 = orig
        self.assertIn(self.alb.name, r["failed"])
        self.assertTrue(self.v1.exists() and self.v2.exists())
        self.assertIn("kept on the PC", mv.load_pending()[self.alb.name]["note"])

    def test_backup_check_failure_moves_nothing(self):
        orig = mv.backup_album
        mv.backup_album = lambda d, root, log=print: (False, "1 of 5 files not on the drive")
        try:
            r = self.after()
        finally:
            mv.backup_album = orig
        self.assertIn(self.alb.name, r["failed"])
        self.assertTrue(self.v1.exists() and self.v2.exists())
        self.assertIn(self.alb.name, mv.load_pending())

    def test_another_move_running_waits(self):
        mv.LOCK.write_text(str(os.getppid()))          # a live process that is not us
        r = self.after()
        self.assertEqual(r["waiting"], [self.alb.name])
        self.assertTrue(self.v1.exists())
        mv.LOCK.write_text("999999")                   # a dead one is taken over
        r = mv.process_pending(self.backup, self.drive, log=self.logs.append, manifest=self.root / "manifest.csv")
        self.assertEqual(r["done"], [self.alb.name])
        self.assertFalse(mv.LOCK.exists(), "the lock is released")

    def test_ingest_calls_the_routine_unless_keep_videos(self):
        import ingest_icloud_download as ing
        calls = []
        old = (ing.run, mv.after_ingest, sys.argv)
        ing.run = lambda a: None
        mv.after_ingest = lambda album, **k: calls.append(album) or {"failed": {}, "done": [album], "waiting": []}
        try:
            for extra, want in (([], 1), (["--keep-videos"], 1), ([], 2)):
                sys.argv = ["ingest", "x.zip", "--album", self.alb.name, "--apply", "--ignore-watcher"] + extra
                ing.main()
                self.assertEqual(len(calls), want)
            sys.argv = ["ingest", "x.zip", "--album", self.alb.name]          # a dry run never moves anything
            ing.main()
            self.assertEqual(len(calls), 2)
        finally:
            ing.run, mv.after_ingest, sys.argv = old


class TestPaths(unittest.TestCase):
    def test_env_override(self):
        import importlib
        old = os.environ.get("BLOG_VIDEO_DIR")
        try:
            os.environ["BLOG_VIDEO_DIR"] = str(TMP / "elsewhere")
            self.assertEqual(importlib.reload(paths).VIDEO_DIR, TMP / "elsewhere")
            os.environ["BLOG_VIDEO_DIR"] = ""
            self.assertIsNone(importlib.reload(paths).VIDEO_DIR)
        finally:
            if old is None:
                os.environ.pop("BLOG_VIDEO_DIR", None)
            else:
                os.environ["BLOG_VIDEO_DIR"] = old
            importlib.reload(paths)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)

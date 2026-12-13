#!/usr/bin/env python3
"""Tests for tools/drafts_bare_photos.py: python tools/test_drafts_bare_photos.py"""
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import drafts_bare_photos as b  # noqa: E402

PAGE = """<html><body>
<div class="img-landscape"><img src="../../../Images/Tunisia/Tunis/IMG_1.jpg" alt="a"></div>
<picture><source srcset="../../../Images/web/Tunisia/Tunis/IMG_2-1x.webp 592w"><img src="../../../Images/web/Tunisia/Tunis/IMG_2-mob-2x.jpg"></picture>
<img alt="x" src="../../../Images/Tunisia/Tunis/Nomad%20Hostel-2.jpeg">
<img src="https://example.com/Images/a.jpg"><img src="data:image/png;base64,AAAA">
<div style="background-image:url('../../../Images/Tunisia/Tunis/hero.jpg')"></div>
</body></html>"""


def site(tmp, page=PAGE, have=("IMG_1.jpg", "Nomad Hostel-2.jpeg")):
    root = Path(tmp)
    d = root / "Drafts" / "Upcoming" / "tunisia"
    d.mkdir(parents=True)
    (d / "tunis.html").write_text(page, encoding="utf-8")
    (root / "Drafts" / "Full Articles").mkdir(parents=True)
    img = root / "Images" / "Tunisia" / "Tunis"
    img.mkdir(parents=True)
    for n in have:
        (img / n).write_bytes(b"x")
    return root


class Bare(unittest.TestCase):
    def test_finds_only_originals(self):
        self.assertEqual(b.bare_originals(PAGE), ["../../../Images/Tunisia/Tunis/IMG_1.jpg",
                                                   "../../../Images/Tunisia/Tunis/Nomad%20Hostel-2.jpeg"])

    def test_processed_page_is_clean(self):
        done = PAGE.replace('<img src="../../../Images/Tunisia/Tunis/IMG_1.jpg"', '<img src="../../../Images/web/Tunisia/Tunis/IMG_1-mob-2x.jpg"')
        done = done.replace('src="../../../Images/Tunisia/Tunis/Nomad%20Hostel-2.jpeg"', 'src="../../../Images/web/x-mob-2x.jpg"')
        self.assertEqual(b.bare_originals(done), [])

    def test_needs_and_missing(self):
        with tempfile.TemporaryDirectory() as t:
            root = site(t, have=("IMG_1.jpg",))
            self.assertEqual(b.needs_pipeline(root), [("Drafts/Upcoming/tunisia/tunis.html", 2, 1)])


class Unfitted(unittest.TestCase):
    BOX = ('<picture><source media="(min-width:769px)" srcset="../../../Images/web/Tunisia/Tunis/IMG_6082.jpg">'
           '<source type="image/webp" srcset="../../../Images/web/Tunisia/Tunis/IMG_6082-mob-2x.webp"><img src="x-mob-2x.jpg"></picture>')
    FIT = ('<picture><source type="image/webp" media="(min-width:769px)" srcset="a-1x.webp 592w, a-2x.webp 896w" sizes="319px">'
           '<source media="(min-width:769px)" srcset="a-1x.jpg 592w, a-2x.jpg 896w" sizes="319px"><img src="a-mob-2x.jpg"></picture>')

    def test_box_pass_is_caught_fitted_is_not(self):
        self.assertEqual(b.unfitted(self.BOX), ["../../../Images/web/Tunisia/Tunis/IMG_6082.jpg"])
        self.assertEqual(b.unfitted(self.FIT), [])

    def test_page_with_only_unfitted_is_queued(self):
        with tempfile.TemporaryDirectory() as t:
            root = site(t, page="<html><body>" + self.BOX + "</body></html>", have=())
            self.assertEqual(b.needs_pipeline(root), [("Drafts/Upcoming/tunisia/tunis.html", 1, 0)])

    def test_box_commit_d994477(self):
        try:
            text = subprocess.run(["git", "show", "d994477:Upcoming/tunisia/tunis.html"], cwd=HERE.parent / "Drafts", capture_output=True,
                                  text=True, check=True, encoding="utf-8").stdout
        except (subprocess.CalledProcessError, OSError):
            self.skipTest("Drafts history not here")
        self.assertEqual(len(b.unfitted(text)), 14)
        self.assertEqual(b.bare_originals(text), [])          # what yesterday's check alone missed


class Run(unittest.TestCase):
    def go(self, root, queue=None, post=None, **kw):
        qf = Path(root) / "q.json"
        if queue is not None:
            qf.write_text(json.dumps(queue))
        said, sent = [], []
        def default_post(rel, server):
            sent.append(rel)
            return True
        out = b.run(root=Path(root), queue_file=qf, say=said.append, post=post or default_post, **kw)
        return out, said, sent

    def test_queues_page_with_all_originals_here(self):
        with tempfile.TemporaryDirectory() as t:
            out, said, sent = self.go(site(t))
            self.assertEqual(out, ["Drafts/Upcoming/tunisia/tunis.html"])
            self.assertEqual(sent, out)

    def test_waits_for_missing_original(self):
        with tempfile.TemporaryDirectory() as t:
            out, said, sent = self.go(site(t, have=("IMG_1.jpg",)))
            self.assertEqual((out, sent), ([], []))
            self.assertIn("not on this computer yet", said[0])

    def test_already_queued_left_alone(self):
        with tempfile.TemporaryDirectory() as t:
            out, said, sent = self.go(site(t), queue={"Drafts/Upcoming/tunisia/tunis.html": {"queued": 1, "tries": 2}})
            self.assertEqual((out, sent, said), ([], [], []))

    def test_dry_run_posts_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            out, said, sent = self.go(site(t), dry_run=True)
            self.assertEqual((out, sent), ([], []))
            self.assertIn("would queue", said[0])

    def test_server_down_is_said_not_raised(self):
        def down(rel, server):
            raise urllib.error.URLError("Connection refused")
        with tempfile.TemporaryDirectory() as t:
            out, said, sent = self.go(site(t), post=down)
            self.assertEqual(out, [])
            self.assertIn("did not answer", said[0])

    def test_real_server_down(self):
        # nothing listens on port 9: the real post raises URLError, which run() reports
        with tempfile.TemporaryDirectory() as t:
            out, said, _ = self.go(site(t), post=b.post_queue, server="http://127.0.0.1:9")
            self.assertEqual(out, [])
            self.assertIn("did not answer", said[0])


class TunisRound2(unittest.TestCase):
    """the draft as it came home on 2026-12-12 (before the pipeline): 35 originals, and the check must see them"""
    def test_old_tunis(self):
        drafts = HERE.parent / "Drafts"
        try:
            text = subprocess.run(["git", "show", "056b74b:Upcoming/tunisia/tunis.html"], cwd=drafts, capture_output=True,
                                  text=True, check=True, encoding="utf-8").stdout
        except (subprocess.CalledProcessError, OSError):
            self.skipTest("Drafts history not here")
        self.assertGreaterEqual(len(b.bare_originals(text)), 30)
        now = (drafts / "Upcoming" / "tunisia" / "tunis.html")
        if now.is_file():
            self.assertEqual(b.bare_originals(now.read_text(encoding="utf-8")), [])


if __name__ == "__main__":
    unittest.main(verbosity=1)

"""The two guards added 2026-12-12 after Tunis kept twelve photos at 200-356 px under srcsets claiming 592-1628w:

  1. fit_image_tiers.mismatched(): a srcset file that is missing or NARROWER than its label is reported (a wider one is not)
  2. photo_editor._fit_page(): a failed fit_image_tiers fails the compress-queue run, so the page stays queued

    python tools/test_fit_tiers_check.py

Nothing real is touched: the pages and images are in a temp folder, and subprocess.run is stubbed for (2).
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ["PHOTO_EDITOR_NO_WORKER"] = "1"

from PIL import Image  # noqa: E402

FAILS = []


def ok(name, cond, extra=""):
    print(("  ok    " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(extra)))
    if not cond:
        FAILS.append(name)


def test_mismatched():
    import fit_image_tiers as fit
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        web = t / "Images" / "web" / "Testland"
        web.mkdir(parents=True)
        Image.new("RGB", (200, 300)).save(web / "A-1x.webp")      # labeled 592w: narrower -> soft
        Image.new("RGB", (1073, 700)).save(web / "B-1x.webp")     # labeled 592w: wider -> fine (a photo on two pages)
        Image.new("RGB", (592, 400)).save(web / "C-1x.webp")      # labeled 592w: right
        page = t / "Drafts" / "testland" / "p.html"
        page.parent.mkdir(parents=True)
        page.write_text('<picture><source srcset="../../Images/web/Testland/A-1x.webp 592w, ../../Images/web/Testland/B-1x.webp 592w">'
                        '<img srcset="../../Images/web/Testland/C-1x.webp 592w, ../../Images/web/Testland/D-1x.webp 300w"></picture>',
                        encoding="utf-8")
        bad = fit.mismatched([str(page)])
        names = sorted((b[1], b[3]) for b in bad)
        ok("M1 a file narrower than its label and a missing one are reported", names == [("A-1x.webp", 200), ("D-1x.webp", "missing")], names)
        ok("M2 a file wider than its label, or the right width, is not", not any(b[1] in ("B-1x.webp", "C-1x.webp") for b in bad), bad)


def test_fit_page():
    import photo_editor as pe
    real = subprocess.run

    class R:
        def __init__(self, code):
            self.returncode, self.stdout, self.stderr = code, "", "Browser logs:\n  - <gracefully close end>" if code else ""

    for code_tiers, code_bg, want, name in ((0, 0, True, "F1 both fitters fine: the run is done"),
                                            (1, 0, False, "F2 fit_image_tiers failed (Tunis, 2026-12-12): the run fails, the page stays queued"),
                                            (0, 1, True, "F3 fit_backgrounds failed: still best effort, the run is done")):
        def fake(args, **kw):
            return R(code_tiers if "fit_image_tiers.py" in str(args[1]) else code_bg)
        pe.subprocess.run = fake
        try:
            log = []
            got = pe._fit_page("Drafts/testland/p.html", log)
        finally:
            pe.subprocess.run = real
        ok(name, got is want and len(log) == 2, (got, log))


if __name__ == "__main__":
    test_mismatched()
    test_fit_page()
    print("ok: all passed" if not FAILS else "FAILED: %d" % len(FAILS))
    sys.exit(1 if FAILS else 0)

"""Tests for tools/r2_archive.py (the Images/ archive into R2 under site/Images/, cloud editor v2 phase 5). No network: a
dict stands in for the bucket (r2_photos.MemoryBackend), the ledger and the blog are temp folders. The real Images/ is never
touched; the test checks it is not the root it walks.

    python tools/test_r2_archive.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r2_photos as r2            # noqa: E402
import r2_archive as ra           # noqa: E402

PASS, FAIL = [], []
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def ok(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  ok    " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(extra)[:500]))


class Head(r2.MemoryBackend):
    """MemoryBackend whose head() also gives the sha256 metadata, like the S3 backend"""
    def __init__(self):
        super().__init__()
        self.meta = {}

    def put(self, key, body, ctype, sha, md5=None):
        super().put(key, body, ctype, sha, md5)
        self.meta[key] = sha

    def head(self, key):
        h = super().head(key)
        if h:
            h["sha256"] = self.meta.get(key)
        return h


def cfg():
    c = dict(r2.DEFAULTS)
    c.update(puts_per_sec=1000, workers=2, cap_gb=1, daily_ops=1000, monthly_ops=1000)
    return c


def main():
    tmp = Path(tempfile.mkdtemp(prefix="r2archive-"))
    try:
        root = tmp / "blog"
        files = {"Images/Testland/Town/IMG_1.JPG": b"a" * 3000, "Images/Testland/Town/Café Ñ.jpg": b"b" * 2000,
                 "Images/Testland/hero.png": b"c" * 100, "Images/dest-cards/x.webp": b"d" * 10,
                 "Images/web/Testland/Town/IMG_1-1x.jpg": b"tier", "Images/Testland/desktop.ini": b"x",
                 "Images/Testland/.DS_Store": b"x", "Images/.hidden/y.jpg": b"y"}
        for rel, data in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        before = {rel: (root / rel).stat().st_mtime_ns for rel in files}

        items = ra.archive_files(root)
        rels = [r for _f, r in items]
        ok("A1 web tiers, OS junk and dot folders are left out", sorted(rels) == sorted(
            ["Images/Testland/Town/IMG_1.JPG", "Images/Testland/Town/Café Ñ.jpg", "Images/Testland/hero.png",
             "Images/dest-cards/x.webp"]), rels)
        ok("A2 keys are repo-relative under site/ (case kept)", ra.key_of("Images/Testland/Town/IMG_1.JPG") == "site/Images/Testland/Town/IMG_1.JPG")
        import unicodedata
        nfd = unicodedata.normalize("NFD", "Images/T/Café.jpg")
        ok("A3 keys are NFC", ra.key_of(nfd) == "site/" + unicodedata.normalize("NFC", "Images/T/Café.jpg"))
        ok("A4 only= filters by prefix", [r for _f, r in ra.archive_files(root, ["Images/dest-cards/"])] == ["Images/dest-cards/x.webp"])

        ledger = r2.Ledger(tmp / "work" / "ledger.sqlite")
        be = Head()
        caps = r2.Caps(cfg(), ledger, tmp / "work", disk=lambda: 10 ** 12)
        run = ra.Run(cfg(), be, ledger, caps, log=lambda *x: None)
        s = run.all(items)
        ok("B1 first run puts every file", s["put"] == 4 and s["errors"] == 0, s)
        ok("B2 bytes are the files' bytes exactly", all(be.objects[ra.key_of(r)] == files[r] for r in rels))
        ok("B3 ledger kind archive with the sha", ra.up_stats(ledger)[0] == 4 and ledger.get(ra.key_of(rels[0]))["sha256"])
        ok("B4 the files on disk were not written", all((root / rel).stat().st_mtime_ns == before[rel] for rel in files))

        heads0 = be.heads
        run2 = ra.Run(cfg(), be, ledger, caps, log=lambda *x: None)
        s2 = run2.all(items)
        ok("C1 a second run is all skipped, no network", s2["put"] == 0 and s2["same"] == 4 and be.heads == heads0, (s2, be.heads))

        ledger2 = r2.Ledger(tmp / "work2" / "ledger.sqlite")
        run3 = ra.Run(cfg(), be, ledger2, r2.Caps(cfg(), ledger2, tmp / "work2", disk=lambda: 10 ** 12), log=lambda *x: None)
        s3 = run3.all(items)
        ok("C2 a lost ledger HEADs and records instead of uploading again", s3["put"] == 0 and s3["found"] == 4, s3)

        (root / "Images/Testland/hero.png").write_bytes(b"C" * 101)
        s4 = ra.Run(cfg(), be, ledger, caps, log=lambda *x: None).all(ra.archive_files(root))
        ok("C3 a changed file goes up again under the same key", s4["put"] == 1 and be.objects["site/Images/Testland/hero.png"] == b"C" * 101, s4)

        c = cfg()
        c["daily_ops"] = ledger.ops()["day_a"]                # no op left today
        (root / "Images/Testland/new.jpg").write_bytes(b"n" * 5)
        r5 = ra.Run(c, be, ledger, r2.Caps(c, ledger, tmp / "work", disk=lambda: 10 ** 12), log=lambda *x: None)
        s5 = r5.all(ra.archive_files(root))
        ok("D1 the daily cap stops the run cleanly", r5.stop_reason and "daily" in r5.stop_reason and s5["put"] == 0, (r5.stop_reason, s5))
        (tmp / "work" / "STOP").write_text("x")
        r6 = ra.Run(cfg(), be, ledger, r2.Caps(cfg(), ledger, tmp / "work", disk=lambda: 10 ** 12), log=lambda *x: None)
        r6.all(ra.archive_files(root))
        ok("D2 the STOP file stops it", r6.stop_reason and "STOP" in r6.stop_reason, r6.stop_reason)
        (tmp / "work" / "STOP").unlink()

        m = run.manifest()
        ok("E1 the manifest lists every file with size and sha", m["files"] == 4 and all(r["sha256"] and r["size"] for r in m["rows"]), m)

        class A:
            only, sample, seed = None, 10, 1
        ra.ROOT, real = root, ra.ROOT
        try:
            import io
            import contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = ra.cmd_verify(cfg(), ledger, A(), backend=be)
            ok("E2 verify: every sampled key matches size and sha", rc == 0 and "match" in buf.getvalue(), buf.getvalue())
            be.meta["site/Images/dest-cards/x.webp"] = "0" * 64
            with contextlib.redirect_stdout(io.StringIO()):
                rc = ra.cmd_verify(cfg(), ledger, A(), backend=be)
            ok("E3 verify catches a wrong sha", rc == 1)
        finally:
            ra.ROOT = real
        ok("F1 the module's real root is the repo, and the test never walked it", ra.ROOT == HERE.parent and root != ra.ROOT)
        ledger.close()
        ledger2.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())

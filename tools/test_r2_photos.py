"""Tests for tools/r2_photos.py (the R2 photo pipeline). No network: the bucket is a MemoryBackend.

    python tools/test_r2_photos.py

Reads (never writes) one real HEIC from ~/Backup for the HEIC and color checks; those skip if it is missing.
"""
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="r2_photos_test_"))
os.environ["R2_PHOTOS_WORK"] = str(TMP / "work")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2_photos as r2  # noqa: E402
from PIL import Image, ImageChops, ImageCms, ImageStat  # noqa: E402

REAL_HEIC = Path.home() / "Backup" / "Kosovo (2025)" / "IMG_5404.HEIC"
SMALL = dict(r2.DEFAULTS, view_px=600, thumb_px=100, workers=2, puts_per_sec=1000)


def p3_icc():
    if REAL_HEIC.exists() and r2.HEIC_OK:
        icc = Image.open(REAL_HEIC).info.get("icc_profile")
        if icc:
            return icc
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def make_jpeg(path, size=(1200, 800), color=(30, 160, 60), orientation=6, gps=True, seed=0):
    """A stored-landscape JPEG with a red block in its STORED top-left corner, EXIF orientation, GPS, XMP, P3 ICC."""
    im = Image.new("RGB", size, color)
    im.paste((255, 0, 0), (0, 0, size[0] // 6, size[1] // 6))
    if seed:
        im.putpixel((size[0] - 1, size[1] - 1), (seed % 256, 0, 0))
    e = Image.Exif()
    e[0x0112] = orientation
    e[0x010F] = "Apple"
    e[0x8769] = {36867: "2025:06:23 09:44:56", 36881: "+02:00", 37521: "123"}
    if gps:
        e[0x8825] = {1: "N", 2: (41.0, 59.0, 30.0), 3: "E", 4: (21.0, 25.0, 50.0)}
    xmp = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><exif:GPSLatitude>41,59.5N</exif:GPSLatitude></x:xmpmeta>'
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "JPEG", quality=92, exif=e.tobytes(), icc_profile=p3_icc(), xmp=xmp)
    return path


def webp_chunks(data):
    """RIFF chunk ids of a WebP file (EXIF, XMP , ICCP, VP8 ...)."""
    out, i = [], 12
    while i + 8 <= len(data):
        cid, n = data[i:i + 4].decode("latin-1"), int.from_bytes(data[i + 4:i + 8], "little")
        out.append(cid)
        i += 8 + n + (n & 1)
    return out


class TestDerive(unittest.TestCase):
    def setUp(self):
        self.src = make_jpeg(TMP / "derive" / "IMG_0001.jpg")

    def test_icc_gps_time_orientation_sizes(self):
        out, meta = r2.derive(self.src, SMALL)
        src_icc = Image.open(self.src).info["icc_profile"]
        for kind, px in (("view", 600), ("thumb", 100)):
            data, w, h = out[kind]
            im = Image.open(io.BytesIO(data))
            self.assertEqual(im.format, "WEBP")
            self.assertEqual(im.info.get("icc_profile"), src_icc, f"{kind}: ICC must be carried through")
            ex = im.getexif()
            self.assertEqual(len(ex.get_ifd(0x8825)), 0, f"{kind}: GPS must be gone")
            self.assertNotIn(0x8825, ex)
            self.assertNotIn(0x0112, ex, "orientation applied, so no tag")
            self.assertNotIn(0x010F, ex, "camera make stripped")
            sub = ex.get_ifd(0x8769)
            self.assertEqual(sub.get(36867), "2025:06:23 09:44:56", "capture time kept")
            self.assertEqual(sub.get(36881), "+02:00")
            self.assertNotIn("XMP ", webp_chunks(data), f"{kind}: no XMP")
            self.assertNotIn(b"GPS", data[:4096])
            # orientation 6: stored 1200x800 displays 800x1200, the stored top-left lands top-right
            self.assertEqual((w, h), im.size)
            self.assertEqual(max(w, h), px)
            self.assertGreater(h, w, "portrait after exif_transpose")
            r, g, b = im.convert("RGB").getpixel((w - 3, 3))
            self.assertGreater(r, 200, "red marker top-right")
            self.assertLess(g, 80)
            r, g, b = im.convert("RGB").getpixel((3, 3))
            self.assertLess(r, 120, "top-left is the green field")
        self.assertEqual((meta["w"], meta["h"]), (800, 1200))
        self.assertEqual(meta["taken"], "2025-06-23T09:44:56.123")
        self.assertEqual(meta["tz"], "+02:00")
        self.assertEqual(meta["taken_utc"], "2025-06-23T07:44:56Z")

    def test_never_enlarged(self):
        small = make_jpeg(TMP / "derive" / "small.jpg", size=(300, 200), orientation=1)
        out, _ = r2.derive(small, SMALL)
        self.assertEqual(out["view"][1:], (300, 200))
        self.assertEqual(out["thumb"][1:], (100, 67))

    def test_png_with_alpha(self):
        p = TMP / "derive" / "shot.png"
        Image.new("RGBA", (500, 300), (0, 0, 255, 0)).save(p)
        out, meta = r2.derive(p, SMALL)
        im = Image.open(io.BytesIO(out["view"][0]))
        self.assertEqual(im.mode, "RGB")
        self.assertEqual(im.getpixel((10, 10)), (255, 255, 255), "transparent -> white, not black")
        self.assertIsNone(meta["taken"])

    @unittest.skipUnless(REAL_HEIC.exists() and r2.HEIC_OK, "needs the real HEIC and pillow-heif")
    def test_real_heic(self):
        out, meta = r2.derive(REAL_HEIC, r2.DEFAULTS)
        src = Image.open(REAL_HEIC)
        self.assertGreater(len(src.getexif().get_ifd(0x8825)), 0, "the source has GPS (else this test proves nothing)")
        data, w, h = out["view"]
        im = Image.open(io.BytesIO(data))
        self.assertEqual(max(w, h), 2048)
        self.assertEqual((w > h), (src.width > src.height), "orientation as the photo editor shows it")
        self.assertEqual(im.info.get("icc_profile"), src.info["icc_profile"])
        self.assertIn("P3", r2.icc_desc(im.info["icc_profile"]))
        self.assertEqual(len(im.getexif().get_ifd(0x8825)), 0)
        self.assertNotIn("XMP ", webp_chunks(data))
        self.assertEqual(meta["has_p3"], 1)
        self.assertEqual(max(out["thumb"][1:]), 400)

    @unittest.skipUnless(REAL_HEIC.exists() and r2.HEIC_OK, "needs the real HEIC and pillow-heif")
    def test_view_colors_match_original_p3(self):
        """Both rendered to sRGB through their own profiles: the view must look like the original. The same view
        read WITHOUT its profile (the grey-photo bug) must differ clearly, or the comparison proves nothing."""
        out, _ = r2.derive(REAL_HEIC, r2.DEFAULTS)
        view = Image.open(io.BytesIO(out["view"][0]))
        orig = Image.open(REAL_HEIC)
        icc = orig.info["icc_profile"]
        orig = orig.convert("RGB").resize(view.size, Image.Resampling.LANCZOS)
        srgb = ImageCms.createProfile("sRGB")
        to_srgb = lambda im, p: ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(p)), srgb,
                                                          outputMode="RGB")
        a = to_srgb(orig, icc)
        b = to_srgb(view.convert("RGB"), view.info["icc_profile"])
        wrong = view.convert("RGB")                       # P3 numbers shown as if sRGB
        same = sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3
        bad = sum(ImageStat.Stat(ImageChops.difference(a, wrong)).mean) / 3
        ma, mb = ImageStat.Stat(a).mean, ImageStat.Stat(b).mean
        self.assertLess(same, 3.0, f"view vs original mean diff {same:.2f}")
        self.assertTrue(all(abs(x - y) < 1.5 for x, y in zip(ma, mb)), f"mean RGB {ma} vs {mb}")
        self.assertGreater(bad, same * 1.5, f"without ICC {bad:.2f} vs with {same:.2f}")


class TestKeys(unittest.TestCase):
    def test_slugs(self):
        self.assertEqual(r2.album_slug("Türkiye (2026)"), "turkiye-2026")
        self.assertEqual(r2.album_slug(unicodedata.normalize("NFD", "Türkiye (2026)")), "turkiye-2026")
        self.assertEqual(r2.album_slug("Amsterdam _ Utrecht (2023)"), "amsterdam-utrecht-2023")
        self.assertEqual(r2.album_slug("Argentina & Paraguay (2024)"), "argentina-paraguay-2024")
        self.assertEqual(r2.album_slug("Turkey 2.0 (2026)"), "turkey-2-0-2026")
        self.assertEqual(r2.stem_slug("IMG_2305(1)"), "IMG_2305-1")
        self.assertEqual(r2.stem_slug("Café Ñ"), "Cafe-N")

    def test_keys_ascii_and_shape(self):
        sha = "ab" * 32
        k = r2.keys_for("Türkiye (2026)", "IMG_2171(1).HEIC", sha)
        self.assertEqual(k["orig"], "orig/turkiye-2026/IMG_2171-1-abababababab.heic")
        self.assertEqual(k["view"], "view/turkiye-2026/IMG_2171-1-abababababab.webp")
        self.assertEqual(k["thumb"], "thumb/turkiye-2026/IMG_2171-1-abababababab.webp")
        for v in k.values():
            self.assertRegex(v, r"^[A-Za-z0-9_./-]+$")
        self.assertNotEqual(r2.keys_for("A (2020)", "x.jpg", "1" * 64)["orig"],
                            r2.keys_for("A (2020)", "x.jpg", "2" * 64)["orig"], "new bytes, new key")

    def test_real_album_slugs_unique(self):
        if not r2.BACKUP.exists():
            self.skipTest("no Backup")
        slugs = [r2.album_slug(d.name) for d in r2.list_albums()]
        self.assertEqual(len(slugs), len(set(slugs)))

    def test_photo_filter(self):
        d = TMP / "filter"
        d.mkdir(exist_ok=True)
        names = ["IMG_1.HEIC", "a.jpgthumb_00001.jpg", "clip.MOV", "x.json", "_manifest.json", "b.PNG", "c.JPEG"]
        for n in names:
            (d / n).write_bytes(b"x")
        self.assertEqual([p.name for p in r2.album_photos(d)], ["b.PNG", "c.JPEG", "IMG_1.HEIC"])

    def test_monthly_hard_ceiling(self):
        p = TMP / "cfg.json"
        p.write_text(json.dumps({"monthly_ops": 5_000_000}))
        self.assertEqual(r2.load_cfg(p)["monthly_ops"], 1_000_000)


def build_backup(root, albums):
    """albums: {name: n photos}. Returns (backup dir, site root with drafts)."""
    b, site = root / "Backup", root / "site"
    for name, n in albums.items():
        for i in range(n):
            make_jpeg(b / name / f"IMG_{i:04d}.jpg", size=(240, 160), seed=i + 1)
        (b / name / "videos").mkdir(exist_ok=True)
        (b / name / "videos" / "clip.MOV").write_bytes(b"v")
        (b / name / "zz.jpgthumb_00001.jpg").write_bytes(b"poster")
    (b / "_meta").mkdir(parents=True, exist_ok=True)
    first = next(iter(albums))
    (b / "_meta" / "picks.json").write_text(json.dumps({f"{first}/IMG_0000.jpg": {"note": "cover?", "at": 1}}))
    for c in ("kosovo", "media-kit"):
        (site / "Drafts" / "Upcoming" / c).mkdir(parents=True, exist_ok=True)
    (site / "Drafts" / "Full Articles" / "turkiye").mkdir(parents=True, exist_ok=True)
    return b, site


class Disk:
    free = 100 * r2.GIB

    def __call__(self):
        return self.free


class TestRun(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=TMP))
        self.backup, self.site = build_backup(self.root, {"Kosovo (2025)": 4, "Japan (2023)": 3,
                                                          "Turkey IG": 2, "Tunisia (2026)": 2})
        self.cfg = dict(SMALL, first=["tunisia"], album_countries={"Turkey IG": ["turkiye"]},
                        album_years={"Turkey IG": 2026})
        self.ledger = r2.Ledger(self.root / "ledger.sqlite")
        self.disk = Disk()

    def tearDown(self):
        self.ledger.close()

    def go(self, be, **kw):
        caps = r2.Caps(self.cfg, self.ledger, self.root / "scratch", disk=self.disk)
        return r2.run(self.cfg, be, self.ledger, backup=self.backup, root=self.site, caps=caps, log=lambda *a: None,
                      **kw)

    def test_order(self):
        order = [(d.name, g) for d, g, cs, y in r2.ordered_albums(self.cfg, self.backup, self.site)]
        self.assertEqual(order, [("Tunisia (2026)", 0), ("Turkey IG", 1), ("Kosovo (2025)", 1), ("Japan (2023)", 2)])

    def test_resumable_and_idempotent(self):
        be = r2.MemoryBackend()
        up = self.go(be)
        n = 11
        photo_keys = [k for k in be.objects if not k.startswith("manifest/")]
        self.assertEqual(len(photo_keys), 3 * n)
        # each album's manifest goes up after the derived pass and again once its originals are up, then the index
        self.assertEqual(be.puts, 3 * n + 2 * 4 + 1)
        self.assertIsNone(up.stop_reason)
        # originals are byte for byte
        for k in photo_keys:
            if k.startswith("orig/kosovo-2025/IMG_0000"):
                self.assertEqual(be.objects[k], (self.backup / "Kosovo (2025)" / "IMG_0000.jpg").read_bytes())
        # second run: nothing to do
        be.puts = 0
        up = self.go(be)
        self.assertEqual(be.puts, 0)
        self.assertEqual(up.stats["skipped"], 3 * n)
        # one photo changes: only its three objects + its album's manifest (twice) + the index
        make_jpeg(self.backup / "Japan (2023)" / "IMG_0001.jpg", size=(240, 160), seed=99)
        up = self.go(be)
        self.assertEqual(be.puts, 3 + 2 + 1)
        # ledger lost, bucket kept: HEAD finds everything, nothing re-uploaded
        self.ledger.close()
        self.ledger = r2.Ledger(self.root / "ledger2.sqlite")
        be.puts = 0
        up = self.go(be)
        self.assertEqual(up.stats["found"], 3 * n)
        self.assertEqual(sum(1 for _ in be.objects if _.startswith("orig/")), n + 1, "old Japan original kept")
        self.assertLessEqual(be.puts, 2 * 4 + 1, "only manifests rewritten")
        self.assertFalse([k for k in be.objects if not k.startswith("manifest/")
                          and self.ledger.get(k) is None and "japan-2023/IMG_0001" not in k])

    def test_derived_first(self):
        order = []
        be = r2.MemoryBackend()
        put = be.put
        be.put = lambda key, *a, **k: (order.append(key), put(key, *a, **k))
        self.go(be)
        kinds = [k.split("/")[0] for k in order if not k.startswith("manifest")]
        self.assertLess(max(i for i, k in enumerate(kinds) if k != "orig"), min(i for i, k in enumerate(kinds)
                                                                               if k == "orig"))
        self.assertEqual(order[0].split("/")[1], "tunisia-2026", "Tunisia first")

    def test_manifest(self):
        be = r2.MemoryBackend()
        self.go(be)
        doc = json.loads(be.objects["manifest/albums/kosovo-2025.json"])
        self.assertEqual(doc["photos"], 4)
        self.assertEqual(len(doc["rows"]), 4)
        cols = set(doc["rows"][0])
        for r in doc["rows"]:
            self.assertEqual(set(r), cols, "every row has the same columns (D1 json_each)")
            for v in r.values():
                self.assertIsInstance(v, (str, int, float, type(None)))
            self.assertTrue(r["key"] and r["thumb_key"] and r["view_key"])
            self.assertEqual(len(r["sha256"]), 64)
            self.assertEqual(r["has_p3"], int("P3" in r2.icc_desc(p3_icc())))
            self.assertEqual((r["w"], r["h"]), (160, 240))
        self.assertFalse(cols & {"lat", "lon", "gps", "latitude", "longitude"}, "no coordinates in the manifest")
        star = [r for r in doc["rows"] if r["star"]]
        self.assertEqual([(r["file"], r["star_note"]) for r in star], [("IMG_0000.jpg", "cover?")])
        idx = json.loads(be.objects["manifest/albums.json"])
        self.assertEqual([a["album"] for a in idx["albums"]][0], "Tunisia (2026)")
        self.assertTrue(all(a["derived_up"] == a["photos"] for a in idx["albums"]))
        self.assertTrue((r2.WORK / "manifest" / "manifest" / "albums" / "kosovo-2025.json").exists(), "local copy")

    def test_size_cap(self):
        be = r2.MemoryBackend()
        self.cfg["cap_gb"] = 20_000 / r2.GIB             # ~20 KB
        up = self.go(be)
        self.assertIn("size cap", up.stop_reason or "")
        self.assertLessEqual(self.ledger.total_bytes(), 20_000)
        self.assertLessEqual(sum(len(v) for v in be.objects.values()), 20_000)
        stored = len(be.objects)
        self.cfg["cap_gb"] = 48                          # raised: the next run carries on from there
        up = self.go(be)
        self.assertIsNone(up.stop_reason)
        self.assertGreater(len(be.objects), stored)

    def test_daily_ops_cap(self):
        be = r2.MemoryBackend()
        self.cfg["daily_ops"] = 7
        # the MemoryBackend does not count ops; count them the way S3Backend does
        put = be.put
        be.put = lambda *a, **k: (self.ledger.count_op("a"), put(*a, **k))
        up = self.go(be)
        self.assertIn("daily cap", up.stop_reason or "")
        self.assertEqual(be.puts, 7)

    def test_disk_guard(self):
        be = r2.MemoryBackend()
        self.disk.free = 7 * r2.GIB
        up = self.go(be)
        self.assertIn("disk", up.stop_reason or "")
        self.assertEqual(be.puts, 0)

    def test_stop_file(self):
        be = r2.MemoryBackend()
        (self.root / "scratch").mkdir(exist_ok=True)
        (self.root / "scratch" / "STOP").write_text("")
        up = self.go(be)
        self.assertIn("STOP", up.stop_reason or "")
        self.assertEqual(be.puts, 0)

    def test_dry_run_puts_nothing(self):
        be = r2.MemoryBackend()
        up = self.go(be, dry_run=True)
        self.assertEqual(be.puts, 0)
        self.assertEqual(self.ledger.total_bytes(), 0)

    def test_sources_untouched(self):
        before = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.backup.rglob("*") if p.is_file()}
        self.go(r2.MemoryBackend())
        after = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.backup.rglob("*") if p.is_file()}
        self.assertEqual(before, after)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)

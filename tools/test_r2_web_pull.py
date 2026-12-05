"""Tests for tools/r2_web_pull.py (2026-12-04): the box's Images/web/ writes come down to this computer, newest wins (W), and
this computer's Images/web/ goes up under the real file names, never over a newer object (P).

    python tools/test_r2_web_pull.py

A stand-in bucket (a dict with ETags and times) and a scratch site folder; the real Images/ and .tmp/r2_photos are hashed
before and after and must not move. No network.
"""
import hashlib
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import r2_web_pull as wp  # noqa: E402

PASS, FAIL = [], []


def ok(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  -> " + str(detail)[:400]), flush=True)


class Bucket:
    def __init__(self):
        self.o, self.gets, self.lists, self.puts, self.meta = {}, 0, 0, 0, {}

    def put_meta(self, key, data, ctype, cache, sha, md5_b64):
        import base64
        assert hashlib.md5(data).digest() == base64.b64decode(md5_b64), "Content-MD5 would be refused"
        self.puts += 1
        self.put(key, data, time.time())
        self.meta[key] = {"ctype": ctype, "cache": cache, "sha256": sha}
        return hashlib.md5(data).hexdigest()

    def put(self, key, data, lm):
        self.o[key] = (data, hashlib.md5(data).hexdigest(), lm)

    def list_meta(self, prefix):
        self.lists += 1
        for k, (d, e, lm) in sorted(self.o.items()):
            if k.startswith(prefix):
                yield k, len(d), e, lm

    def get(self, key):
        self.gets += 1
        return self.o[key][0]


def real_sig():
    out = {}
    for p in [ROOT / "Images" / "web" / "Estonia", ROOT / ".tmp" / "r2_photos"]:
        if p.is_dir():
            for f in p.iterdir():
                if f.is_file():
                    out[str(f)] = f.stat().st_mtime_ns
    return out


BEFORE = real_sig()
SCR = Path(tempfile.mkdtemp(prefix="webpull-"))
try:
    site, work = SCR / "site", SCR / "work"
    web = site / "Images" / "web" / "Estonia"
    web.mkdir(parents=True)
    (site / "Images" / "Estonia").mkdir(parents=True)
    old_t = time.time() - 30 * 86400
    for n in ("hero-tallinn.webp", "hero-tallinn-2x.jpg", "kept.webp"):
        (web / n).write_bytes(b"old " + n.encode())
        os.utime(web / n, (old_t, old_t))
    (site / "Images" / "Estonia" / "IMG_1.jpg").write_bytes(b"original")
    b = Bucket()
    t_box = time.time() - 3600
    b.put("site/Images/web/Estonia/hero-tallinn.webp", b"NEW hero webp \x00\xff", t_box)
    b.put("site/Images/web/Estonia/hero-tallinn-2x.jpg", b"NEW hero jpg", t_box)
    b.put("site/Images/web/Estonia/hero-tallinn-mob.webp", b"NEW mob (no local copy yet)", t_box)
    b.put("site/Images/web/Estonia/hero-tallinn", b"one-key copy from r2_site_tiers (no extension)", t_box)
    b.put("site/Images/web/__box_bench__/w.jpg", b"bench", t_box)
    b.put("site/Images/Estonia/IMG_1.jpg", b"archive original", t_box)
    # the laptop changed kept.webp AFTER the box wrote its version
    b.put("site/Images/web/Estonia/kept.webp", b"box version", t_box)
    now_local = time.time() - 600
    (web / "kept.webp").write_bytes(b"laptop's newer cut")
    os.utime(web / "kept.webp", (now_local, now_local))
    n = wp.run(b, site, work, log=lambda *a: None)
    ok("W1 the box's new hero files come down byte for byte (a changed one and a new one)",
       (web / "hero-tallinn.webp").read_bytes() == b"NEW hero webp \x00\xff" and (web / "hero-tallinn-2x.jpg").read_bytes() == b"NEW hero jpg"
       and (web / "hero-tallinn-mob.webp").read_bytes() == b"NEW mob (no local copy yet)" and n["pulled"] == 3, n)
    ok("W2 ... with the box's write time as their mtime", abs((web / "hero-tallinn.webp").stat().st_mtime - t_box) < 1)
    ok("W3 a file the laptop changed after the box wrote its version stays the laptop's", (web / "kept.webp").read_bytes() == b"laptop's newer cut"
       and n["kept_local_newer"] == 1, n)
    ok("W4 never an original outside web/, an extension-less one-key copy or the box's bench file",
       (site / "Images" / "Estonia" / "IMG_1.jpg").read_bytes() == b"original" and not (web / "hero-tallinn").exists()
       and not (site / "Images" / "web" / "__box_bench__").exists() and n["listed"] == 4, n)
    g0 = b.gets
    n = wp.run(b, site, work, log=lambda *a: None)
    ok("W5 a second run downloads nothing (same ETags and times)", b.gets == g0 and n["same"] == 4 and n["pulled"] == 0, n)
    # the box writes the hero again; the laptop just touched the 2x jpg (a tier cut running): that one waits
    t2 = time.time() - 60
    b.put("site/Images/web/Estonia/hero-tallinn.webp", b"NEWER hero", t2)
    b.put("site/Images/web/Estonia/hero-tallinn-2x.jpg", b"NEWER jpg", t2)
    (web / "hero-tallinn-2x.jpg").write_bytes(b"laptop cutting now")
    n = wp.run(b, site, work, log=lambda *a: None)
    ok("W6 the box's next write comes down; a file the laptop is writing right now is left alone",
       (web / "hero-tallinn.webp").read_bytes() == b"NEWER hero" and (web / "hero-tallinn-2x.jpg").read_bytes() == b"laptop cutting now"
       and n["busy"] == 1, n)
    # a write on the laptop while the download runs: its copy stays
    b.put("site/Images/web/Estonia/race.webp", b"box", time.time() - 300)
    (web / "race.webp").write_bytes(b"laptop old")
    os.utime(web / "race.webp", (old_t, old_t))
    real_get = b.get

    def get_and_race(key):
        if key.endswith("race.webp"):
            (web / "race.webp").write_bytes(b"laptop wrote during the download")
            os.utime(web / "race.webp", (old_t + 5, old_t + 5))
        return real_get(key)
    b.get = get_and_race
    n = wp.run(b, site, work, log=lambda *a: None)
    ok("W7 the laptop writing the file during the download wins (nothing replaced)",
       (web / "race.webp").read_bytes() == b"laptop wrote during the download" and n["moved_meanwhile"] == 1, n)
    b.get = real_get
    ok("W8 a key that would land outside Images/web/ is refused", wp.local_path(site, "site/Images/web/../../x.jpg") is None
       and wp.local_path(site, "site/Images/web/Estonia/a.jpg") == (web / "a.jpg").resolve())
    n = wp.run(b, site, work, dry=True, log=lambda *a: None)
    ok("W9 --dry-run writes nothing", (web / "race.webp").read_bytes() == b"laptop wrote during the download")
    ok("W10 no temp file is left beside the photos", not [p for p in web.iterdir() if p.name.endswith(".r2pull.tmp")])
    # ============================================================== P: push (this computer's Images/web/ up)
    site2, work2 = SCR / "site2", SCR / "work2"
    w2 = site2 / "Images" / "web" / "Estonia" / "Tallinn"
    w2.mkdir(parents=True)
    (site2 / "Images" / "Estonia").mkdir(parents=True)
    (site2 / "Images" / "Estonia" / "orig.jpg").write_bytes(b"an original, never pushed")
    files = {"IMG_5534-1x.jpg": b"\xff\xd8 jpg 1x", "IMG_5534-1x.webp": b"RIFF webp 1x", "IMG_5534-mob-2x.webp": b"RIFF mob",
             "map.png": b"\x89PNG", ".hidden.jpg": b"no", "notes.txt": b"not a photo"}
    for nm, data in files.items():
        (w2 / nm).write_bytes(data)
        os.utime(w2 / nm, (old_t, old_t))
    b2 = Bucket()
    b2.put("site/Images/web/Estonia/Tallinn/IMG_5534", b"one-key copy", t_box)            # r2_site_tiers' copy stays as it is
    n = wp.push(b2, site2, work2, log=lambda *a: None)
    up = sorted(k for k in b2.o if k.startswith("site/Images/web/Estonia/Tallinn/IMG_5534-") or k.endswith("map.png"))
    ok("P1 the tier files go up under their real names, byte for byte (dot files, non-photos and originals not)",
       up == ["site/Images/web/Estonia/Tallinn/IMG_5534-1x.jpg", "site/Images/web/Estonia/Tallinn/IMG_5534-1x.webp",
              "site/Images/web/Estonia/Tallinn/IMG_5534-mob-2x.webp", "site/Images/web/Estonia/Tallinn/map.png"]
       and b2.o["site/Images/web/Estonia/Tallinn/IMG_5534-1x.jpg"][0] == files["IMG_5534-1x.jpg"] and n["pushed"] == 4
       and not any("orig" in k or "hidden" in k or k.endswith(".txt") for k in b2.o), (up, n))
    m = b2.meta["site/Images/web/Estonia/Tallinn/IMG_5534-1x.webp"]
    ok("P2 with its Content-Type, Content-MD5 (checked), \"private, no-cache\" and its sha256 as metadata",
       m["ctype"] == "image/webp" and m["cache"] == "private, no-cache" and m["sha256"] == hashlib.sha256(files["IMG_5534-1x.webp"]).hexdigest(), m)
    ok("P3 the one-key copy beside them is untouched", b2.o["site/Images/web/Estonia/Tallinn/IMG_5534"][0] == b"one-key copy")
    l0, p0 = b2.lists, b2.puts
    n = wp.push(b2, site2, work2, log=lambda *a: None)
    ok("P4 a second push with nothing changed here makes no request at all (no LIST, no put)", b2.lists == l0 and b2.puts == p0
       and n["settled"] == 4 and n["candidates"] == 0, n)
    g0 = b2.gets
    n = wp.run(b2, site2, work2, log=lambda *a: None)
    ok("P5 the pull downloads none of what was pushed (their ETags are on record)", b2.gets == g0 and n["pulled"] == 0
       and n["same"] == 4, n)
    for k, (d, e, _lm) in list(b2.o.items()):               # those uploads were made a day ago
        b2.o[k] = (d, e, time.time() - 86400)
    # the box writes the 1x jpg again (newer than the laptop's file); the laptop recuts the mob webp later still
    b2.put("site/Images/web/Estonia/Tallinn/IMG_5534-1x.jpg", b"BOX recut", time.time() - 3000)
    (w2 / "IMG_5534-mob-2x.webp").write_bytes(b"RIFF mob, laptop recut")
    os.utime(w2 / "IMG_5534-mob-2x.webp", (time.time() - 600, time.time() - 600))
    os.utime(w2 / "IMG_5534-1x.jpg", (time.time() - 5000, time.time() - 5000))          # touched here, but before the box's write
    n = wp.push(b2, site2, work2, log=lambda *a: None)
    ok("P6 an object newer than the laptop's file (the box's write) is never overwritten",
       b2.o["site/Images/web/Estonia/Tallinn/IMG_5534-1x.jpg"][0] == b"BOX recut" and n["r2_newer"] == 1, n)
    ok("P7 a file recut here after its upload goes up again", b2.o["site/Images/web/Estonia/Tallinn/IMG_5534-mob-2x.webp"][0]
       == b"RIFF mob, laptop recut" and n["pushed"] == 1, n)
    os.utime(w2 / "map.png", (time.time() - 300, time.time() - 300))                       # touched, same bytes
    p0 = b2.puts
    n = wp.push(b2, site2, work2, log=lambda *a: None)
    ok("P8 a file touched here with the same bytes is not sent again (Content-MD5 equals the ETag)", b2.puts == p0 and n["identical"] == 1, n)
    (w2 / "busy.webp").write_bytes(b"being cut")
    n = wp.push(b2, site2, work2, log=lambda *a: None)
    ok("P9 a file written in the last 2 minutes waits for the next run", "site/Images/web/Estonia/Tallinn/busy.webp" not in b2.o
       and n["busy"] == 1, n)
    # caps: a Stop after 2 uploads ends the run; the next run sends the rest
    site3, work3 = SCR / "site3", SCR / "work3"
    w3 = site3 / "Images" / "web" / "Peru"
    w3.mkdir(parents=True)
    for i in range(6):
        (w3 / ("p%d-1x.jpg" % i)).write_bytes(b"peru %d" % i)
        os.utime(w3 / ("p%d-1x.jpg" % i), (old_t, old_t))

    class Stop(Exception):
        pass

    class Caps:
        def __init__(self, allow):
            self.allow = allow

        def reserve(self, size, is_new=True):
            if self.allow <= 0:
                raise Stop("daily cap")
            self.allow -= 1

        def release(self, size):
            pass
    b3 = Bucket()
    n = wp.push(b3, site3, work3, caps=Caps(2), stop_exc=(Stop,), log=lambda *a: None)
    ok("P10 a cap ends the run cleanly after what it allowed", n["pushed"] == 2 and n["stopped"] == "daily cap" and len(b3.o) == 2, n)
    n = wp.push(b3, site3, work3, caps=Caps(100), stop_exc=(Stop,), log=lambda *a: None)
    ok("P11 ... and the next run sends only the rest (resumable)", n["pushed"] == 4 and len(b3.o) == 6 and b3.puts == 6, n)
    site4 = SCR / "site4"
    (site4 / "Images" / "web" / "X").mkdir(parents=True)
    (site4 / "Images" / "web" / "X" / "a.jpg").write_bytes(b"a")
    os.utime(site4 / "Images" / "web" / "X" / "a.jpg", (old_t, old_t))
    b4 = Bucket()
    n = wp.push(b4, site4, SCR / "work4", dry=True, log=lambda *a: None)
    ok("P12 --dry-run sends nothing", not b4.o and n["pushed"] == 1, n)
    w5 = SCR / "work5"
    a_, b_ = wp.load_state(w5), wp.load_state(w5)          # a pull and a long push that loaded the record at the same time
    a_["keys"]["site/Images/web/A/pulled.jpg"] = {"etag": "e1", "how": "pulled"}
    b_["keys"]["site/Images/web/A/pushed.jpg"] = {"etag": "e2", "how": "pushed"}
    b_["pushed"]["Images/web/A/pushed.jpg"] = [1, 2]
    wp.save_state(w5, a_, "runs", {"pulled": 1})
    wp.save_state(w5, b_, "push_runs", {"pushed": 1})
    fin = wp.load_state(w5)
    ok("P13 a pull and a push saving the record at the same time keep each other's entries", set(fin["keys"]) ==
       {"site/Images/web/A/pulled.jpg", "site/Images/web/A/pushed.jpg"} and fin["pushed"] and fin["runs"] and fin["push_runs"], dict(fin))
finally:
    shutil.rmtree(SCR, ignore_errors=True)
    after = real_sig()
    ok("Z the real Images/web/Estonia and .tmp/r2_photos did not move", after == BEFORE, [k for k in after if after.get(k) != BEFORE.get(k)][:5])
    print("\n%s: %d passed, %d failed" % ("ok" if not FAIL else "FAILED", len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)

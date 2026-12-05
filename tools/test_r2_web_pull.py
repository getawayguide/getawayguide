"""Tests for tools/r2_web_pull.py (2026-12-04): the box's Images/web/ writes come down to this computer, newest wins (W), and
this computer's Images/web/ goes up under the real file names, never over a newer object (P), and the originals the box saved
that the drafts here need come down, never over a file (O).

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
        self.o, self.gets, self.lists, self.puts, self.meta, self.heads, self.umeta = {}, 0, 0, 0, {}, 0, {}

    def head_meta(self, key):
        self.heads += 1
        if key not in self.o:
            return None
        d, e, lm = self.o[key]
        return len(d), e, lm, dict(self.umeta.get(key) or {})

    def put_meta(self, key, data, ctype, cache, sha, md5_b64, IfNoneMatch=None, IfMatch=None):
        import base64
        assert hashlib.md5(data).digest() == base64.b64decode(md5_b64), "Content-MD5 would be refused"
        self.conds = getattr(self, "conds", []) + [(key, IfNoneMatch, IfMatch)]
        if getattr(self, "before_put", None):           # someone else writes between the listing and this put
            self.before_put(key)
        if IfNoneMatch == "*" and key in self.o or IfMatch is not None and (key not in self.o or IfMatch.strip('"') != self.o[key][1]):
            self.puts += 1
            raise wp.Precondition(key)                    # R2's 412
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
    for p in [ROOT / "Images" / "web" / "Estonia", ROOT / ".tmp" / "r2_photos", ROOT / "Images" / "Estonia" / "Estonia Before You Go",
              ROOT / "Images" / "Estonia" / "Tallinn"]:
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
    # P14-P17 (2026-12-05 launch test): every put is conditional; a 412 (the box wrote the key after the listing) is skipped
    site7, work7 = SCR / "site7", SCR / "work7"
    w7 = site7 / "Images" / "web" / "Chile"
    w7.mkdir(parents=True)
    for nm in ("new.jpg", "old.jpg", "fine.jpg"):
        (w7 / nm).write_bytes(b"laptop " + nm.encode())
        os.utime(w7 / nm, (old_t, old_t))
    b7 = Bucket()
    b7.put("site/Images/web/Chile/old.jpg", b"R2 old", old_t - 5000)            # older than the laptop's: a replace
    b7.put("site/Images/web/Chile/fine.jpg", b"R2 fine", old_t - 5000)

    def box_writes(key):
        if key.endswith(("new.jpg", "old.jpg")):
            b7.put(key, b"BOX wrote it meanwhile", time.time())
    b7.before_put = box_writes
    n = wp.push(b7, site7, work7, log=lambda *a: None)
    b7.before_put = None
    c = {k.rsplit("/", 1)[-1]: (inm, im) for k, inm, im in b7.conds}
    ok("P14 a new key goes up with If-None-Match: *, a replace with If-Match: the listed ETag",
       c.get("new.jpg") == ("*", None) and c.get("old.jpg") == (None, '"%s"' % hashlib.md5(b"R2 old").hexdigest())
       and c.get("fine.jpg") == (None, '"%s"' % hashlib.md5(b"R2 fine").hexdigest()), c)
    ok("P15 a key the box wrote after the listing (new or replaced) is skipped: the box's bytes stay, reported as r2_moved",
       b7.o["site/Images/web/Chile/new.jpg"][0] == b"BOX wrote it meanwhile" and b7.o["site/Images/web/Chile/old.jpg"][0]
       == b"BOX wrote it meanwhile" and b7.o["site/Images/web/Chile/fine.jpg"][0] == b"laptop fine.jpg" and n["r2_moved"] == 2
       and n["pushed"] == 1 and n["errors"] == 0, n)
    rec = wp.load_state(work7)
    ok("P16 the skipped ones are not settled or recorded as pushed (the next run looks again and leaves the box's newer copy)",
       "Images/web/Chile/new.jpg" not in rec["pushed"] and "site/Images/web/Chile/new.jpg" not in rec["keys"]
       and wp.push(b7, site7, work7, log=lambda *a: None)["r2_newer"] == 2 and b7.o["site/Images/web/Chile/new.jpg"][0]
       == b"BOX wrote it meanwhile", rec["pushed"])

    class _S3:                                              # the real client's path: the condition reaches put_object, a 412 is a skip
        def __init__(self):
            self.kw = None

        def put_object(self, **kw):
            self.kw = kw
            e = Exception("An error occurred (PreconditionFailed) when calling the PutObject operation")
            e.response = {"Error": {"Code": "PreconditionFailed"}, "ResponseMetadata": {"HTTPStatusCode": 412}}
            raise e

    class _Be:
        bucket, s3 = "b", _S3()

        def _count(self, k):
            pass
    try:
        wp._put(_Be(), "site/Images/web/Chile/x.jpg", w7 / "fine.jpg", "image/jpeg", "ab", "1B2M2Y8AsgTpgAmY7PhCfg==",
                cond=wp.put_condition(None))
        raised = False
    except wp.Precondition:
        raised = True
    ok("P17 the real put_object call carries IfNoneMatch='*' and R2's 412 becomes a skip (Precondition)",
       raised and _Be.s3.kw.get("IfNoneMatch") == "*" and "IfMatch" not in _Be.s3.kw, _Be.s3.kw)
    # ============================================================== O: originals the box saved, down (the drafts say which)
    site6, work6 = SCR / "site6", SCR / "work6"
    art = site6 / "Images" / "Estonia" / "Estonia Before You Go"
    tal = site6 / "Images" / "Estonia" / "Tallinn"
    tal.mkdir(parents=True)
    dr = site6 / "Drafts" / "Upcoming" / "estonia"
    dr.mkdir(parents=True)
    (site6 / "tools").mkdir()
    (tal / "IMG_100.jpg").write_bytes(b"the laptop's own original")
    os.utime(tal / "IMG_100.jpg", (old_t, old_t))
    (dr / "estonia-before-you-go.html").write_text(
        '<html><body><div class="article-body">'
        '<img src="../../../Images/Estonia/Estonia%20Before%20You%20Go/IMG_5475.jpg" alt="a bare original (Edit/resize in the cloud)">'
        '<picture><source type="image/webp" srcset="../../../Images/web/Estonia/Estonia%20Before%20You%20Go/IMG_5534-1x.webp 758w, '
        '../../../Images/web/Estonia/Estonia%20Before%20You%20Go/IMG_5534-2x.webp 1148w" sizes="401px">'
        '<img src="../../../Images/web/Estonia/Estonia%20Before%20You%20Go/IMG_5534-mob-2x.jpg"></picture>'
        '<img src="../../../Images/web/Estonia/Tallinn/IMG_100-mob-2x.jpg">'
        '<img src="../../../Images/web/Estonia/Tallinn/IMG_200-mob-2x.jpg">'
        '<img src="../../../Images/web/Estonia/guide-card-tartu-1x.webp"><img src="../../../Images/web/explore/estonia-tartu-1x.jpg">'
        '<img src="../../../Images/web/Estonia/Tallinn/IMG_999-1x.webp">'
        '<img src="../../../Images/web/flags/ee.png"><img src="../../../Images/Estonia/../../tools/x.jpg">'
        '<div style="background-image:url(\'../../../Images/Estonia/Tallinn/IMG_300.jpg\')"></div>'
        '</div></body></html>', encoding="utf-8")
    page_before = (dr / "estonia-before-you-go.html").read_bytes()
    b6 = Bucket()
    t_box = time.time() - 1800
    o5475, o5534, o300 = b"\xff\xd8 5475 with its P3 ICC \x00\x01", b"\xff\xd8 5534 original", b"\xff\xd8 300"
    b6.put("site/Images/Estonia/Estonia Before You Go/", b"", t_box)                         # the mount's folder marker
    b6.put("site/Images/Estonia/Estonia Before You Go/IMG_5475.jpg", o5475, t_box)
    b6.put("site/Images/Estonia/Estonia Before You Go/IMG_5534.JPG", o5534, t_box)          # a tier names the stem, any type
    b6.put("site/Images/Estonia/Estonia Before You Go/IMG_5534 Copy.jpg", b"not this one", t_box)
    b6.put("site/Images/Estonia/Estonia Before You Go/.IMG_5534.jpg", b"dot file", t_box)
    b6.put("site/Images/web/Estonia/Estonia Before You Go/IMG_5534-mob-2x.jpg", b"a tier: run's business", t_box)
    b6.put("site/Images/Estonia/Tallinn/IMG_100.jpg", b"R2's copy DIFFERS from the laptop's", time.time() - 60)
    b6.put("site/Images/Estonia/Tallinn/IMG_200.jpg", b"the laptop's own upload", t_box)
    b6.umeta["site/Images/Estonia/Tallinn/IMG_200.jpg"] = {"sha256": "ab" * 32}
    b6.put("site/Images/Estonia/Tallinn/IMG_300.jpg", b"being written right now", time.time() - 20)
    outside = {str(p): p.stat().st_mtime_ns for p in site6.rglob("*") if p.is_file() and "Images" not in p.parts}
    want = wp.wanted_originals(site6)
    ok("O0 the drafts name what they need: a bare original, the stem behind each tier, a CSS url(); no furniture, Explore or guide cards, no ..",
       want == {"Images/Estonia/Estonia Before You Go/IMG_5475": "IMG_5475.jpg", "Images/Estonia/Estonia Before You Go/IMG_5534": None,
                "Images/Estonia/Tallinn/IMG_100": None, "Images/Estonia/Tallinn/IMG_200": None, "Images/Estonia/Tallinn/IMG_999": None,
                "Images/Estonia/Tallinn/IMG_300": "IMG_300.jpg"}, want)
    n = wp.originals_down(b6, site6, work6, log=lambda *a: None)
    ok("O1 a missing original a draft shows comes down byte for byte, with the box's write time",
       (art / "IMG_5475.jpg").read_bytes() == o5475 and abs((art / "IMG_5475.jpg").stat().st_mtime - t_box) < 1, n)
    ok("O2 the original behind a draft's tiers comes down (any photo type with that stem), not 'IMG_5534 Copy' or a dot file",
       (art / "IMG_5534.JPG").read_bytes() == o5534 and sorted(x.name for x in art.iterdir()) == ["IMG_5475.jpg", "IMG_5534.JPG"]
       and n["orig_pulled"] == 2, (sorted(x.name for x in art.iterdir()), n))
    ok("O3 an original the laptop has is never touched, even when R2's differs (not even listed)",
       (tal / "IMG_100.jpg").read_bytes() == b"the laptop's own original" and abs((tal / "IMG_100.jpg").stat().st_mtime - old_t) < 1
       and n["orig_missing"] == 5, n)
    ok("O4 the laptop's own upload (r2_archive's sha256 metadata) is never brought back", not (tal / "IMG_200.jpg").exists()
       and n["orig_laptop"] == 1, n)
    ok("O5 a key written in the last 2 minutes waits", not (tal / "IMG_300.jpg").exists() and n["orig_busy"] == 1, n)
    ok("O6 web/ keys and folder markers are not written as originals; nothing outside Images/ is written; the draft untouched",
       not (site6 / "Images" / "web").exists() and {str(p): p.stat().st_mtime_ns for p in site6.rglob("*") if p.is_file() and "Images" not in p.parts} == outside
       and (dr / "estonia-before-you-go.html").read_bytes() == page_before and not (site6 / "tools" / "x.jpg").exists(), n)
    ok("O7 no temp file is left, and the pulls are on record", not [p for p in art.iterdir() if p.name.endswith(".r2pull.tmp")]
       and wp.load_state(work6)["originals"]["site/Images/Estonia/Estonia Before You Go/IMG_5475.jpg"]["how"] == "pulled")
    l0, g0 = b6.lists, b6.gets
    n = wp.originals_down(b6, site6, work6, log=lambda *a: None)
    ok("O8 the next run lists only the one that was busy (the rest: here now, or settled for a day)", b6.lists == l0 + 1 and n["orig_listed"] == 1
       and n["orig_settled"] == 2, n)
    b6.put("site/Images/Estonia/Tallinn/IMG_300.jpg", b"done writing", time.time() - 300)
    n = wp.originals_down(b6, site6, work6, log=lambda *a: None)
    ok("O9 ... and once it has settled, it comes down", (tal / "IMG_300.jpg").read_bytes() == b"done writing" and n["orig_pulled"] == 1, n)
    l0 = b6.lists
    n = wp.originals_down(b6, site6, work6, now=time.time() + wp.RECHECK_S + 5, log=lambda *a: None)
    ok("O10 a stem with nothing for us is asked again only after a day", b6.lists == l0 + 2 and n["orig_listed"] == 2, n)
    # the laptop makes the file while it downloads: its copy stays (a hard link refuses an existing name)
    (dr / "two.html").write_text('<img src="../../../Images/Estonia/Tallinn/IMG_400.jpg">', encoding="utf-8")
    b6.put("site/Images/Estonia/Tallinn/IMG_400.jpg", b"box", t_box)
    real6 = b6.get

    def get_race(key):
        if key.endswith("IMG_400.jpg"):
            (tal / "IMG_400.jpg").write_bytes(b"the laptop's, made during the download")
        return real6(key)
    b6.get = get_race
    n = wp.originals_down(b6, site6, work6, log=lambda *a: None)
    b6.get = real6
    ok("O11 an original the laptop makes during the download stays the laptop's", (tal / "IMG_400.jpg").read_bytes()
       == b"the laptop's, made during the download" and n["orig_local"] == 1 and n["orig_pulled"] == 0, n)
    ok("O12 a key that would land outside Images/ or in Images/web/ is refused",
       wp.original_path(site6, "site/Images/web/Estonia/a.jpg") is None and wp.original_path(site6, "site/Images/../tools/a.jpg") is None
       and wp.original_path(site6, "site/Images/Estonia/.hidden.jpg") is None and wp.original_path(site6, "site/Drafts/a.jpg") is None
       and wp.original_path(site6, "site/Images/Estonia/a.jpg") == (site6 / "Images" / "Estonia" / "a.jpg").resolve())
    (dr / "three.html").write_text('<img src="../../../Images/Estonia/Tallinn/IMG_500.jpg">', encoding="utf-8")
    b6.put("site/Images/Estonia/Tallinn/IMG_500.jpg", b"box 500", t_box)
    n = wp.originals_down(b6, site6, work6, dry=True, log=lambda *a: None)
    ok("O13 --dry-run writes nothing", not (tal / "IMG_500.jpg").exists() and n["orig_pulled"] == 1, n)
    b6.put("site/Images/Estonia/Tallinn/IMG_500.jpg", b"box 500", t_box)
    b6.o["site/Images/Estonia/Tallinn/IMG_500.jpg"] = (b"box 500", "0" * 32, t_box)        # an ETag the bytes do not match
    n = wp.originals_down(b6, site6, work6, log=lambda *a: None)
    ok("O14 bytes that do not match the listing are not written (the next run tries again)", not (tal / "IMG_500.jpg").exists()
       and n["orig_errors"] == 1, n)
    b6.put("site/Images/Estonia/Tallinn/IMG_500.jpg", b"box 500", t_box)
    b6.put("site/Images/web/Estonia/Tallinn/NEW-1x.webp", b"a box tier", t_box)
    n = wp.run(b6, site6, work6, originals=True, log=lambda *a: None)
    st6 = wp.load_state(work6)
    ok("O15 run --originals does both passes in one record (the tier into web/, the original beside the article)",
       (site6 / "Images" / "web" / "Estonia" / "Tallinn" / "NEW-1x.webp").read_bytes() == b"a box tier"
       and (tal / "IMG_500.jpg").read_bytes() == b"box 500" and n["pulled"] >= 1 and n["orig_pulled"] == 1
       and "site/Images/Estonia/Tallinn/IMG_500.jpg" in st6["originals"] and st6["runs"][-1].get("orig_pulled") == 1, n)
    n = wp.run(b6, site6, work6, log=lambda *a: None)
    ok("O16 run without --originals leaves originals alone (the setting is off by default)", "orig_wanted" not in n, n)
finally:
    shutil.rmtree(SCR, ignore_errors=True)
    after = real_sig()
    ok("Z the real Images/web/Estonia and .tmp/r2_photos did not move", after == BEFORE, [k for k in after if after.get(k) != BEFORE.get(k)][:5])
    print("\n%s: %d passed, %d failed" % ("ok" if not FAIL else "FAILED", len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)

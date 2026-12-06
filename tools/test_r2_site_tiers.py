"""Tests for tools/r2_site_tiers.py (the drafts' web tiers into R2, phase F1). No network: a dict stands in for the
bucket (r2_photos.MemoryBackend), the ledger is a throwaway one, the blog is a temp folder. The one read of the real repo
is T7: every photo the real drafts name gets the same base here as in get apps' stage_blog.py (read only).

    python tools/test_r2_site_tiers.py
"""
import importlib.util
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r2_photos as r2            # noqa: E402
import r2_site_tiers as st        # noqa: E402

PASS, FAIL = [], []
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def ok(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  ok    " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(extra)[:500]))


# the Worker's photoTier() pattern, as written in worker/blog.mjs (kept here as text: a change there must show here)
WORKER_RE = re.compile(r"^(.*?)(?:-(?:mob-)?[123]x|-mob|-\d{2,4}w)?\.(jpe?g|webp|png|gif|svg)$", re.I)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="sitetiers-"))
    try:
        root = tmp / "blog"
        web = root / "Images" / "web" / "Testland" / "Town"
        web.mkdir(parents=True)
        for n in ("A-mob-2x.webp", "A-mob-2x.jpg", "A-1x.webp", "B(1)-1x.webp", "C.jpg", "Hero-mob.webp", "Hero-1200w.webp"):
            (web / n).write_bytes(n.encode() * 50)
        pg = root / "Drafts" / "Upcoming" / "testland"
        pg.mkdir(parents=True)
        (pg / "town.html").write_text(
            '<style>.h{background:url(../../../Images/web/Testland/Town/Hero-1200w.webp)}</style>'
            '<img src="../../../Images/web/flags/tl.png"><picture><source srcset="../../../Images/web/Testland/Town/A-1x.webp 576w, '
            '../../../Images/web/Testland/Town/A-3x.webp 1728w"><img src="../../../Images/web/Testland/Town/A-mob-2x.jpg"></picture>'
            '<img src="../../../Images/web/Testland/Town/B%281%29-1x.webp"><img src="../../../Images/web/Testland/Town/C.jpg">'
            '<img src="../../../Images/web/Testland/Town/Gone-mob-2x.jpg"><img src="../../../Images/web/Testland/Town/A&amp;B-1x.webp">',
            encoding="utf-8")
        (root / "Drafts" / "Upcoming" / ".scratch").mkdir()
        (root / "Drafts" / "Upcoming" / ".scratch" / "x.html").write_text('<img src="Images/web/Testland/Town/C.jpg">', encoding="utf-8")
        (root / "Drafts" / "Field Notes" / "testland").mkdir(parents=True)
        (root / "Drafts" / "Field Notes" / "testland" / "fn.html").write_text('<img src="../../../Images/web/Testland/Town/Hero-mob.webp">', encoding="utf-8")

        for name, want in (("Images/web/X/IMG_1-mob-2x.webp", "IMG_1"), ("Images/web/X/IMG_1(1)-3x.jpg", "IMG_1(1)"), ("Images/web/X/h-1200w.webp", "h"),
                           ("Images/web/X/h-mob.webp", "h"), ("Images/web/X/a.b-1x.png", "a.b"), ("Images/web/X/map.svg", "map")):
            k, m = st.key_of(name), WORKER_RE.match(name)
            ok("T1 key %s -> site/<base>, the same base the Worker's photoTier() computes" % name.split("/")[-1],
               k == "site/Images/web/X/" + want and k == "site/" + m.group(1), k)
        pages = st.draft_pages(root, ["Upcoming", "Full Articles"])
        ok("T2 the drafts the cloud syncs (Upcoming, Full Articles), dot folders left out", [p.name for p in pages] == ["town.html"], pages)
        items, missing = st.plan_items(root, pages)
        got = {k: v[1] for k, v in items.items()}
        ok("T3 one key per photo, its best tier (-mob-2x.webp first), %XX and &amp; decoded, flags left out, a missing file listed",
           got == {"site/Images/web/Testland/Town/A": "Images/web/Testland/Town/A-mob-2x.webp",
                   "site/Images/web/Testland/Town/B(1)": "Images/web/Testland/Town/B(1)-1x.webp",
                   "site/Images/web/Testland/Town/C": "Images/web/Testland/Town/C.jpg",
                   "site/Images/web/Testland/Town/Hero": "Images/web/Testland/Town/Hero-mob.webp"}
           and missing == {"Images/web/Testland/Town/Gone-mob-2x.jpg", "Images/web/Testland/Town/A&B-1x.webp"}, (got, missing))
        cfg = dict(r2.DEFAULTS, puts_per_sec=1000, workers=2)
        work = tmp / "work"
        work.mkdir()
        led = r2.Ledger(work / "ledger.sqlite")
        be = r2.MemoryBackend()
        run = st.Run(cfg, be, led, r2.Caps(cfg, led, work, disk=lambda: 100 * r2.GIB), log=lambda *a: None)
        s = run.all(items)
        ok("T4 a first run puts each once, under site/, the file's bytes as they are", s["put"] == 4 and set(be.objects) == set(items)
           and be.objects["site/Images/web/Testland/Town/A"] == (web / "A-mob-2x.webp").read_bytes(), s)
        run2 = st.Run(cfg, be, led, r2.Caps(cfg, led, work, disk=lambda: 100 * r2.GIB), log=lambda *a: None)
        s2 = run2.all(items)
        ok("T5 again: nothing put, no network call (the ledger's sha says it is up)", s2["put"] == 0 and s2["same"] == 4 and be.puts == 4, s2)
        os.utime(web / "A-mob-2x.webp", None)
        (web / "A-mob-2x.webp").write_bytes(b"recut" * 99)
        s3 = st.Run(cfg, be, led, r2.Caps(cfg, led, work, disk=lambda: 100 * r2.GIB), log=lambda *a: None).all(items)
        ok("T6 a tier cut again since (fit_image_tiers, a crop job): up again under the same key", s3["put"] == 1 and be.objects["site/Images/web/Testland/Town/A"] == b"recut" * 99, s3)
        (web / "C.jpg").write_bytes(b"new" * 9)
        (work / "STOP").write_text("x")
        r4 = st.Run(cfg, be, led, r2.Caps(cfg, led, work, disk=lambda: 100 * r2.GIB), log=lambda *a: None)
        s4 = r4.all(items)
        ok("T6b the STOP file halts it cleanly", s4["put"] == 0 and "STOP" in (r4.stop_reason or ""), r4.stop_reason)
        (work / "STOP").unlink()
        r5 = st.Run(cfg, be, led, r2.Caps(cfg, led, work, disk=lambda: 3 * r2.GIB), log=lambda *a: None)
        r5.all(items)
        ok("T6c C: under min_free_gb halts it (the same disk guard as r2_photos.py)", "disk" in (r5.stop_reason or ""), r5.stop_reason)
        led.count_op("a", int(cfg["daily_ops"]))
        r6 = st.Run(cfg, be, led, r2.Caps(cfg, led, work, disk=lambda: 100 * r2.GIB), log=lambda *a: None)
        r6.all(items)
        ok("T6d the day's Class A cap (shared with r2_photos.py through the ledger) halts it", "daily cap" in (r6.stop_reason or ""), r6.stop_reason)
        led.close()

        # T7: parity with get apps' stage_blog.py on the real drafts (read only)
        sb_path = HERE.parent.parent / "get apps" / "tools" / "stage_blog.py"
        if sb_path.is_file():
            spec = importlib.util.spec_from_file_location("stage_blog_ro", sb_path)
            sb = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(sb)
            real = st.draft_pages()
            bases = {b for b in sb.photo_bases(str(HERE.parent), [str(p) for p in real]) if not re.search(r"\.(svg|gif|avif)$", b, re.I)}
            ours = set()
            for p in real:
                for rel in st.refs(p):
                    if re.search(r"\.(jpe?g|webp|png)$", rel, re.I):
                        ours.add(st.key_of(rel)[len("site/"):])
            only_sb, only_us = bases - ours, ours - bases
            ok("T7 the real drafts (%d): every photo stage_blog.py finds has the same base here (%d photos)" % (len(real), len(bases)),
               not only_sb and not only_us, (sorted(only_sb)[:5], sorted(only_us)[:5]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("%s: %d passed, %d failed" % ("FAILED" if FAIL else "ok", len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()

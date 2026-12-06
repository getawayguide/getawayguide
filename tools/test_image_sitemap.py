#!/usr/bin/env python3
"""tools/image_sitemap.py + the gen_sitemap.py wiring, on a scratch site tree only (memory
feedback_test_cleanup_never_in_real_folders: ROOT is pointed at a temp folder and the real tree is never written).

  1. what is listed   body photos (largest desktop tier, JPEG on a tie), the hero (inline url + image-set + bg-fit bands,
                      stacked suffixes like -1499w-3600w), hub cards; NOT nav flags/icons/map preview, Explore More
                      cards, field-notes guide cards, og images, city maps, logos, SVG/PNG, originals outside
                      Images/web/, missing files
  2. which pages      the canonical's URL form; redirect stubs, noindex pages, archive/, Drafts/, tools/ are skipped;
                      a page with no photo gets no <url>; a field-notes page (no <section> before Explore More) keeps
                      its body photos
  3. URLs             absolute, percent-encoded spaces, the case on disk (a wrong-case reference is reported)
  4. the file         well-formed, Google's image namespace, only image:loc, --check passes, a stale file fails
  5. gen_sitemap      one run writes sitemap.xml AND sitemap-images.xml, --no-images writes only the first, robots.txt
                      gets one Sitemap: line per file, idempotent, CRLF kept
  6. wiring           both launch tools still run gen_sitemap.py, and gen_sitemap.py builds the image sitemap

    python tools/test_image_sitemap.py
"""
import io
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
REAL_ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import gen_sitemap        # noqa: E402
import image_sitemap      # noqa: E402

passed = failed = 0
D = "https://getawayguide.io/"
NSI = "{http://www.google.com/schemas/sitemap-image/1.1}"
NSS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def check(name, ok, detail=""):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        sys.stdout.buffer.write(("FAIL %s %s\n" % (name, detail)).encode("utf-8"))


def wr(root, rel, text, crlf=False):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with io.open(p, "w", encoding="utf-8", newline="\r\n" if crlf else "\n") as f:
        f.write(text)


def img(root, rel, w):
    from PIL import Image
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (w, max(1, w // 2)), (120, 140, 160)).save(p, quality=60)


def page(canon, body, head=""):
    return ('<!DOCTYPE html><html><head><link rel="canonical" href="%s">'
            '<meta property="og:image" content="https://getawayguide.io/Images/web/og/x.jpg">%s</head><body>'
            '<nav><img src="../Images/web/flags/al.png"><img src="../Images/web/continents/europe.svg">'
            '<img src="../Images/web/nav-map-preview.png"><img class="fl" src="../Images/web/flags/al.webp"></nav>'
            '<!-- MOBILE NAV DRAWER --><div class="mobile-drawer"><img src="../Images/web/continents/asia.svg"></div>'
            '%s<footer><img src="../Images/web/icons/ig.svg"></footer></body></html>') % (canon, head, body)


def picture(base, w1, w3):
    """the site's <picture>: desktop -1x/-2x/-3x in webp + jpg, mobile tiers, the -mob-2x fallback"""
    return ('<picture><source type="image/webp" media="(min-width:769px)" srcset="../%s-1x.webp %dw, ../%s-3x.webp %dw" sizes="576px">'
            '<source media="(min-width:769px)" srcset="../%s-1x.jpg %dw, ../%s-3x.jpg %dw" sizes="576px">'
            '<source type="image/webp" srcset="../%s-mob-1x.webp 393w" sizes="393px">'
            '<img src="../%s-mob-2x.jpg" srcset="../%s-mob-1x.jpg 393w" alt="x"></picture>'
            % (base, w1, base, w3, base, w1, base, w3, base, base, base))


def tiers(root, base, w1, w3):
    for t, w in (("1x", w1), ("3x", w3), ("mob-1x", 393), ("mob-2x", 786)):
        img(root, "%s-%s.jpg" % (base, t), w)
        img(root, "%s-%s.webp" % (base, t), w)


def build_site(root):
    A = "Images/web/Armenia/Yerevan/Cascade"
    tiers(root, A, 600, 1800)
    tiers(root, "Images/web/El Salvador/Santa Ana/Lake View", 500, 1500)
    tiers(root, "Images/web/explore/armenia-gyumri", 300, 900)
    tiers(root, "Images/web/dest-cards/card-kosovo-field-notes", 300, 900)
    tiers(root, "Images/web/Kosovo/Prishtina/Statue", 400, 1200)
    # the hero: inline jpg, image-set 2x jpg, bg-fit bands cut from a tier file (stacked suffix)
    img(root, "Images/web/Armenia/hero-yerevan-1499w.jpg", 1499)
    img(root, "Images/web/Armenia/hero-yerevan-1499w-2x.jpg", 2400)
    img(root, "Images/web/Armenia/hero-yerevan-1499w-3600w.webp", 3600)
    img(root, "Images/web/Armenia/hero-yerevan-1499w-mob.jpg", 900)
    img(root, "Images/web/city-maps/yerevan.webp", 1400)
    img(root, "Images/web/og/x.jpg", 1200)
    img(root, "Images/Armenia/IMG_ORIGINAL.jpg", 4000)            # the archive: never listed even when referenced
    img(root, "Images/web/dest-cards/armenia.jpg", 600)
    img(root, "Images/web/dest-cards/armenia-772w.webp", 772)
    img(root, "Images/web/dest-cards/armenia-356w.webp", 356)
    wr(root, "robots.txt", "User-agent: *\nDisallow: /editor.html\nDisallow: /archive/\n\nSitemap: https://getawayguide.io/sitemap.xml\n",
       crlf=True)

    hero_head = ("<style id=\"hero-tiers\">.article-hero{background-image:image-set(url('../Images/web/Armenia/hero-yerevan-1499w.jpg') 1x,"
                 " url('../Images/web/Armenia/hero-yerevan-1499w-2x.jpg') 2x)} @media (max-width:768px){.article-hero{background-image:"
                 "url('../Images/web/Armenia/hero-yerevan-1499w-mob.jpg')}}</style><style id=\"bg-fit\">@media (min-width:1536px)"
                 "{[data-bgfit=\"1\"]{background-image:url('../Images/web/Armenia/hero-yerevan-1499w-3600w.webp')!important}}</style>")
    body = ("<section class=\"article-hero\" style=\"background:url('../Images/web/Armenia/hero-yerevan-1499w.jpg') center/cover\"></section>"
            "<div class=\"article-body\">" + picture("Images/web/Armenia/Yerevan/Cascade", 600, 1800)
            + picture("Images/web/El%20Salvador/Santa%20Ana/Lake%20View", 500, 1500)
            + '<img src="../Images/web/city-maps/yerevan.webp" alt="map">'
            + '<img src="../Images/Armenia/IMG_ORIGINAL.jpg" alt="raw">'
            + '<img src="../Images/web/Armenia/gone-3x.jpg" alt="missing">'
            + '<a class="gb-card" href="../kosovo/field-notes.html" data-guide="../kosovo/field-notes.html">'
            + picture("Images/web/dest-cards/card-kosovo-field-notes", 300, 900) + '<span>Read the guide</span></a><!-- /gb-card -->'
            + "</div><section class=\"xm\" id=\"explore-more\"><h2>Explore More</h2>"
            + picture("Images/web/explore/armenia-gyumri", 300, 900) + "</section><!-- /explore-more -->")
    wr(root, "armenia/yerevan.html", page(D + "armenia/yerevan.html", body, hero_head))
    # a field-notes page: no <section> between the drawer and Explore More, a wrong-case reference
    fn_body = ("<div class=\"page\"><p>Text</p>" + picture("Images/web/kosovo/Prishtina/Statue", 400, 1200)
               + "</div><section class=\"xm\" id=\"explore-more\">" + picture("Images/web/explore/armenia-gyumri", 300, 900)
               + "</section><!-- /explore-more -->")
    wr(root, "kosovo/field-notes.html", page(D + "kosovo/field-notes.html", fn_body))
    # a country page: cards (a background card with bands, jpg fallback smaller than the largest band)
    cards = ("<a class=\"card\" style=\"background:url('../Images/web/dest-cards/armenia.jpg')\"></a>"
             "<style id=\"bg-fit\">@media (min-width:769px){.c{background-image:url('../Images/web/dest-cards/armenia-356w.webp')}}"
             "@media (min-width:1536px){.c{background-image:url('../Images/web/dest-cards/armenia-772w.webp')}}</style>")
    wr(root, "armenia/index.html", page(D + "armenia/", cards))
    wr(root, "index.html", page(D, "<p>home, no photos</p>"))
    wr(root, "serbia/field-notes.html", '<html><head><meta http-equiv="refresh" content="0;url=index.html"></head><body>'
       + picture("Images/web/Armenia/Yerevan/Cascade", 600, 1800) + "</body></html>")
    wr(root, "links.html", '<html><head><meta name="robots" content="noindex"></head><body>'
       + picture("Images/web/Armenia/Yerevan/Cascade", 600, 1800) + "</body></html>")
    for rel in ("archive/armenia/yerevan.html", "Drafts/Full Articles/x.html", "tools/ig_post_page.html"):
        wr(root, rel, page(D + rel, picture("Images/web/Armenia/Yerevan/Cascade", 600, 1800)))


def run(root):
    build_site(root)
    # gen_sitemap dates <lastmod> from git and stops when there is no history (tools/git_history.py, 2026-12-05),
    # so the scratch site is a repository with one commit
    import subprocess
    for a in (["init", "-q"], ["add", "-A"], ["-c", "user.name=test", "-c", "user.email=test@example.invalid",
                                              "-c", "commit.gpgsign=false", "commit", "-q", "-m", "scratch"]):
        subprocess.run(["git", "-C", str(root)] + a, capture_output=True, text=True)
    image_sitemap.ROOT = gen_sitemap.ROOT = str(root)

    # 1-3: what is listed
    problems = []
    rows = image_sitemap.build(str(root), None, problems)
    by = {u: imgs for u, _r, imgs in rows}
    check("pages: only the three with photos", sorted(by) == sorted([D + "armenia/yerevan.html", D + "kosovo/field-notes.html",
                                                                     D + "armenia/"]), sorted(by))
    y = by.get(D + "armenia/yerevan.html", [])
    check("hero: the largest band (3600w webp beats the 2x jpg)", y[:1] == [D + "Images/web/Armenia/hero-yerevan-1499w-3600w.webp"], y)
    check("hero: one entry for jpg/2x/band (stacked suffix)", sum("hero-yerevan-1499w-" in u and "-mob" not in u for u in y)
          + sum(u.endswith("hero-yerevan-1499w.jpg") for u in y) == 1, y)
    check("body: -3x JPEG, not webp, not mobile", D + "Images/web/Armenia/Yerevan/Cascade-3x.jpg" in y, y)
    check("body: one file per photo", sum("Cascade" in u for u in y) == 1, y)
    check("body: space percent-encoded", D + "Images/web/El%20Salvador/Santa%20Ana/Lake%20View-3x.jpg" in y, y)
    joined = " ".join(u for v in by.values() for u in v)
    for bad in ("flags/", "continents/", "icons/", "nav-map-preview", "/og/", "city-maps/", "explore/", "card-kosovo",
                "IMG_ORIGINAL", "gone-", ".svg", ".png", "-mob-1x", "-mob-2x"):
        check("never listed: " + bad, bad not in joined, joined)
    check("never an original outside Images/web/", all(u.startswith(D + "Images/web/") for v in by.values() for u in v))
    check("problem: missing file reported", any("missing file Images/web/Armenia/gone-3x.jpg" in p for p in problems), problems)
    check("problem: original reported", any("unserved original Images/Armenia/IMG_ORIGINAL.jpg" in p for p in problems), problems)
    k = by.get(D + "kosovo/field-notes.html", [])
    check("field notes: body photo kept, disk case used", k == [D + "Images/web/Kosovo/Prishtina/Statue-3x.jpg"], k)
    check("field notes: wrong case reported", any("case differs" in p and "kosovo/Prishtina" in p for p in problems), problems)
    c = by.get(D + "armenia/", [])
    check("country page: card at its largest band", c == [D + "Images/web/dest-cards/armenia-772w.webp"], c)
    check("tie at the same width: JPEG chosen", image_sitemap.page_images(str(root), "armenia/yerevan.html") and
          any(f.endswith("Cascade-3x.jpg") for _k, f in image_sitemap.page_images(str(root), "armenia/yerevan.html")))

    # 4-5: gen_sitemap writes both files and registers both
    old_argv = sys.argv
    out = io.StringIO()
    so = sys.stdout
    try:
        sys.stdout = out
        gen_sitemap.main([])
        gen_sitemap.main([])
    finally:
        sys.stdout = so
        sys.argv = old_argv
    sm = (Path(root) / "sitemap.xml").read_text(encoding="utf-8")
    check("sitemap.xml: still written, stubs/noindex/archive/Drafts/tools out",
          "armenia/yerevan.html" in sm and "serbia/field-notes" not in sm and "links.html" not in sm and "archive/" not in sm
          and "Drafts" not in sm and "tools/" not in sm, sm)
    p = Path(root) / "sitemap-images.xml"
    check("sitemap-images.xml written", p.is_file())
    if p.is_file():
        t = ET.parse(str(p)).getroot()
        check("namespace", t.tag == NSS + "urlset")
        tags = {e.tag for e in t.iter()} - {NSS + "urlset", NSS + "url", NSS + "loc"}
        check("only image:image + image:loc", tags == {NSI + "image", NSI + "loc"}, tags)
        locs = [u.findtext(NSS + "loc") for u in t.findall(NSS + "url")]
        check("every page is in sitemap.xml", all(("<loc>%s</loc>" % l) in sm for l in locs), locs)
    errs, counts = image_sitemap.check(str(root))
    check("--check passes on a fresh build", errs == [], errs)
    check("--check counts", dict(counts).get(D + "armenia/yerevan.html") == 3, counts)
    rb = (Path(root) / "robots.txt").read_bytes()
    check("robots: one line per sitemap, idempotent", rb.count(b"Sitemap: https://getawayguide.io/sitemap-images.xml") == 1
          and rb.count(b"Sitemap: https://getawayguide.io/sitemap.xml") == 1, rb)
    check("robots: CRLF kept", b"\r\n" in rb and b"\n" not in rb.replace(b"\r\n", b""), rb)
    check("robots: rules kept", b"Disallow: /archive/" in rb)

    # a stale or broken file fails --check
    txt = p.read_text(encoding="utf-8")
    p.write_text(txt.replace("Cascade-3x.jpg", "Cascade-9x.jpg"), encoding="utf-8")
    errs, _ = image_sitemap.check(str(root))
    check("--check: a missing image fails", any("no such file" in e for e in errs), errs)
    p.write_text(txt.replace("</urlset>", ""), encoding="utf-8")
    errs, _ = image_sitemap.check(str(root))
    check("--check: broken XML fails", any("well-formed" in e for e in errs), errs)
    p.write_text(txt, encoding="utf-8")
    wr(root, "armenia/gyumri.html", page(D + "armenia/gyumri.html", picture("Images/web/Armenia/Yerevan/Cascade", 600, 1800)))
    errs, _ = image_sitemap.check(str(root))
    check("--check: a new page makes it stale", any("stale" in e for e in errs), errs)

    # --no-images
    p.unlink()
    so = sys.stdout
    try:
        sys.stdout = io.StringIO()
        gen_sitemap.main(["--no-images"])
    finally:
        sys.stdout = so
    check("--no-images writes only sitemap.xml", not p.exists())


def test_wiring():
    pc = (HERE / "publish_country.py").read_text(encoding="utf-8")
    rf = (HERE / "retire_field_notes.py").read_text(encoding="utf-8")
    gs = (HERE / "gen_sitemap.py").read_text(encoding="utf-8")
    check("publish_country runs gen_sitemap.py", '("gen_sitemap.py", "sitemap")' in pc)
    check("retire_field_notes runs gen_sitemap.py", '"gen_sitemap.py"' in rf)
    check("gen_sitemap builds the image sitemap by default", "image_sitemap.write(ROOT, pages)" in gs and '"--no-images" not in argv' in gs)
    check("the real robots.txt names both", all(("Sitemap: https://getawayguide.io/%s" % n) in (REAL_ROOT / "robots.txt").read_text(encoding="utf-8")
                                              for n in ("sitemap.xml", "sitemap-images.xml")))


def main():
    real = {p: p.stat().st_mtime_ns for p in [REAL_ROOT / "sitemap.xml", REAL_ROOT / "sitemap-images.xml", REAL_ROOT / "robots.txt"]
            if p.exists()}
    real_root = (image_sitemap.ROOT, gen_sitemap.ROOT)
    tmp = tempfile.mkdtemp(prefix="image_sitemap_")
    try:
        try:
            run(Path(tmp) / "site")
        except Exception:
            import traceback
            check("run crashed", False, traceback.format_exc())
        finally:
            image_sitemap.ROOT, gen_sitemap.ROOT = real_root
        test_wiring()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    check("real tree untouched", all(p.stat().st_mtime_ns == m for p, m in real.items()))
    print("%d passed, %d failed" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

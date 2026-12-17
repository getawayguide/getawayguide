#!/usr/bin/env python3
"""Pin down tools/hero_preload.py on scratch pages (never a real file).

    python tools/test_hero_preload.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hero_preload as H

PASS = FAIL = 0


def ok(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("FAIL %s %s" % (name, detail))


def page(tiers, nl="\n"):
    return nl.join([
        "<!DOCTYPE html>", '<html lang="en"><head>', '<meta charset="UTF-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
        "<title>T</title>", '<link rel="stylesheet" href="../styles.css?v=17">',
        tiers, "</head><body><div class=\"article-hero gg-banner\" style=\"background:url('../Images/web/X Y/hero-x.jpg')\"></div></body></html>", ""])


ONE = """<style id="hero-tiers">
@supports (background-image: image-set(url("a.webp") type("image/webp"))) {
  .article-hero.gg-banner { background-image: image-set(url('../Images/web/X Y/hero-x.webp') 1x type('image/webp'), url('../Images/web/X Y/hero-x-2x.webp') 2x type('image/webp'), url('../Images/web/X Y/hero-x.jpg') 1x type('image/jpeg')) !important; }
  @media (max-width:768px) {
    .article-hero.gg-banner { background-image: image-set(url('../Images/web/X Y/hero-x-mob.webp') type('image/webp'), url('../Images/web/X Y/hero-x-mob.jpg') type('image/jpeg')) !important; }
  }
}
.article-hero.gg-banner { background-position:50% 50% !important; }
@media (max-width:768px) { .article-hero.gg-banner { background-position:50% 50% !important; } }
</style>"""

PAIR = """<style id="hero-tiers">
@supports (background-image: image-set(url("a.webp") type("image/webp"))) {
  @media (max-width:768px) {
    .article-hero.gg-banner { background-image: image-set(url('../Images/web/G/hero-t-mob-1x.webp') 1x type('image/webp'), url('../Images/web/G/hero-t-mob.webp') 2x type('image/webp'), url('../Images/web/G/hero-t-mob-1x.jpg') 1x type('image/jpeg')) !important; }
  }
}
</style>"""

CROPS_ONLY = """<style id="hero-tiers">
.article-hero.gg-banner { background-position:50% 52.4% !important; }
@media (max-width:768px) { .article-hero.gg-banner { background-position:50% 59.7% !important; } }
</style>"""


def main():
    # 1. the phone file, encoded, right after the viewport meta; never the dummy a.webp, never a desktop line
    html, lines = H.apply(page(ONE))
    ok("one line", lines and len(lines) == 1, lines)
    ln = lines[0]
    ok("phone media", 'media="(max-width:768px)"' in ln, ln)
    ok("phone file, space encoded", 'href="../Images/web/X%20Y/hero-x-mob.webp"' in ln, ln)
    ok("no dummy", "a.webp" not in ln, ln)
    ok("no srcset for one file", "imagesrcset" not in ln, ln)
    ok("webp typed", 'type="image/webp"' in ln, ln)
    vp = html.index('name="viewport"')
    ok("after viewport, before css", vp < html.index("data-hero-preload") < html.index('rel="stylesheet"'))

    # 2. idempotent, and a changed cover replaces the old line instead of adding one
    ok("idempotent", H.apply(html)[0] == html)
    moved = html.replace("hero-x-mob.webp", "hero-z-mob.webp").replace("X%20Y/hero-z-mob", "X%20Y/hero-x-mob")
    again = H.apply(moved)[0]
    ok("new cover followed", again.count("data-hero-preload") == 1 and "X%20Y/hero-z-mob.webp" in again, again[:600])

    # 3. a 1x/2x phone pair becomes imagesrcset with x descriptors
    _, lines = H.apply(page(PAIR))
    ok("pair srcset", lines and 'imagesrcset="../Images/web/G/hero-t-mob-1x.webp 1x, ../Images/web/G/hero-t-mob.webp 2x"' in lines[0], lines)

    # 4. crops only (itineraries), or no tiers at all: nothing written, an old line removed
    for name, t in (("crops only", CROPS_ONLY), ("no tiers", "")):
        h, lines = H.apply(page(t))
        ok(name, lines is None and "data-hero-preload" not in h)
    stale = page(CROPS_ONLY).replace("<title>", '<link rel="preload" as="image" data-hero-preload href="x.webp">\n<title>')
    ok("old line dropped", "data-hero-preload" not in H.apply(stale)[0])

    # 5. CRLF pages keep CRLF, and only the one line is added
    src = page(ONE.replace("\n", "\r\n"), "\r\n")
    out = H.apply(src)[0]
    ok("crlf kept", out.count("\r\n") == src.count("\r\n") + 1 and "\n" not in out.replace("\r\n", ""))

    # 6. the command line: dry run writes nothing, --apply writes, --check is then clean
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "x"))
        f = os.path.join(d, "x", "a.html")
        open(f, "w", encoding="utf-8", newline="").write(page(ONE))
        before = open(f, encoding="utf-8", newline="").read()
        ok("check finds it", H.main(["--root", d, "--check"]) == 1)
        H.main(["--root", d])
        ok("dry run writes nothing", open(f, encoding="utf-8", newline="").read() == before)
        H.main(["--root", d, "--apply"])
        ok("apply writes", "data-hero-preload" in open(f, encoding="utf-8", newline="").read())
        ok("check clean", H.main(["--root", d, "--check"]) == 0)

    print("hero_preload: %d passed, %d failed" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())

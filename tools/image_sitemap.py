#!/usr/bin/env python3
"""
image_sitemap.py - the image sitemap (sitemap-images.xml) that tells Google Images which photos each page shows.

Kevin, 2026-11-23 (away queue "Image sitemap"): once the alt text was fixed (Nov 21), help Google Images find the
site's photos.

Google's rules (developers.google.com/search/docs/crawling-indexing/sitemaps/image-sitemaps, checked 2026-11-23):
  - only <image:image> and <image:loc> are read. <image:caption>, <image:title>, <image:geo_location> and
    <image:license> were deprecated in May 2022 and have had no effect since 2022-08-06, so they are not written.
  - up to 1,000 images per <url>; a sitemap file holds at most 50,000 URLs / 50 MB.
  - a separate image sitemap or image tags inside the main sitemap are "equally fine for Google". This is a separate
    file so sitemap.xml stays byte-identical to what Search Console already has, and the photos get their own row in
    the Sitemaps report. Both are named in robots.txt (Google allows any number of Sitemap: lines).

What is listed, per live page (the same page set as sitemap.xml: no redirect stub, no noindex page, nothing robots.txt
disallows, no archive/, Drafts/, tools/):
  - the page URL exactly as the page's own <link rel="canonical"> spells it (Netlify serves pretty URLs, but every
    canonical is the .html / folder form, and that is what sitemap.xml lists too);
  - every photo the page itself shows: article body photos, the hero, and on hub pages (home, Destinations, Posts, a
    country page) their cards. NOT the nav (flags, continent icons, map preview), Explore More cards and field-notes
    guide cards (they show another page's photo), og share images, city/itinerary maps, logos, icons, SVG/PNG.
  - ONE file per photo: the largest desktop tier the page serves (largest pixel width among the files the page itself
    references; JPEG when the JPEG and WebP of that tier are the same size). Google indexes both formats; the JPEG is the
    form the page's own fallbacks use and every client opens. Only files under Images/web/ are eligible: the
    full-resolution originals under Images/ are never served and are never listed.
  - absolute https://getawayguide.io/ URLs, spelled with the case of the file on disk (Netlify and GitHub Pages are
    case sensitive) and percent-encoded (spaces in "El Salvador").

    python tools/image_sitemap.py            write sitemap-images.xml (tools/gen_sitemap.py also does, every run)
    python tools/image_sitemap.py --check    validate the file on disk against the site; exit 1 on a problem
    python tools/image_sitemap.py --report   per-page counts
"""
import io
import os
import re
import sys
from urllib.parse import quote, unquote
from xml.sax.saxutils import escape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # gen_sitemap, whatever the caller's cwd

ROOT =os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOMAIN = "https://getawayguide.io"
OUT_NAME = "sitemap-images.xml"
NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
NS_IMAGE = "http://www.google.com/schemas/sitemap-image/1.1"
MAX_PER_URL = 1000

# Images/web/<first folder> that never represent a page
SKIP_DIRS = {"flags", "continents", "icons", "og", "city-maps", "explore", "logos"}
SKIP_NAME_RX = re.compile(r"^(nav-map-preview|map-card-option)", re.I)
PHOTO_EXT = (".jpg", ".jpeg", ".webp")

# blocks of a page whose pictures belong to OTHER pages or to the site chrome. Every pattern stops at its own close
# tag: a first draft also cut the mobile drawer up to the next <section>, and on a field-notes page (no <section> until
# Explore More) that swallowed the body photos. The drawer's pictures (flags, continent icons, the map preview) are
# skipped by path instead.
STRIP_RX = [
    re.compile(r"<nav[\s>].*?</nav>", re.S | re.I),
    re.compile(r"<footer[\s>].*?</footer>", re.S | re.I),
    re.compile(r"<section[^>]*\bid=\"explore-more\".*?(?:<!--\s*/explore-more\s*-->|</section>)", re.S),
    re.compile(r"<a class=\"gb-card\".*?</a>", re.S),          # a guide card holds no nested link
    re.compile(r"<script\b.*?</script>", re.S | re.I),
    re.compile(r"<meta\b[^>]*>", re.I),
    re.compile(r"<link\b[^>]*>", re.I),
]
REF_RX = re.compile(r"""(?:\b(?:src|srcset|data-src|data-srcset)\s*=\s*"([^"]*)"|\b(?:src|srcset)\s*=\s*'([^']*)'"""
                    r"""|url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"]*))\s*\))""", re.I)
CANON_RX = re.compile(r"""<link\b[^>]*\brel=["']canonical["'][^>]*>""", re.I)
HREF_RX = re.compile(r"""\bhref=["']([^"']+)["']""", re.I)
TIER_RX = re.compile(r"(?:-mob)?(?:-[123]x|-\d{2,5}w)?$")


def rel(p, root=None):
    return os.path.relpath(p, root or ROOT).replace("\\", "/")


# ---------------------------------------------------------------- disk lookups (exact case, pixel width)

_listing = {}


def _ls(d):
    if d not in _listing:
        try:
            _listing[d] = set(os.listdir(d))
        except OSError:
            _listing[d] = set()
    return _listing[d]


def exact_case(root, relpath):
    """the path as it is spelled on disk, or None when no file has that name in any case.
    Returns (disk_rel, matched_exactly)."""
    cur, out, exact = root, [], True
    for seg in relpath.split("/"):
        names = _ls(cur)
        if seg in names:
            hit = seg
        else:
            low = {n.lower(): n for n in names}
            hit = low.get(seg.lower())
            if hit is None:
                return None, False
            exact = False
        out.append(hit)
        cur = os.path.join(cur, hit)
    return ("/".join(out) if os.path.isfile(cur) else None), exact


_widths = {}


def pixel_width(path):
    if path not in _widths:
        try:
            from PIL import Image
            with Image.open(path) as im:
                _widths[path] = im.size[0]
        except Exception:
            _widths[path] = 0
    return _widths[path]


# ---------------------------------------------------------------- one page

def canonical_of(src):
    m = CANON_RX.search(src)
    if not m:
        return None
    h = HREF_RX.search(m.group(0))
    return h.group(1).strip() if h else None


def _candidates(value):
    """the URLs in a src / srcset / url() value"""
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(.*?)\s+\d+(?:\.\d+)?[wx]$", part)
        yield (m.group(1) if m else part).strip()


def image_refs(src):
    """every image path the page's own content references (nav, footer, Explore More, guide cards, head meta stripped)"""
    body = src
    for rx in STRIP_RX:
        body = rx.sub(" ", body)
    out = []
    for m in REF_RX.finditer(body):
        v = next((g for g in m.groups() if g is not None), "")
        for u in _candidates(v):
            out.append(u)
    return out


def resolve(page_rel, url):
    """a page-relative reference -> repo-relative path, or None for anything off-site / not a file reference"""
    u = url.split("#")[0].split("?")[0].strip()
    if not u or u.startswith(("data:", "http:", "https:", "//", "mailto:")):
        if u.startswith(DOMAIN + "/"):
            return unquote(u[len(DOMAIN) + 1:])
        return None
    u = unquote(u)
    if u.startswith("/"):
        return os.path.normpath(u.lstrip("/")).replace("\\", "/")
    base = os.path.dirname(page_rel)
    return os.path.normpath(os.path.join(base, u)).replace("\\", "/")


def eligible(path):
    """a served content photo: under Images/web/, a photo format, not chrome/maps/share images"""
    if not path.startswith("Images/web/"):
        return False
    parts = path.split("/")
    if len(parts) > 3 and parts[2] in SKIP_DIRS:
        return False
    if any(p in SKIP_DIRS for p in parts[2:-1]):
        return False
    name = parts[-1]
    if SKIP_NAME_RX.match(name):
        return False
    return name.lower().endswith(PHOTO_EXT)


def photo_key(path):
    """one key per photo: the folder + the name with its tier suffix (-1x, -mob-2x, -1499w, ...) and extension cut"""
    d, name = path.rsplit("/", 1)
    stem = os.path.splitext(name)[0]
    # suffixes stack: fit_backgrounds cuts its bands from a file that is already a tier
    # (hero-thessaloniki-1499w.jpg -> hero-thessaloniki-1499w-1795w.webp), so strip until nothing changes
    while True:
        cut = TIER_RX.sub("", stem)
        if cut == stem or not cut:
            break
        stem = cut
    return d + "/" + stem


def page_images(root, page_rel, src=None, problems=None):
    """[(photo_key, disk_rel)] for one page: the best file per photo, in the order the page first shows them"""
    if src is None:
        with io.open(os.path.join(root, page_rel), encoding="utf-8", errors="replace") as f:
            src = f.read()
    groups, order = {}, []
    for u in image_refs(src):
        p = resolve(page_rel, u)
        if not p or not p.startswith("Images/"):
            continue
        if p.startswith("Images/") and not p.startswith("Images/web/") and p.lower().endswith(PHOTO_EXT):
            if problems is not None and not p.startswith("Images/resources/"):
                problems.append("%s: shows an unserved original %s (not listed)" % (page_rel, p))
            continue
        if not eligible(p):
            continue
        disk, exact = exact_case(root, p)
        if disk is None:
            if problems is not None:
                problems.append("%s: missing file %s (not listed)" % (page_rel, p))
            continue
        if not exact and problems is not None:
            problems.append("%s: case differs from disk: %s -> %s (run tools/fix_case.py)" % (page_rel, p, disk))
        k = photo_key(disk)
        if k not in groups:
            groups[k] = set()
            order.append(k)
        groups[k].add(disk)
    out = []
    for k in order:
        files = groups[k]
        desk = [f for f in files if "-mob" not in os.path.basename(f)] or list(files)
        best = max(desk, key=lambda f: (pixel_width(os.path.join(root, f)), f.lower().endswith((".jpg", ".jpeg")), f))
        out.append((k, best))
    return out


def image_url(disk_rel):
    return DOMAIN + "/" + quote(disk_rel, safe="/")


# ---------------------------------------------------------------- the whole site

def build(root=None, pages=None, problems=None):
    """[(page_url, page_rel, [image_url, ...])] for every live page that shows a photo"""
    root = root or ROOT
    _listing.clear()                     # a fresh look at the disk on every build (the tests add files between builds)
    _widths.clear()
    import gen_sitemap
    if pages is None:
        pages = gen_sitemap.live_pages(root)
    rows = []
    for r in pages:
        with io.open(os.path.join(root, r), encoding="utf-8", errors="replace") as f:
            src = f.read()
        canon = canonical_of(src)
        url = canon if canon and canon.startswith(DOMAIN + "/") else gen_sitemap.url_for(r)
        if problems is not None and (not canon or not canon.startswith(DOMAIN + "/")):
            problems.append("%s: no canonical on getawayguide.io, used %s" % (r, url))
        imgs = []
        for _k, disk in page_images(root, r, src, problems):
            iu = image_url(disk)
            if iu not in imgs:
                imgs.append(iu)
        if len(imgs) > MAX_PER_URL:
            if problems is not None:
                problems.append("%s: %d images, cut to Google's %d" % (r, len(imgs), MAX_PER_URL))
            imgs = imgs[:MAX_PER_URL]
        if imgs:
            rows.append((url, r, imgs))
    return rows


def render(rows):
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="%s" xmlns:image="%s">' % (NS, NS_IMAGE)]
    for url, _r, imgs in rows:
        lines += ["  <url>", "    <loc>%s</loc>" % escape(url)]
        for iu in imgs:
            lines += ["    <image:image>", "      <image:loc>%s</image:loc>" % escape(iu), "    </image:image>"]
        lines.append("  </url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def write(root=None, pages=None, quiet=False):
    root = root or ROOT
    import paths as _paths  # a photo not on this disk is left out of the sitemap (paths.require_images, 2026-12-15)
    _paths.require_images("image_sitemap.py", root)
    problems = []
    rows = build(root, pages, problems)
    text = render(rows)
    out = os.path.join(root, OUT_NAME)
    old = None
    if os.path.exists(out):
        with io.open(out, encoding="utf-8", newline="") as f:
            old = f.read()
    if old != text:
        with io.open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    n = sum(len(i) for _u, _r, i in rows)
    if not quiet:
        say("Wrote %s with %d images on %d pages%s" % (OUT_NAME, n, len(rows), "" if old != text else " (unchanged)"))
        for p in problems:
            say("  note: " + p)
    return rows, problems


# ---------------------------------------------------------------- validation

def check(root=None):
    """the file on disk: well-formed, Google's namespace, absolute URLs on the domain, every image a real file under
    Images/web/ with the exact case, every page a live sitemap.xml page, nothing over the limits, and it matches a
    fresh build. Returns a list of errors (empty = good) and per-page counts."""
    import xml.etree.ElementTree as ET
    root = root or ROOT
    errs, counts = [], []
    path = os.path.join(root, OUT_NAME)
    if not os.path.exists(path):
        return ["%s is missing" % OUT_NAME], counts
    if os.path.getsize(path) > 50 * 1024 * 1024:
        errs.append("over 50 MB")
    try:
        tree = ET.parse(path)
    except ET.ParseError as e:
        return ["not well-formed XML: %s" % e], counts
    sm_locs = set()
    smp = os.path.join(root, "sitemap.xml")
    if os.path.exists(smp):
        sm_locs = {e.text for e in ET.parse(smp).getroot().iter("{%s}loc" % NS)}
    urls = tree.getroot().findall("{%s}url" % NS)
    if tree.getroot().tag != "{%s}urlset" % NS:
        errs.append("root element is %s" % tree.getroot().tag)
    if len(urls) > 50000:
        errs.append("over 50,000 URLs")
    seen_pages = set()
    for u in urls:
        loc = (u.findtext("{%s}loc" % NS) or "").strip()
        if loc in seen_pages:
            errs.append("page listed twice: %s" % loc)
        seen_pages.add(loc)
        if sm_locs and loc not in sm_locs:
            errs.append("page not in sitemap.xml: %s" % loc)
        imgs = u.findall("{%s}image" % NS_IMAGE)
        if len(imgs) > MAX_PER_URL:
            errs.append("%s: %d images (limit %d)" % (loc, len(imgs), MAX_PER_URL))
        for im in imgs:
            for child in im:
                if child.tag != "{%s}loc" % NS_IMAGE:
                    errs.append("%s: unsupported tag %s" % (loc, child.tag))
            il = (im.findtext("{%s}loc" % NS_IMAGE) or "").strip()
            if not il.startswith(DOMAIN + "/Images/web/"):
                errs.append("%s: image outside Images/web/: %s" % (loc, il))
                continue
            p = unquote(il[len(DOMAIN) + 1:])
            disk, exact = exact_case(root, p)
            if disk is None:
                errs.append("%s: no such file %s" % (loc, p))
            elif not exact or disk != p:
                errs.append("%s: case differs from disk: %s (disk %s)" % (loc, p, disk))
            elif not eligible(p):
                errs.append("%s: not a content photo: %s" % (loc, p))
        counts.append((loc, len(imgs)))
    fresh = render(build(root))
    with io.open(path, encoding="utf-8", newline="") as f:
        if f.read() != fresh:
            errs.append("%s is stale: run python tools/gen_sitemap.py" % OUT_NAME)
    return errs, counts


def say(s):
    """utf-8 whatever the console (a redirected stdout here is cp1252: memory reference_python_stdout_cp1252)"""
    buf = getattr(sys.stdout, "buffer", None)
    if buf is None:
        sys.stdout.write(s + "\n")
    else:
        sys.stdout.flush()
        buf.write((s + "\n").encode("utf-8"))
    sys.stdout.flush()


def main(argv):
    if "--check" in argv or "--report" in argv:
        import paths as _paths
        _paths.warn_images("image_sitemap.py")
        errs, counts = check()
        if "--report" in argv:
            for loc, n in counts:
                say("%4d  %s" % (n, loc))
        say("%s: %d pages, %d images, %s" % (OUT_NAME, len(counts), sum(n for _l, n in counts),
                                              "OK" if not errs else "%d problem(s)" % len(errs)))
        for e in errs:
            say("  " + e)
        return 1 if errs else 0
    write()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

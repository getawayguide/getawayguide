#!/usr/bin/env python3
"""Start every guide's banner photo downloading as soon as the page arrives.

The banner is a CSS background (the page's <style id="hero-tiers"> image-set), and a browser only
fetches a background once the stylesheets are in and the banner is laid out. On a phone that put
the banner behind the first body photo, the fonts and analytics: Bitola's hero-bitola-mob.webp
started at 1.2 s and finished last, at 2.6 s, so the top of the page sat grey and then popped
(Kevin, 2026-12-17: "any way to load photos faster too?").

This writes a <link rel="preload" as="image" media="(max-width:768px)"> line into the <head> naming
exactly the file the hero-tiers phone rule asks for, so a phone starts the request while the HTML is
still being read. It never invents a file: the URL comes from the page's own tiers. Wider screens are
left alone (see preload_lines).

    python tools/hero_preload.py            # dry run: what would change, and pages it can't read
    python tools/hero_preload.py --apply    # write it
    python tools/hero_preload.py --check    # exit 1 if any page's preload is missing or stale

Idempotent: the line carries data-hero-preload and are rebuilt from the tiers on every run, so a
new cover (hero picker, editor Covers) is followed by running this again (retire_field_notes.py
runs it at launch; lint_site.py reports drift).
"""
import argparse
import glob
import os
import re
import sys
from urllib.parse import quote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP = ("Drafts/", ".tmp/", ".git/", "archive/", "tools/", "workflows/", "_content/", "assets/", "node_modules/")

TIERS_RE = re.compile(r'<style id="hero-tiers">(.*?)</style>', re.S)
OLD_RE = re.compile(r'[ \t]*<link\b[^>]*\bdata-hero-preload\b[^>]*>(?:\r?\n)?')
IMGSET_RE = re.compile(r'image-set\((.*?)\)\s*(?:!important)?\s*;', re.S)
ENTRY_RE = re.compile(r"""url\(\s*['"]?([^'")]+?)['"]?\s*\)\s*(\d+(?:\.\d+)?x)?\s*(?:type\(\s*['"]([^'"]+)['"]\s*\))?""")
PHONE_RE = re.compile(r'@media\s*\(\s*max-width\s*:\s*(\d+)px\s*\)\s*\{')


def _url(u):
    """the URL as the browser will request it: spaces and non-ASCII percent-encoded, what is already
    encoded left alone (imagesrcset splits on whitespace, so a raw space would break it)"""
    return quote(u, safe="/:@!$&'()*+,;=-._~%")


def _pick(body):
    """the candidates of one image-set(): WebP when it offers WebP (every current browser takes it),
    else the rest; [(url, '1x'|'2x'|None)]"""
    ents = [(u.strip(), x, (t or "").lower()) for u, x, t in ENTRY_RE.findall(body)]
    webp = [e for e in ents if e[2] == "image/webp" or (not e[2] and e[0].lower().endswith(".webp"))]
    use = webp or ents
    return [(u, x or None) for u, x, _ in use], ("image/webp" if webp else "")


def _depth_ranges(css):
    """[(start, end)] of each @media (max-width:N) block's body, by brace matching"""
    out = []
    for m in PHONE_RE.finditer(css):
        i, depth = m.end(), 1
        while i < len(css) and depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        out.append((m.end(), i, int(m.group(1))))
    return out


def tiers(html):
    """(wide, phone, phone_max) from the page's hero-tiers, each (candidates, type) or None; None when
    the page has no tiers block"""
    m = TIERS_RE.search(html)
    if not m:
        return None
    # the @supports test names a dummy image-set(url("a.webp")); drop the condition, keep the block
    css = re.sub(r'@supports\s*\((?:[^(){}]|\((?:[^(){}]|\([^(){}]*\))*\))*\)\s*\{', '@supports {', m.group(1))
    phones = _depth_ranges(css)
    wide = phone = None
    pmax = 768
    for s in IMGSET_RE.finditer(css):
        # only the banner's own rule: the selector just before this declaration names the hero
        sel = css[:s.start()].rsplit("}", 1)[-1].rsplit("{", 1)[0]
        if "hero" not in sel and "banner" not in sel:
            continue
        inside = [r for r in phones if r[0] <= s.start() < r[1]]
        cand = _pick(s.group(1))
        if not cand[0]:
            continue
        if inside:
            if phone is None:
                phone, pmax = cand, inside[0][2]
        elif wide is None:
            wide = cand
    return wide, phone, pmax


def _link(cands, typ, media):
    attrs = ['rel="preload"', 'as="image"', 'fetchpriority="high"', 'data-hero-preload']
    if media:
        attrs.append('media="%s"' % media)
    if typ:
        attrs.append('type="%s"' % typ)
    attrs.append('href="%s"' % _url(cands[0][0]))         # the 1x, and what a browser without imagesrcset takes
    if len(cands) > 1 and all(x for _, x in cands):
        attrs.append('imagesrcset="%s"' % ", ".join("%s %s" % (_url(u), x) for u, x in cands))
    return "<link %s>" % " ".join(attrs)


def preload_lines(html):
    """Phones only. A phone takes one file from the tiers' max-width rule, the same on every page. Wider
    windows take theirs from window-width bands (bg-fit) or a 1x/2x pair whose pick depends on the
    screen, so a desktop preload could name a file the banner then doesn't use (a second download);
    desktops are also the visitors with fast connections, where the wait was short anyway."""
    t = tiers(html)
    if not t or not t[1]:
        return None
    _, phone, pmax = t
    return [_link(*phone, "(max-width:%dpx)" % pmax)]


def apply(html):
    """the page with its preload lines rebuilt (unchanged when it has no hero tiers); (html, lines)"""
    lines = preload_lines(html)
    clean = OLD_RE.sub("", html)
    if not lines:
        return clean, None
    nl = "\r\n" if "\r\n" in clean[:2000] else "\n"
    block = "".join("  %s%s" % (ln, nl) for ln in lines)
    # as early as possible: right after the viewport meta (charset and viewport stay first), else
    # before the first stylesheet, else at the top of <head>
    m = re.search(r'<meta\b[^>]*name="viewport"[^>]*>(?:\r?\n)?', clean)
    if m:
        at = m.end()
        if clean[at - 1] != "\n":
            block = nl + block
        return clean[:at] + block + clean[at:], lines
    m = re.search(r'[ \t]*<link\b[^>]*rel="stylesheet"', clean)
    if m:
        return clean[:m.start()] + block + clean[m.start():], lines
    m = re.search(r'<head[^>]*>(?:\r?\n)?', clean)
    if not m:
        return clean, None
    return clean[:m.end()] + block + clean[m.end():], lines


def pages(root):
    for p in sorted(glob.glob(os.path.join(root, "**", "*.html"), recursive=True)):
        r = os.path.relpath(p, root).replace("\\", "/")
        if r.startswith(SKIP) or "/" not in r:
            continue
        yield p, r


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("files", nargs="*", help="only these pages (paths relative to the root)")
    a = ap.parse_args(argv)
    todo = [(os.path.join(a.root, f), f) for f in a.files] if a.files else list(pages(a.root))
    changed, stale, n = [], [], 0
    for p, r in todo:
        html = open(p, encoding="utf-8", newline="").read()      # keep the page's own line endings
        if 'id="hero-tiers"' not in html and "data-hero-preload" not in html:
            continue
        new, lines = apply(html)
        n += 1
        if lines is None and "image-set(" in (TIERS_RE.search(html) or [""])[0] and "max-width" in html:
            print("  ? %s: hero-tiers it can't read, left as it is" % r)
            continue
        if new != html:
            changed.append(r)
            if a.apply:
                with open(p, "w", encoding="utf-8", newline="") as f:
                    f.write(new)
    verb = "updated" if a.apply else ("stale or missing" if a.check else "would update")
    print("hero_preload: %d page(s) with a banner, %d %s" % (n, len(changed), verb))
    for r in changed:
        print("  " + r)
    return 1 if (a.check and changed) else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Size every body photo's files to where the page actually shows it.

Kevin, 2026-09-30: "these two photos look blurry on the yerevan page" (the view from the Cascade
and the abandoned plane). Two causes, both fixed here:

  * the files were too small. tools/gen_image_tiers.py anchors a photo's 3x file on its existing
    desktop web copy, which was cut for a pair (600 px) or a 576 px column, so a photo shown 686 px
    wide, or a portrait photo filling a 3:2 landscape frame, had nothing sharp to serve: 771 px of
    plane from a 600 px file.
  * `sizes` was a guess. tools/tier_srcsets.py read a portrait photo as a pair photo (283 px) even
    in a full-width landscape frame, so the browser picked a file for a slot half the width.

So this measures instead of guessing. Each page is rendered at 1440 px and at 393 px (a phone);
for every body <picture> the rendered frame gives the width the photo must cover (with object-fit:
cover a photo is drawn at max(frame width, frame height x its aspect)). The 1x/2x/3x files are cut
again from the ARCHIVAL ORIGINAL at those widths (never past its own width; ICC carried through, as
CLAUDE.md requires: these are Display P3), JPEG + WebP, under the same names, and the <picture>
gets the real widths and a `sizes` that says how wide it is drawn: px on a monitor, vw on a phone.
A photo used on several pages is cut for the widest place it appears.

The desktop files are NOT cut at exactly 1x/2x/3x the drawn width (Kevin, 2026-09-30, on his 1x
monitor: "these photos look noticeably worse than before"). Chrome shrinks a photo by halving it
first (a mipmap) and resampling the rest of the way bilinearly, so a file at exactly 1x or exactly
2x the drawn width ends up resampled by a fraction of a pixel, the softest result there is: on
Yerevan's pairs that cost a third of the fine detail against the old 600 px files. Measured in
Chrome (.tmp/tier_sweep.py), detail climbs from 1.0x to a peak near 1.9x and falls off a cliff at
2.0x. So the desktop tiers are 1.85x / 2.8x / 3.7x the drawn width: a 1x monitor gets 1.85x,
1.25x gets 1.5x, a 2x Retina screen 1.4x, and no common screen lands on 1.0x or 2.0x. The names
still say which screen each file is for. The phone tier stays 1x/2x/3x (bytes matter there,
and at 3x density a fraction of a device pixel does not show).

A photo whose files are all there, at the widths needed, and newer than its original is not cut
again (2026-10-16: every run re-cut every photo of the page, most of the minutes a compress took);
an original rewritten since (an Edit re-bakes it) is newer, so its photo is cut again. --force
cuts everything.

Needs the photo server (http://127.0.0.1:5003) for /site/.

    python tools/fit_image_tiers.py "Drafts/.Full Articles/armenia/yerevan.html" [...] [--dry-run] [--only=TEXT ...] [--force]
"""
import io
import math
import re
import sys
from pathlib import Path
from urllib.parse import quote, unquote

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import gen_image_tiers as git          # original_for, save, WEB
from tier_srcsets import enc, srcset, PICTURE, IMG

SITE = "http://127.0.0.1:5003/site/"
PHONE_MAX = 430                        # the widest phone the vw sizes are cut for (iPhone Pro Max)
DESK_MULT = (1.85, 2.8, 3.7)           # x the drawn width, for 1x/2x/3x screens: never on 1.0 or 2.0 (see above)
PHONE_MULT = (1, 2, 3)
MEASURE = """() => [...document.querySelectorAll('picture')].map(p => {
  const img = p.querySelector('img'); const r = img.getBoundingClientRect();
  return { src: img.getAttribute('src') || '', w: r.width, h: r.height, hero: !!p.closest('section'),
           shown: r.width > 0 && r.height > 0 && getComputedStyle(img).visibility !== 'hidden' };
})"""


def measure(rels):
    """{page: {width: [{src, w, h, hero, shown}, ...]}} in document order"""
    # 2026-12-12 (Tunis): the browser was closed under this run once ("Browser logs ... <gracefully close end>"), the
    # compress queue counted the page done, and twelve photos kept small files under srcsets that claimed the fitted
    # widths. A crashed browser is now launched again once, and a slow file (a font, a map) no longer stops the measuring:
    # every photo's box is reserved by its CSS and width/height, so the layout is final before the last file arrives.
    from playwright.sync_api import sync_playwright
    out = {}
    with sync_playwright() as p:
        for attempt in (1, 2):
            b = p.chromium.launch()
            try:
                for rel in rels:
                    if len(out.get(rel, {})) == 2:
                        continue
                    out[rel] = {}
                    for vw, vh in ((1440, 900), (393, 852)):
                        pg = b.new_page(viewport={"width": vw, "height": vh})
                        pg.goto(SITE + quote(rel), wait_until="domcontentloaded", timeout=60000)
                        try:
                            pg.wait_for_load_state("load", timeout=60000)
                        except Exception:
                            print("  (%s at %d px: still loading after 60 s; measured anyway)" % (rel, vw))
                        pg.wait_for_timeout(500)
                        out[rel][vw] = pg.evaluate(MEASURE)
                        pg.close()
                break
            except Exception as e:
                if attempt == 2:
                    raise
                print("  the browser failed (%s); once more with a new one" % str(e).splitlines()[0][:160])
            finally:
                try:
                    b.close()
                except Exception:
                    pass
    return out


def base_of(src):
    """the page-relative base path of a body photo's files: .../X-mob-2x.jpg -> .../X"""
    m = re.match(r"(.*?)(?:-mob-[123]x|-mob|-[123]x)?\.(?:jpg|jpeg|webp)$", unquote(src), re.I)
    return m.group(1) if m and "/Images/web/" in unquote(src) else None


def widths(need, orig_w, mult=PHONE_MULT):
    """the files for 1x/2x/3x screens for a photo drawn `need` px wide, never past the original, no duplicates"""
    base = int(math.ceil(need / 10.0) * 10)
    out = []
    for k in mult:
        w = min(int(round(base * k)), orig_w)
        if not out or w > out[-1]:
            out.append(w)
    return out


def cut(orig, web_base, desk, mob, dry):
    """write web_base-1x/2x/3x and -mob-1x/2x/3x (.jpg + .webp) at those widths; returns {name: width}"""
    src = ImageOps.exif_transpose(Image.open(orig))
    icc = src.info.get("icc_profile")              # grab BEFORE convert(): Display P3
    rgb = src.convert("RGB")
    made = {}
    for tag, ws in (("", desk), ("-mob", mob)):
        for i, w in enumerate(ws):
            h = round(rgb.height * w / rgb.width)
            im = rgb if w == rgb.width else rgb.resize((w, h), Image.LANCZOS)
            for ext in (".jpg", ".webp"):
                dest = Path(str(web_base) + "%s-%dx%s" % (tag, i + 1, ext))
                git.save(im, dest, icc, dry)
            made["%s-%dx" % (tag, i + 1)] = w
    return made


def existing_widths(orig, web_base, tag, n):
    """the widths of this photo's cut files for one tier set (desktop "" or phone "-mob"), when all n exist, are
    non-empty, newer than the original and ascending; else None"""
    try:
        o_mt = Path(orig).stat().st_mtime
    except OSError:
        return None
    out = []
    for i in range(n):
        ws = set()
        for ext in (".jpg", ".webp"):
            f = Path(str(web_base) + "%s-%dx%s" % (tag, i + 1, ext))
            try:
                st = f.stat()
                if st.st_size == 0 or st.st_mtime < o_mt:
                    return None
                with Image.open(f) as im:
                    ws.add(im.size[0])
            except OSError:
                return None
        if len(ws) != 1:
            return None
        out.append(ws.pop())
    return out if out == sorted(out) and len(set(out)) == len(out) else None


def current(orig, web_base, desk, mob):
    """True when every file of this photo is already cut at these widths, after its original was last written,
    and none is empty (a cut stopped halfway leaves a 0-byte file)"""
    try:
        o_mt = Path(orig).stat().st_mtime
    except OSError:
        return False
    for tag, ws in (("", desk), ("-mob", mob)):
        for i, w in enumerate(ws):
            for ext in (".jpg", ".webp"):
                f = Path(str(web_base) + "%s-%dx%s" % (tag, i + 1, ext))
                try:
                    st = f.stat()
                    if st.st_size == 0 or st.st_mtime < o_mt:
                        return False
                    with Image.open(f) as im:
                        if im.size[0] != w:
                            return False
                except OSError:
                    return False
    return True


def run(rels, dry=False, only=(), force=False):
    data = measure(rels)
    need = {}                                       # web base (repo path) -> [[desk px per place], phone px at 393, orig, orig width]
    seen = {}                                       # (page, index) -> (web base, desk px here, phone px here)
    for rel, res in data.items():
        page_dir = (ROOT / rel).parent
        for i, d in enumerate(res[1440]):
            m = res[393][i] if i < len(res[393]) else None
            if d["hero"] or not d["shown"]:
                continue
            b = base_of(d["src"])
            if not b:
                continue
            web_base = (page_dir / b).resolve()
            orig = git.original_for(web_base)
            if not orig:
                print("  no original for", web_base.relative_to(ROOT))
                continue
            with Image.open(orig) as im:
                ow, oh = ImageOps.exif_transpose(im).size
            ar = ow / oh
            # cover: drawn at the wider of the two. NOT the cell width: a 3:4 photo in a 283 x 425 pair cell is
            # drawn 318.7 px wide and cropped, so its 592 px file is 1.86x (the peak), though 2.09x the cell.
            # Re-tested 2026-11-21 (.tmp/pairs2): cutting pairs at 1.85x the CELL (536 px) was softer on all 16
            # pilot photos (-2 to -5% detail at 1x), as on 2026-11-08. Do not "fix" this to the cell width.
            nd = max(d["w"], d["h"] * ar)
            nm = max(m["w"], m["h"] * ar) if m and m["shown"] else nd * 393 / 1440
            k = str(web_base)
            if only and not any(o.replace("\\", "/").lower() in k.replace("\\", "/").lower() for o in only):
                continue
            cur = need.get(k)
            need[k] = [(cur[0] if cur else []) + [nd], max(nm, cur[1]) if cur else nm, orig, ow]
            seen[(rel, i)] = (k, nd, nm)
    tiers = {}
    for k, (nds, nm, orig, ow) in need.items():
        # one set of files serves every place the photo appears. Cut for the narrowest place when the
        # places are within 1.42x of each other (then every page lands between 1.3x and 1.85x); cut
        # for the widest when they differ more (the narrow page then picks a larger tier). Cutting
        # for the widest always put the narrower page past the 2x cliff (Tacos Shalpa: 319 and 276).
        lo, hi = min(nds), max(nds)
        nd = lo if hi <= 1.42 * lo else hi
        desk = widths(nd, ow, DESK_MULT)            # an original too small for these is served as it is (cutting it smaller only loses pixels)
        mob = widths(nm * PHONE_MAX / 393, ow)
        # One set of files serves every page the photo is on. A page fitted on its own must never cut the files
        # NARROWER than they are: another page that draws the photo wider still declares the old widths, and
        # was left serving a 592 px file in a 576 px slot (stress test 2026-10-23). Wider existing files are kept
        # and declared as they are; --force recuts regardless.
        if not force:
            for tag, ws in (("", desk), ("-mob", mob)):
                have = existing_widths(orig, Path(k), tag, len(ws))
                if have and have[0] > ws[0]:
                    if tag: mob = have
                    else: desk = have
        tiers[k] = (desk, mob, nd, nm)
        if not (force or only) and current(orig, Path(k), desk, mob):     # --only asks for those photos to be cut
            print("  %-60s desk %s  phone %s  (already cut)" % (Path(k).relative_to(ROOT / "Images" / "web"), desk, mob))
            continue
        made = cut(orig, Path(k), desk, mob, dry)
        print("  %-60s desk %s  phone %s" % (Path(k).relative_to(ROOT / "Images" / "web"), desk, mob))
    # the markup: real widths, and sizes as drawn
    for rel in rels:
        p = ROOT / rel
        raw = io.open(p, encoding="utf-8", newline="").read()
        stamp = p.stat().st_mtime_ns
        page_dir = p.parent
        blocks = list(PICTURE.finditer(raw))
        s, pos, out = raw, 0, []
        for i, m in enumerate(blocks):
            hit = seen.get((rel, i))
            if not hit or hit[0] not in tiers:
                continue
            k, nd, nm = hit                            # sizes say how wide THIS page draws it
            desk, mob, _, _ = tiers[k]
            b = base_of(re.search(r'<img\b[^>]*\bsrc="([^"]+)"', m.group(0)).group(1))
            names = lambda tag, n: [b + "%s-%dx" % (tag, j + 1) for j in range(n)]
            d_set = lambda ext: srcset([(enc(u + ext), w) for u, w in zip(names("", len(desk)), desk)])
            m_set = lambda ext: srcset([(enc(u + ext), w) for u, w in zip(names("-mob", len(mob)), mob)])
            S, M = "%dpx" % round(nd), "%dvw" % min(100, round(nm / 393 * 100))
            tag = IMG.search(m.group(0)).group(0)
            keep = re.sub(r'\s(?:src|srcset|sizes)="[^"]*"', "", tag[4:-1].rstrip("/")).strip()
            fallback = names("-mob", len(mob))[min(1, len(mob) - 1)] + ".jpg"
            new = ('<picture><source type="image/webp" media="(min-width:769px)" srcset="%s" sizes="%s">'
                   '<source media="(min-width:769px)" srcset="%s" sizes="%s">'
                   '<source type="image/webp" srcset="%s" sizes="%s">'
                   '<img src="%s" %s srcset="%s" sizes="%s"></picture>'
                   % (d_set(".webp"), S, d_set(".jpg"), S, m_set(".webp"), M, enc(fallback), keep, m_set(".jpg"), M))
            out.append(raw[pos:m.start()])
            out.append(new)
            pos = m.end()
        out.append(raw[pos:])
        s = "".join(out)
        if s != raw and not dry:
            if p.stat().st_mtime_ns != stamp:        # saved while the tiers were cut: a write now would drop that save
                print("! %s changed while this ran; its srcsets were not rewritten (queue it again)" % rel)
                sys.exit(3)
            io.open(p, "w", encoding="utf-8", newline="").write(s)
        print("%s%s: %d picture(s) sized" % ("[dry] " if dry else "", rel, sum(1 for (r, _) in seen if r == rel)))


def main():
    rels = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not rels:
        print(__doc__)
        return 2
    # --only=TEXT (repeatable): recut only the photos whose web path contains TEXT; the rest are left alone
    only = [a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--only=")]
    dry = "--dry-run" in sys.argv
    run(rels, dry=dry, only=only, force="--force" in sys.argv)
    if dry:
        return 0
    bad = mismatched(rels)
    for page, name, claim, real in bad[:20]:
        print("  ! %s: %s says %dw, the file is %s" % (page, name, claim, real))
    if bad:
        print("! %d srcset file(s) missing or narrower than they claim" % len(bad))
        return 1
    return 0


def mismatched(rels):
    """every srcset entry of these pages whose file is missing or NARROWER than it claims: [(page, file, claimed, real)].
    A photo served at 200 px under a 592w label looks soft and nothing else notices (Tunis, 2026-12-12). A file WIDER than
    its label is left out: a photo on two pages is cut for the one that draws it bigger (774 of those on 2026-12-12), which
    costs bytes, not sharpness."""
    out = []
    for rel in rels:
        page = ROOT / rel
        try:
            html = page.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        seen = set()
        for ss in re.findall(r'srcset="([^"]+)"', html):
            for part in ss.split(","):
                bits = part.strip().rsplit(" ", 1)
                if len(bits) != 2 or not bits[1].endswith("w") or not bits[1][:-1].isdigit():
                    continue
                url, claim = bits[0], int(bits[1][:-1])
                if "/Images/web/" not in "/" + unquote(url).lstrip("./") and "Images/web/" not in unquote(url):
                    continue
                if "city-maps/" in url or url in seen:
                    continue
                seen.add(url)
                f = (page.parent / unquote(url)).resolve()
                try:
                    with Image.open(f) as im:
                        real = im.size[0]
                except OSError:
                    out.append((rel, f.name, claim, "missing"))
                    continue
                if real < claim - 3:
                    out.append((rel, f.name, claim, real))
    return out


if __name__ == "__main__":
    sys.exit(main())

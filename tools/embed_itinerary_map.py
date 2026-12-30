#!/usr/bin/env python3
"""Embed (or re-embed) an itinerary map SVG into an article page.

Automates the repetitive embed steps so map iteration stays token-cheap:
  - reads the built SVG from .tmp/previews/<slug>-map.svg
  - makes the <svg> responsive (width:100%)
  - computes the FONT-CONSISTENT embed width = round(K * viewBox_width),
    K = 720/946 (the El Salvador standard) so text renders the same px on
    every map regardless of country shape  (see feedback_itinerary_map_protocol)
  - ensures the page loads Montserrat (the SVG's font)
  - REPLACES the existing <figure class="itinerary-map"> in place if present
    (the common re-embed case during label tuning), else INSERTS a titled
    figure after --after "anchor text"

Typical use:
  # build + visually QA first:
  python tools/itinerary_map.py tools/itinerary_maps/argentina.json --shot
  # first embed (needs an anchor to insert after):
  python tools/embed_itinerary_map.py argentina argentina/field-notes.html \\
      --after "to fully explore the Patagonia region.</p>"
  # any later tweak (rebuild, then just re-run; it replaces in place):
  python tools/embed_itinerary_map.py argentina argentina/field-notes.html
"""
import argparse, json, pathlib, re, sys

K = 720 / 946           # Font-size standard: px per SVG unit (El Salvador 720/946 =
                        # Egypt 451/592). Base embed width = K*vw.
MAX_VH = 531            # Egypt's viewBox height = the max rendered height (~404px).
                        # A taller map is embedded NARROWER so its height caps at
                        # Egypt's. The builder (itinerary_map.render) pre-scales that
                        # map's annotations by vh/MAX_VH, so this width cap leaves the
                        # TEXT at Egypt's px size — only the country outline shrinks.
                        # Net: every map = same font size AND height <= Egypt.
TITLE = "Suggested Route Overview"
FIG_STYLE = "margin:0 auto 2.25rem;max-width:{w}px;border-radius:4px;overflow:hidden"
TITLE_STYLE = "text-align:center;max-width:{w}px;margin:1.75rem auto .5rem"
MONT = "&amp;family=Montserrat:wght@400;500;600;700"


def load_svg(slug):
    p = pathlib.Path(".tmp/previews") / f"{slug}-map.svg"
    if not p.exists():
        sys.exit(f"! {p} not found — build it first: "
                 f"python tools/itinerary_map.py tools/itinerary_maps/{slug}.json --shot")
    svg = p.read_text(encoding="utf-8").strip()
    if 'style="width:100%' not in svg:
        svg = re.sub(r"<svg ", '<svg style="width:100%;height:auto;display:block" ', svg, count=1)
    m = re.search(r'viewBox="[\d.\-]+ [\d.\-]+ ([\d.]+) ([\d.]+)"', svg)
    if not m:
        sys.exit("! could not parse viewBox from SVG")
    return svg, float(m.group(1)), float(m.group(2))


def ensure_montserrat(html):
    if "family=Montserrat" in html:
        return html, False
    if "&amp;display=swap" in html:
        return html.replace("&amp;display=swap", MONT + "&amp;display=swap", 1), True
    # no Google Fonts link at all: the page takes its faces from the site stylesheets
    # (fonts.css / styles.css @font-face), so there is nothing to extend and nothing to add
    print("  (no Google Fonts link on this page; Montserrat left to the stylesheets)")
    return html, False


def html_text(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("target", help="article html path")
    ap.add_argument("--after", help="insert the figure right after this substring (first embed only)")
    ap.add_argument("--title", default=None,
                    help='map caption; else the config\'s "title", else "%s"' % TITLE)
    ap.add_argument("--no-title", action="store_true")
    ap.add_argument("--width", type=int, help="override the computed embed width (px)")
    args = ap.parse_args()

    svg, vw, vh = load_svg(args.slug)
    # height-capped width; the builder already scaled a tall map's annotations so
    # the text still lands at Egypt's px size after this cap
    w = args.width or round(K * vw * min(1.0, MAX_VH / vh))
    # a config with a "mobile" build (tools/itinerary_map.py) embeds both SVGs in the one figure: the desktop
    # one above 700 px, the phone one at and below it (the city maps' breakpoint, so a page's maps switch
    # together); "embed_width" fixes the figure's width (the boat-tour map takes the city maps' 760 px)
    cpath = pathlib.Path("tools/itinerary_maps") / f"{args.slug}.json"
    cfg = json.load(open(cpath, encoding="utf-8")) if cpath.exists() else {}
    # the caption: --title, else the config's "title" (France 2026-12-30: "Where I Went", the map is not one
    # route), else the default. Only an explicit one rewrites the caption of an already-embedded map, so a
    # plain re-embed of any other map leaves its title as it is.
    title_explicit = bool(args.title or cfg.get("title"))
    args.title = html_text(args.title or cfg.get("title") or TITLE)
    if cfg.get("embed_width") and not args.width:
        w = cfg["embed_width"]
    if cfg.get("mobile"):
        msvg, _, _ = load_svg(args.slug + "-mob")
        sel = f'figure[data-map="{args.slug}"]'
        svg = (f'<style>{sel} .imap-mob{{display:none !important}}@media (max-width:700px){{{sel} .imap-desk'
               f'{{display:none !important}}{sel} .imap-mob{{display:block !important}}}}</style>'
               + svg.replace("<svg ", '<svg class="imap-desk" ', 1)
               + msvg.replace("<svg ", '<svg class="imap-mob" ', 1))
    p = pathlib.Path(args.target)
    # newline="" both ways: the default turned an LF article into CRLF on Windows at every re-embed
    with open(p, encoding="utf-8", newline="") as fh:
        html = fh.read()
    html, mont_added = ensure_montserrat(html)

    # a page can carry several route maps (Ohrid: bus routes + the boat tour, 2026-11-02), so each figure
    # names its config in data-map. Re-embed THIS map's figure; a figure with no data-map (embedded before
    # the tag existed) is taken only when there is no --after, i.e. the old one-map-per-page re-embed.
    existing = re.search(r'<figure class="itinerary-map" data-map="%s"[^>]*>' % re.escape(args.slug), html)
    if not existing and not args.after:
        existing = re.search(r'<figure class="itinerary-map"(?![^>]*data-map=)[^>]*>', html)
    if existing:
        start = existing.start()
        end = html.index("</figure>", existing.end()) + len("</figure>")
        # widen the region back to a preceding fn-sub-hd title, if adjacent
        head = html[:start]
        tdiv = list(re.finditer(r'<div class="fn-sub-hd"[^>]*>[^<]*</div>\s*$', head))
        region_start = tdiv[-1].start() if tdiv else start
        region = html[region_start:end]
        new_fig = re.sub(r'(<figure class="itinerary-map"[^>]*>).*?(</figure>)',
                         lambda mo: mo.group(1) + svg + mo.group(2), region, count=1, flags=re.S)
        # only the figure's own style: a two-build figure carries a max-width media query inside it
        new_fig = re.sub(r'(<figure class="itinerary-map"[^>]*?)max-width:\d+px',
                         lambda mo: mo.group(1) + f"max-width:{w}px", new_fig, count=1)
        if "data-map=" not in new_fig[:new_fig.index(">", new_fig.index('<figure class="itinerary-map"'))]:
            new_fig = new_fig.replace('<figure class="itinerary-map"',
                                      f'<figure class="itinerary-map" data-map="{args.slug}"', 1)
        if title_explicit and not args.no_title:
            if tdiv:
                # an old embed titled with .fn-sub-hd (the accent bar down its left edge): becomes the
                # centered .rm-h caption inside a .route-map block, as a first embed makes it
                ls = html.rfind("\n", 0, region_start) + 1
                ind = html[ls:region_start] if not html[ls:region_start].strip() else "    "
                fig = new_fig[new_fig.index('<figure class="itinerary-map"'):]
                new_fig = (f'<div class="route-map">\n{ind}  <div class="serif rm-h">{args.title}</div>\n'
                           f'{ind}  {fig}\n{ind}</div>')
            else:
                cap = list(re.finditer(r'(<div class="serif rm-h">)[^<]*(</div>\s*)$', head))
                if cap:
                    c0 = cap[-1]
                    head = head[:c0.start()] + c0.group(1) + args.title + c0.group(2)
                    html = head + html[start:]
                    end += len(head) - start
                    region_start = start = len(head)
        html = html[:region_start] + new_fig + html[end:]
        action = "replaced"
    elif args.after:
        if html.count(args.after) != 1:
            sys.exit(f"! --after anchor must occur exactly once (found {html.count(args.after)})")
        # the caption is .rm-h, the centered serif every route map uses; .fn-sub-hd is a section sub-head and
        # draws the accent bar down its left edge (Kevin, 2026-10-20: "the title shouldn't have the green bar")
        title = "" if args.no_title else f'\n    <div class="serif rm-h">{args.title}</div>'
        fig = ('\n  <div class="route-map">' + title +
               f'\n    <figure class="itinerary-map" data-map="{args.slug}" style="{FIG_STYLE.format(w=w)}">{svg}</figure>\n  </div>')
        html = html.replace(args.after, args.after + fig, 1)
        action = "inserted"
    else:
        # auto: insert in the General section, before its first <ul> or fn-sub-hd
        g = re.search(r'<div class="fn-section" id="general">', html)
        if not g:
            sys.exit("! no General section — pass --after to insert manually")
        gstart = g.end()
        gm = re.search(r'<div class="fn-section"', html[gstart:])
        gend = gstart + gm.start() if gm else len(html)
        seg = html[gstart:gend]
        cands = [m.start() for m in (re.search(r'<ul>', seg),
                                     re.search(r'<div class="fn-sub-hd"', seg)) if m]
        if not cands:
            sys.exit("! could not find an insertion point in General — pass --after")
        ins = gstart + min(cands)
        ls = html.rfind("\n", 0, ins) + 1
        indent = html[ls:ins]
        title = "" if args.no_title else f'{indent}  <div class="serif rm-h">{args.title}</div>\n'
        block = (f'{indent}<div class="route-map">\n' + title +
                 f'{indent}  <figure class="itinerary-map" data-map="{args.slug}" style="{FIG_STYLE.format(w=w)}">{svg}</figure>\n'
                 f'{indent}</div>\n')
        html = html[:ls] + block + html[ls:]
        action = "auto-inserted"

    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write(html)
    print(f"{action}: {args.target}  vw={vw:.0f} vh={vh:.0f}  max-width={w}px  "
          f"height~{round(w*vh/vw)}px  montserrat={'added' if mont_added else 'ok'}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
publish_country.py — move a field-notes country from Drafts/ to the live site
and wire it in everywhere. Formalizes the manual protocol (first used for Tanzania).

Does, in order:
  1. Move Drafts/Upcoming|Field Notes/<slug>/field-notes.html -> <slug>/field-notes.html (fix ../../../ -> ../)
  2. Regenerate the grouped Field Notes nav dropdown on every page (grouped by continent)
  3. Insert the index.html flag-card (alphabetical)
  4. Insert the destinations.html grid card (data-continent) + fieldNotesMap entry
  5. Compress the thumbnail -> Images/web/dest-cards/<slug>.jpg (portrait 600x900, q85, keep ICC)
  6. Remove the empty Drafts/<folder>/<slug>/ folder
  7. Rebuild search-index.js so the new country/text is searchable (also adds the
     search.js script tag to the moved page, which drafts lack)
  8. SEO metadata — keyword <title>/og:title, "<Country> Travel Guide" H1, trimmed
     description, rel=canonical, og:type article, Article datePublished/dateModified.
     This is NOT optional and NOT a follow-up: Belgium and Germany both went live with
     the old "X - Field Notes" title and no canonical because it used to be a separate
     manual step. The run ends by asserting canonical + og:type + dates are present and
     says so in the log.
  8b. "Last updated ... · Contains affiliate links" footnote before Explore More + the date under the
     hero description (tools/updated_line.py --apply), before step 9 and again after the SEO dates.
  9. Affiliate links (optional, OFF): tools/affiliate_links.py on the new page. It only writes when .env
     has the program IDs AND AFFILIATE_LINKS=on; until then the log shows its dry-run line.
  10. Currency converter: tools/currency_widget.py --refresh-rates --apply --live-only (today's rates on every
     live itinerary; keeps the saved rates when there is no network). PUBLISH_NO_RATES=1 in the environment
     skips --refresh-rates (the cloud box: the twin's monthly Action owns the rates).

Usage:
  python tools/publish_country.py <slug> --name "Name" --iso2 xx --continent europe \
        [--thumb "Images/dest-cards/Name_1.JPG"] [--pos "50% 50%"] [--dry-run]

The destinations card (step 5, and its background-position in step 4) is Kevin's Covers card pick when he made one
(thumb_picks.json, the draft's entry: its photo and positions.card), unless --thumb or --pos says otherwise: the pick's
original when it is on this disk (framed as Covers framed it), else the web card copy Covers cut from it
(Images/web/<Country>/card-<slug>.jpg, which the cloud box reads from R2). No pick: Images/dest-cards/<Name>_1.JPG as before.
(Kevin, 2027-01-02: a launch from the cloud editor ignored his card pick and logged "thumbnail source not found".)

Always run tools/lint_site.py and a screenshot afterward. Do NOT push until Kevin reviews.
"""
import os, re, glob, sys, shutil, argparse
import thumb_lock  # preserve hand-edited dest-card thumbnails across runs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def rel(p): return os.path.relpath(p, ROOT).replace("\\", "/")
def read(p): return open(p, encoding="utf-8").read()
def write(p, s):
    if not DRY: open(p, "w", encoding="utf-8", newline="").write(s)

def live_pages():
    for p in glob.glob(os.path.join(ROOT, "**", "*.html"), recursive=True):
        r = rel(p)
        # archive/ is the frozen, noindexed pre-redesign site (commit 8a00fbe). Regenerating its
        # nav added links to countries it has no page for (41 broken links on Guatemala).
        if r.startswith(("Drafts/", ".tmp/", ".git/", "archive/")): continue
        yield p, r

def insert_after_alpha(html, item_re, name_grp, new_name, make_line):
    """Insert a new <a>/block alphabetically among existing matches of item_re.
    make_line(indent, prefix) builds the new line. Returns (html, changed)."""
    matches = list(re.finditer(item_re, html, re.M))
    if not matches:
        return html, False
    # is the new item already present?
    for m in matches:
        if m.group(name_grp).strip().lower() == new_name.lower():
            return html, False
    target = None
    for m in matches:
        if m.group(name_grp).strip().lower() > new_name.lower():
            target = m; before = True; break
    if target is None:
        target = matches[-1]; before = False
    indent = re.match(r"[ \t]*", target.group(0).split("\n")[0]).group(0)
    # prefix (../ depth) taken from the target line's href
    pm = re.search(r'href="((?:\.\./)*)', target.group(0)) or re.search(r"location\.href='((?:\.\./)*)", target.group(0))
    prefix = pm.group(1) if pm else ""
    line = make_line(indent, prefix)
    if before:
        # insert at start of the target's line (before its indent)
        pos = target.start()
        # back up to line start
        ls = html.rfind("\n", 0, pos) + 1
        return html[:ls] + line + "\n" + html[ls:], True
    else:
        pos = target.end()
        return html[:pos] + "\n" + line + html[pos:], True

# ---- grouped "Field Notes" nav dropdown, regenerated from destinations.html ----
# The dropdown is identical on every page and changes on every publish, so we rebuild
# it wholesale from a single source of truth rather than inserting into a flat list.
# Countries that have FULL multi-page guides (not just field notes). They're folded into
# their continent group in the merged dropdown and flagged with a green dot. (name, iso2,
# continent, href-to-guide-index). New Zealand's guides are unfinished -> moved to Drafts, omitted.
# The list lives in _content/full_guides.json (2026-12-05): a launch adds to it (retire_field_notes.py),
# and a tool editing its own source could not run in the cloud box. Read and written only through these two.
FULL_GUIDES_FILE = os.path.join(ROOT, "_content", "full_guides.json")


def load_full_guides(path=None):
    """[(name, iso2, continent, href)] in the file's (alphabetical) order"""
    import json
    with open(path or FULL_GUIDES_FILE, encoding="utf-8") as f:
        return [(g["name"], g["iso2"], g["continent"], g["href"]) for g in json.load(f)]


def save_full_guides(guides, path=None):
    """write the list, one guide per line, sorted the way the nav lists them"""
    guides = sorted(guides, key=lambda g: g[0].lower())
    import json
    rows = ["  " + json.dumps(dict(zip(("name", "iso2", "continent", "href"), g)), ensure_ascii=False) for g in guides]
    with open(path or FULL_GUIDES_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write("[\n" + ",\n".join(rows) + "\n]\n")


FULL_GUIDES = load_full_guides()
NAV_SUBCOLS = [["europe", "africa"], ["asia", "americas", "oceania"]]  # left/right; empty groups skipped
CONT_LABEL = {"europe": "Europe", "asia": "Asia", "americas": "Americas",
              "africa": "Africa", "oceania": "Oceania"}
# real continent silhouettes (tools/gen_continent_icons.py), not emoji: emoji read as
# clip-art next to this site's type, and at 13px 🌍/🌎/🌏 are indistinguishable anyway.
# Served as cached SVG files rather than inlined - the paths are ~10KB and the nav is on
# 45 pages, so inlining would add ~400KB of markup site-wide.
CONT_ICON = ["europe", "asia", "americas", "africa", "oceania", "all"]


def _cont_ico(pfx, key):
    return ('<img class="nav-cont-ico" src="%sImages/web/continents/%s.svg" width="13" '
            'height="13" alt="" aria-hidden="true" loading="lazy">' % (pfx, key))
_DARK = 'style="pointer-events:none;cursor:default;white-space:nowrap;color:#1C2821"'
NAV_RE = re.compile(r'<div class="nav-dropdown[ "].*?</div>\s*</li>', re.DOTALL)

def _nav_a(pfx, name, iso2, href, full=False):
    dot = '<span class="nav-fulldot" title="Full guide available"></span>' if full else ''
    return ('<a href="%s%s" class="nav-dropdown-item"><img loading="lazy" '
            'src="%sImages/web/flags/%s.png" width="16" height="12" alt="">'
            '<span class="country-name">%s</span>%s</a>') % (pfx, href, pfx, iso2, name, dot)

def parse_countries(dest_html):
    """{continent: [(name, iso2, slug) alpha]} joined from destinations.html grid + fieldNotesMap."""
    cont_by_slug = {m.group(2): m.group(1) for m in re.finditer(
        r'data-continent="([a-z]+)" onclick="location\.href=\'([a-z-]+)/field-notes\.html\'"', dest_html)}
    by_cont = {}
    for m in re.finditer(r'"([A-Z]{2})": \{ name: "([^"]+)",\s*url: "([a-z-]+)/field-notes\.html"', dest_html):
        c = cont_by_slug.get(m.group(3))
        if c:
            by_cont.setdefault(c, []).append((m.group(2), m.group(1).lower(), m.group(3)))
    for c in by_cont:
        by_cont[c].sort(key=lambda t: t[0].lower())
    return by_cont

MEGA_COLS = [["europe"], ["africa", "asia", "americas", "oceania"]]   # left / right


def build_nav(pfx, by_cont):
    """The Destinations mega-menu, exactly as the redesign ships it (.megam/.mm-cols).

    Until 2026-09-13 this still emitted the pre-redesign .nav-dropdown-col/.nav-fn-groups
    markup, whose CSS the 2026-09-01 re-theme removed. Publishing Guatemala therefore
    replaced the mega-menu on every page with a single 1,144px column that scrolled.
    This version was verified byte-for-byte against the committed menu on a root page
    and two subpages before it replaced the old one.
    """
    merged = {c: [(n, iso, "%s/field-notes.html" % sl, False) for (n, iso, sl) in lst]
              for c, lst in by_cont.items()}
    for name, iso, cont, href in FULL_GUIDES:
        merged.setdefault(cont, []).append((name, iso, href, True))
    for c in merged:
        merged[c].sort(key=lambda t: t[0].lower())

    def a(n, iso, href, full):
        dot = '<span class="nav-fulldot"></span>' if full else ''
        return ('<a href="%s%s"><img class="fl" src="%sImages/web/flags/%s.png" alt="" width="16" '
                'height="12" loading="lazy"><span>%s</span>%s</a>') % (pfx, href, pfx, iso, n, dot)   # as the committed nav has it

    cols = []
    for col in MEGA_COLS:
        parts = []
        for c in col:
            if merged.get(c):
                parts.append('<div class="mm-h">%s</div>' % CONT_LABEL[c])
                parts += [a(*t) for t in merged[c]]
        if parts:
            cols.append('<div class="mm-col">%s</div>' % "".join(parts))
    head = ('<div class="nav-dropdown nav-dropdown-fn"><div class="megam"><div class="mm-guides">'
            '<div class="mm-head"><span class="mm-head-t">Available guides</span>'
            '<span class="nav-guides-legend"><span class="nav-fulldot"></span>In-depth guide</span></div>'
            '<div class="mm-cols">%s</div></div><div class="mm-side-live">' % "".join(cols))
    # right-hand side: a still of the interactive map (tools/gen_nav_map_preview.py), so
    # opening the menu costs nothing, then the continent jumps
    side = ['          <a href="%sdestinations.html#explore-map" class="nav-map-card">' % pfx,
            '            <span class="nav-map-title">Explore the Interactive Map</span>',
            '            <img src="%sImages/web/nav-map-preview.png" class="nav-map-thumb" width="280" height="150" '
            'loading="lazy" decoding="async" alt="World map of the countries I have traveled to">' % pfx,
            '          </a>',
            '          <span class="nav-dropdown-continent" %s>Explore by Continent</span>' % _DARK]
    side += ['          <a href="%sdestinations.html#%s" class="nav-dropdown-continent">%s%s</a>'
             % (pfx, c, _cont_ico(pfx, c), CONT_LABEL[c])
             for c in ("africa", "americas", "asia", "europe", "oceania")]
    # no icon on All Destinations - it isn't a continent
    side += ['          <a href="%sdestinations.html" class="nav-dropdown-continent nav-all-dest">'
             'All Destinations</a>' % pfx,
             '        </div></div></div>']
    return head + "\n" + "\n".join(side)

def remove_draft(src, dry=False):
    """Delete the published draft file, then its folder only if nothing else is in it. Returns log lines."""
    src_dir = os.path.dirname(src)
    if dry:
        others = [f for f in os.listdir(src_dir) if f != os.path.basename(src)] if os.path.isdir(src_dir) else []
        return ["removed %s%s" % (rel(src), ("; %s/ kept (%d other file(s))" % (rel(src_dir), len(others))) if others
                                  else "; removed %s/ (empty)" % rel(src_dir))]
    if os.path.exists(src):
        os.remove(src)
    try:
        left = os.listdir(src_dir)
    except FileNotFoundError:
        return ["removed %s" % rel(src)]
    if left:
        return ["removed %s; %s/ kept (%d other file(s))" % (rel(src), rel(src_dir), len(left))]
    os.rmdir(src_dir)
    return ["removed %s; removed %s/ (empty)" % (rel(src), rel(src_dir))]


BACKUP = os.path.join(os.path.expanduser("~"), "Backup")     # the album originals (tools/hero_picker.py BACKUP)
DEFAULT_POS = "50% 50%"
POS_RE = re.compile(r"^-?\d+(?:\.\d+)?%\s+-?\d+(?:\.\d+)?%$")


def card_pick(slug, draft_rel, picks_file=None):
    """Kevin's Covers card pick for this field-notes draft -> {"src", "pos", "angle", "flip", "what"} or None.

    The pick is thumb_picks.json's entry for the draft (Drafts/<folder>/<slug>/field-notes.html), or one saved under its
    live address (<slug>/field-notes.html). Its photo, in this order:
      1. the original it names, when this disk has it (the laptop's ~/Backup/<album>/<file>, or site:Images/...), to be
         mirrored and straightened as Covers did (gen_card_variants.frame), since positions.card is a percentage of that frame
      2. the web card copy Covers cut from it, Images/web/<Country>/card-<slug>.jpg (already framed; 1400 px on its short
         edge, far more than the 600x900 card needs). In the cloud box Images/ is R2, so this is the one it finds.
    pos is positions.card: Covers' "Country page card" slot is the same 2:3 portrait as the destinations card."""
    import json
    import draft_paths as dp
    import state_paths as sp
    try:
        f = picks_file or sp.covers_file("thumb_picks.json", default=os.path.join(ROOT, ".tmp", "thumb_picks.json"))
        with open(f, encoding="utf-8-sig") as fh:
            tp = json.load(fh)
    except Exception:
        return None
    if not isinstance(tp, dict):
        return None
    live = "%s/field-notes.html" % slug
    pick = tp.get(draft_rel)
    if not isinstance(pick, dict):
        pick = next((v for k, v in tp.items() if isinstance(v, dict) and dp.live_rel(k) == live), None)
    if not isinstance(pick, dict) or not isinstance(pick.get("path"), str) or not pick["path"]:
        return None
    pos = str((pick.get("positions") or {}).get("card") or "").strip()
    pos = pos if POS_RE.match(pos) else DEFAULT_POS
    path = pick["path"].replace("\\", "/")
    try:
        angle = float(pick.get("angle") or 0)
    except (TypeError, ValueError):
        angle = 0.0
    flip = "".join(c for c in str(pick.get("flip") or "").lower() if c in "hv")

    def under(base, sub):                                  # a path of the pick's, never one that climbs out
        segs = [x for x in sub.split("/") if x not in ("", ".")]
        return os.path.join(base, *segs) if segs and ".." not in segs and not any(":" in x for x in segs) else None
    cands = []
    if path.startswith("site:"):
        cands.append((under(ROOT, path[5:]), "the original"))
    elif path.startswith("web:"):                          # Covers' own stand-in for an original it could not find
        cands.append((under(ROOT, path[4:]), "the web copy Covers showed"))
    elif not path.startswith("/"):
        cands.append((under(BACKUP, path), "the original"))
    folder, cslug = str(pick.get("country") or ""), str(pick.get("slug") or "field-notes")
    if re.match(r"^[^/\\:]+$", folder) and folder not in (".", "..") and re.match(r"^[\w-]+$", cslug):
        cands.append((os.path.join(ROOT, "Images", "web", folder, "card-%s.jpg" % cslug), "the web card copy Covers cut"))
    for src, what in cands:
        if not src or not os.path.isfile(src) or os.path.getsize(src) == 0:   # an empty file is a preview's stand-in
            continue
        framed = what == "the original"
        return {"src": src, "pos": pos, "angle": angle if framed else 0.0, "flip": flip if framed else "", "what": what,
                "photo": path}
    return {"src": None, "pos": pos, "angle": 0.0, "flip": "", "what": "not found", "photo": path}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--name", required=True)
    ap.add_argument("--iso2", required=True)
    ap.add_argument("--continent", required=True, choices=["europe", "americas", "asia", "africa", "oceania"])
    ap.add_argument("--thumb", default=None, help="source image; default Kevin's Covers card pick, else Images/dest-cards/<Name>_1.JPG")
    ap.add_argument("--pos", default=None, help="dest-card background-position; default the Covers card pick's, else 50%% 50%%")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="regenerate even a hand-edited thumbnail")
    ap.add_argument("--skip-generators", action="store_true",
                    help="don't run OG/JSON-LD/sitemap generators + lint afterwards")
    a = ap.parse_args()
    global DRY, FORCE; DRY = a.dry_run; FORCE = a.force
    if not DRY:
        # it cuts the card and search photos and rebuilds Explore More and both sitemaps from the disk: with the photos not
        # here every live page would lose them, part way through a launch (paths.require_images, 2026-12-15)
        import paths as _paths
        _paths.require_images("publish_country.py", ROOT)
    slug, name, iso2, cont = a.slug, a.name, a.iso2.lower(), a.continent
    tag = "[dry-run] " if DRY else ""
    log = []

    import draft_paths as _dp          # Drafts/Upcoming or Drafts/Field Notes (2026-10-24)
    src = os.path.join(ROOT, _dp.locate(slug, "field-notes.html") or os.path.join("Drafts", "Field Notes", slug, "field-notes.html"))
    src_dir = os.path.dirname(src)
    dst = os.path.join(ROOT, slug, "field-notes.html")
    if not os.path.exists(src): sys.exit("ERROR: draft not found: %s" % rel(src))
    # the destinations card's photo and crop: --thumb/--pos, else Kevin's Covers card pick, else the old default
    pick = None if a.thumb else card_pick(slug, rel(src))
    if pick and pick["src"]:
        if a.pos is None:
            a.pos = pick["pos"]
        log.append("card: your Covers card pick %s at %s, from %s (%s)" % (pick["photo"], pick["pos"], rel(pick["src"]) if pick["src"].startswith(ROOT) else pick["src"], pick["what"]))
    elif pick:
        log.append("WARN: your Covers card pick %s is not on this disk and Covers' web card copy is missing: the default thumbnail is used" % pick["photo"])
        pick = None
    if a.pos is None:
        a.pos = DEFAULT_POS
    if os.path.exists(dst) and not DRY: sys.exit("ERROR: live page already exists: %s" % rel(dst))
    # the date steps (sync_guides, the SEO dates, updated_line, the sitemap) read git history: without it they would
    # stop half way through the launch, so stop here, before anything is written (tools/git_history.py, 2026-12-05)
    import git_history
    no_history = git_history.allow_dry_run(ROOT) if DRY else None
    if no_history:
        # a dry run writes nothing, so it goes on without the dates: the cloud editor's box has no history until a real launch
        # clones it (box/box_launch.py), and its Publish dialog enables Publish only after a clean dry run (Kevin, 2027-01-02:
        # the dry run stopped here in the cloud, so Nicaragua could not be published from the cloud editor)
        log.append("WARN: dry run without git history (%s): the dates are not worked out here; the real publish needs the history "
                   "and stops without it (in the cloud editor the launch brings it)" % no_history)
    else:
        git_history.require(ROOT, "publish_country.py")

    # 1. move + fix path depth (+ ensure the site-search script tag, which draft
    #    pages don't have — a subpage loads it from ../)
    # a draft sits three folders down (Drafts/<folder>/<slug>/), a live page one
    html = read(src).replace("../../../", "../")
    assert "../../" not in html
    if "search.js" not in html and "</body>" in html:
        html = html.replace("</body>", '<script defer src="../search.js"></script>\n</body>', 1)
    if not DRY:
        os.makedirs(os.path.join(ROOT, slug), exist_ok=True)
        write(dst, html)
    log.append("moved draft -> %s (../../../ -> ../, +search.js)" % rel(dst))

    # 2. nav is regenerated for every page in step 4c (needs the updated destinations data first)

    # 3. index flag-card — only if that section still exists. The 2026-07 restructure REMOVED
    #    the "Field Notes" flag strip from index.html; this used to log "already present" for a
    #    section that no longer exists, which read like success. Skip explicitly instead.
    ip = os.path.join(ROOT, "index.html"); s = read(ip)
    if "fn-flag-card" in s:
        fc = lambda indent, pfx: ('%s<a href="%s/field-notes.html" class="fn-flag-card">'
            '<img src="Images/web/flags/%s.png" width="32" height="24" alt="%s">'
            '<span class="fn-flag-name">%s</span></a>') % (indent, slug, iso2, name, name)
        fc_re = r'[ \t]*<a href="[a-z-]+/field-notes\.html" class="fn-flag-card"><img[^>]*><span class="fn-flag-name">(?P<n>[^<]+)</span></a>'
        s2, ch = insert_after_alpha(s, fc_re, "n", name, fc); write(ip, s2)
        log.append("index flag-card: " + ("added" if ch else "already present"))
    else:
        log.append("index flag-card: n/a (section removed in the 2026-07 restructure)")

    # 4. destinations grid card + fieldNotesMap
    dp = os.path.join(ROOT, "destinations.html"); s = read(dp)
    def card(indent):
        return ("\n".join([
            '%s<!-- %s -->' % (indent, name),
            '%s<div class="home-dest-card" data-continent="%s" onclick="location.href=\'%s/field-notes.html\'" style="cursor:pointer">' % (indent, cont, slug),
            '%s  <div class="dest-bg" style="background-image:url(\'Images/web/dest-cards/%s.jpg\');background-size:cover;background-position:%s"></div>' % (indent, slug, a.pos),
            '%s  <div class="dest-overlay"></div>' % indent,
            '%s  <div class="art-card-info">' % indent,
            '%s    <p class="art-card-name">%s</p>' % (indent, name),
            '%s    <span class="art-card-btn">Read Notes</span>' % indent,
            '%s  </div>' % indent, '%s</div>' % indent]))
    # Alphabetical insert among the cards in #articles-grid. The 2026-07 restructure merged
    # the two grids and dropped the `<!-- Name -->` comment that used to precede each card,
    # so anchor on the card div itself and read its .art-card-name (NOT the old comment —
    # that regex silently matched nothing, so publishes reported success while inserting
    # nothing, which also dropped the country from parse_countries -> from the nav).
    def grid_cards(html):
        out = []
        for m in re.finditer(r'[ \t]*<div class="home-dest-card"[^>]*>', html):
            nm = re.search(r'class="art-card-name">([^<]+)<', html[m.end():m.end() + 800])
            if nm:
                out.append((m.start(), nm.group(1).strip()))
        return out
    cards = grid_cards(s)
    if not cards:
        sys.exit("ERROR: no .home-dest-card entries found in destinations.html — the grid markup "
                 "changed again; update grid_cards() before publishing.")
    if not re.search(r"location\.href='%s/field-notes\.html'" % slug, s):
        ins = card("      ") + "\n\n"
        nxt = next((pos for pos, nm in cards if nm.lower() > name.lower()), None)
        if nxt is not None:
            ls = s.rfind("\n", 0, nxt) + 1
            s = s[:ls] + ins + s[ls:]
        else:                                   # alphabetically last: append after the final card
            lastpos = cards[-1][0]
            end = s.index("</div>", s.index("art-card-info", lastpos))
            end = s.index("</div>", end + 1)    # the card's own closing tag
            s = s[:end + 6] + "\n\n" + card("      ") + s[end + 6:]
        log.append("destinations grid card added (among %d)" % len(cards))
    else:
        log.append("destinations grid card already present")
    # fieldNotesMap
    if '"%s":' % iso2.upper() not in s:
        entries = list(re.finditer(r'\n( *)"([A-Z]{2})": \{ name: "([^"]+)",\s*url:', s))
        newe = '  "%s": { name: "%s",%surl: "%s/field-notes.html" },' % (
            iso2.upper(), name, " " * max(1, 15 - len(name)), slug)
        target = None
        for m in entries:
            if m.group(3).lower() > name.lower(): target = m; break
        if target is not None:
            s = s[:target.start()] + "\n" + newe + s[target.start():]
        elif entries:
            m = entries[-1]; eol = s.index("\n", m.end())
            # add a comma to the (previously last) entry, then append ours
            s = s[:eol] + "," + "\n" + newe + s[eol:]
        log.append("fieldNotesMap entry added")
    else:
        log.append("fieldNotesMap already present")
    write(dp, s)

    # 4c. Regenerate the grouped Field Notes nav dropdown on every page from the
    #     just-updated destinations.html (the single source of truth for the country set +
    #     continents). This replaces the whole dropdown, so old drafts / prior layouts and
    #     nav-drift are all resolved in one pass.
    by_cont = parse_countries(s)
    nfiles = list(live_pages())
    override = {}
    if DRY:                                   # moved page isn't written in dry-run
        nfiles.append((dst, rel(dst))); override[dst] = html
    nchanged = 0
    for np, nr in nfiles:
        cur = override.get(np) or (read(np) if os.path.exists(np) else None)
        if not cur or '<div class="nav-dropdown' not in cur:
            continue
        pfx = "../" if "/" in nr else ""
        new = NAV_RE.sub(build_nav(pfx, by_cont) + "\n    </li>", cur, count=1)
        if new != cur:
            if np not in override:
                write(np, new)
            nchanged += 1
    log.append("regenerated grouped nav on %d pages" % nchanged)

    # 5. thumbnail
    if pick:
        tsrc = pick["src"]
        thumb = rel(tsrc) if tsrc.startswith(ROOT) else tsrc
    else:
        thumb = a.thumb or "Images/dest-cards/%s_1.JPG" % name
        tsrc = os.path.join(ROOT, thumb)
    tdst = os.path.join(ROOT, "Images", "web", "dest-cards", "%s.jpg" % slug)
    if os.path.exists(tsrc):
        if not DRY and not FORCE and thumb_lock.is_manual(tdst):
            log.append("kept hand-edited thumbnail %s (skipped)" % rel(tdst))
        elif not DRY:
            from PIL import Image, ImageOps
            import gen_card_variants               # registers the HEIC opener; frames an original as Covers did
            im = ImageOps.exif_transpose(Image.open(tsrc)); icc = im.info.get("icc_profile")
            if pick and (abs(pick["angle"]) > 1e-3 or pick["flip"]):
                im = gen_card_variants.frame(im, pick["angle"], pick["flip"])
            W, H = im.size
            box = (600, 900) if H > W else ((1200, 800) if W > H else (900, 900))
            im = im.convert("RGB"); im.thumbnail(box, Image.LANCZOS)
            kw = {"format": "JPEG", "quality": 85, "optimize": True}
            if icc: kw["icc_profile"] = icc
            im.save(tdst, **kw); thumb_lock.record(tdst)
            log.append("thumbnail %s -> %s" % (thumb, rel(tdst)))
        else:
            log.append("thumbnail %s -> %s" % (thumb, rel(tdst)))
    else:
        log.append("WARN: thumbnail source not found: %s (add manually)" % thumb)

    # 6. remove the draft: field-notes.html only, then its folder only if that left it empty. It used to rmtree the
    #    whole folder, which would take any other draft kept beside it (cloud editor plan A, 2026-12-05).
    log += remove_draft(src, DRY)

    # 6b. a new field-notes page is one more article: recount the home hero's "N and counting." and keep
    #     the posts page's Guides section in step (tools/sync_guides.py; Kevin, 2026-10-02)
    import sync_guides
    log += sync_guides.run(DRY)

    # 7. rebuild the search index so the new country is searchable
    if not DRY:
        try:
            import gen_search_index
            gen_search_index.main()
            log.append("rebuilt search-index.js")
        except Exception as e:
            log.append("WARN: search index not rebuilt (%s) — run tools/gen_search_index.py" % e)
    else:
        log.append("would rebuild search-index.js")
    # 7-thumbs. the search results' photos: gen_search_index writes the index without them, so every rebuild drops them
    #     all until tools/build_search_thumbs.py runs (North Macedonia, 2026-11-10: run by hand). Existing ones are reused.
    import subprocess as _sp
    try:
        r = _sp.run([sys.executable, os.path.join(ROOT, "tools", "build_search_thumbs.py")] + (["--dry-run"] if DRY else []),
                    cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
        out = (r.stdout or "").strip().splitlines()
        log.append(("search thumbnails: %s" % (out[-1].strip() if out else "-")) if r.returncode == 0
                   else "WARN: build_search_thumbs.py failed - run it by hand")
    except Exception as e:
        log.append("WARN: build_search_thumbs.py not run (%s) - run it by hand" % e)

    # 7a. Explore More (Kevin, 2026-10-23): a new page changes which three cards every live page shows, and
    #     the new page gets its own three
    try:
        import explore_more as xm
        cat, pins, n = xm.catalog(), xm.load_pins(), 0
        for r in xm.live_pages():
            n += xm.apply_page(r, cat, pins, DRY)[1] == "ok"
        log.append("%sExplore More cards picked again on %d pages" % ("would: " if DRY else "", n))
    except Exception as e:
        log.append("WARN: Explore More not rebuilt (%s) — run tools/explore_more.py" % e)

    # 7a2. Cross-links (Kevin, 2026-11-10): bare sibling mentions get their first link per section (tools/crosslink.py;
    #      repoint suggestions go to .tmp/crosslink/<slug>-review.md). Existing links are never touched: no relink pass,
    #      so Google Maps pins and booking links stay as they are (Kevin, 2026-11-10: "map links should be linked to map
    #      pins like google maps or booking links"). Report-only on a dry run.
    try:
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import crosslink
        cx = crosslink.run(slug, apply=not DRY, mentions=True)                        # mentions only: relinks removed
        log += ["crosslink: " + ln for ln in cx["log"]]
    except Exception as e:
        log.append("WARN: cross-links not run (%s) — run tools/crosslink.py %s --apply" % (e, slug))

    # 7b. City-map drift (Kevin's 2026-07-31 rule): articles gain bullets after their city map
    #     was built, and the editor can strip the mobile pin overlay. Warn if the live article
    #     no longer matches its map configs so the maps get re-extracted before pushing.
    maps = []
    for cfgp in glob.glob(os.path.join(ROOT, "tools", "city_maps", "*.json")):
        try:
            import json as _json
            c = _json.load(open(cfgp, encoding="utf-8"))
        except Exception:
            continue
        if c.get("article") in ("%s/field-notes.html" % slug, "Drafts/%s/field-notes.html" % slug, rel(src).replace("\\", "/")):
            maps.append((os.path.basename(cfgp)[:-5], c))
    if maps:
        art = read(dst) if os.path.exists(dst) else html   # dry-run: use the in-memory page
        # compare against UNESCAPED article text, else every pin whose name contains & or '
        # looks "missing" (the article stores &amp;)
        import html as _html
        art_txt = _html.unescape(art)
        stale = [m for m, c in maps if c.get("article") != "%s/field-notes.html" % slug]
        gone = [(m, p["name"]) for m, c in maps for p in c.get("pois", [])
                if p["name"] not in art_txt]
        nomap = [m for m, c in maps if "city-maps/%s.png" % m not in art]
        log.append("city maps for %s: %d config(s)" % (slug, len(maps)))
        if stale:
            # Repoint them at the live page. This matters beyond tidiness: city_map.py derives
            # the image path depth from article.count("/"), so a config left on Drafts/ would
            # emit ../../Images/... and break every map image on the published page.
            if not DRY:
                import json as _json
                for m, c in maps:
                    if m not in stale: continue
                    p = os.path.join(ROOT, "tools", "city_maps", m + ".json")
                    c["article"] = "%s/field-notes.html" % slug
                    _json.dump(c, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                log.append("    repointed %d map config(s) to %s/: %s" % (len(stale), slug, ", ".join(stale)))
            else:
                log.append("    would repoint %d map config(s) Drafts/ -> %s/: %s" % (len(stale), slug, ", ".join(stale)))
        if nomap: log.append("    ! not embedded in the live page: %s (rebuild with --embed)" % ", ".join(nomap))
        if gone:  log.append("    ! %d pin(s) no longer named in the article, e.g. %s"
                             % (len(gone), "; ".join("%s:%s" % g for g in gone[:3])))

        # ACCOMMODATION (Kevin, 2026-08-02: "often missed"). Hostels are usually linked to
        # Hostelworld/Booking, which carry no coordinates, so mapgen silently drops them and
        # the map ships with no ACCOMMODATION section at all. Flag any map whose article
        # section HAS a "Where to Stay" block but whose config has no `stay` pin.
        # Also list places the section links on Maps that never made it onto the map.
        secs = dict(re.findall(r'<div class="fn-section" id="([^"]+)">', art) and [])
        ms = list(re.finditer(r'<div class="fn-section" id="([^"]+)">', art))
        body = {}
        for i, mm in enumerate(ms):
            end = ms[i + 1].start() if i + 1 < len(ms) else len(art)
            body[mm.group(1)] = re.sub(r'<figure class="citymap-fig">.*?</figure>', "",
                                       art[mm.start():end], flags=re.S)
        nostay, uncovered, nolabels = [], [], []
        for m, c in maps:
            seg = body.get(m, "")
            if not seg:
                continue
            if re.search(r'fn-sub-hd">\s*Where to Stay', seg, re.I) and \
               not any(p.get("cat") == "stay" for p in c.get("pois", [])):
                nostay.append(m)
            # DISTRICT LABELS: articles name neighbourhoods constantly ("stay in De Pijp"),
            # and they read far better as faint map labels than as pins on a street corner.
            # A map with none is usually a map that never got them, not one that didn't need
            # them - so flag it and list the neighbourhood-ish names the section mentions.
            if not c.get("district_labels") and not c.get("district_label"):
                hood = re.compile(r"\b(?:the\s+)?([A-Z][\w'’-]+(?: [A-Z][\w'’-]+)?)\s+"
                                  r"(?:neighbou?rhood|district|quarter|barrio|old town)", re.I)
                names = {h.strip() for h in hood.findall(re.sub(r"<[^>]+>", " ", seg))}
                nolabels.append((m, sorted(names)[:5]))
            keys = [p.get("match", p["name"].lower()) for p in c.get("pois", [])]
            keys += [t.get("match", t["name"].lower())
                     for k in ("day_trips", "multi_day_trips", "activities") for t in c.get(k, [])]
            for _t in re.findall(
                    r'<a[^>]*href="https://www\.google\.com/maps/[^"]+"[^>]*>(.*?)</a>', seg, re.S):
                nm = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", _t)).strip()
                low = nm.lower()
                if not nm or low in (c.get("city", "").lower(), slug):
                    continue
                if not any(k in low or low[:22] in k for k in keys):
                    uncovered.append((m, nm))
        if nostay:
            log.append("    ! NO ACCOMMODATION pin on: %s  (article has a Where to Stay block - "
                       "add it with: py tools/resolve_place.py --add <map> \"<hotel> <city>\" \"<label>\")"
                       % ", ".join(nostay))
        if uncovered:
            seen, shown = set(), []
            for m, nm in uncovered:
                if (m, nm) in seen: continue
                seen.add((m, nm)); shown.append("%s:%s" % (m, nm))
            log.append("    ! %d article place(s) not on a map, e.g. %s"
                       % (len(shown), "; ".join(shown[:4])))
        for m, names in nolabels:
            log.append("    ! NO NEIGHBORHOOD LABELS on %s%s  (add district_labels: "
                       "[{text,lat,lon}] - see tools/city_maps/amsterdam.json)"
                       % (m, ("; article mentions " + ", ".join(names)) if names else ""))
        if not (stale or nomap or gone or nostay or uncovered or nolabels):
            log.append("    maps look in sync (re-extract anyway if you edited the article recently)")

    # 7c. Post-publish generators + lint (protocol steps 7-8). Separate top-level scripts,
    #     so run them as subprocesses rather than importing.
    if not DRY and not a.skip_generators:
        import subprocess
        # the nav flags are served locally, so a NEW country needs its flag downloaded or
        # the dropdown shows a broken image (Netherlands shipped without nl.png)
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "localize_flags.py"),
                            "--fetch", "--rewrite"], cwd=ROOT, capture_output=True, text=True)
        fl = os.path.join(ROOT, "Images", "web", "flags", "%s.png" % a.iso2.lower())
        log.append("flag %s.png: %s" % (a.iso2.lower(),
                                        "ok" if os.path.exists(fl) else "MISSING - fetch it manually"))

        # a freshly-promoted draft carries Google-Docs paste artifacts and whole-line-bold
        # that the live-page passes never saw; clean them before the lint gate below
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "strip_paste_artifacts.py"), slug],
                           cwd=ROOT, capture_output=True, text=True)
        log.append("ran strip_paste_artifacts.py (%s)" % (r.stdout or "").strip().splitlines()[-1:] or "-")

        # prose QA: double spaces, repeated words, spacing around punctuation
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "lint_prose.py"), "--fix"],
                           cwd=ROOT, capture_output=True, text=True)
        head = (r.stdout or "").strip().splitlines()
        log.append("ran lint_prose.py --fix (%s)" % (head[0] if head else "-"))
        page = read(dst)
        if "<b><b>" in page:
            n = page.count("<b><b>")
            write(dst, page.replace("<b><b>", "<b>").replace("</b></b>", "</b>"))
            log.append("collapsed %d nested <b> (whole-line bold)" % n)

        for script, why in [("gen_og_images.py", "OG images"), ("add_structured_data.py", "JSON-LD"),
                            ("gen_sitemap.py", "sitemap")]:
            r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", script)],
                               cwd=ROOT, capture_output=True, text=True)
            if r.returncode == 0:
                log.append("ran %s (%s)" % (script, why))
            else:
                tail = (r.stderr or r.stdout or "").strip().splitlines()
                log.append("WARN: %s failed - run manually. %s" % (script, tail[-1] if tail else ""))

        # Cloudflare Web Analytics beacon in the head of every live page, the new one included.
        # Idempotent, and a no-op when CF_ANALYTICS_TOKEN is missing from .env.
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "analytics_snippet.py"), "--apply"],
                           cwd=ROOT, capture_output=True, text=True)
        head = (r.stdout or "").strip().splitlines()
        log.append(("ran analytics_snippet.py --apply (%s)" % (head[0] if head else "-")) if r.returncode == 0
                   else "WARN: analytics_snippet.py failed - run it manually")

        # The currency converter on the live itineraries (tools/currency_widget.py; Kevin, 2026-11-08): today's
        # mid-market rates, then the widget refreshed / inserted. With no network the refresh keeps the rates it
        # has and the apply still runs, so this never fails a launch.
        # PUBLISH_NO_RATES=1 (the cloud box, where the twin's monthly Action owns the rates) applies the saved rates only.
        rates = [] if os.environ.get("PUBLISH_NO_RATES", "") not in ("", "0") else ["--refresh-rates"]
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "currency_widget.py")]
                           + rates + ["--apply", "--live-only"],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        lines = (r.stdout or "").strip().splitlines()
        log.append(("currency converter: %s; %s" % (lines[0] if lines else "-", lines[-1] if lines else "-"))
                   if r.returncode == 0 else "WARN: currency_widget.py failed - run it manually")

        # The "Last updated: <Month YYYY> · Based on firsthand experience · Contains affiliate links" footnote
        # (right before Explore More) and the date under the hero description (tools/updated_line.py; Kevin,
        # 2026-11-08). The footnote is the page's affiliate disclosure, so it goes in BEFORE affiliate_links.py,
        # which then never adds its old tip box; it runs again after the SEO dates below so both lines show the
        # page's dateModified.
        def _updated_line(when):
            r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "updated_line.py"), "--root", ROOT, "--apply"],
                               cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
            head = (r.stdout or "").strip().splitlines()
            log.append(("ran updated_line.py --apply (%s): %s" % (when, head[0] if head else "-")) if r.returncode == 0
                       else "WARN: updated_line.py failed - run it manually")
        _updated_line("before affiliate links")

        # The email sign-up's empty slot after the footnote, and signup.js before </body> (tools/newsletter_signup.py,
        # 2026-11-21). Nothing shows until Kevin pastes his Kit form's URL into signup.js, so this is safe at every launch.
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "newsletter_signup.py"), "--root", ROOT, "--apply"],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        lines = (r.stdout or "").strip().splitlines()
        log.append(("email sign-up slots: %s" % (lines[-1] if lines else "-")) if r.returncode == 0
                   else "WARN: newsletter_signup.py failed - run it manually")

        # Affiliate links (roadmap R2, 2026-11-07): OFF until Kevin puts his program IDs in .env AND sets
        # AFFILIATE_LINKS=on there. On, it cleans the new page's booking links, tags them, adds
        # rel="sponsored" and the one disclosure line. Off, it only reports, so a launch never writes it.
        aff = [sys.executable, os.path.join(ROOT, "tools", "affiliate_links.py"), "--pages", rel(dst)]
        try:
            sys.path.insert(0, os.path.join(ROOT, "tools"))
            import affiliate_links as _al
            aff_on = _al.enabled()
        except Exception:
            aff_on = False
        r = subprocess.run(aff + (["--apply"] if aff_on else []), cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        head = (r.stdout or "").strip().splitlines()
        log.append(("affiliate links %s: %s" % ("applied" if aff_on else "OFF (AFFILIATE_LINKS not on in .env), dry run",
                                                 head[1] if len(head) > 1 else "-")) if r.returncode == 0
                   else "WARN: affiliate_links.py failed - run it manually")

        # SEO METADATA. Belgium and Germany both shipped with the old "X - Field Notes"
        # title, no rel=canonical, og:type website and no Article dates, because this step
        # did not exist and nobody remembers to run it by hand. It runs here now.
        #
        # The date + proposal generators read `git ls-files`, so a page published seconds ago
        # is invisible to them until it is staged. Stage it first; the publish is going to be
        # committed anyway.
        subprocess.run(["git", "add", "--", rel(dst)], cwd=ROOT, capture_output=True, text=True)
        seo_ok = True
        # tools/seo/ (they lived in the untracked .tmp/ until 2026-12-05, so the cloud box's pack never had them)
        for script, why in [(os.path.join("tools", "seo", "seo_content_dates.py"), "prose dates"),
                            (os.path.join("tools", "seo", "seo_proposals.py"), "title/H1 proposals"),
                            (os.path.join("tools", "seo", "seo_descriptions.py"), "descriptions")]:
            p = os.path.join(ROOT, script)
            if not os.path.exists(p):
                log.append("WARN: %s missing - SEO metadata NOT applied" % script)
                seo_ok = False
                break
            r = subprocess.run([sys.executable, p], cwd=ROOT, capture_output=True, text=True)
            if r.returncode != 0:
                tail = (r.stderr or r.stdout or "").strip().splitlines()
                log.append("WARN: %s failed (%s) %s" % (script, why, tail[-1] if tail else ""))
                seo_ok = False
                break
        if seo_ok:
            for script, why in [("seo_apply.py", "title / H1 / description / og / JSON-LD"),
                                ("seo_meta.py", "canonical / og:type / Article dates")]:
                args = [sys.executable, os.path.join(ROOT, "tools", script)]
                if script == "seo_meta.py":
                    args += ["--canonical", "--og-type", "--dates"]
                r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
                head = (r.stdout or "").strip().splitlines()
                log.append("ran %s (%s): %s" % (script, why, head[-1] if head else "-"))
            page = read(dst)
            missing = [w for w, probe in (("canonical", 'rel="canonical"'),
                                          ("og:type article", 'content="article"'),
                                          ("Article dates", '"datePublished"')) if probe not in page]
            log.append("SEO metadata: %s" % ("complete" if not missing
                                             else "STILL MISSING " + ", ".join(missing)))
        _updated_line("after the SEO dates")

        # every pin's coords vs the place its own link opens (catches a pin in the wrong part
        # of town, e.g. Oaxaca's "La Popular" 5km out on Monte Alban)
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "check_pin_coords.py")],
                           cwd=ROOT, capture_output=True, text=True)
        bad = sum(int(x.rsplit(":", 1)[1]) for x in (r.stdout or "").splitlines()
                  if x.startswith(("BAD LINK", "BAD PIN", "UNCLEAR")) and ":" in x)
        log.append("check_pin_coords: %s" % ("clean" if not bad else
                   "%d pin(s) off - run: py tools/check_pin_coords.py" % bad))

        # publishing changes the nav on live pages only, so every remaining draft goes stale: all of them, articles too
        # (it passed only the field-notes drafts' countries). Nav block only, byte-safe, so a draft with uncommitted
        # work is safe to touch (tools/update_draft_nav.py says why).
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "update_draft_nav.py")],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = (r.stdout or "").strip().splitlines()
        log.append(("draft navs: %s" % (out[-1] if out else "-")) if r.returncode == 0
                   else "WARN: update_draft_nav.py failed - run it by hand")
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "lint_site.py"), "--ci"],
                           cwd=ROOT, capture_output=True, text=True)
        log.append("lint_site --ci: PASS" if r.returncode == 0
                   else "LINT FAILED - run: py tools/lint_site.py")
    elif DRY:
        log.append("would run gen_og_images / add_structured_data / gen_sitemap / lint_site --ci")
        # what the share-image and draft-nav steps would do (the moved page is not on disk in a dry run; its share
        # image comes from gen_og_images' country loop, which covers every live field-notes page)
        try:
            import gen_og_images
            log += ["og: " + ln for ln in gen_og_images.ensure([rel(p) for p in glob.glob(os.path.join(ROOT, slug, "*.html"))], True)] \
                or ["og: %s/field-notes.html gets Images/web/og/%s.jpg from gen_og_images.py" % (slug, slug)]
        except Exception as e:
            log.append("WARN: share images not checked (%s)" % e)
        import subprocess
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "update_draft_nav.py"), "--dry-run"],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = (r.stdout or "").strip().splitlines()
        log.append("draft navs: %s" % (out[-1] if out else "-"))

    # 8. VERIFY. Every wiring step above has silently no-opped at least once when the site
    #    markup drifted (the grid-card comment anchor, the removed index flag strip). Assert
    #    the end state instead of trusting the steps, so a publish can never *look* fine
    #    while leaving the country off destinations / the nav / the search index.
    if not DRY:
        problems = []
        d = read(os.path.join(ROOT, "destinations.html"))
        if "location.href='%s/field-notes.html'" % slug not in d:
            problems.append("destinations.html has no grid card for %s" % slug)
        if '"%s":' % iso2.upper() not in d:
            problems.append("destinations.html fieldNotesMap missing %s" % iso2.upper())
        by = parse_countries(d)
        if not any(x[2] == slug for v in by.values() for x in v):
            problems.append("parse_countries() cannot see %s -> it will be MISSING from the nav" % slug)
        missing_nav = [nr for np, nr in live_pages()
                       if '<div class="nav-dropdown' in read(np)
                       and '%s/field-notes.html' % slug not in read(np)]
        if missing_nav:
            problems.append("nav dropdown missing %s on %d page(s), e.g. %s"
                            % (slug, len(missing_nav), ", ".join(missing_nav[:3])))
        if not os.path.exists(dst):
            problems.append("live page %s was not written" % rel(dst))
        if os.path.exists(src):
            problems.append("%s still exists" % rel(src))
        if problems:
            log.append("VERIFY FAILED:")
            log += ["    ! " + p for p in problems]
        else:
            log.append("verified: live page, destinations card + map entry, nav on all pages")

    print(tag + ("\n" + tag).join("- " + x for x in log))
    if not DRY and any("VERIFY FAILED" in x for x in log):
        sys.exit("\nPublish did NOT fully wire up %s — fix the items above before pushing." % slug)
    print("\nNext: python tools/lint_site.py  &&  python tools/gen_sitemap.py  &&  screenshot the 3 pages. Do not push until reviewed.")

if __name__ == "__main__":
    DRY = False
    main()

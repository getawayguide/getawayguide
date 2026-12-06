#!/usr/bin/env python3
"""The Launch tab's checks (tools/prelaunch.py), pinned down after the 2026-11-15 stress test. Everything runs on a
throwaway site in a temp folder: every module's ROOT is pointed there and the real tree is never written (memory
feedback_test_cleanup_never_in_real_folders).

  twins        a draft and its promoted live copy are ONE article (countries(), _ctx, the request page list); a
               field-notes draft still stands for the live notes it replaces
  mentions     the tab's mention check is crosslink.py's scan (first per section, field notes too, the longer-name and
               "train station" rules); a link from a live page to a draft is listed as the launch's, not offered;
               Link them never writes a Drafts/ href into a live page, a twin link, or a link on part of a longer name
  unlaunched   a live page that links into Drafts/ is flagged
  internal     dead links inside an inline SVG map and dead card targets (onclick location.href) are found
  seo          canonical, og:url, JSON-LD dates, og:title length and match, the headline on drafts too
  cards        the country page's and field notes' share image must exist; a draft's own share image is the launch's job
  search       every live page is in the site search with a photo
  draft navs   a draft with an old menu is flagged
  country page articles with no country page, or live ahead of it, are flagged
  home tile    a guide country with no tile and a full grid warns BEFORE the launch; "no tile on purpose" is remembered
  explore      a block with fewer than three cards is flagged
  repeats      the "Last updated" footnote is not a repeated sentence
  api          empty explore/archive fixes are refused; junk tick and plan keys are refused; `only` as a string; old
               relink offers in a last-run file are never served; old last-run files are pruned
  render       the render tool takes its site from --site and treats a non-200 page as not loaded
  dry run      retire_field_notes._finish previews with the new guide in FULL_GUIDES and puts the list back

    python tools/test_prelaunch_checks.py
"""
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REAL_ROOT = HERE.parent
sys.path.insert(0, str(HERE))

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        sys.stdout.buffer.write(("FAIL %s %s\n" % (name, str(detail)[:600])).encode("utf-8"))


def wr(root, rel, text, crlf=False):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with io.open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("\n", "\r\n") if crlf else text)
    return p


def rd(root, rel):
    with io.open(Path(root) / rel, encoding="utf-8", newline="") as f:
        return f.read()


# ---------------------------------------------------------------- the scratch site
D = "https://getawayguide.io/"
NAV = '<li><a href="#" class="nav-dropdown-trigger" onclick="location.href=\'{up}destinations.html\'">Destinations</a>\n<div class="nav-dropdown">\n<a href="{up}index.html">Home</a>\n</div>\n    </li>'
XM = ('<section class="xm" id="explore-more"><h2>Explore More</h2>'
      '<a class="xm-c" href="{a}" data-xm="auto">A</a><a class="xm-c" href="{b}" data-xm="auto">B</a><a class="xm-c" href="{c}" data-xm="auto">C</a>'
      '</section>\n<!-- /explore-more -->')


def page(slug, name, title, body, up="../", kind="article", og=None, ld=True, xm=("stockholm.html", "malmo.html", "field-notes.html")):
    url = D + "sweden/" + ("" if name == "index.html" else name)
    head = ['<title>%s</title>' % title, '<meta name="description" content="A short description of %s.">' % slug,
            '<meta property="og:title" content="%s">' % title, '<meta property="og:description" content="A short description of %s.">' % slug,
            '<meta property="og:type" content="%s">' % ("website" if kind == "country" else "article"),
            '<meta property="og:url" content="%s">' % url, '<link rel="canonical" href="%s">' % url,
            '<meta property="og:image" content="%sImages/web/og/%s">' % (D, og or "sweden.jpg")]
    if ld and kind != "country":
        head.append('<script type="application/ld+json">{"@type": "Article", "headline": "%s", "datePublished": "2026-10-31", "dateModified": "2026-10-31"}</script>' % title)
    cls = "fn-body" if kind == "field-notes" else "article-body"
    tail = "" if kind == "country" else XM.format(a=xm[0], b=xm[1], c=xm[2])
    return ('<!doctype html>\n<html><head>\n%s\n</head><body>\n<nav><ul>%s</ul></nav>\n<h1>%s</h1>\n<div class="%s">\n%s\n%s\n</div>\n'
            '<footer><a href="%sabout.html">About</a></footer></body></html>\n'
            % ("\n".join(head), NAV.format(up=up), title.split(":")[0], cls, body, tail, up))


MALMO = """<h2 id="getting-there">Getting there</h2>
<p>Trains from Copenhagen cross the bridge. Stockholm is four hours north by train, a different trip entirely.</p>
<h2 id="see">What to see</h2>
<p>Lilla Torg is the square everyone photographs, and it earns the attention on a warm evening after work.</p>
<svg viewBox="0 0 10 10"><a class="imap-link" href="stockholm.html"><circle r="1"/></a></svg>"""
STOCKHOLM = """<h2 id="getting-there">Getting there</h2>
<p>The Arlanda Express is quick. Malmö Castle is not here, and the Malmö train station is far to the south.</p>
<h2 id="old-town">Gamla Stan</h2>
<p>Gamla Stan is the old town. Later I took the train down to Malmö for a day and liked it more than I expected.</p>"""
ITIN = """<h2 id="plan">The plan</h2>
<p>Start in Stockholm for three days. Stockholm deserves the time. Then take the train to Malmö for one more.</p>
<h2 id="costs">Costs</h2>
<p>Stockholm is expensive, and the airport train alone costs more than a meal in most of the countries I have been to.</p>"""
FIELD = """<div class="fn-section"><div class="fn-sub-hd">Stockholm</div>
<p>The best way to explore Stockholm is by neighborhood, starting from the north and walking down to the water.</p></div>
<div class="fn-section"><div class="fn-sub-hd">The south</div>
<p>From Copenhagen the train reaches Malmö in under forty minutes, which makes it the easiest day trip there is.</p></div>"""
INDEX = """<div class="country-article-card" onclick="location.href='sweden-itinerary.html'">Itinerary</div>
<div class="country-article-card" onclick="location.href='stockholm.html'">Stockholm</div>
<div class="country-article-card" onclick="location.href='malmo.html'">Malmö</div>"""
UP = "Drafts/Upcoming/sweden/"


def tile(slug, page_, n):
    return ('<a class="tile" href="%s/%s"><div class="tile-bg" style="background-image:url(\'Images/web/dest-cards/%s.jpg\')" data-bgfit="%d"></div>'
            '<div class="lab"><div class="serif nm">%s</div><div class="sub">Field notes</div><span class="rn">Read Notes</span></div></a>' % (slug, page_, slug, n, slug.title()))


def home(n_tiles):
    tiles = "".join(tile("c%d" % i, "field-notes.html", i) for i in range(n_tiles - 1))
    return ('<!doctype html><html><body><p>12 and counting.</p>\n<div class="tiles five">%s'
            '<a class="tile map-live" href="destinations.html"><div class="tile-bg"></div></a></div>\n</body></html>\n' % tiles)


DEST = ('<!doctype html><html><body>\n<div class="home-dest-card" data-continent="europe" onclick="location.href=\'sweden/field-notes.html\'">'
        '<div class="dest-bg" style="background-image:url(\'Images/web/dest-cards/sweden.jpg\')"></div><div class="art-card-info">Sweden'
        '<span class="art-card-btn">Read Notes</span></div></div>\n<script>var M = {"SE": { name: "Sweden", url: "sweden/field-notes.html" }};</script>\n</body></html>\n')


def build(root, state="draft"):
    """Sweden: live field notes, and a country page + itinerary + two guides as drafts ("draft"), as drafts AND promoted
    live copies ("half"), or live only ("live")"""
    for f in ("about.html", "posts.html"):
        wr(root, f, "<html><body>x</body></html>")
    wr(root, "index.html", home(10))
    wr(root, "destinations.html", DEST)
    wr(root, "search-index.js", "window.__SEARCH_INDEX__=" + json.dumps({"countries": [{"name": "Sweden", "url": "sweden/field-notes.html", "thumb": "Images/web/dest-cards/sweden.jpg"}],
                                                                           "articles": [], "pages": [{"url": "sweden/field-notes.html"}]}) + ";\n")
    for f in ("Images/web/og/sweden.jpg", "Images/web/dest-cards/sweden.jpg"):
        wr(root, f, "jpg")
    wr(root, "sweden/field-notes.html", page("sweden", "field-notes.html", "Sweden Travel Guide: Stockholm & Malmö".replace("&", "&amp;"), FIELD, kind="field-notes",
                                             xm=("../about.html", "../posts.html", "../index.html")))
    arts = {"index.html": ("Sweden Travel Guide: Stockholm and Malmö", INDEX, "country"),
            "sweden-itinerary.html": ("Sweden Travel Guide with Perfect 4-Day Itinerary", ITIN, "article"),
            "stockholm.html": ("The Ultimate Guide to Stockholm", STOCKHOLM, "article"),
            "malmo.html": ("Malmö Guide: The Easy Day Trip from Copenhagen", MALMO, "article")}
    for name, (title, body, kind) in arts.items():
        if state in ("draft", "half"):
            wr(root, UP + name, page("sweden", name, title, body, up="../../../", kind=kind,
                                     xm=("stockholm.html", "malmo.html", "../../../sweden/field-notes.html")), crlf=(name == "stockholm.html"))
        if state in ("half", "live"):
            wr(root, "sweden/" + name, page("sweden", name, title, body, kind=kind), crlf=(name == "stockholm.html"))
    for f in ("Drafts/Upcoming", "Drafts/Full Articles", "Drafts/Field Notes"):
        (Path(root) / f).mkdir(parents=True, exist_ok=True)


def point(root):
    """every module that holds the repo root looks at the scratch site"""
    import crosslink as cl
    import draft_paths as dp
    import prelaunch as pl
    import retire_field_notes as rf
    import site_archive as sa
    root = Path(root)
    dp.ROOT, dp.DRAFTS = root, root / "Drafts"
    dp.UPCOMING, dp.FULL, dp.FIELD, dp.ARCHIVE = (root / "Drafts" / n for n in ("Upcoming", "Full Articles", "Field Notes", ".Archive"))
    cl.ROOT, cl.ALIASES, cl.REVIEW_DIR = root, root / "none.json", root / ".tmp" / "crosslink"
    rf.ROOT = root
    sa.ROOT, sa.ARCHIVE, sa.REDIRECTS = root, root / "Drafts" / ".Archive", root / "_redirects"
    pl.ROOT, pl.STATE = root, root / ".tmp" / "prelaunch"
    pl.TICKS, pl.PLAN = pl.STATE / "ticks.json", pl.STATE / "plan.json"
    return pl


def app_for(pl):
    from flask import Flask
    app = Flask("prelaunch_test")
    app.register_blueprint(pl.bp, name="prelaunch_%d" % len(APPS))
    pl.bp_app["app"] = app
    APPS.append(app)
    return app.test_client()


APPS = []


def ctx_of(pl, state_rels=None):
    c = next(x for x in pl.countries() if x["country"] == "sweden")
    rels = state_rels or [a["rel"] for a in c["articles"]]
    return pl._ctx(rels, pl.bp_app["app"].test_client()), c


def details(r, page_=None):
    return [i["detail"] for i in r["items"] if not i.get("ok") and (page_ is None or i.get("page") == page_)]


# ---------------------------------------------------------------- tests
def test_twins(root):
    build(root, "half")
    pl = point(root)
    app_for(pl)
    ctx, c = ctx_of(pl)
    rels = [a["rel"] for a in c["articles"]]
    check("twins: five articles, each once", sorted(rels) == sorted(["sweden/field-notes.html", "sweden/index.html", "sweden/malmo.html",
                                                                     "sweden/stockholm.html", "sweden/sweden-itinerary.html"]), rels)
    both = rels + [UP + n for n in ("index.html", "malmo.html", "stockholm.html", "sweden-itinerary.html")]
    check("twins: a request naming both copies folds to the live ones", pl._rels(both) == rels, pl._rels(both))
    check("twins: _ctx folds too", pl._ctx(both, None)["set"] == rels)
    check("twins: no sentence 'repeated' between twins", pl.c_repeats(ctx)["status"] == "pass", pl.c_repeats(ctx))
    items = pl.mention_scan(ctx)
    check("twins: no offer between a page and its twin, none into Drafts/",
          items and not any("Drafts/" in i["href"] or i["target"].startswith("Drafts/") for i in items), [(i["page"], i["href"]) for i in items])
    # an upgraded field-notes draft stands for the live notes, as before
    wr(root, "Drafts/Field Notes/sweden/field-notes.html", page("sweden", "field-notes.html", "Sweden Field Notes - Quick Guides", FIELD, up="../../../", kind="field-notes"))
    rels2 = [a["rel"] for a in next(x for x in pl.countries() if x["country"] == "sweden")["articles"]]
    check("twins: a field-notes draft replaces the live notes in the list", "Drafts/Field Notes/sweden/field-notes.html" in rels2 and "sweden/field-notes.html" not in rels2, rels2)
    check("twins: fold keeps the field-notes draft", pl.fold_twins(["sweden/field-notes.html", "Drafts/Field Notes/sweden/field-notes.html"]) == ["Drafts/Field Notes/sweden/field-notes.html"])


def test_mentions(root):
    import crosslink as cl
    build(root, "draft")
    pl = point(root)
    app_for(pl)
    ctx, c = ctx_of(pl)
    items = pl.mention_scan(ctx)
    cx = cl.run("sweden", apply=False, repoints=False)        # only the live field notes exist: nothing to compare yet
    by = lambda pg: [(i["text"], i["target"].split("/")[-1], i["apply"]) for i in items if i["page"].endswith(pg)]
    it = by("sweden-itinerary.html")
    check("mentions: first per SECTION (Stockholm in both itinerary sections)", sum(1 for t in it if t[0] == "Stockholm") == 2 and sum(1 for t in it if t[0] == "Malmö") == 1, it)
    st = by("stockholm.html")
    check("mentions: 'Malmö Castle' and 'the Malmö train station' skipped, the bare Malmö in the next section offered",
          [t for t in st if t[0] == "Malmö"] == [("Malmö", "malmo.html", True)], st)
    sitem = next(i for i in items if i["page"].endswith("stockholm.html") and i["text"] == "Malmö")
    check("mentions: the offer is the one in Gamla Stan", "took the train down to [[Malmö]]" in sitem["value"], sitem["value"])
    fn = by("field-notes.html")
    check("mentions: field notes are scanned, and a live page -> draft link is the launch's, not offered",
          len(fn) == 2 and all(t[2] is False for t in fn), fn)
    r = pl.c_mentions(ctx)
    check("mentions: warn, with the launch's links listed after", r["status"] == "warn" and r["fix"]["kind"] == "mentions" and "the launch adds 2 more" in r["summary"], r["summary"])
    check("mentions: context is text, not markup", not any("class=" in i["value"] or "<" in i["value"] for i in items))
    # apply: a CRLF page (stockholm) gets its link at the right place, byte-identical otherwise
    before = rd(root, UP + "stockholm.html")
    done, missed = pl.mentions_apply([i for i in items if i["apply"]])
    after = rd(root, UP + "stockholm.html")
    check("apply: every offered link written", len(done) == len([i for i in items if i["apply"]]) and not missed, (len(done), missed))
    check("apply: CRLF page, only the new <a> added", after == before.replace("train down to Malmö for", 'train down to <a href="malmo.html">Malmö</a> for') and after != before)
    check("apply: Malmö Castle / the Malmö train station untouched", "Malmö Castle is not here, and the Malmö train station" in after)
    check("apply: the live field notes were not written", "<a href" not in rd(root, "sweden/field-notes.html").split('class="fn-body"')[1].split("<section")[0])
    r2 = pl.c_mentions(pl._ctx(ctx["set"], None))
    check("mentions: after Link them only the launch's links remain, as a pass", r2["status"] == "pass" and len(r2["items"]) == 2, r2["summary"])
    # hostile or stale items
    s = rd(root, UP + "stockholm.html")
    a = s.index("Malmö Castle")
    d1, m1 = pl.mentions_apply([{"page": UP + "stockholm.html", "at": a, "end": a + 5, "text": "Malmö", "href": "malmo.html"}])
    check("apply: a hand-made item on 'Malmö Castle' is refused", not d1 and len(m1) == 1 and rd(root, UP + "stockholm.html") == s)
    f = rd(root, "sweden/field-notes.html")
    a = f.index("reaches Malmö") + len("reaches ")
    d2, m2 = pl.mentions_apply([{"page": "sweden/field-notes.html", "at": a, "end": a + 5, "text": "Malmö", "href": "../Drafts/Upcoming/sweden/malmo.html"}])
    check("apply: a Drafts/ href into a live page is refused", not d2 and len(m2) == 1 and rd(root, "sweden/field-notes.html") == f)
    d3, m3 = pl.mentions_apply([{"page": "sweden/field-notes.html", "at": "x", "end": 5, "text": "Malmö", "href": "malmo.html"}, {"page": "sweden/field-notes.html"}])
    check("apply: malformed items are skipped, not a crash", not d3 and len(m3) == 2)
    check("href_ok: dead and unsafe hrefs", not pl.href_ok("nope.html", "sweden/field-notes.html") and not pl.href_ok("../../x.html", "sweden/field-notes.html")
          and not pl.href_ok("javascript:x.html", "sweden/field-notes.html") and pl.href_ok("../../../sweden/field-notes.html", UP + "malmo.html"))
    # the tab and the launch's cross-link pass agree once the pages are live
    root2 = Path(root) / "live"
    build(root2, "live")
    pl = point(root2)
    ctx, c = ctx_of(pl)
    tab = sorted((i["page"], i["at"], i["target"]) for i in pl.mention_scan(ctx) if i["apply"])
    cx = cl.run("sweden", apply=False, repoints=False)
    launch = sorted((i["page"], i["at"], i["target"]) for i in cx["applied"])
    check("mentions: the tab offers exactly what the launch's cross-link pass would add", tab == launch and len(tab) >= 5, (tab, launch))
    # a live page that already links into Drafts/
    s = rd(root2, "sweden/stockholm.html")
    wr(root2, "sweden/stockholm.html", s.replace("down to Malmö for", 'down to <a href="../Drafts/Upcoming/sweden/malmo.html">Malmö</a> for'))
    r = pl.c_unlaunched(pl._ctx(ctx["set"], None))
    check("unlaunched: a live page linking into Drafts/ fails", r["status"] == "fail" and any("Drafts/" in d for d in details(r, "sweden/stockholm.html")), r)


def test_checks(root):
    build(root, "draft")
    pl = point(root)
    app_for(pl)
    ctx, c = ctx_of(pl)
    M, S, I, T = UP + "malmo.html", UP + "stockholm.html", UP + "index.html", UP + "sweden-itinerary.html"
    # ---- seo
    r = pl.c_seo(ctx)
    check("seo: a complete set passes", r["status"] == "pass", r["items"])
    live = "sweden/field-notes.html"
    keep = rd(root, live)
    h = keep
    h = re.sub(r'<link rel="canonical"[^>]*>\n', "", h)
    h = re.sub(r'<meta property="og:url"[^>]*>\n', "", h)
    h = re.sub(r', "datePublished": "[^"]*", "dateModified": "[^"]*"', "", h)
    h = re.sub(r'(<meta property="og:title" content=")[^"]*', r"\1Totally Different Old Title That Is Far Longer Than Sixty Characters Allowed Here", h)
    wr(root, live, h)
    d = details(pl.c_seo(pl._ctx(ctx["set"], None)), live)
    for want in ("No canonical link", "No og:url", "No datePublished in the page's JSON-LD", "No dateModified in the page's JSON-LD", "og:title differs from the search title"):
        check("seo live: " + want, want in d, d)
    check("seo live: og:title length", any(x.startswith("og:title is 81 characters") for x in d), d)
    wr(root, live, keep)
    keep = rd(root, M)
    wr(root, M, keep.replace('"headline": "Malmö Guide: The Easy Day Trip from Copenhagen"', '"headline": "Old Working Title"')
       .replace('<link rel="canonical" href="%ssweden/malmo.html">' % D, '<link rel="canonical" href="%sDrafts/Upcoming/sweden/malmo.html">' % D))
    d = details(pl.c_seo(pl._ctx(ctx["set"], None)), M)
    check("seo draft: headline mismatch read on drafts", "The JSON-LD headline does not match the title" in d, d)
    check("seo draft: canonical pointing into Drafts/", any(x.startswith("The canonical link is not this page's address") for x in d), d)
    wr(root, M, re.sub(r"<title>.*?</title>", "<title>%s</title>" % ("A" * 61), keep).replace('<meta name="description" content="A short description of sweden.">', '<meta name="description" content=" ">'))
    d = details(pl.c_seo(pl._ctx(ctx["set"], None)), M)
    check("seo: 61-character title and a blank description", "Search title is 61 characters (60 or fewer)" in d and "No description" in d, d)
    wr(root, M, keep.replace("<title>", '<TITLE lang="en">').replace("</title>", "</TITLE>"))
    check("seo: a <TITLE lang> tag is still read", not details(pl.c_seo(pl._ctx(ctx["set"], None)), M))
    wr(root, M, keep.replace('"headline": "Malmö Guide: The Easy Day Trip from Copenhagen"', '"headline": "Malmö Guide: The Easy Day Trip from Copenhagen - Getawayguide"'))
    check("seo: a brand ending on the headline is not a mismatch", not details(pl.c_seo(pl._ctx(ctx["set"], None)), M))
    wr(root, M, keep)
    hints = pl.kevin_hints(ctx, M)["k-search"]
    wr(root, M, re.sub(r"<title>.*?</title>", "<title>%s</title>" % ("A" * 61), keep))
    check("hint: the tick agrees with the /60 it prints", hints["ok"] is True and pl.kevin_hints(pl._ctx(ctx["set"], None), M)["k-search"]["ok"] is False)
    wr(root, M, keep)
    # ---- internal: SVG map links and card targets
    check("internal: clean set passes (a draft's ../destinations.html menu target is right for its live address)", pl.c_internal(ctx)["status"] == "pass", pl.c_internal(ctx)["items"])
    wr(root, M, keep.replace('<a class="imap-link" href="stockholm.html">', '<a class="imap-link" href="../denmark/copenhagen.html">'))
    keep_i = rd(root, I)
    wr(root, I, keep_i.replace("location.href='malmo.html'", "location.href='malmoo.html'"))
    r = pl.c_internal(pl._ctx(ctx["set"], None))
    check("internal: a dead link inside an SVG map", "A map link to a file that does not exist" in details(r, M), r["items"])
    check("internal: a card that opens a missing page", "A card opens a page that does not exist" in details(r, I), r["items"])
    check("country-page: the article whose card is gone", "No card on the country page" in details(pl.c_country_page(pl._ctx(ctx["set"], None)), M))
    wr(root, M, keep); wr(root, I, keep_i)
    # ---- repeats: the launch's footnote
    foot = '<div class="measure gg-updated">Last updated: October 2026 · Based on firsthand experience · Contains affiliate links</div>\n<section class="xm"'
    for n in (M, S):
        wr(root, n, rd(root, n).replace('<section class="xm"', foot, 1))
    check("repeats: the Last updated footnote is not a repeat", pl.c_repeats(pl._ctx(ctx["set"], None))["status"] == "pass", pl.c_repeats(pl._ctx(ctx["set"], None))["items"])
    same = "<p>This one sentence is here word for word in both of the guides on purpose today.</p>\n<section class=\"xm\""
    for n in (M, T):
        wr(root, n, rd(root, n).replace('<section class="xm"', same, 1))
    check("repeats: a real repeat is still found", pl.c_repeats(pl._ctx(ctx["set"], None))["status"] == "warn")
    wr(root, M, keep)
    # ---- explore: three cards
    check("explore: three cards pass", pl.c_explore(pl._ctx(ctx["set"], None))["status"] == "pass")
    cards = re.findall(r'<a class="xm-c".*?</a>', keep)
    wr(root, M, keep.replace(cards[0], "").replace(cards[1], ""))
    r = pl.c_explore(pl._ctx(ctx["set"], None))
    check("explore: one card is flagged and fixable", "1 card in the Explore More block, three expected" in details(r, M) and r["fix"]["pages"] == [M], r)
    wr(root, M, keep.replace(cards[0], "").replace(cards[1], "").replace(cards[2], ""))
    check("explore: an empty block is flagged", "0 cards in the Explore More block, three expected" in details(pl.c_explore(pl._ctx(ctx["set"], None)), M))
    wr(root, M, keep)
    # ---- cards: share images
    r = pl.c_cards(ctx)
    check("cards: live field notes with their share image pass", not details(r, "sweden/field-notes.html"), r["items"])
    os.remove(Path(root) / "Images/web/og/sweden.jpg")
    r = pl.c_cards(pl._ctx(ctx["set"], None))
    check("cards: the field notes' missing share image file is flagged", "The share image file is missing" in details(r, "sweden/field-notes.html"), r["items"])
    check("cards: a draft country page gets its image at launch (not a warning)", not details(r, I) and any(i["page"] == I and i.get("ok") for i in r["items"]), r["items"])
    wr(root, "Images/web/og/sweden.jpg", "jpg")
    # ---- search
    r = pl.c_search(ctx)
    check("search: live field notes in the index with a photo pass; drafts join at launch", r["status"] == "pass" and len(r["items"]) == 4, r)
    idx = rd(root, "search-index.js")
    wr(root, "search-index.js", idx.replace(', "thumb": "Images/web/dest-cards/sweden.jpg"', ""))
    r = pl.c_search(ctx)
    check("search: a row without its photo is flagged, with the rebuild fix", r["status"] == "warn" and r["fix"]["kind"] == "search"
          and "No photo beside the country in the search results" in details(r), r)
    wr(root, "search-index.js", idx)
    os.remove(Path(root) / "Images/web/dest-cards/sweden.jpg")
    check("search: a thumbnail file that is gone is flagged", "The search photo's file is missing" in details(pl.c_search(ctx)))
    wr(root, "Images/web/dest-cards/sweden.jpg", "jpg")
    # ---- country page
    os.remove(Path(root) / I)
    ctx2, c2 = ctx_of(pl)
    r = pl.c_country_page(ctx2)
    check("country-page: articles and no country page is a warning, not a skip", r["status"] == "warn" and len(r["items"]) == 3, r)
    wr(root, I, keep_i)
    wr(root, "sweden/malmo.html", page("sweden", "malmo.html", "Malmö Guide: The Easy Day Trip from Copenhagen", MALMO))
    ctx3, c3 = ctx_of(pl)
    check("countries: a lone promoted article is listed, live, once", [a["rel"] for a in c3["articles"] if a["rel"].endswith("malmo.html")] == ["sweden/malmo.html"], c3["articles"])
    r = pl.c_country_page(ctx3)
    check("country-page: an article live ahead of its country page", any(x.startswith("Live, but the country page is still a draft") for x in details(r, "sweden/malmo.html")), r)
    os.remove(Path(root) / "sweden/malmo.html")


def test_home_tile_and_navs(root):
    build(root, "draft")
    pl = point(root)
    client = app_for(pl)
    ctx, c = ctx_of(pl)
    r = pl.c_home_tile(ctx)
    check("home tile: full grid + no tile warns BEFORE the launch", r["status"] == "warn" and "the grid is full (10 tiles)" in " ".join(details(r))
          and r["fix"] == {"kind": "no-tile", "label": "No tile on purpose", "pages": ["sweden"]}, r)
    j = client.post("/api/launch/fix", json={"kind": "no-tile", "pages": ["sweden"]})
    check("home tile: 'no tile on purpose' is stored in plan.json", j.status_code == 200 and json.loads(rd(root, ".tmp/prelaunch/plan.json"))["sweden"]["home_tile"] == "none")
    r = pl.c_home_tile(ctx)
    check("home tile: marked -> pass, with a way back", r["status"] == "pass" and r["fix"]["kind"] == "want-tile", r)
    client.post("/api/launch/fix", json={"kind": "want-tile", "pages": ["sweden"]})
    check("home tile: unmarked -> warns again", pl.c_home_tile(ctx)["status"] == "warn")
    check("home tile: a junk country is refused", client.post("/api/launch/fix", json={"kind": "no-tile", "pages": ["../../etc", 5]}).status_code == 400)
    wr(root, "index.html", home(9))                      # a free cell: the launch adds the tile itself
    r = pl.c_home_tile(ctx)
    check("home tile: a free cell -> the launch adds it (pass)", r["status"] == "pass" and any("The launch adds its tile" in i["detail"] for i in r["items"]), r)
    wr(root, "index.html", home(10).replace('href="c1/field-notes.html"', 'href="sweden/field-notes.html"'))
    r = pl.c_home_tile(ctx)
    check("home tile: a field-notes tile before launch is not called 'opens the country page'", r["status"] == "pass" and "open the country page" not in r["summary"]
          and any("until the country page is live" in i["detail"] for i in r["items"]), r)
    only_fn = pl._ctx(["sweden/field-notes.html"], None)
    wr(root, "index.html", home(10))
    check("home tile: field notes only -> no tile expected", pl.c_home_tile(only_fn)["status"] == "pass" and not pl.c_home_tile(only_fn)["items"])
    # ---- draft navs (needs publish_country's nav builder; the scratch destinations page has one country)
    try:
        import update_draft_nav as udn
        by_cont = udn.parse_countries(rd(root, "destinations.html"))
        fresh = udn.build_nav("../../../", by_cont)
    except Exception as e:
        check("draft navs: nav builder available", False, e)
        return
    for n in ("index.html", "malmo.html", "stockholm.html", "sweden-itinerary.html"):
        s = rd(root, UP + n)
        new = udn.nav_swap(s, fresh)
        if new:
            wr(root, UP + n, new)
    r = pl.c_draft_navs(ctx)
    check("draft navs: current menus pass", r["status"] == "pass", r)
    s = rd(root, UP + "malmo.html")
    m = udn.NAV_RE.search(s)
    wr(root, UP + "malmo.html", s[:m.start()] + m.group(0).replace("</div>", "<!-- old menu --></div>", 1) + s[m.end():])
    r = pl.c_draft_navs(ctx)
    check("draft navs: a draft with an old menu is flagged, fixable", r["status"] == "warn" and r["fix"] == {"kind": "draft-navs", "label": "Refresh the draft menus", "pages": [UP + "malmo.html"]}, r)
    check("draft navs: no drafts -> skip", pl.c_draft_navs(only_fn)["status"] == "skip")


def test_api(root):
    build(root, "draft")
    pl = point(root)
    client = app_for(pl)
    ran = []
    real_run = pl.subprocess.run
    pl.subprocess.run = lambda *a, **k: ran.append(a[0]) or type("R", (), {"returncode": 0, "stdout": "ok", "stderr": ""})()
    try:
        for kind in ("explore", "archive"):
            for pages in ([], ["nope/x.html", 5, None], ["../x.html"]):
                r = client.post("/api/launch/fix", json={"kind": kind, "pages": pages})
                check("fix %s %r: refused, nothing run" % (kind, pages), r.status_code == 400 and r.get_json()["ok"] is False and not ran, (r.status_code, ran))
        r = client.post("/api/launch/fix", json={"kind": "explore", "pages": [UP + "malmo.html"]})
        check("fix explore with a real page still runs, on that page only", r.status_code == 200 and len(ran) == 1 and ran[0][-1] == UP + "malmo.html", ran)
        check("fix: pages as a string is refused", client.post("/api/launch/fix", json={"kind": "dates", "pages": "sweden/field-notes.html"}).status_code == 400)
        check("fix relink: retired, writes nothing", client.post("/api/launch/fix", json={"kind": "relink", "items": [{"page": "sweden/field-notes.html"}]}).get_json()["ok"] is False)
    finally:
        pl.subprocess.run = real_run
    check("tick: a junk key is refused", client.post("/api/launch/tick", json={"key": "../../x", "id": "k-search", "done": True}).status_code == 400)
    check("tick: a junk id is refused", client.post("/api/launch/tick", json={"key": "sweden/field-notes.html", "id": "<img src=x>", "done": True}).status_code == 400)
    check("tick: a real page and check are stored", client.post("/api/launch/tick", json={"key": "sweden/field-notes.html", "id": "k-search", "done": True}).status_code == 200
          and client.post("/api/launch/tick", json={"key": "country:sweden", "id": "k-home", "done": True}).status_code == 200
          and sorted(json.loads(rd(root, ".tmp/prelaunch/ticks.json"))) == ["country:sweden", "sweden/field-notes.html"])
    check("plan: a junk country is refused", client.post("/api/launch/plan", json={"country": "../../etc", "field_notes": "retire"}).status_code == 400
          and client.get("/api/launch/plan?country=../sweden").status_code == 400)
    check("plan: a real country is stored", client.post("/api/launch/plan", json={"country": "sweden", "field_notes": "retire"}).get_json()["field_notes"] == "retire"
          and list(json.loads(rd(root, ".tmp/prelaunch/plan.json"))) == ["sweden"])
    client.post("/api/launch/plan", json={"country": "sweden", "field_notes": "keep"})
    check("run: an unknown check is refused", client.post("/api/launch/run", json={"rels": ["sweden/field-notes.html"], "only": ["nope"]}).status_code == 400)
    check("run: only as a list of non-strings is refused", client.post("/api/launch/run", json={"rels": ["sweden/field-notes.html"], "only": [5]}).status_code == 400)
    # `only` as a bare string runs that check (it used to run none)
    rels = ["sweden/field-notes.html"]
    j = client.post("/api/launch/run", json={"rels": rels, "only": "dates"}).get_json()
    for _ in range(100):
        job = client.get("/api/launch/job/" + j["job"]).get_json()
        if job["state"] == "done" and (pl.STATE / ("last-" + pl._key(rels) + ".json")).is_file():
            break
        time.sleep(0.1)
    check("run: only='dates' runs the dates check", list(job["results"]) == ["dates"], job)
    time.sleep(0.3)
    # a last-run file from before the relink check was retired
    f = pl.STATE / ("last-" + pl._key(rels) + ".json")
    d = json.loads(f.read_text(encoding="utf-8"))
    d["results"]["relink"] = {"status": "warn", "summary": "103 links could link to your own article instead of Google Maps",
                              "items": [{"page": rels[0], "apply": True, "text": "x", "target": rels[0], "href": "a.html"}], "fix": {"kind": "relink", "label": "Apply selected"}}
    d["results"]["a-check-that-is-gone"] = {"status": "warn", "summary": "x", "items": []}
    f.write_text(json.dumps(d), encoding="utf-8")
    last = client.post("/api/launch/last", json={"rels": rels}).get_json()
    rl = last["results"]["relink"]
    check("last: an old file's relink offers are never served", rl["status"] == "skip" and not rl["items"] and "fix" not in rl and "a-check-that-is-gone" not in last["results"], rl)
    check("last: malformed bodies answer empty", client.post("/api/launch/last", json={"rels": "abc"}).get_json()["results"] == {}
          and client.post("/api/launch/last", json=[]).get_json()["results"] == {} and client.post("/api/launch/last", json={"rels": [1, 2]}).get_json()["results"] == {})
    # pruning
    old = time.time() - 90 * 86400
    for i in range(4):
        q = pl.STATE / ("last-sweden-old%d.json" % i)
        q.write_text(json.dumps({"rels": rels, "results": {}}), encoding="utf-8")
        os.utime(q, (old - i, old - i))
    junk = pl.STATE / "last-junk.json"
    junk.write_text("{nope", encoding="utf-8")
    os.utime(junk, (old, old))
    fresh_junk = pl.STATE / "last-junk-new.json"
    fresh_junk.write_text("{nope", encoding="utf-8")
    other = pl.STATE / "ticks.json"
    n = pl.prune_last()
    left = sorted(p.name for p in pl.STATE.glob("last-*.json"))
    check("prune: old extra files and an old unreadable one go; the newest two per country, new files and ticks.json stay",
          n == 4 and left == sorted([f.name, "last-sweden-old0.json", "last-junk-new.json"]) and other.is_file(), (n, left))


def test_render_and_dry_run(root):
    import prelaunch_render as pr
    src = io.open(HERE / "prelaunch_render.py", encoding="utf-8").read()
    check("render: the response status is checked", "resp.status" in src and "status != 200" in src)
    check("render: the site is a parameter", "--site" in src and "site + quote(rel)" in src and pr.main.__code__.co_argcount == 2)
    old = os.environ.get("PHOTO_EDITOR_PORT")
    import importlib
    try:
        os.environ["PHOTO_EDITOR_PORT"] = "5016"
        os.environ.pop("PRELAUNCH_SITE", None)
        check("render: a spare server's port is its default site", importlib.reload(pr).SITE == "http://127.0.0.1:5016/site/")
    finally:
        if old is None:
            os.environ.pop("PHOTO_EDITOR_PORT", None)
        else:
            os.environ["PHOTO_EDITOR_PORT"] = old
        importlib.reload(pr)
    check("render: :5003 when nothing says otherwise", old is not None or pr.SITE == "http://127.0.0.1:5003/site/")
    pl = point(root)
    psrc = io.open(HERE / "prelaunch.py", encoding="utf-8").read()
    check("render: the tab passes its own address", '"--site", ctx["site"]' in psrc and "request.host_url" in psrc)
    # the launch tool's dry run sees the new guide in FULL_GUIDES for the later steps, then puts the list back
    import publish_country as pc
    import retire_field_notes as rf
    build(root, "live")
    rf.ROOT = Path(root)
    before = list(pc.FULL_GUIDES)
    seen = {}
    real = rf._finish_steps
    rf._finish_steps = lambda dry, page=None, dest=None: seen.update(guides=[g[3] for g in pc.FULL_GUIDES], dest=dest, dry=dry) or ["ok"]
    try:
        guide = ("Sweden", "se", "europe", "sweden/index.html")
        out = rf._finish(True, "sweden/field-notes.html", dest="DEST", guide=guide)
        check("dry run: later steps see the new guide and the changed destinations page", out == ["ok"] and "sweden/index.html" in seen["guides"] and seen["dest"] == "DEST", seen)
        check("dry run: FULL_GUIDES is put back", pc.FULL_GUIDES == before)
        rf._finish(False, "sweden/field-notes.html", dest="DEST", guide=guide)
        check("real run: FULL_GUIDES is not patched in memory (step 2 wrote the file)", "sweden/index.html" not in seen["guides"] and seen["dest"] is None, seen)
        os.remove(Path(root) / "sweden/index.html")
        rf._finish(True, "sweden/field-notes.html", dest="DEST", guide=guide)
        check("dry run before the country page is live: no guide patched in", "sweden/index.html" not in seen["guides"], seen)
    finally:
        rf._finish_steps = real
    # the stale-nav count of a dry run is made in this process, from the destinations page it is given
    check("dry run: draft navs counted from the given destinations page", rf.draft_navs(True, dest=rd(root, "destinations.html"))[0].startswith("draft navs: nav would change on"))


def main():
    real = {p: p.stat().st_mtime_ns for p in [REAL_ROOT / "index.html", REAL_ROOT / "destinations.html", REAL_ROOT / "search-index.js",
                                              REAL_ROOT / "tools" / "publish_country.py", REAL_ROOT / "sweden" / "field-notes.html"] if p.exists()}
    state = REAL_ROOT / ".tmp" / "prelaunch"
    real_state = {p.name: p.stat().st_mtime_ns for p in state.glob("*.json")} if state.is_dir() else {}
    tmp = tempfile.mkdtemp(prefix="prelaunch_checks_")
    try:
        for i, fn in enumerate((test_twins, test_mentions, test_checks, test_home_tile_and_navs, test_api, test_render_and_dry_run)):
            root = Path(tmp) / ("site%d" % i)
            root.mkdir()
            try:
                fn(root)
            except Exception:                               # a crash is a failure, and the rest still run
                import traceback
                check(fn.__name__ + " crashed", False, traceback.format_exc()[-1500:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    check("real tree untouched", all(p.stat().st_mtime_ns == m for p, m in real.items()))
    check("real .tmp/prelaunch untouched", real_state == ({p.name: p.stat().st_mtime_ns for p in state.glob("*.json")} if state.is_dir() else {}))
    sys.stdout.buffer.write(("%d passed, %d failed\n" % (passed, failed)).encode("utf-8"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

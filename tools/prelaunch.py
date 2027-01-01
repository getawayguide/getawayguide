"""The prelaunch checklist behind the editor's Launch tab (Kevin, 2026-09-30).

Kevin: "a prelaunch checklist tab ... should list out all the checks claude does before launch.
Drop down to choose a country and article. it will show all the claude checks and the checks that
I should do ... There should also be buttons taking me to the right tool to clean these up."

Two lists:
  CLAUDE   deterministic checks that run here, built from workflows/publish_article.md, the
           publish protocol and tools/audit.py, which they import rather than copy (prose_check,
           audit.check_tiers/check_heroes, voice_check, coverage_check, the review store).
  KEVIN    the judgment calls. Each shows what the page says today, so a tick is informed rather
           than from memory, and names the tool that changes it. Ticks live in .tmp/prelaunch/.

The RELINK check (Maps links swapped for links to his own articles) was RETIRED on 2026-11-10. Kevin:
"map links should be linked to map pins like google maps or booking links". It reports nothing and
its Apply writes nothing; a Maps pin or booking link is never rewritten.

Checks read the files on disk. Nothing here writes an article except an explicit Fix from the tab
(the mention links, the photo pipeline, article_dates --fix)."""
import html as H
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

from flask import Blueprint, abort, jsonify, request, send_file

# every child gets a hidden console of its own: under the pythonw launcher a console program
# (git, PowerShell, python.exe) otherwise opens a visible window (QA 2026-10-08)
_NOWIN = 0x08000000 if __import__("sys").platform == "win32" else 0

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
import draft_paths as dp          # where the drafts live (Upcoming / Full Articles / Field Notes; 2026-10-24)
STATE = ROOT / ".tmp" / "prelaunch"            # the last runs' results (a cache); the plan and the ticks: _plan_path, _ticks_path
import state_paths as _state  # noqa: E402  (.tmp/prelaunch, or Drafts/_state/launch once `state_migrate.py --add` moved them)
# None: where state_paths keeps it, asked at each use (2026-12-04: the cloud editor's box lost them when it slept); a test
# sets a path of its own
TICKS = None
ALIASES = TOOLS / "relink_aliases.json"
bp = Blueprint("prelaunch", __name__)
_lock = threading.Lock()


# ----------------------------------------------------------------------------- pages
def _read(p):
    return io.open(p, encoding="utf-8", errors="replace").read()


def safe_rel(r):
    """a page path a request may name: relative, inside the site, an .html file that exists. Returned in ONE
    spelling (forward slashes, no ./, the case the disk has): the compress queue held the same draft under
    five spellings, and a page open under one was compressed under another (stress test 2026-10-15)."""
    if not isinstance(r, str) or not r.lower().endswith(".html") or r.startswith(("/", "\\")) or ":" in r or ".." in r.replace("\\", "/").split("/"):
        return None
    if r.replace("\\", "/").lstrip("./").startswith(".tmp/"):
        return None                                # scratch pages never reach the site-wide pipeline
    p = ROOT / r.replace("\\", "/")
    if not p.is_file():
        return None
    try:
        real, root = p.resolve(), ROOT.resolve()
        if root != real and root not in real.parents:
            return None
        return real.relative_to(root).as_posix()
    except (OSError, ValueError):
        return None


SAFE_HREF = re.compile(r"^(?:\.\./)*[\w-]+(?:/[\w-]+)*\.html(?:#[\w-]+)?$")


def href_ok(href, page):
    """an href the tab may write into `page`: a plain relative .html path that lands on a file, and never a path into
    Drafts/ from a live page (stress test 2026-11-15: "Link them" wrote ../Drafts/Upcoming/sweden/malmo.html into the
    live sweden/malmo.html while a draft and its promoted copy both existed)"""
    if not isinstance(href, str) or not SAFE_HREF.match(href):
        return False
    t = resolve_rel(href, page)
    if not t or t.startswith("..") or not (ROOT / t).is_file():
        return False
    if not page.startswith("Drafts/") and (t.startswith("Drafts/") or "Drafts/" in href):
        return False
    return True


def _text(s):
    return re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _fold(s):
    """lowercase, accents off, punctuation to spaces: 'El Paredón' and 'el paredon' are one name"""
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def kind_of(rel):
    name = rel.rsplit("/", 1)[-1]
    if name == "index.html":
        return "country"
    if name == "field-notes.html":
        return "field-notes"
    if "itinerary" in name:
        return "itinerary"
    if name.startswith("top-10"):
        return "top10"
    return "guide"


def title_of(html):
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
    return _text(m.group(1)) if m else ""


def draft_twins(rel):
    """the draft paths a live page was launched from"""
    if rel.startswith("Drafts/"):
        return []
    c, p = (rel.split("/", 1) + [""])[:2]
    return ["Drafts/%s/%s" % (f, rel) for f in dp.WORK]


def live_twin(rel):
    """where a draft goes when it is published: Drafts/<folder>/<c>/<p> -> <c>/<p>"""
    return dp.live_rel(rel) if rel.startswith("Drafts/") else rel


def fold_twins(rels):
    """one entry per article. A draft and the live page it was promoted to are the same article (a launch copies the
    drafts live and removes them afterwards; in between both exist): the live page is the one readers get, so it stays
    and the draft is dropped. A field-notes draft is the exception, as before: it is the upgraded page that will
    REPLACE the live notes, so the draft stays and the live page is dropped. Before 2026-11-15 both were listed, every
    tab appeared twice, each page "repeated" every sentence of its twin, and Link them linked twins to each other."""
    have, out = set(rels), []
    for r in rels:
        if r.startswith("Drafts/"):
            if kind_of(r) != "field-notes" and (ROOT / live_twin(r)).is_file():
                continue                              # promoted: the live copy stands for it
        elif kind_of(r) == "field-notes" and any(t in have for t in draft_twins(r)):
            continue                                  # an upgraded draft replaces these notes
        if r not in out:
            out.append(r)
    return out


def countries():
    """Every country with something to launch: the draft articles, the draft field notes, and
    the live countries whose articles can be re-checked (El Salvador)."""
    out = {}

    def add(country, rel, status):
        p = ROOT / rel
        h = _read(p)
        c = out.setdefault(country, {"country": country, "label": "", "articles": []})
        c["articles"].append({"rel": rel, "title": title_of(h) or p.stem, "kind": kind_of(rel), "status": status,
                              "live": status == "live" or (ROOT / live_twin(rel)).is_file()})
    for p in dp.draft_pages():                        # Upcoming, Full Articles and Field Notes (2026-10-24)
        rel = p.relative_to(ROOT).as_posix()
        twin = live_twin(rel)
        if kind_of(rel) != "field-notes" and (ROOT / twin).is_file():
            # promoted already: the live copy is the article (fold_twins). It is listed here even when its folder has
            # no country page yet, so a lone promoted article is not invisible
            if 'http-equiv="refresh"' not in _read(ROOT / twin) and not any(a["rel"] == twin for a in out.get(p.parent.name, {}).get("articles", [])):
                add(p.parent.name, twin, "live")
            continue
        add(p.parent.name, rel, "draft")
    for d in sorted(ROOT.iterdir()):
        idx = d / "index.html"
        if d.is_dir() and d.name not in ("Drafts", "archive", ".tmp", "tools") and idx.is_file() and "country-article-card" in _read(idx):
            for p in sorted(d.glob("*.html")):
                rel = p.relative_to(ROOT).as_posix()
                if 'http-equiv="refresh"' in _read(p):        # retired field notes: a redirect, not a page
                    continue
                if not any(a["rel"] == rel for a in out.get(d.name, {}).get("articles", [])):
                    add(d.name, rel, "live")
    for c in list(out):                               # a country's LIVE field notes, while it launches its guide
        if not out[c]["articles"]:
            continue
        fn = ROOT / c / "field-notes.html"
        rel = "%s/field-notes.html" % c
        if fn.is_file() and not any(a["rel"] == rel or a["kind"] == "field-notes" for a in out[c]["articles"]) \
                and 'http-equiv="refresh"' not in _read(fn):
            add(c, rel, "live")
    order = {"field-notes": -1, "country": 0, "itinerary": 1, "top10": 2, "guide": 3}
    for c in out.values():
        keep = set(fold_twins([a["rel"] for a in c["articles"]]))      # one entry per article (a draft and its live copy)
        c["articles"] = [a for a in c["articles"] if a["rel"] in keep]
        c["articles"].sort(key=lambda a: (order.get(a["kind"], 9), a["title"].lower()))
        idx = next((a for a in c["articles"] if a["kind"] == "country"), None)
        c["label"] = (idx["title"] if idx and idx["title"] else c["country"].replace("-", " ").title())
        c["live"] = (ROOT / c["country"] / "index.html").is_file() or (ROOT / c["country"] / "field-notes.html").is_file()
    return sorted(out.values(), key=lambda c: c["label"].lower())


def live_articles():
    """every published full article: the pages a relink may point at today"""
    out = []
    for d in sorted(ROOT.iterdir()):
        idx = d / "index.html"
        if d.is_dir() and d.name not in ("Drafts", "archive", ".tmp", "tools") and idx.is_file() and "country-article-card" in _read(idx):
            out += [p.relative_to(ROOT).as_posix() for p in sorted(d.glob("*.html"))]
    return out


# ----------------------------------------------------------------------------- helpers
ANCHOR = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.S | re.I)
HREF = re.compile(r'\bhref="([^"]*)"', re.I)
GMAPS = re.compile(r"https?://(?:www\.)?(?:google\.[a-z.]+/maps|maps\.google\.[a-z.]+|maps\.app\.goo\.gl|goo\.gl/maps)", re.I)
MASK = re.compile(r"<(script|style|svg)\b.*?</\1>", re.S | re.I)


def body_span(html):
    """where the article's own text is: from the article body to the footer (hero, nav, footer out)"""
    m = re.search(r'class="(?:article-body|artbody|fn-body|fn-content)[^"]*"', html)
    start = m.start() if m else 0
    end = html.find("<footer", start)
    return start, (end if end > 0 else len(html))


# the block ends at its own </section>; the marker is optional, since the editor saves it on its own line and a save once
# dropped it (North Macedonia, 2026-11-10), and the strict pattern then counted the cards' blurbs as this page's prose
XM_RE = re.compile(r'<section class="xm[^>]*>.*?</section>(?:\s*<!-- /explore-more -->)?', re.S)


def body_of(html):
    s, e = body_span(html)
    # the Explore More cards repeat other pages' titles, blurbs and photos by design (tools/explore_more.py):
    # not this page's prose or photos
    return XM_RE.sub("", html[s:e])


def resolve_rel(href, page_rel):
    """a page-relative href to a repo path, or None for anything that is not a local file"""
    h = H.unescape(href).split("#")[0].split("?")[0].strip()
    if not h or re.match(r"^[a-z]+:|^//", h, re.I):
        return None
    from urllib.parse import unquote
    if h.startswith("/"):                               # site-root relative: /Images/web/icons/...
        return os.path.normpath(unquote(h).lstrip("/")).replace("\\", "/")
    return os.path.normpath(os.path.join(os.path.dirname(page_rel), unquote(h))).replace("\\", "/")


def relpath(target, page_rel):
    return os.path.relpath(target, os.path.dirname(page_rel) or ".").replace("\\", "/")


def result(status, summary, items=None, fix=None, tool=None, note=None):
    r = {"status": status, "summary": summary, "items": items or []}
    if fix:
        r["fix"] = fix
    if tool:
        r["tool"] = tool
    if note:
        r["note"] = note
    return r


def count_label(n, one, many=None):
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def agree(n, one, many):
    """the verb after count_label(): "1 page states", "2 pages state" """
    return one if n == 1 else many


# ----------------------------------------------------------------------------- relink (retired 2026-11-10)
# The name rules live in tools/crosslink.py; the names below stay importable for older callers. The relink pass itself
# is gone from crosslink and from this tab: map pins and booking links stay as they are.
import crosslink as cl
GENERIC_NAMES, SLUG_TAILS, PLACE_TAILS = cl.GENERIC_NAMES, cl.SLUG_TAILS, cl.PLACE_TAILS
article_names, name_matches = cl.article_names, cl.name_matches


RELINK_RETIRED = ("Retired 2026-11-10: Google Maps pins and booking links stay as they are (Kevin: \"map links should be "
                  "linked to map pins like google maps or booking links\"). Bare mentions are linked by the check below.")


def relink_scan(ctx):
    """RETIRED 2026-11-10. This used to offer swapping Google Maps links for links to his own articles; Kevin wants map
    pins and booking links kept as they are, so it reports nothing. Do not bring it back."""
    return []


def _title(rel, ctx):
    h = ctx["html"].get(rel) or _read(ROOT / rel)
    return re.sub(r"^(?:The\s+)?(?:Ultimate\s+Guide\s+to\s+)?", "", title_of(h).split("—")[0].split(":")[0].strip(), flags=re.I) or Path(rel).stem


def relink_apply(items):
    """RETIRED 2026-11-10: an existing link (a Maps pin, a booking link) is never rewritten. Writes nothing."""
    return [], list(items or [])


# ----------------------------------------------------------------------------- mentions
# The rules are tools/crosslink.py's, imported, not copied (stress test 2026-11-15): the tab used to look for the first
# mention on a PAGE, only on pages with no link to that article, and never in the field notes, while the launch's
# cross-link pass links the first mention in every SECTION. The tab said "every page links..." and the launch then
# added 13 links to Sweden; and without crosslink's name rules Link them wrote <a>Malmö</a> Castle.
def _raw(rel):
    """the page as the files hold it (newline=""): the offsets a mention item carries are offsets into this text, and
    the apply reads the same way. ctx["html"] is read with newline translation, so on a CRLF page its offsets are not
    the file's."""
    return io.open(ROOT / rel, encoding="utf-8", errors="replace", newline="").read()


def _same_article(a, b):
    return live_twin(a) == live_twin(b)


def mention_scan(ctx):
    """crosslink.scan_mentions over the launching pages: the first bare mention of a sibling article in each section.
    An item is `apply` when the tab can write it today; a link from a live page to a draft cannot be written yet (the
    launch's own cross-link pass adds it once the draft is live), so it is listed as coming, not as a problem."""
    from page_variants import blank_hidden
    cache = {}

    def html_of(rel):
        if rel not in cache:
            cache[rel] = blank_hidden(_raw(rel))
        return cache[rel]
    rels = list(ctx["set"])
    targets = {r: cl.target_info(r, html_of(r)) for r in rels}
    items = []
    for country in ctx["countries"]:
        mine = [r for r in rels if r.split("/")[-2] == country]
        tg = {r: targets[r] for r in mine}
        label = cl.country_label(country, tg)
        for it in cl.scan_mentions(mine, html_of, tg, label):
            src, trel = it["page"], it["target"]
            if _same_article(src, trel):
                continue                              # a draft and its live copy are one article
            can = href_ok(it["href"], src)
            row = {"page": src, "target": trel, "text": it["text"], "at": it["at"], "end": it["end"], "href": it["href"],
                   "apply": can, "value": it["context"][:240], "why": it["why"],
                   "detail": it["detail"] if can else "“%s” gets its link to your %s article at launch (it is still a draft)" % (it["text"], _title(trel, ctx))}
            if not can:
                row["ok"] = True
            items.append(row)
    return items


def mentions_apply(items):
    """wrap each mention in a link to its article. Every item is judged again here, on the file as it is now: the text
    at the recorded offsets must still be the name, bare (not inside a link or a tag), not part of a longer name
    (crosslink.mention_problem), and the href must be one the page may carry (href_ok: resolves, and never into
    Drafts/ from a live page). A page is saved only if every link it had is still there byte for byte."""
    by_page, done, missed = {}, [], []
    for it in items:
        by_page.setdefault(it["page"], []).append(it)
    for page, its in by_page.items():
        p = ROOT / page
        raw = io.open(p, encoding="utf-8", newline="").read()
        masked = cl.MASK.sub(lambda mm: " " * len(mm.group(0)), raw)
        s0, _e0 = cl.body_span(masked)
        s, page_done = raw, []
        for it in sorted(its, key=lambda x: -int(x["at"]) if str(x.get("at", "")).lstrip("-").isdigit() else 0):
            try:
                a, b = int(it["at"]), int(it["end"])
                text, href = it["text"], it.get("href") or ""
            except (KeyError, TypeError, ValueError):
                missed.append(it)
                continue
            if not isinstance(text, str) or not text or a < 0 or b <= a or s[a:b] != text or raw[a:b] != text:
                missed.append(it)
                continue
            if not href_ok(href, page) or _same_article(resolve_rel(href, page) or "", page):
                missed.append(it)                     # a link into Drafts/ from a live page, a self link, a dead link
                continue
            if "<" in text or ">" in text or cl.inside_anchor(raw, a) or cl.inside_anchor(raw, b - 1):
                missed.append(it)                     # hard guard (2026-11-10): text inside an existing link is never linked
                continue
            proper = kind_of(resolve_rel(href, page) or "") == "guide"
            if cl.mention_problem(masked, a, b, text, proper, s0):
                missed.append(it)                     # "Malmö Castle", "the Malmö train station": not the city
                continue
            s = s[:a] + '<a href="%s">%s</a>' % (href, text) + s[b:]
            page_done.append(it)
        before, after = cl._anchor_counts(raw), cl._anchor_counts(s)
        if any(after.get(k, 0) < n for k, n in before.items()):
            missed += page_done                       # an existing link would change: the page is not written
            continue
        done += page_done
        if s != raw:
            io.open(p, "w", encoding="utf-8", newline="").write(s)
    return done, missed


# ----------------------------------------------------------------------------- CLAUDE's checks
def c_prose(ctx):
    import prose_check
    items, errs = [], 0
    for rel in ctx["set"]:
        for f in prose_check.check(ctx["html"][rel]):
            if f["kind"] == "maps":
                continue
            a = f.get("anchor") or {}
            q = (a.get("before", "")[-30:] + "[" + a.get("quote", "") + "]" + a.get("after", "")[:24]).strip()
            errs += f.get("severity") == "error"
            items.append({"page": rel, "detail": f["message"], "value": q, "rule": f["kind"]})
    if not items:
        return result("pass", "No typos, spacing slips, British spellings, em dashes in body prose or leftover notes.")
    return result("fail" if errs else "warn", "%s: %s." % (count_label(len(items), "finding"), ", ".join(sorted({i["rule"] for i in items}))),
                  items, tool={"kind": "review", "label": "Fix in the review margin"})


def c_voice(ctx):
    import voice_check
    items, low = [], 0
    for rel in ctx["set"]:
        if ctx["kind"][rel] in ("country",):
            continue
        try:
            r = voice_check.score(ctx["html"][rel])
        except Exception as e:
            items.append({"page": rel, "detail": "voice check failed: %s" % e})
            continue
        if r.get("score") is None:
            continue
        low += r["score"] < 70
        off = [l for l in r.get("lines", []) if isinstance(l, dict) and not l.get("ok")]
        items.append({"page": rel, "ok": r["score"] >= 70, "detail": "Voice %s (%d words)" % (r["score"], r.get("words", 0)),
                      "value": "; ".join("%s %s, you %s" % (l.get("label"), l.get("value"), l.get("base")) for l in off[:3]) or "on your baseline"})
    if not items:
        return result("pass", "Nothing long enough to score.")
    return result("warn" if low else "pass", "Measured against your published pages: " + ", ".join(
        "%s %s" % (Path(i["page"]).stem, i["detail"].split()[1]) for i in items[:8]), items,
                  tool={"kind": "review", "label": "See it in the editor"})


UPDATED_LINE = re.compile(r'<(div|p)\b[^>]*class="[^"]*\bgg-updated\b[^"]*"[^>]*>.*?</\1>', re.S)


def c_repeats(ctx):
    """a sentence that appears word for word in two of the launching pages (the de-template and
    overlap passes of workflows/publish_article.md, stage 2)"""
    pages = [r for r in ctx["set"] if ctx["kind"][r] != "field-notes"]
    if len(pages) < 2:
        return result("skip", "Needs two or more pages.")
    seen = {}
    for rel in pages:
        # the "Last updated ... Based on firsthand experience ... Contains affiliate links" footnote is the same line
        # on every article by design (tools/updated_line.py): not a repeated sentence
        t = _text(MASK.sub(" ", UPDATED_LINE.sub(" ", body_of(ctx["html"][rel]))))
        for sent in re.split(r"(?<=[.!?])\s+", t):
            w = _fold(sent).split()
            if len(w) >= 9 and not (w[:2] == ["last", "updated"] and "firsthand" in w):
                seen.setdefault(" ".join(w), set()).add(rel)
    items = [{"page": sorted(v)[0], "detail": "Also in " + ", ".join(Path(x).name for x in sorted(v)[1:]), "value": k[:140]}
             for k, v in seen.items() if len(v) > 1]
    if not items:
        return result("pass", "No sentence is repeated word for word across these pages.")
    return result("warn", count_label(len(items), "sentence") + " %s in more than one page." % agree(len(items), "appears", "appear"), items[:40],
                  tool={"kind": "editor", "label": "Open in the editor"})


def c_relink(ctx):
    """retired 2026-11-10 (see relink_scan): says so and offers nothing to apply"""
    return result("skip", RELINK_RETIRED)


MENTION_NOTE = ("The first mention in each section, by the same rules the launch's cross-link pass uses (tools/crosslink.py): "
                "never part of a longer name, never inside an existing link.")


def c_mentions(ctx):
    items = mention_scan(ctx)
    todo = [i for i in items if i["apply"]]
    later = [i for i in items if not i["apply"]]
    if not items:
        return result("pass", "Every section links to the other articles it mentions.", note=MENTION_NOTE)
    if not todo:
        return result("pass", "The launch adds %s from the live pages to the new articles; nothing else is unlinked." % count_label(len(later), "link"),
                      later, note=MENTION_NOTE)
    return result("warn", "%s of places you wrote about %s linked to the article%s." % (
        count_label(len(todo), "mention"), agree(len(todo), "isn't", "aren't"),
        " (and the launch adds %d more from the live pages)" % len(later) if later else ""),
        todo + later, fix={"kind": "mentions", "label": "Link them"}, note=MENTION_NOTE)


def c_unlaunched(ctx):
    """links from a launching page to a draft that is not launching with it: after the publish
    they point at a page that does not exist"""
    items = []
    launching = {live_twin(r) for r in ctx["set"]}
    for rel in ctx["set"]:
        for m in HREF.finditer(ctx["html"][rel]):
            t = resolve_rel(m.group(1), rel)
            if not t or not t.endswith(".html"):
                continue
            if not rel.startswith("Drafts/"):
                # a LIVE page: nothing under Drafts/ is on the site, whether or not that draft is launching
                if t.startswith("Drafts/") or re.search(r"(?:^|/)Drafts/", H.unescape(m.group(1))):
                    items.append({"page": rel, "detail": "A live page links into Drafts/, which is not on the site", "value": H.unescape(m.group(1))})
                continue
            if t.startswith("Drafts/") and live_twin(t) not in launching and not (ROOT / live_twin(t)).is_file():
                items.append({"page": rel, "detail": "Links to %s, a draft that is not in this launch" % Path(t).name, "value": t})
    uniq = {(i["page"], i["value"]): i for i in items}
    items = list(uniq.values())
    if not items:
        return result("pass", "Every article these pages link to is live or launching with them.")
    return result("fail", "%s to drafts that are not launching, or into Drafts/ from a live page: they 404 once these are live." % count_label(len(items), "link"),
                  items, tool={"kind": "editor", "label": "Open in the editor"},
                  note="Move those drafts into this country's launch folder so they launch too, or unlink them.")


def c_internal(ctx):
    items = []
    for rel in ctx["set"]:
        h = ctx["html"][rel]
        ids = re.findall(r'\bid="([^"]+)"', MASK.sub(" ", h))
        for d in sorted({i for i in ids if ids.count(i) > 1}):
            items.append({"page": rel, "detail": "Duplicate id", "value": d})
        idset = set(ids) | set(re.findall(r'\bname="([^"]+)"', h))
        for m in HREF.finditer(MASK.sub(" ", h)):
            href = H.unescape(m.group(1))
            if href.startswith("#") and len(href) > 1 and href[1:] not in idset:
                items.append({"page": rel, "detail": "Anchor with no target", "value": href})
                continue
            t = resolve_rel(href, rel)
            if t and not (ROOT / t).exists():
                items.append({"page": rel, "detail": "Link to a file that does not exist", "value": href})
                continue
            # a link into another page's section: that page must have the anchor (section relinks, 2026-09-30)
            frag = href.split("#", 1)[1] if "#" in href and not href.startswith("#") else ""
            s0, e0 = body_span(h)          # the article's own links: the nav's destinations.html#asia are read by script
            if t and frag and t.endswith(".html") and s0 <= m.start() < e0 and t != "destinations.html":
                other = ctx["html"].get(t) or _read(ROOT / t)
                if not re.search(r'\b(?:id|name)="%s"' % re.escape(frag), other):
                    items.append({"page": rel, "detail": "Links to a section %s does not have" % Path(t).name, "value": href})
        # links the pass above never saw (stress test 2026-11-15): a route map's pins are <a> tags inside an inline
        # <svg>, which MASK blanks, and a card or a hero chip opens its page from onclick="location.href='x.html'"
        extra = set()
        for sv in re.finditer(r"<svg\b.*?</svg>", h, re.S | re.I):
            for m in re.finditer(r'<a\b[^>]*?\b(?:xlink:)?href="([^"]+)"', sv.group(0), re.I):
                extra.add(("A map link to a file that does not exist", H.unescape(m.group(1))))
        for m in re.finditer(r"location\.href\s*=\s*(?:'|&#39;|&apos;)([^'&\"+]+)(?:'|&#39;|&apos;)", MASK.sub(" ", h)):
            extra.add(("A card opens a page that does not exist", H.unescape(m.group(1))))
        for detail, href in sorted(extra):
            t = resolve_rel(href, rel)
            if not t or href.startswith("#") or (ROOT / t).exists():
                continue
            # a draft's menu opens ../destinations.html, right for the page's live address and wrong only for the
            # draft folder's depth: what resolves from where the page will live is not a broken link
            lt = resolve_rel(href, live_twin(rel)) if rel.startswith("Drafts/") else None
            if lt and (ROOT / lt).exists():
                continue
            items.append({"page": rel, "detail": detail, "value": href})
    if not items:
        return result("pass", "Every internal link, anchor, map link, card and table-of-contents entry resolves.")
    return result("fail", count_label(len(items), "broken link") + ".", items, tool={"kind": "editor", "label": "Open in the editor"})


def c_maps_search(ctx):
    items = []
    for rel in ctx["set"]:
        for m in ANCHOR.finditer(MASK.sub(" ", ctx["html"][rel])):
            hm = HREF.search(m.group(1))
            if hm and re.search(r"google\.[a-z.]+/maps/search/|maps\?q=|/maps/search\?", H.unescape(hm.group(1))):
                items.append({"page": rel, "detail": "Still a search", "value": _text(m.group(2))[:60]})
    if not items:
        return result("pass", "Every Google Maps link opens a place, not a results page.")
    return result("fail", "%s still %s the reader on a Google search." % (count_label(len(items), "map link"), agree(len(items), "drops", "drop")), items,
                  tool={"kind": "review", "label": "Resolve in the editor"})


def c_affiliate(ctx):
    """roadmap R2 (2026-11-07): booking links carry no ad-click junk; once Kevin's IDs are in .env and
    AFFILIATE_LINKS=on, every one of a joined program is tagged. Tagging stays OFF until then."""
    import affiliate_links as al
    on, ids = al.enabled(), al.load_ids()
    items = []
    for rel in ctx["set"]:
        for m in ANCHOR.finditer(MASK.sub(" ", ctx["html"][rel])):
            hm = HREF.search(m.group(1))
            if not hm or not hm.group(1).startswith("http"):
                continue
            u = H.unescape(hm.group(1))
            junk = al.junk_in(u)
            if junk:
                items.append({"page": rel, "detail": "Tracking junk (%s)" % ", ".join(junk[:3]), "value": _text(m.group(2))[:60]})
            elif on and al.is_booking(u) and al.tag_url(u, ids, rel)[1]:
                items.append({"page": rel, "detail": "Not tagged with your affiliate ID", "value": _text(m.group(2))[:60]})
    state = ("tagging ON for %s" % ", ".join(k for k in al.ENV_KEYS if k in ids)) if on else \
        "tagging OFF until your IDs are in .env and AFFILIATE_LINKS=on"
    if not items:
        return result("pass", "Every booking link is a clean address (%s)." % state)
    return result("warn", "%s to clean or tag (%s)." % (count_label(len(items), "booking link"), state), items,
                  fix={"kind": "affiliate", "label": "Clean them" + (" and tag them" if on else ""),
                       "pages": sorted({i["page"] for i in items})})


IMGTAG = re.compile(r"<img\b[^>]*>", re.I)


def _attr(tag, name):
    m = re.search(r'\b%s="([^"]*)"' % name, tag, re.I)
    return H.unescape(m.group(1)) if m else None


def c_photos(ctx):
    items = []
    for rel in ctx["set"]:
        for t in IMGTAG.findall(body_of(ctx["html"][rel])):
            src = _attr(t, "src") or ""
            if "/Images/" in src and "/Images/web/" not in src:
                items.append({"page": rel, "detail": "Full-resolution original", "value": src.rsplit("/", 1)[-1]})
    if not items:
        return result("pass", "Every body photo is a compressed web copy.")
    fixable = [r for r in {i["page"] for i in items} if r.startswith(dp.PREFIXES[:2])]
    return result("fail", "%s still at full resolution: a phone downloads the original." % count_label(len(items), "photo"), items,
                  fix={"kind": "photos", "label": "Run the photo pipeline", "pages": fixable} if fixable else None)


def c_tiers(ctx):
    import audit
    pages = [(ROOT / r, r) for r in ctx["set"]]
    have = lambda f: (ROOT / f).is_file()
    items = []
    for g in audit.check_tiers(pages, have) + audit.check_heroes(pages, have):
        for f in g["findings"]:
            if f["rule"] in ("hero-unchecked",):
                continue
            items.append({"page": g["name"], "detail": f["detail"], "value": f.get("value", ""), "sev": f["severity"]})
    if not items:
        return result("pass", "Every <picture> and hero has its phone, tablet and 2x/3x files.")
    high = any(i["sev"] == "high" for i in items)
    fixable = sorted({i["page"] for i in items if i["page"].startswith(dp.PREFIXES[:2])})
    kinds = {}
    for i in items:
        k = "missing files" if "not published" in i["detail"] else "single-size sources" if "single size" in i["detail"] else "no WebP" if "WebP" in i["detail"] else "originals as fallback" if "original" in i["detail"] else "other"
        kinds[k] = kinds.get(k, 0) + 1
    return result("fail" if high else "warn", ", ".join("%d %s" % (n, k) for k, n in sorted(kinds.items(), key=lambda x: -x[1])) + ".", items[:80],
                  fix={"kind": "photos", "label": "Run the photo pipeline", "pages": fixable} if fixable else None)


def c_alt(ctx):
    items = []
    for rel in ctx["set"]:
        for t in IMGTAG.findall(body_of(ctx["html"][rel])):
            full = _attr(t, "src") or ""
            src = full.rsplit("/", 1)[-1]
            if "/flags/" in full or "city-maps" in full or full.lower().endswith(".svg"):
                continue
            alt = _attr(t, "alt")
            if alt is None or not alt.strip():
                items.append({"page": rel, "detail": "No alt text", "value": src})
            elif re.match(r"^(img|dsc|pxl|photo|image)[\s_-]?\d", alt.strip(), re.I) or re.search(r"\.(jpe?g|png|heic|webp)$", alt, re.I) or re.match(r"^[0-9a-f]{16,}$", alt.strip()):
                items.append({"page": rel, "detail": "Alt text is a file name", "value": alt})
    if not items:
        return result("pass", "Every photo describes itself for screen readers and image search.")
    return result("fail", count_label(len(items), "photo") + " without real alt text.", items,
                  tool={"kind": "editor", "label": "Write them in the editor"})


def c_dup_photos(ctx):
    guides = [r for r in ctx["set"] if ctx["kind"][r] == "guide"]
    if len(guides) < 2:
        return result("skip", "Needs two or more guides.")
    seen = {}
    for rel in guides:
        for t in IMGTAG.findall(body_of(ctx["html"][rel])):
            src = _attr(t, "src") or ""
            if "/flags/" in src or "city-maps" in src or "itinerary-maps" in src:
                continue
            stem = re.sub(r"-(?:mob-)?(?:[123]x)$|-mob$", "", src.rsplit("/", 1)[-1].rsplit(".", 1)[0])
            seen.setdefault(stem, set()).add(rel)
    items = [{"page": sorted(v)[0], "detail": "Also in " + ", ".join(Path(x).name for x in sorted(v)[1:]), "value": k}
             for k, v in seen.items() if len(v) > 1]
    if not items:
        return result("pass", "No photo is used in two guides (the itinerary and the top 10 may borrow).")
    return result("warn", count_label(len(items), "photo") + " %s in more than one article." % agree(len(items), "appears", "appear"), items,
                  tool={"kind": "editor", "label": "Open in the editor"})


def c_city_maps(ctx):
    import math
    items, n = [], 0
    for cf in sorted((TOOLS / "city_maps").glob("*.json")):
        try:
            c = json.loads(cf.read_text(encoding="utf-8"))
        except Exception:
            continue
        art = (c.get("article") or "").replace("\\", "/")
        if art not in ctx["set"]:
            continue
        n += 1
        h = ctx["html"][art]
        slug = c.get("slug", cf.stem)
        fig = next((m.group(0) for m in re.finditer(r'<figure class="citymap-fig".*?</figure>', h, re.S)
                    if "city-maps/%s.png" % slug in m.group(0)), None)
        if not fig:
            # a config the page outgrew (gyumri.json still names the field notes, which now carry gyumri-guide): not a
            # missing map but a stale config, and nothing to run (stress test 2026-11-06)
            if re.search(r'city-maps/%s-[a-z0-9-]+\.png' % re.escape(slug), h):
                continue
            items.append({"page": art, "detail": "The %s map is not embedded" % cf.stem, "value": "python tools/city_map.py %s" % cf.stem})
            continue
        pos = {p["name"]: (p["lat"], p["lon"]) for p in c.get("pois", [])}
        for u, name in re.findall(r'<a class="cmrow"[^>]*href="([^"]+)"[^>]*>.*?<span class="nm">([^<]+)</span>', fig, re.S):
            name = H.unescape(name)
            if name not in pos:
                continue
            if not re.search(r"google\.[a-z.]+/maps|maps\.app\.goo\.gl", u):
                continue                            # a Wikipedia (or any other) link is a choice, not a search (2026-11-06)
            if "/maps/place/" not in u:
                items.append({"page": art, "detail": "%s map: %s links to a search" % (cf.stem, name), "value": u[:80]})
                continue
            pts = re.findall(r"!3d(-?[\d.]+)!4d(-?[\d.]+)", u) or re.findall(r"@(-?[\d.]+),(-?[\d.]+)", u)
            if pts:
                la, lo = map(float, pts[-1])
                d = math.hypot((la - pos[name][0]) * 111, (lo - pos[name][1]) * 111 * math.cos(math.radians(la)))
                if d > 3:
                    items.append({"page": art, "detail": "%s map: %s's link lands %.1f km from its pin" % (cf.stem, name, d), "value": u.split("/data=")[0][-60:]})
    for rel in ctx["set"]:
        if ctx["kind"][rel] == "itinerary" and "itinerary-map" not in ctx["html"][rel] and "Suggested Route Overview" not in ctx["html"][rel]:
            items.append({"page": rel, "detail": "No route map", "value": "tools/itinerary_map.py + embed_itinerary_map.py"})
    if not items:
        return result("pass", "%s embedded; every key row lands on its pin." % count_label(n, "city map") if n else "No city maps belong to these pages.")
    return result("warn", count_label(len(items), "map problem") + ".", items, tool={"kind": "maps", "label": "Open the Maps tab"})


def _meta(html, prop, attr="property"):
    m = re.search(r'<meta[^>]*%s="%s"[^>]*content="([^"]*)"' % (attr, re.escape(prop)), html, re.I) or \
        re.search(r'<meta[^>]*content="([^"]*)"[^>]*%s="%s"' % (attr, re.escape(prop)), html, re.I)
    return H.unescape(m.group(1)) if m else None


DOMAIN = "https://getawayguide.io/"
TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.S | re.I)


def page_title(html):
    t = TITLE_RE.search(html)
    return H.unescape(re.sub(r"\s+", " ", t.group(1)).strip()) if t else ""


def live_urls(rel):
    """the addresses a page may call its own once live: https://getawayguide.io/<c>/<page>.html, and for a country
    page the folder address too (greece/index.html's canonical is .../greece/)"""
    lr = live_twin(rel)
    out = {DOMAIN + lr}
    if lr.endswith("/index.html"):
        out.add(DOMAIN + lr[:-len("index.html")])
    return out


def _canonical(html):
    m = re.search(r'<link\b[^>]*rel="canonical"[^>]*>', html, re.I)
    if not m:
        return None
    h = re.search(r'href="([^"]*)"', m.group(0), re.I)
    return H.unescape(h.group(1)) if h else ""


def _norm_title(x):
    """a title for comparing: case and a " - getawayguide" ending aside (Meteora's og:title capitalizes the brand, and a
    title at the 60 cap drops the ending its headline still has)"""
    return re.sub(r"\s*[-–—|]\s*getawayguide\s*$", "", re.sub(r"\s+", " ", x or "").strip(), flags=re.I).casefold()


def _same_title(a, b):
    return _norm_title(a) == _norm_title(b)


def c_seo(ctx):
    """what the publish rules require of every published page (.claude/skills/publish-country/SKILL.md): title and
    og:title 60 or fewer and the same, description under 160 and the same as og:description, rel=canonical equal to
    og:url and to the page's own address, og:type, JSON-LD datePublished + dateModified and a headline matching the
    title. Until 2026-11-15 the canonical, og:url, the dates and the og:title were never read, and the headline was
    skipped on drafts: a live page with all of them removed passed."""
    items = []
    for rel in ctx["set"]:
        h = ctx["html"][rel]
        kind = ctx["kind"][rel]
        title = page_title(h)
        desc = (_meta(h, "description", "name") or "").strip()
        if not title:
            items.append({"page": rel, "detail": "No search title", "sev": "high"})
        elif len(title) > 60:
            items.append({"page": rel, "detail": "Search title is %d characters (60 or fewer)" % len(title), "value": title})
        at_publish = rel.startswith("Drafts/") and kind == "field-notes"
        # an upgraded (Armenia-template) field-notes page leads its title with "<Country> Field Notes"
        # on purpose (Kevin, 2026-11-02; same test as audit.check_seo), so its h1 names that kind too
        lead = re.split(r"\s*(?::|\s[-–—]\s)\s*", title, maxsplit=1)[0].strip()
        fn_titled = kind == "field-notes" and lead.lower().endswith("field notes")
        if "field notes" in title.lower() and not at_publish and not fn_titled:
            items.append({"page": rel, "detail": "“Field Notes” in the title is brand, nobody searches it", "value": title})
        if not desc:
            items.append({"page": rel, "detail": "No description", "sev": "high"})
        elif len(desc) >= 160:
            items.append({"page": rel, "detail": "Description is %d characters (under 160)" % len(desc), "value": desc})
        ogt = _meta(h, "og:title")
        if not (ogt or "").strip():
            items.append({"page": rel, "detail": "No og:title"})
        else:
            if len(ogt.strip()) > 60:
                items.append({"page": rel, "detail": "og:title is %d characters (60 or fewer)" % len(ogt.strip()), "value": ogt})
            if title and not _same_title(ogt, title) and not at_publish:
                items.append({"page": rel, "detail": "og:title differs from the search title", "value": ogt})
        ogd = _meta(h, "og:description")
        if ogd is not None and ogd.strip() != desc:
            items.append({"page": rel, "detail": "og:description differs from the description", "value": ogd[:120]})
        if kind not in ("country",) and (_meta(h, "og:type") or "") != "article" and not at_publish:
            items.append({"page": rel, "detail": "og:type is %r, an article page is \"article\"" % _meta(h, "og:type")})
        # canonical + og:url: the page's own live address, and the same one. A field-notes draft gets both from the
        # publish; everything else must carry them (the launch of a full-article country does not write them)
        canon, ogu, want = _canonical(h), _meta(h, "og:url"), live_urls(rel)
        if not at_publish or canon is not None or ogu is not None:
            if not canon:
                if not at_publish:
                    items.append({"page": rel, "detail": "No canonical link"})
            elif canon not in want:
                items.append({"page": rel, "detail": "The canonical link is not this page's address (%s)" % sorted(want)[-1], "value": canon})
            if not ogu:
                if not at_publish:
                    items.append({"page": rel, "detail": "No og:url"})
            elif ogu not in want:
                items.append({"page": rel, "detail": "og:url is not this page's address (%s)" % sorted(want)[-1], "value": ogu})
            if canon and ogu and canon != ogu and canon in want and ogu in want:
                items.append({"page": rel, "detail": "The canonical link and og:url differ", "value": "%s / %s" % (canon, ogu)})
        ld = re.search(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', h, re.S)
        if ld and '"headline"' in ld.group(1):
            hm = re.search(r'"headline"\s*:\s*"((?:[^"\\]|\\.)*)"', ld.group(1))
            try:
                head = json.loads('"%s"' % hm.group(1)) if hm else ""
            except Exception:
                head = hm.group(1) if hm else ""
            if hm and title and _norm_title(H.unescape(head)) not in _norm_title(title) and not at_publish:
                items.append({"page": rel, "detail": "The JSON-LD headline does not match the title", "value": head})
        if kind != "country" and not at_publish:        # a country page is a card grid: no Article block
            for key in ("datePublished", "dateModified"):
                if not (ld and re.search(r'"%s"\s*:\s*"\d{4}-\d\d-\d\d' % key, ld.group(1))):
                    items.append({"page": rel, "detail": "No %s in the page's JSON-LD" % key})
        if kind == "field-notes" and not at_publish:
            h1 = title_of(h)
            want_h1 = "field notes" if fn_titled else "travel guide"
            if h1 and not h1.lower().endswith(want_h1):
                items.append({"page": rel, "detail": ("A field-notes page titled as field notes has the headline “<Country> Field Notes”"
                                                      if fn_titled else "A country guide headline reads “<Country> Travel Guide”"), "value": h1})
    note = ("A field-notes draft gets its keyword title, headline, og:type, canonical link, og:url and JSON-LD dates from the "
            "publish (publish_country.py step 8). Every other page must carry them already: the launch does not write them.")
    if not items:
        return result("pass", "Titles, descriptions, share tags, canonical links and dates are in place and within length.", note=note)
    high = any(i.get("sev") == "high" for i in items)
    return result("fail" if high else "warn", count_label(len(items), "metadata problem") + ".", items,
                  tool={"kind": "seo", "label": "Open the Search tab"}, note=note)


def c_dates(ctx):
    import article_dates as ad
    items = []
    for rel in ctx["set"]:
        h = ctx["html"][rel]
        b, j = ad.BYLINE.search(h), ad.JSONLD.search(h)
        if b and j and ad.iso(b.group(2)) and ad.iso(b.group(2)) != j.group(2):
            items.append({"page": rel, "detail": "The date under the subtitle says %s, dateModified says %s" % (b.group(2), j.group(2))})
    if not items:
        return result("pass", "The date under each subtitle agrees with the page's dateModified.")
    return result("warn", count_label(len(items), "page") + " %s two different dates." % agree(len(items), "states", "state"), items,
                  fix={"kind": "dates", "label": "Settle them (article_dates --fix)", "pages": [i["page"] for i in items]})


def _thumbs(ctx, rel):
    try:
        from urllib.parse import quote
        return ctx["client"].get("/api/thumbs?rel=" + quote(rel)).get_json() or {}
    except Exception:
        return {}


def _covers_current(rel, slots):
    """Covers' reading of an article's thumbnails (tools/hero_picker.py /thumb_current), or None"""
    import urllib.request
    try:
        req = urllib.request.Request("http://127.0.0.1:5004/thumb_current", data=json.dumps({"rel": rel, "slots": slots}).encode(),
                                     headers={"Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(req, timeout=120))
    except Exception:
        return None


def _og_file(html):
    """(the og:image as written, its repo path or None)"""
    og = _meta(html, "og:image") or ""
    m = re.match(r"https?://(?:www\.)?getawayguide\.io/(.+)$", og)
    from urllib.parse import unquote
    return og, (unquote(m.group(1).split("?")[0]) if m else None)


def c_cards(ctx):
    """the country-page card and the share image: present, this article's own, and one photo. A country page and a
    field-notes page have no card, but they are shared too: their share image must be a file that exists (stress test
    2026-11-15: Images/web/og/sweden.jpg deleted, nothing noticed)."""
    items, recut, will = [], [], []
    for rel in ctx["set"]:
        draft = rel.startswith("Drafts/")
        if ctx["kind"][rel] in ("country", "field-notes"):
            og, f = _og_file(ctx["html"][rel])
            what = "country page" if ctx["kind"][rel] == "country" else "field notes"
            if og and f and (ROOT / f).is_file():
                continue
            if draft:               # the launch cuts it (retire_field_notes 5a, gen_og_images.ensure)
                will.append({"page": rel, "ok": True, "detail": "The %s get%s a share image at launch" % (what, "s" if what == "country page" else "")})
            elif not og:
                items.append({"page": rel, "detail": "No share image on the %s" % what})
            else:
                items.append({"page": rel, "detail": "The share image file is missing", "value": og.rsplit("/", 1)[-1]})
            continue
        d = _thumbs(ctx, rel)
        sl = {s["key"]: s for s in d.get("slots", [])}
        card, og = (sl.get("card") or {}).get("img") or "", (sl.get("og") or {}).get("img") or ""
        if not card:
            items.append({"page": rel, "detail": "No card on the country page"})
        elif "/dest-cards/" in card:
            items.append({"page": rel, "detail": "The card is still the country's placeholder photo", "value": card.rsplit("/", 1)[-1]})
        country = rel.split("/")[-2]
        own_card = bool(card) and "/dest-cards/" not in card
        if not og:
            items.append({"page": rel, "detail": "No share image"})
        elif og.rsplit("/", 1)[-1] in ("%s.jpg" % country, "og-image.jpg"):
            if draft and own_card:
                # the launch cuts <country>-<page>.jpg from the card's photo itself (gen_og_images.ensure): nothing for
                # Kevin to do, so not a warning on every draft (stress test 2026-11-15)
                will.append({"page": rel, "ok": True, "detail": "Gets its own share image at launch, cut from its card photo"})
            else:
                items.append({"page": rel, "detail": "The share image is the country's, not this article's", "value": og.rsplit("/", 1)[-1]})
        elif own_card:
            cur = _covers_current(rel, d.get("slots", []))
            if cur and cur.get("og") and cur["og"].get("how") == "recut" and not (cur.get("photo") or {}).get("path", "").startswith("web:"):
                items.append({"page": rel, "detail": "The share image is not cut from the card's photo", "value": og.rsplit("/", 1)[-1]})
                recut.append(rel)
    if not items:
        return result("pass", "The launch cuts %s; every other page has its own card photo and share image." % count_label(len(will), "share image") if will
                      else "Every article has its own card photo and share image, cut from the same photo, and the country page and field notes have theirs.", will)
    return result("warn", count_label(len(items), "thumbnail problem") + ".", items + will,
                  tool={"kind": "thumbs", "label": "Open Thumbnails"},
                  fix={"kind": "share", "label": "Cut the share image from the card", "pages": recut} if recut else None)


# ----------------------------------------------------------------------------- the site search (stress test 2026-11-15)
def _search_index():
    f = ROOT / "search-index.js"
    try:
        return json.loads(f.read_text(encoding="utf-8").partition("=")[2].rstrip().rstrip(";"))
    except Exception:
        return None


def c_search(ctx):
    """every live page is in the site search, and its row has a photo. gen_search_index.py writes the index without
    photos, so every rebuild drops all of them until build_search_thumbs.py runs (North Macedonia, 2026-11-10); the
    launch runs both, and this catches an index left without them, or a thumbnail file that is gone."""
    live = [r for r in ctx["set"] if not r.startswith("Drafts/")]
    drafts = [r for r in ctx["set"] if r.startswith("Drafts/")]
    will = [{"page": r, "ok": True, "detail": "Joins the site search at launch"} for r in drafts]
    if not live:
        return result("pass", "The launch adds these pages to the site search.", will) if will else result("skip", "No live page in this set.")
    idx = _search_index()
    if idx is None:
        return result("fail", "search-index.js is missing or unreadable.", [{"page": live[0], "detail": "No search index", "sev": "high"}],
                      fix={"kind": "search", "label": "Rebuild the search index and its photos", "pages": live})
    arts = {a.get("url"): a for a in idx.get("articles", [])}
    lands = {c.get("url", "").split("/")[0]: c for c in idx.get("countries", [])}
    pages = {p.get("url") for p in idx.get("pages", [])}
    items = []

    def photo(entry, rel, what):
        t = (entry or {}).get("thumb")
        if not t:
            items.append({"page": rel, "detail": "No photo beside %s in the search results" % what})
        elif not (ROOT / t).is_file():
            items.append({"page": rel, "detail": "The search photo's file is missing", "value": t.rsplit("/", 1)[-1]})
    for rel in live:
        k, country = ctx["kind"][rel], rel.split("/")[0]
        if k == "country":
            c = lands.get(country)
            if not c:
                items.append({"page": rel, "detail": "The country is not in the site search"})
            elif c.get("url") != rel:
                items.append({"page": rel, "detail": "The search opens %s for this country, not the country page" % c.get("url")})
            else:
                photo(c, rel, "the country")
        elif k == "field-notes":
            if rel not in pages and rel not in arts and (lands.get(country) or {}).get("url") != rel:
                items.append({"page": rel, "detail": "Not in the site search"})
            elif (lands.get(country) or {}).get("url") == rel:
                photo(lands[country], rel, "the country")
        else:
            if rel not in arts:
                items.append({"page": rel, "detail": "Not in the site search"})
            else:
                photo(arts[rel], rel, "this article")
    if not items:
        return result("pass", "Every live page is in the site search, with its photo." + (" The launch adds the drafts." if will else ""), will)
    return result("warn", count_label(len(items), "search problem") + ".", items + will,
                  fix={"kind": "search", "label": "Rebuild the search index and its photos", "pages": sorted({i["page"] for i in items})})


def c_draft_navs(ctx):
    """a draft's menu is the site's current one. Every launch changes the menu (a new guide, its green dot) and
    refreshes every draft's copy (tools/update_draft_nav.py, nav block only); this catches drafts left with an old
    menu, as North Macedonia's launch left them (2026-11-10)."""
    drafts = [r for r in ctx["set"] if r.startswith("Drafts/")]
    if not drafts:
        return result("skip", "No drafts in this set.")
    try:
        import update_draft_nav as udn
        by_cont = udn.parse_countries(_raw("destinations.html"))
    except Exception as e:
        return result("error", "The menu could not be built: %s" % str(e)[:140])
    navs, items = {}, []
    for rel in drafts:
        cur = _raw(rel)
        if '<div class="nav-dropdown' not in cur:
            continue
        pfx = dp.depth_prefix(rel)
        if pfx not in navs:
            navs[pfx] = udn.build_nav(pfx, by_cont)
        try:
            new = udn.nav_swap(cur, navs[pfx])
        except AssertionError:
            new = None
        if new is not None and new != cur:
            items.append({"page": rel, "detail": "The menu is an older one than the site's"})
    if not items:
        return result("pass", "Every draft carries the site's current menu.")
    return result("warn", count_label(len(items), "draft") + " %s an old menu." % agree(len(items), "carries", "carry"), items,
                  fix={"kind": "draft-navs", "label": "Refresh the draft menus", "pages": [i["page"] for i in items]},
                  note="Only the menu block is rewritten, byte for byte around it (tools/update_draft_nav.py).")


def c_country_page(ctx):
    arts = [r for r in ctx["set"] if ctx["kind"][r] not in ("country", "field-notes")]
    idx = (next((r for r in ctx["set"] if ctx["kind"][r] == "country"), None)
           or next((r for r in ctx["all_country"] if r.endswith("/index.html") and not r.startswith("Drafts/")), None)
           or next((r for r in ctx["all_country"] if r.endswith("/index.html")), None))
    if not idx:
        if not arts:
            return result("skip", "This country has no country page.")
        # articles and no country page at all (stress test 2026-11-15: this was a skip, and a lone promoted article
        # was flagged nowhere): nothing on the site would list them
        return result("warn", "%s and no country page: nothing on the site would list %s." % (
            count_label(len(arts), "article"), agree(len(arts), "it", "them")),
            [{"page": r, "detail": "No country page to carry its card" + ("" if r.startswith("Drafts/") else " (and this one is live already)")} for r in arts],
            tool={"kind": "editor", "label": "Open in the editor"})
    h = _read(ROOT / idx)
    items = []
    for rel in arts:
        name = rel.rsplit("/", 1)[-1]
        if ("location.href='%s'" % name) not in h and ('href="%s"' % name) not in h:
            items.append({"page": rel, "detail": "No card on the country page", "value": idx})
        if idx.startswith("Drafts/") and not rel.startswith("Drafts/"):
            items.append({"page": rel, "detail": "Live, but the country page is still a draft: nothing on the site lists it", "value": idx})
    if not items:
        return result("pass", "Every launching article has a card on the country page.")
    return result("warn", count_label(len({i["page"] for i in items}), "article") + " missing from the country page, or live ahead of it.", items,
                  tool={"kind": "editor-page", "label": "Open the country page", "rel": idx})


def c_home_tile(ctx):
    """the home page's Explore tile for a guide country opens its country page, not the field notes (Kevin, 2026-10-24:
    "Turkiye card on home should link to the index card"). The launch does it (retire_field_notes step 1b).
    A country with NO tile: the launch adds one in a free cell, but with the grid full it writes nothing and logs ACTION
    NEEDED, which nobody saw until after North Macedonia's launch (2026-11-10). So this asks the launch tool itself,
    before the launch (retire_field_notes._home_tile, dry), and warns then. A country that has no tile on purpose
    (Serbia) is marked so from the tab; the mark lives in .tmp/prelaunch/plan.json as home_tile: "none"."""
    h = _read(ROOT / "index.html"); dest = _read(ROOT / "destinations.html")
    plan = load_plan()
    items, will, noted, untiled, marked = [], [], [], [], []
    for country in ctx["countries"]:
        live = (ROOT / country / "index.html").is_file()
        guide = live or any(ctx["kind"][r] == "country" and r.split("/")[-2] == country for r in ctx["set"])
        m = re.search(r'<a class="tile" href="%s/(field-notes|index)\.html">.*?</a>' % re.escape(country), h, re.S)
        if not m:
            if not guide:
                continue                              # field notes only: most countries have no tile, by design
            if (plan.get(country) or {}).get("home_tile") == "none":
                noted.append({"page": "index.html", "ok": True, "value": country, "detail": "No home tile, on purpose (your choice)"})
                marked.append(country)
                continue
            try:
                import retire_field_notes as rf
                line = rf._home_tile(country, dry=True)[0][-1]
            except Exception as e:
                line = "ACTION NEEDED index.html: could not work out the home tile (%s)" % str(e)[:100]
            needed = line.startswith("ACTION NEEDED")
            line = re.sub(r"^(ACTION NEEDED )?index\.html: ", "", line)
            if needed:
                items.append({"page": "index.html", "value": country, "detail": rf_plain(line)})
                untiled.append(country)
            else:
                will.append({"page": "index.html", "ok": True, "value": country, "detail": "The launch adds its tile (%s)" % line})
            continue
        if not live:
            will.append({"page": "index.html", "ok": True, "detail": "The tile opens the field notes until the country page is live; the launch rewires it", "value": country})
            continue
        if m.group(1) != "index" or "Read Guide" not in m.group(0):
            items.append({"page": "index.html", "detail": "The home tile still opens the field notes / says Read Notes", "value": country})
        # the destinations card: opens the country page, wears the badge, says Read Guide (Kevin, 2026-10-24)
        dc = re.search(r"<div class=\"home-dest-card\"[^>]*location\.href='%s/(field-notes|index)\.html'[^>]*>.*?art-card-btn\">([^<]*)</span>" % re.escape(country), dest, re.S)
        if dc and (dc.group(1) != "index" or dc.group(2) != "Read Guide" or "art-card-badge" not in dc.group(0)):
            items.append({"page": "destinations.html", "detail": "The destinations card should open the country page, wear the In-Depth badge and say Read Guide", "value": country + " (" + dc.group(2) + ")"})
        # the map's entry: its url is what the hover box reads ("Read Guide" for an index.html url)
        me = re.search(r'"[A-Z]{2}":\s*\{\s*name:\s*"[^"]*",\s*url:\s*"%s/(field-notes|index)\.html"' % re.escape(country), dest)
        if me and me.group(1) != "index":
            items.append({"page": "destinations.html", "detail": "The map's entry still opens the field notes, so its hover box says Field Notes", "value": country})
    if items:
        if untiled:
            return result("warn", "%s no tile under Explore by Destination and the launch cannot add one by itself." % (
                "%s has" % untiled[0].replace("-", " ").title() if len(untiled) == 1 else "%d countries have" % len(untiled)),
                items + will + noted, fix={"kind": "no-tile", "label": "No tile on purpose", "pages": untiled},
                note="Tell Claude which tile makes way (the launch then runs with --replace-tile=<slug>), or press the button "
                     "if this country should have no home tile.")
        return result("warn", count_label(len(items), "card") + " not treating this as a guide country (the launch tool's steps 1 and 1b fix it: python tools/retire_field_notes.py <slug> --keep-field-notes).", items + will + noted)
    if not ctx["countries"]:
        return result("pass", "No country in this set.")
    if noted and not will:
        return result("pass", "No home tile, as you chose; the destinations card is in order.", noted,
                      fix={"kind": "want-tile", "label": "It should have a tile", "pages": marked})
    if will or noted:
        return result("pass", "The launch sets up the home tile: nothing to do before it.", will + noted)
    if not any((ROOT / c / "index.html").is_file() for c in ctx["countries"]):
        return result("pass", "Not a guide country yet: no home tile is expected.")
    return result("pass", "The home tile and the destinations card open the country page and say Read Guide.")


def rf_plain(line):
    """the launch tool's ACTION NEEDED line in the tab's words"""
    m = re.search(r"has no tile under Explore by Destination and the grid is full \((\d+) tiles, (\d+) a row\)\.[^;]*(?:; field-notes tiles: (.*))?$", line)
    if not m:
        return re.sub(r"^ACTION NEEDED\s*", "", line)
    return "No home tile, and the grid is full (%s tiles): the launch adds none until you say which tile makes way%s" % (
        m.group(1), (" (field-notes tiles: %s)" % m.group(3)) if m.group(3) else "")


def c_guide_cards(ctx):
    """a kept field-notes page carries the guide card under each city whose guide is live (tools/guide_cards.py;
    Kevin, 2026-10-23). The launch adds them (retire_field_notes.py, step 5b); this says which, and catches a guide
    that went live without one."""
    import guide_cards as gc
    launching = {r.rsplit("/", 1)[-1] for r in ctx["set"] if ctx["kind"][r] not in ("country", "field-notes")}
    will, missing, pages = [], [], []
    for country in ctx["countries"]:
        fn = ROOT / country / "field-notes.html"
        rel = "%s/field-notes.html" % country
        if not fn.is_file() or not gc.published(fn):
            continue
        if field_notes_plan(country) == "retire":
            continue
        live_guides = gc.guide_files(ROOT / country)
        for sec, guide in gc.section_guides(fn, live_guides | launching):
            live = guide in live_guides
            if live and not gc.has_card(fn, guide):
                missing.append({"page": rel, "detail": "Guide is live, no card in this section", "value": "#%s -> %s" % (sec, guide)})
                pages.append(rel)
            elif not live and guide in launching:
                will.append({"page": rel, "detail": "Gets its guide card at launch", "value": "#%s -> %s" % (sec, guide)})
    if missing:
        return result("warn", count_label(len(missing), "field-notes section") + " without the card for %s guide." % agree(len(missing), "its", "their"),
                      missing + will, fix={"kind": "guide-cards", "label": "Add the guide cards", "pages": sorted(set(pages))})
    if will:
        return result("pass", "The launch adds %s to the field notes." % count_label(len(will), "guide card"), will)
    return result("pass", "No field-notes section needs a guide card.")


def c_folders(ctx):
    """a launching country's live folder holds live pages only (Kevin, 2026-10-24: "remove any files that are not online
    anymore like armenia field notes, those belong in the archive folder. Add this to the launch process"). A retired
    page's address is a 301 in _redirects and the page lives in Drafts/.Archive (tools/site_archive.py); the retire step
    of a launch does it, and this catches a stub or a stray file left in the folder."""
    import site_archive
    items = [{"page": rel, "detail": "A redirect stub: the address belongs in _redirects, the page in Drafts/.Archive" if kind == "stub"
              else "Not a page: it belongs in Drafts/.Archive", "value": detail if kind == "stub" else rel.split("/")[-1]}
             for kind, rel, detail in site_archive.plan(ctx["countries"])]
    if not items:
        return result("pass", "Each country folder holds its live pages and nothing else.")
    return result("warn", count_label(len(items), "file") + " in the country folder that is not on the site.", items,
                  fix={"kind": "archive", "label": "Move them to the archive", "pages": sorted({i["page"] for i in items})})


def c_explore(ctx):
    """every launching page ends with the three Explore More cards (tools/explore_more.py; Kevin, 2026-10-23). The
    launch picks them again across the site; this catches a page that never got them, or a card pointing at a
    page that is not there."""
    items, pages, will = [], [], []
    for rel in ctx["set"]:
        if ctx["kind"][rel] == "country":
            continue
        h = ctx["html"][rel]
        if 'id="explore-more"' not in h:
            if rel.startswith("Drafts/"):                     # a draft gets its cards when it goes live
                will.append({"page": rel, "detail": "Gets its Explore More cards at launch"})
            else:
                items.append({"page": rel, "detail": "No Explore More cards"}); pages.append(rel)
            continue
        n = h.count('id="explore-more"')
        if n > 1:        # the itinerary layout's "xm measure" block went unrecognized and stacked a copy per run (2026-10-24)
            items.append({"page": rel, "detail": "%d Explore More blocks stacked on one page" % n}); pages.append(rel)
        elif h.count("<!-- /explore-more -->") < n:      # an editor save dropped it (North Macedonia, 2026-11-10)
            items.append({"page": rel, "detail": "The Explore More block lost its closing marker (picking the cards again repairs it)"}); pages.append(rel)
        for t in re.findall(r'class="xm-c" href="([^"]+)"', h):
            if not (ROOT / rel).parent.joinpath(t.split("#")[0]).resolve().is_file():
                items.append({"page": rel, "detail": "An Explore More card points at a page that is not there", "value": t}); pages.append(rel)
        if n == 1:                                       # three cards, not one or none (stress test 2026-11-15)
            blk = XM_RE.search(h)
            cards = len(re.findall(r'class="xm-c"', blk.group(0))) if blk else 0
            if cards != 3:
                items.append({"page": rel, "detail": "%s in the Explore More block, three expected" % count_label(cards, "card")}); pages.append(rel)
    if not items:
        return result("pass", "The launch adds the Explore More cards to %s; every live page has three that resolve." % count_label(len(will), "draft") if will
                      else "Every page ends with three Explore More cards that resolve.", will)
    return result("warn", count_label(len(items), "Explore More problem") + ".", items,
                  fix={"kind": "explore", "label": "Pick the cards again", "pages": sorted(set(pages))})


def c_coverage(ctx):
    import coverage_check as cc
    out = []
    for country in ctx["countries"]:
        fn = ROOT / country / "field-notes.html"
        if not fn.exists():
            fn = next(iter(dp.field_notes(country)), fn)
        arts = dp.articles(country) or sorted(p for p in (ROOT / country).glob("*.html") if p.name != "field-notes.html")
        if not fn.exists() or not arts:
            continue
        texts = [cc.prose(p) for p in arts]
        linked = cc.article_places(arts)
        for n, u in cc.linked_names(fn):
            if not cc.covered(n, texts) and not (cc.place_keys(H.unescape(u)) & linked):
                out.append({"page": fn.relative_to(ROOT).as_posix(), "detail": "In the field notes, in no article", "value": n})
    if not out:
        return result("pass", "Every place in the field notes made it into an article.")
    return result("warn", count_label(len(out), "place") + " from the field notes %s in no article." % agree(len(out), "is", "are"), out,
                  tool={"kind": "editor", "label": "Open in the editor"})


def c_render(ctx):
    """load each page at phone, tablet and desktop width: broken images, sideways scroll, script errors"""
    args = [sys.executable, str(TOOLS / "prelaunch_render.py")] + (["--site", ctx["site"]] if ctx.get("site") else []) + list(ctx["set"])
    try:
        pr = subprocess.Popen(args, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              encoding="utf-8", errors="replace", creationflags=_NOWIN)
        def follow():                                  # "3/10" lines on stderr: the tab shows the progress
            for line in pr.stderr:
                if line.startswith("PROGRESS ") and ctx.get("progress"):
                    ctx["progress"]("page %s of %s" % tuple(line.split()[1].split("/")))
        tf = threading.Thread(target=follow, daemon=True); tf.start()
        # stdout on its own reader: communicate() also read stderr, so it and follow() took turns with
        # the PROGRESS lines and only 1 or 2 of 7 to 10 reached the tab (stress test 2026-10-09)
        chunks = []
        to = threading.Thread(target=lambda: chunks.append(pr.stdout.read()), daemon=True); to.start()
        pr.wait(timeout=900)
        to.join(timeout=60)
        out = "".join(chunks)
        data = json.loads((out or "").strip().splitlines()[-1])
    except Exception as e:
        try: pr.kill()
        except Exception: pass
        return result("error", "The render check could not run: %s" % str(e)[:160])
    items = []
    at = lambda w: "%s px on a 1x screen" % w[:-3] if w.endswith("@1x") else "%s px" % w
    for rel, widths in data.items():
        for w, f in widths.items():
            for b in f.get("broken", []):
                items.append({"page": rel, "detail": "Broken image at %s" % at(w), "value": b, "sev": "high"})
            if f.get("overflow"):
                items.append({"page": rel, "detail": "Scrolls sideways at %s (%dpx wide)" % (at(w), f["overflow"]), "value": f.get("wide", "")})
            for x in f.get("soft", [])[:8]:
                items.append({"page": rel, "detail": "Soft at %s" % at(w), "value": x})
            for e in f.get("errors", [])[:3]:
                items.append({"page": rel, "detail": "Script error at %s" % at(w), "value": e[:140]})
            if f.get("error"):
                items.append({"page": rel, "detail": "Did not load at %s" % at(w), "value": f["error"][:140], "sev": "high"})
    if not items:
        return result("pass", "Loads clean and sharp at 393, 820 and 1440 px, and at 1440 on a 1x monitor: no broken images, no soft photos, no sideways scroll, no script errors.")
    high = any(i.get("sev") == "high" for i in items)
    return result("fail" if high else "warn", count_label(len(items), "render problem") + ".", items,
                  tool={"kind": "preview", "label": "Preview it"})


PASS_TEXT = {
    "prose": "No typos, spacing slips, British spellings, em dashes or leftover notes here.",
    "repeats": "No sentence here appears word for word in another page.",
    "relink": "Retired: Google Maps pins and booking links stay as they are.",
    "mentions": "Every mention here of a place you wrote about links to it.",
    "unlaunched": "Every article this page links to is live or launching with it.",
    "internal": "Every link, anchor and table-of-contents entry here resolves.",
    "maps-search": "Every Google Maps link here opens a place.",
    "photos": "Every photo here is a compressed web copy.",
    "tiers": "Every photo here has its phone, 2x and 3x files.",
    "alt": "Every photo here has real alt text.",
    "dup-photos": "No photo here is used in another guide.",
    "city-maps": "Its maps are embedded and every key row lands on its pin.",
    "seo": "Title, description, share tags, canonical link and dates are in place and within length.",
    "cards": "It has its own card and share image, cut from the same photo.",
    "search-index": "It is in the site search, with its photo.",
    "draft-navs": "Its menu is the site's current one.",
    "explore": "It ends with three Explore More cards that resolve.",
    "dates": "The date under the subtitle matches dateModified.",
    "render": "Loads clean and sharp at 393, 820 and 1440 px.",
}


def _short(rel, ctx):
    """what the tab calls a page: Yerevan, Itinerary, Top 10 (launch.js shortTitle)"""
    k = ctx["kind"].get(rel) or kind_of(rel)
    if k != "guide":
        return {"itinerary": "Itinerary", "top10": "Top 10", "country": "Country page", "field-notes": "Field notes"}.get(k, Path(rel).stem)
    t = re.split(r"\s*[—–:]\s*|\s+-\s+", title_of(ctx["html"].get(rel) or _read(ROOT / rel)))[0]
    t = re.sub(r"^(The Ultimate Guide to|The)\s+", "", t)
    if not re.search(r"\s(&|and)\s", t) and len(t.split(",")) == 2:
        t = t.split(",")[0]
    return t


def links_per_page(ctx):
    """what each page links to among the launching pages: 'Yerevan 10, Itinerary 2'"""
    out = {}
    for src in ctx["set"]:
        h = ctx["html"][src]
        s0, e0 = body_span(h)
        n = {}
        for m in HREF.finditer(h, s0, e0):
            t = resolve_rel(m.group(1), src)
            if t in ctx["set"] and t != src:
                n[t] = n.get(t, 0) + 1
        out[src] = ("Links to %s: " % count_label(len(n), "other page") + ", ".join(
            "%s %d" % (_short(t, ctx), c)
            for t, c in sorted(n.items(), key=lambda x: -x[1]))) if n else "Links to none of the other pages."
    return out


CLAUDE = [
    # (id, group, title, why, fn)
    ("prose", "Writing", "Typos, spacing, American spelling, em dashes, leftover notes",
     "Typos, spacing, British spellings, em dashes, pasted junk and leftover [ ] notes. Tools: prose_check (lint_prose, americanize, paste artifacts).", c_prose),
    ("voice", "Writing", "Sounds like you", "Contractions, numbers and pet words per 1,000 words, against your live pages. Tools: voice_check.py.", c_voice),
    ("repeats", "Writing", "No sentence repeated across articles", "The de-template and overlap passes: one sentence, one page.", c_repeats),
    ("relink", "Links", "Map pins and booking links stay (relink retired)", "Retired 2026-11-10: a Google Maps or booking link is never swapped for a link to your own article.", c_relink),
    ("mentions", "Links", "Articles link to each other where they mention each other", "The first mention of a place you wrote about links to that article (the field notes used to be the hub).", c_mentions),
    ("unlaunched", "Links", "No links to drafts that aren't launching", "A link to a draft left behind is a 404 the day these go live.", c_unlaunched),
    ("internal", "Links", "Internal links, anchors and the table of contents resolve", "Missing files, #anchors with no target, duplicate ids.", c_internal),
    ("maps-search", "Links", "Map links open a place, not a search", "A search link drops the reader on a Google results page.", c_maps_search),
    ("affiliate", "Links", "Booking links are clean (and tagged once your IDs exist)", "No ad-click junk in the links. Tagging, the sponsored mark and the disclosure line stay off until affiliate links are switched on. Tools: affiliate_links.py (AFFILIATE_LINKS=on in .env).", c_affiliate),
    ("photos", "Photos", "Photos are compressed", "No full-resolution original in the body (some are 13 MB).", c_photos),
    ("tiers", "Photos", "Every photo has its phone, 2x and 3x files", "Checked against the files on disk. Tools: audit.py (tier and hero checks).", c_tiers),
    ("alt", "Photos", "Every photo has real alt text", "Not missing, not a file name.", c_alt),
    ("dup-photos", "Photos", "No photo used in two articles", "Across the pages launching together.", c_dup_photos),
    ("city-maps", "Maps", "City and route maps are embedded and point true", "Each key row's link lands on its pin; itineraries have a route map.", c_city_maps),
    ("seo", "Search & sharing", "Search title, description and share tags", "The publish rules: title and og:title 60 characters or fewer and the same, description under 160, canonical link and og:url are the page's own address, JSON-LD dates, headline matches.", c_seo),
    ("cards", "Search & sharing", "Each article has its own card and share image", "Not the country's placeholder, the share image cut from the card's photo, and the country page's and field notes' share image is a file that exists.", c_cards),
    ("search-index", "Search & sharing", "In the site search, with a photo", "Every live page has its row in the site search, and the row's thumbnail exists. Tools: gen_search_index.py, then build_search_thumbs.py.", c_search),
    ("dates", "Search & sharing", "One date per page", "The date under the subtitle and dateModified agree.", c_dates),
    ("country-page", "Country", "The country page has a card for every article", "An article with no card is only findable by search.", c_country_page),
    ("home-tile", "Country", "Home tile and destinations card treat it as a guide", "A guide country's home tile and destinations card open its country page and say Read Guide; the card wears the In-Depth badge.", c_home_tile),
    ("guide-cards", "Country", "Field notes point to the new guides", "A field-notes section whose city has its own guide gets the guide card under its heading. Tools: guide_cards.py.", c_guide_cards),
    ("explore", "Links", "Explore More cards at the end of every page", "Three related articles by Kevin's rules; pinned slots kept. Tools: explore_more.py.", c_explore),
    ("draft-navs", "Country", "Drafts carry the site's current menu", "A launch changes the menu; a draft left with the old one shows it in previews and carries it live. Tools: update_draft_nav.py.", c_draft_navs),
    ("folders", "Country", "The country folder holds live pages only", "A retired page's address redirects and the page is in the archive; nothing else sits in the folder. Tools: site_archive.py (_redirects, Drafts/.Archive).", c_folders),
    ("coverage", "Country", "Everything in the field notes made it into an article", "Sevanavank, the Black Wall and the plane once fell through. Tools: coverage_check.py.", c_coverage),
    ("render", "Rendering", "Loads clean and sharp at phone, tablet and desktop width", "Broken images, photos softer than the screen, sideways scroll and script errors at 393, 820 and 1440 px, and 1440 on a 1x monitor.", c_render),
]

# the checks that are about the launch as a whole; every other one is reported per article
COUNTRY_SCOPE = {"repeats", "dup-photos", "country-page", "coverage", "guide-cards", "home-tile", "folders"}

KEVIN = [
    # (id, title, why, tool kind, tool label, scope)
    # Kevin, 2026-09-30: "keep review is clear, search title, thumbnails", then "remove maps look right"
    ("k-review", "Review is clear", "Ticks itself once every comment is resolved and every proposed change decided.", "review", "Open the review", "article"),
    ("k-search", "Search title and description read right", "What Google shows. Lead with what people search, then real place names.", "seo", "Open the Search tab", "article"),
    ("k-thumbs", "Thumbnails and share image", "The card on the country page, the home and posts card, the phone card and the link preview.", "thumbs", "Open Thumbnails", "article"),
]


def kevin_hints(ctx, rel):
    """what each of Kevin's checks can see today, as one line"""
    import redline
    h = ctx["html"].get(rel) or _read(ROOT / rel)
    out = {}
    try:
        st = redline.review_state(rel)
        open_c = [t for t in (st.get("comments") or {}).get("threads", []) if not t.get("resolved")]
        pend = [c for c in st.get("changes", []) if c["id"] not in (st.get("decisions") or {})]
        loose = lambda x: re.sub(r"\s+", " ", (x or "").replace("&nbsp;", " ").replace(" ", " "))
        page = loose(h)
        stale = [c for c in pend if c.get("kind") == "grammar" and loose(c.get("find")) not in page]
        out["k-review"] = {"text": "Clear: no open comments, no undecided changes." if not (open_c or pend) else
                           "%s, %s%s." % (count_label(len(open_c), "open comment"), count_label(len(pend), "undecided change"),
                                          (" (%d no longer match the text: they were written before an edit)" % len(stale)) if stale else ""),
                           "ok": not (open_c or pend)}
    except Exception as e:
        out["k-review"] = {"text": "Could not read the review: %s" % e}
    title = page_title(h)
    desc = (_meta(h, "description", "name") or "").strip()
    out["k-search"] = {"text": "%s (%d/60) · %s (%d/160)" % (title or "no title", len(title), desc or "no description", len(desc)),
                       "ok": bool(title) and len(title) <= 60 and bool(desc) and len(desc) < 160}
    if ctx["kind"].get(rel) not in ("country", "field-notes"):
        d = _thumbs(ctx, rel)
        sl = {s["key"]: s for s in d.get("slots", [])}
        card = ((sl.get("card") or {}).get("img") or "").rsplit("/", 1)[-1]
        og = ((sl.get("og") or {}).get("img") or "").rsplit("/", 1)[-1]
        out["k-thumbs"] = {"text": "Card: %s · share image: %s" % (card or "none", og or "none"),
                           "ok": bool(card) and "dest-cards" not in ((sl.get("card") or {}).get("img") or ""), "img": (sl.get("card") or {}).get("img")}
    hero = re.search(r"hero-([a-z0-9-]+?)(?:-2x|-mob-1x|-mob)?\.(?:jpg|webp)", h)
    out["k-hero"] = {"text": "hero-%s" % hero.group(1) if hero else "No hero image found"}
    lead = re.search(r'class="(?:article-lead|artsub|fn-hero-sub)[^"]*"[^>]*>(.*?)</p>', h, re.S)
    out["k-headline"] = {"text": title_of(h) + ((" · " + _text(lead.group(1))) if lead else "")}
    words = len(_text(MASK.sub(" ", body_of(h))).split())
    out["k-read"] = {"text": "%d words, about %d minutes" % (words, max(1, round(words / 230)))}
    body = body_of(h)
    imgs = [t for t in IMGTAG.findall(body) if "/flags/" not in t and "city-maps" not in t]
    out["k-photos"] = {"text": count_label(len(imgs), "photo")}
    txt = _text(MASK.sub(" ", body))
    prices = re.findall(r"[$€£]\s?\d[\d,.]*|\b\d[\d,.]*\s?(?:AMD|dram|USD|EUR|GEL|lari|TRY|lira|GTQ|quetzales?|MKD|denars?|NZD)\b", txt, re.I)
    hours = re.findall(r"\b\d{1,2}(?::\d{2})?\s?(?:am|pm)\b", txt, re.I)
    out["k-facts"] = {"text": "%s and %s mentioned" % (count_label(len(prices), "price"), count_label(len(hours), "time"))}
    ext = [H.unescape(m.group(1)) for m in HREF.finditer(body) if m.group(1).startswith("http") and not GMAPS.search(m.group(1))
           and "getawayguide.io" not in m.group(1)]
    doms = {}
    for u in ext:
        d = re.sub(r"^https?://(www\.)?", "", u).split("/")[0]
        doms[d] = doms.get(d, 0) + 1
    out["k-links"] = {"text": ", ".join("%s %d" % kv for kv in sorted(doms.items(), key=lambda x: -x[1])[:5]) or "No outside links"}
    maps = len(re.findall(r'class="citymap-fig"', h)) + ("Suggested Route Overview" in h)
    out["k-maps"] = {"text": count_label(maps, "map") + " embedded", "n": maps}
    return out


# ----------------------------------------------------------------------------- jobs
JOBS = {}


def _ctx(rels, client):
    # a retired field-notes page is a redirect stub (tools/retire_field_notes.py), not a page to check
    rels = [r for r in rels if (ROOT / r).is_file() and 'http-equiv="refresh"' not in _read(ROOT / r)]
    rels = fold_twins(rels)                          # a draft and its promoted copy are one article (2026-11-15)
    cs = sorted({r.split("/")[-2] for r in rels})
    all_country = []
    for c in cs:
        all_country += [p.relative_to(ROOT).as_posix() for p in dp.draft_pages(c)]
        all_country += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / c).glob("*.html"))] if (ROOT / c).is_dir() else []
    from page_variants import blank_hidden          # hidden layout variants are not content
    return {"set": rels, "html": {r: blank_hidden(_read(ROOT / r)) for r in rels}, "kind": {r: kind_of(r) for r in rels},
            "countries": cs, "all_country": all_country, "client": client}


def _key(rels):
    """the last-run file's name: the country plus a hash of the WHOLE page list (it used to be the list's
    last 120 characters, so two sets that ended alike shared a file and showed each other's results)"""
    import hashlib
    rels = sorted(rels)
    country = rels[0].split("/")[-2] if rels and "/" in rels[0] else "pages"
    return "%s-%s" % (re.sub(r"[^a-z0-9]+", "-", country.lower()), hashlib.sha1("|".join(rels).encode()).hexdigest()[:12])


def _old_key(rels):
    return re.sub(r"[^a-z0-9]+", "-", ("|".join(sorted(rels))).lower())[-120:]


def _last_file(rels):
    """this page set's last run, read from the file an older version of the tab wrote if that is all there is"""
    f = STATE / ("last-" + _key(rels) + ".json")
    old = STATE / ("last-" + _old_key(rels) + ".json")
    if f.is_file() or not old.is_file():
        return f
    try:
        same = sorted(json.loads(old.read_text(encoding="utf-8")).get("rels") or []) == sorted(rels)
    except Exception:
        same = False
    return old if same else f


def _clean_results(results):
    """stored results as the tab may show them today. The relink check was retired on 2026-11-10, but last-run files
    written before that still held its offers, and the tab drew them with an Apply button (stress test 2026-11-15:
    "103 links could link to your own article instead of Google Maps" on North Macedonia). Whatever a file holds for
    it, the answer is the retired one; a check that no longer exists is dropped."""
    known = {c[0] for c in CLAUDE}
    out = {k: v for k, v in (results or {}).items() if k in known and isinstance(v, dict)}
    if "relink" in out:
        out["relink"] = dict(c_relink(None), pass_text=PASS_TEXT.get("relink", ""))
    return out


def prune_last(keep=2, days=45):
    """the last-run files are one per page set, and a page set changes with every draft added or launched, so they
    piled up for good. Keep the newest `keep` per country; older ones go once they are `days` old, as does a file
    that cannot be read. Only last-*.json inside .tmp/prelaunch/ is ever touched."""
    try:
        files = sorted(STATE.glob("last-*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    except OSError:
        return 0
    seen, gone, now = {}, 0, time.time()
    for f in files:
        try:
            rels = json.loads(f.read_text(encoding="utf-8")).get("rels") or []
            country = rels[0].split("/")[-2] if rels and isinstance(rels[0], str) and "/" in rels[0] else ""
        except Exception:
            country = None
        seen[country] = seen.get(country, 0) + 1
        old = now - f.stat().st_mtime > days * 86400
        if (country is None and old) or (country is not None and seen[country] > keep and old):
            try:
                if f.parent.resolve() == STATE.resolve() and f.name.startswith("last-") and f.suffix == ".json":
                    f.unlink()
                    gone += 1
            except OSError:
                pass
    return gone


def _run(jid, rels, only, client, site=None):
    job = JOBS[jid]
    ctx = _ctx(rels, client)
    ctx["site"] = site
    ctx["progress"] = lambda text: job.__setitem__("detail", text)
    per_page = links_per_page(ctx)
    for cid, group, title, why, fn in CLAUDE:
        if only and cid not in only:
            continue
        job["current"] = cid
        job["detail"] = None
        t0 = time.time()
        try:
            r = fn(ctx)
        except Exception as e:
            import traceback
            r = result("error", "The check crashed: %s" % e, [{"detail": traceback.format_exc().splitlines()[-1]}])
        r["ms"] = int((time.time() - t0) * 1000)
        if cid in ("mentions", "relink"):
            r["per_page"] = per_page
        r["pass_text"] = PASS_TEXT.get(cid, "")
        job["results"][cid] = r
    job["current"] = None
    job["state"] = "done"
    job["finished"] = datetime.now().isoformat(timespec="seconds")
    STATE.mkdir(parents=True, exist_ok=True)
    src = _last_file(rels)
    last = STATE / ("last-" + _key(rels) + ".json")
    prev = json.loads(src.read_text(encoding="utf-8")) if src.is_file() and only else {"results": {}}
    prev["results"] = _clean_results(prev.get("results"))
    prev["results"].update(job["results"])
    prev["rels"] = rels
    if not only or not prev.get("finished"):          # a partial re-run is not a new "Last run"
        prev["finished"] = job["finished"]
    job["last_finished"] = prev["finished"]
    last.write_text(json.dumps(prev, indent=1, ensure_ascii=False), encoding="utf-8")
    try:
        prune_last()
    except Exception:
        pass


PLAN = None


def _plan_path():
    return Path(PLAN) if PLAN is not None else _state.launch_file("plan.json", default=STATE / "plan.json")


def _ticks_path():
    return Path(TICKS) if TICKS is not None else _state.launch_file("ticks.json", default=STATE / "ticks.json")


def load_plan():
    try:
        p = _plan_path()
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except Exception:
        return {}


def field_notes_plan(country):
    """"keep" (the default: field notes stay up and link to the articles) or "retire" (taken down
    when the whole country launches)"""
    return (load_plan().get(country) or {}).get("field_notes", "keep")


def _ticks():
    try:
        t = _ticks_path()
        return json.loads(t.read_text(encoding="utf-8")) if t.is_file() else {}
    except Exception:
        return {}


# ----------------------------------------------------------------------------- routes
@bp.route("/launch.js")
def launch_js():
    return send_file(ROOT / "launch.js", mimetype="application/javascript")


@bp.route("/api/launch/articles")
def api_articles():
    return jsonify({"ok": True, "countries": countries()})


@bp.route("/api/launch/checks")
def api_checks():
    return jsonify({"ok": True,
                    "claude": [{"id": c[0], "group": c[1], "title": c[2], "why": c[3], "scope": "country" if c[0] in COUNTRY_SCOPE else "article"} for c in CLAUDE],
                    "kevin": [{"id": k[0], "title": k[1], "why": k[2], "tool": {"kind": k[3], "label": k[4]} if k[3] else None, "scope": k[5],
                               "auto": k[0] == "k-review"} for k in KEVIN],
                    "pass_text": PASS_TEXT})


def _rels(x):
    """the page list of a request: real pages only, one spelling each, a draft and its live copy folded into one"""
    if not isinstance(x, list):
        return []
    return fold_twins(list(dict.fromkeys(r for r in (safe_rel(v) for v in x) if r)))


COUNTRY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")


def known_country(c):
    """a country slug the tab may store something under: a folder of the site or of the drafts"""
    return isinstance(c, str) and bool(COUNTRY_RE.match(c)) and ((ROOT / c).is_dir() or bool(dp.draft_pages(c)))


@bp.route("/api/launch/run", methods=["POST", "OPTIONS"])
def api_run():
    if request.method == "OPTIONS":
        return "", 204
    d = request.get_json(force=True) or {}
    if not isinstance(d, dict):
        return jsonify({"ok": False, "error": "Bad request."}), 400
    rels = _rels(d.get("rels"))
    if not rels:
        return jsonify({"ok": False, "error": "This country has no pages to check yet."}), 400
    # `only` is a list of check ids. A bare string ("seo") used to be read letter by letter, so the job ran no check at
    # all and still wrote a "run" (stress test 2026-11-15); an unknown id is refused rather than silently skipped
    only = d.get("only") or []
    if isinstance(only, str):
        only = [only]
    known = {c[0] for c in CLAUDE}
    if not isinstance(only, list) or any(not isinstance(x, str) or x not in known for x in only):
        return jsonify({"ok": False, "error": "No such check."}), 400
    only = sorted(set(only))
    # the render check loads the pages from THIS server, whatever its port (it was hard-coded to :5003, so a second
    # server rendered the first one's tree; stress test 2026-11-15). 127.0.0.1, not localhost: IPv6 costs ~2 s a request
    site = request.host_url.rstrip("/").replace("//localhost", "//127.0.0.1") + "/site/"
    jid = uuid.uuid4().hex[:10]
    with _lock:
        for k, j in JOBS.items():                    # a double click, or Run pressed again mid-run
            if j["state"] == "running" and sorted(j["rels"]) == sorted(rels) and j.get("only", []) == only:
                return jsonify({"ok": True, "job": k, "joined": True})
        done = [k for k, j in JOBS.items() if j["state"] == "done"]
        for k in done[:-20]:                         # keep the last 20 finished jobs
            JOBS.pop(k, None)
        JOBS[jid] = {"state": "running", "results": {}, "current": None, "rels": rels, "only": only,
                     "started": datetime.now().isoformat(timespec="seconds")}
    client = bp_app["app"].test_client()
    threading.Thread(target=_run, args=(jid, rels, set(only), client, site), daemon=True).start()
    return jsonify({"ok": True, "job": jid})


@bp.route("/api/launch/active", methods=["POST", "OPTIONS"])
def api_active():
    """a run still going on these pages (a country re-opened mid-run follows it instead of saying "Not run yet")"""
    if request.method == "OPTIONS":
        return "", 204
    d = request.get_json(force=True) or {}
    rels = sorted(_rels(d.get("rels") if isinstance(d, dict) else None))
    for k, j in list(JOBS.items()):
        if j["state"] == "running" and sorted(j["rels"]) == rels:
            return jsonify({"ok": True, "job": k, "only": j.get("only") or [], "started": j.get("started")})
    return jsonify({"ok": True, "job": None})


@bp.route("/api/launch/job/<jid>")
def api_job(jid):
    j = JOBS.get(jid)
    if not j:
        abort(404)
    return jsonify(dict(j, ok=True))


@bp.route("/api/launch/last", methods=["POST", "OPTIONS"])
def api_last():
    if request.method == "OPTIONS":
        return "", 204
    d = request.get_json(force=True) or {}
    rels = _rels(d.get("rels") if isinstance(d, dict) else None)
    f = _last_file(rels) if rels else None
    if not f or not f.is_file():
        return jsonify({"ok": True, "results": {}})
    try:
        out = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return jsonify({"ok": True, "results": {}})
    out["results"] = _clean_results(out.get("results"))     # never a retired check's old offers
    return jsonify(dict(out, ok=True))


@bp.route("/api/launch/kevin", methods=["POST", "OPTIONS"])
def api_kevin():
    if request.method == "OPTIONS":
        return "", 204
    d = request.get_json(force=True) or {}
    rels = _rels(d.get("rels") if isinstance(d, dict) else None)
    ctx = _ctx(rels, bp_app["app"].test_client())
    ticks = _ticks()
    for r in rels:                                    # launched: the draft's ticks carry over to the live page
        for twin in draft_twins(r):
            if twin in ticks:
                ticks[r] = dict(ticks[twin], **ticks.get(r, {}))
    hints = {}
    for r in rels:
        try:
            hints[r] = kevin_hints(ctx, r)
        except Exception as e:
            hints[r] = {"_error": {"text": str(e)}}
    countries_ = {r.split("/")[-2] for r in rels}
    home = _read(ROOT / "index.html") if (ROOT / "index.html").is_file() else ""
    for c in countries_:
        dc = "Images/web/dest-cards/%s.jpg" % c
        n = len(re.findall(r'href="%s/' % re.escape(c), home))
        hints["country:" + c] = {"k-destcard": {"text": dc.split("/")[-1] if (ROOT / dc).is_file() else "No destination card yet",
                                                "ok": (ROOT / dc).is_file(), "img": dc if (ROOT / dc).is_file() else None},
                                 "k-home": {"text": "%s from the home page today" % count_label(n, "link")}}
    return jsonify({"ok": True, "hints": hints, "ticks": {k: v for k, v in ticks.items() if k in rels or (k.startswith("country:") and k.split(":", 1)[-1] in countries_)}})


@bp.route("/api/launch/plan", methods=["GET", "POST", "OPTIONS"])
def api_plan():
    if request.method == "OPTIONS":
        return "", 204
    if request.method == "POST":
        d = request.get_json(force=True) or {}
        if not isinstance(d, dict):
            return jsonify({"ok": False}), 400
        c, v = d.get("country") or "", d.get("field_notes")
        # a real country only: "../../etc" was stored as a key (stress test 2026-11-15)
        if not known_country(c) or v not in ("keep", "retire"):
            return jsonify({"ok": False, "error": "No such country."}), 400
        with _lock:
            p = load_plan()
            p.setdefault(c, {})["field_notes"] = v
            p[c]["at"] = datetime.now().isoformat(timespec="seconds")
            _plan_path().parent.mkdir(parents=True, exist_ok=True)
            _plan_path().write_text(json.dumps(p, indent=1, ensure_ascii=False), encoding="utf-8")
    body = request.get_json(silent=True)
    c = request.args.get("country") or (body.get("country") if isinstance(body, dict) else "") or ""
    if not isinstance(c, str) or not COUNTRY_RE.match(c):
        return jsonify({"ok": False, "error": "No such country."}), 400
    out = {"ok": True, "country": c, "field_notes": field_notes_plan(c)}
    if request.args.get("preview") != "1":            # the preview reads every page (~3 s): only when asked
        return jsonify(out)
    try:
        import retire_field_notes as rf
        out["retire"] = rf.plan(c) if (ROOT / c / "field-notes.html").is_file() else None
    except Exception as e:
        out["retire"] = {"error": str(e)}
    return jsonify(out)


@bp.route("/api/launch/tick", methods=["POST", "OPTIONS"])
def api_tick():
    if request.method == "OPTIONS":
        return "", 204
    d = request.get_json(force=True) or {}
    if not isinstance(d, dict):
        return jsonify({"ok": False}), 400
    key, cid = d.get("key") or "", d.get("id") or ""
    # a tick belongs to a page that exists (or to "country:<slug>") and to one of the listed checks: any string used
    # to be stored, "../../x" and markup included (stress test 2026-11-15)
    if isinstance(key, str) and key.startswith("country:"):
        key = key if known_country(key.split(":", 1)[1]) else ""
    else:
        key = safe_rel(key) or ""
    if not key or not isinstance(cid, str) or not re.match(r"^k-[a-z0-9-]{1,30}$", cid):
        return jsonify({"ok": False, "error": "No such page or check."}), 400
    with _lock:
        t = _ticks()
        row = t.setdefault(key, {})
        if d.get("done"):
            row[cid] = {"at": datetime.now().isoformat(timespec="seconds")}
        else:
            row.pop(cid, None)
            if not row:
                t.pop(key, None)                      # an emptied row does not stay behind as {} (QA 2026-10-08)
        _ticks_path().parent.mkdir(parents=True, exist_ok=True)
        _ticks_path().write_text(json.dumps(t, indent=1, ensure_ascii=False), encoding="utf-8")
    return jsonify({"ok": True, "tick": t.get(key, {}).get(cid)})


@bp.route("/api/launch/fix", methods=["POST", "OPTIONS"])
def api_fix():
    """the fixes the tab can run itself; every other check opens the tool that fixes it"""
    if request.method == "OPTIONS":
        return "", 204
    d = request.get_json(force=True) or {}
    if not isinstance(d, dict):
        return jsonify({"ok": False, "error": "no such fix"}), 400
    kind = d.get("kind")
    if not isinstance(d.get("pages") or [], list) or not isinstance(d.get("items") or [], list):
        return jsonify({"ok": False, "error": "pages and items are lists"}), 400
    if kind == "relink":
        # retired 2026-11-10: Maps pins and booking links are never rewritten (Kevin: "map links should be linked to
        # map pins like google maps or booking links")
        return jsonify({"ok": False, "log": RELINK_RETIRED, "pages": []})
    if kind == "mentions":
        items = [i for i in d.get("items") or [] if isinstance(i, dict) and safe_rel(i.get("page"))]
        done, missed = mentions_apply(items)
        return jsonify({"ok": True, "log": "%s linked%s." % (count_label(len(done), "mention"), ", %d skipped (the text moved, or it is not a link this page may carry; run again)" % len(missed) if missed else ""),
                        "pages": sorted({i["page"] for i in done})})
    if kind == "photos":
        pages = [p for p in (safe_rel(x) for x in d.get("pages") or []) if p and p.startswith(dp.PREFIXES[:2])]
        logs = []
        for p in pages:
            r = subprocess.run([sys.executable, str(TOOLS / "draft_images.py"), p], cwd=str(ROOT), capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=3600, creationflags=_NOWIN)
            logs.append("%s: %s" % (Path(p).name, "done" if r.returncode == 0 else "failed: " + (r.stderr or r.stdout)[-300:]))
        return jsonify({"ok": True, "log": "\n".join(logs), "pages": pages})
    if kind == "share":
        import urllib.request
        from urllib.parse import quote
        logs, client = [], bp_app["app"].test_client()
        for p in [p for p in (safe_rel(x) for x in d.get("pages") or []) if p]:
            slots = (client.get("/api/thumbs?rel=" + quote(p)).get_json() or {}).get("slots", [])
            try:
                req = urllib.request.Request("http://127.0.0.1:5004/recut_share", data=json.dumps({"rel": p, "slots": slots}).encode(),
                                             headers={"Content-Type": "application/json"})
                r = json.load(urllib.request.urlopen(req, timeout=300))
            except Exception as e:
                r = {"log": "%s: Covers did not answer (%s)" % (Path(p).name, e)}
            logs.append(r.get("log") or r.get("error") or "")
        return jsonify({"ok": True, "log": "\n".join(logs), "pages": d.get("pages") or []})
    if kind == "archive":                            # tools/site_archive.py over the countries those files are in
        pages = [p for p in (safe_rel(x) for x in d.get("pages") or []) if p and not p.startswith(("Drafts/", "archive/"))]
        countries = sorted({p.split("/")[0] for p in pages if "/" in p})
        if not countries:
            # site_archive.py with no country sweeps EVERY country folder: an empty or all-invalid page list (a page
            # deleted since the run) must do nothing (stress test 2026-11-15)
            return jsonify({"ok": False, "log": "Nothing to archive: none of those pages exist any more. Run the checks again.", "pages": []}), 400
        r = subprocess.run([sys.executable, str(TOOLS / "site_archive.py")] + countries, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300, creationflags=_NOWIN)
        return jsonify({"ok": r.returncode == 0, "log": (r.stdout or r.stderr).strip()[-800:], "pages": pages})
    if kind == "explore":
        pages = [p for p in (safe_rel(x) for x in d.get("pages") or []) if p]
        if not pages:
            # explore_more.py with no page rewrites the block on EVERY live page (stress test 2026-11-15)
            return jsonify({"ok": False, "log": "Nothing to pick: none of those pages exist any more. Run the checks again.", "pages": []}), 400
        r = subprocess.run([sys.executable, str(TOOLS / "explore_more.py")] + pages, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600, creationflags=_NOWIN)
        return jsonify({"ok": True, "log": (r.stdout or r.stderr).strip()[-800:], "pages": pages})
    if kind == "affiliate":                          # tools/affiliate_links.py; tags only when switched on in .env
        import affiliate_links as al
        pages = [p for p in (safe_rel(x) for x in d.get("pages") or []) if p and not p.startswith("archive/")]
        args = [sys.executable, str(TOOLS / "affiliate_links.py"), "--apply"] + ([] if al.enabled() else ["--clean-only"])
        r = subprocess.run(args + ["--pages"] + pages, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300, creationflags=_NOWIN) if pages else None
        return jsonify({"ok": bool(r) and r.returncode == 0, "log": (r.stdout or r.stderr).strip()[-800:] if r else "no pages", "pages": pages})
    if kind == "guide-cards":
        pages = [p for p in (safe_rel(x) for x in d.get("pages") or []) if p and p.endswith("/field-notes.html")]
        logs = []
        for p in pages:
            r = subprocess.run([sys.executable, str(TOOLS / "guide_cards.py"), p], cwd=str(ROOT), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=300, creationflags=_NOWIN)
            logs.append((r.stdout or r.stderr).strip()[-600:])
        return jsonify({"ok": True, "log": "\n".join(logs), "pages": pages})
    if kind == "dates":
        pages = [p for p in (safe_rel(x) for x in d.get("pages") or []) if p]
        logs = []
        for p in pages:
            args = [sys.executable, str(TOOLS / "article_dates.py"), "--fix", "--match", p]
            if p.startswith("Drafts/"):
                args.append("--drafts")
            r = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=_NOWIN)
            logs.append((r.stdout or r.stderr).strip()[-300:])
        return jsonify({"ok": True, "log": "\n".join(logs), "pages": pages})
    if kind in ("no-tile", "want-tile"):             # a country with no home tile on purpose (Serbia): plan.json
        cs = [c for c in d.get("pages") or [] if known_country(c)]
        if not cs:
            return jsonify({"ok": False, "log": "No such country.", "pages": []}), 400
        with _lock:
            p = load_plan()
            for c in cs:
                row = p.setdefault(c, {})
                if kind == "no-tile":
                    row["home_tile"] = "none"
                else:
                    row.pop("home_tile", None)
                row["at"] = datetime.now().isoformat(timespec="seconds")
            _plan_path().parent.mkdir(parents=True, exist_ok=True)
            _plan_path().write_text(json.dumps(p, indent=1, ensure_ascii=False), encoding="utf-8")
        return jsonify({"ok": True, "pages": [], "log": ("Noted: %s has no home tile on purpose." if kind == "no-tile" else
                                                         "Noted: %s should have a home tile.") % ", ".join(cs)})
    if kind == "search":                             # the two steps the launch runs: the index, then its photos
        pages = [p for p in (safe_rel(x) for x in d.get("pages") or []) if p]
        if not pages:
            return jsonify({"ok": False, "log": "Nothing to rebuild for: none of those pages exist any more.", "pages": []}), 400
        logs, ok = [], True
        for tool in ("gen_search_index.py", "build_search_thumbs.py"):
            r = subprocess.run([sys.executable, str(TOOLS / tool)], cwd=str(ROOT), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=900, creationflags=_NOWIN)
            ok = ok and r.returncode == 0
            tail = ((r.stdout or "").strip().splitlines() or [""])[-1]
            logs.append("%s: %s" % (tool, tail if r.returncode == 0 else "failed: " + (r.stderr or r.stdout).strip()[-300:]))
        return jsonify({"ok": ok, "log": "\n".join(logs), "pages": []})
    if kind == "draft-navs":                         # tools/update_draft_nav.py over the countries those drafts are in
        pages = [p for p in (safe_rel(x) for x in d.get("pages") or []) if p and p.startswith("Drafts/")]
        slugs = sorted({p.split("/")[-2] for p in pages})
        if not slugs:
            return jsonify({"ok": False, "log": "No draft to refresh.", "pages": []}), 400
        r = subprocess.run([sys.executable, str(TOOLS / "update_draft_nav.py")] + slugs, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600, creationflags=_NOWIN)
        return jsonify({"ok": r.returncode == 0, "log": ((r.stdout or r.stderr).strip().splitlines() or [""])[-1], "pages": pages})
    return jsonify({"ok": False, "error": "no such fix"}), 400


bp_app = {}


# the site preview (Kevin, 2027-01-01: "website preview to look at website pre launch when launch articles"):
# /api/launch/preview builds the site as the launch will leave it in a scratch copy, /launch-preview/<key>/ serves it
import launch_preview as _preview  # noqa: E402
_preview.register(bp)


def register(app):
    """photo_editor.py calls this: the Launch tab's API lives on the photo server"""
    bp_app["app"] = app
    app.register_blueprint(bp)

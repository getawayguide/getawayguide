#!/usr/bin/env python3
"""Build the site-wide article map: one interactive world map with a pin for every live article (DRAFT page).

Kevin, 2026-11-23 (away queue, "Site-wide article map (draft)"): "one interactive draft map with a pin for
every article, linking to it." The page is a draft: it is never linked from a live page and never pushed.

    python tools/build_article_map.py              # rebuild the page (geocodes only places it has not seen)
    python tools/build_article_map.py --check      # rebuild, then verify every live link resolves
    python tools/build_article_map.py --no-geocode # never touch the network; unknown places fall back to the country

Re-run it after every launch (publish_country.py / retire_field_notes.py change what is live).

Output   Drafts/Upcoming/site-map/articles-map.html  (preview: http://127.0.0.1:5003/site/Drafts/Upcoming/site-map/articles-map.html)
Data     .tmp/article_map/pins.json (what was placed where, and from which source)
Cache    .tmp/article_map/geocode.json (Nominatim answers; delete an entry to look it up again)

What gets a pin
  Live:   every article sync_guides.live_articles() lists (each live field-notes page + every article of an
          In-Depth Guide country), kept only if it is committed in HEAD and not 301'd in _redirects.
  Drafts: every page in Drafts/Upcoming/<country>/ except the country index (faint, behind a toggle that is
          off by default). site-map/ and media-kit/ are not countries and are skipped.

Where a pin goes (first source that answers wins; pins.json records which one did)
  1. PLACE below: a hand-set query or (lat, lon) for pages whose name is not a place (day trips, treks, cruises).
  2. Country-level pages (field notes, itinerary, top 10, before-you-go) sit on the country's point from
     Nominatim (featureType=country), so they spider together instead of piling onto the capital's city guide.
  3. The article's own route map (tools/itinerary_maps/*.json, "page" == this page): its starred base stop.
  4. The article's city map (tools/city_maps/<stem>.json, <stem>-guide.json, or "article" == this page): its
     "center", else the median of its pins.
  5. Nominatim search for the page's place name (from the file name), limited to the country.
  6. The country's point, logged as a fallback.

Nominatim is called through PowerShell (the Bash tool has no internet and Python's TLS is broken on this box), with
a generic User-Agent, at most one request per second, and no email or personal details in any request.

Photos: each live pin's card reuses the article's card photo from posts.html, picked per screen density from the
files that already exist (1.35-1.95x the drawn width, never on the 2x cliff; see reference_photo_tier_sharpness).
Nothing is cut or re-encoded.

The map reuses destinations.html's stack: amCharts 4 (same CDN files, Miller projection, colors) and its manual
mobile touch engine (pinch pair = two newest fingers, 16px edge band, incremental zoom, clampView). Clustering is
done here in the page (amCharts 4 has none): screen-space greedy clusters, rebuilt per quarter-octave of zoom; a
cluster zooms in on tap, and spiders out when its pins cannot be separated.
"""
import argparse
import html as _html
import io
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
OUT = ROOT / "Drafts" / "Upcoming" / "site-map" / "articles-map.html"
PFX = "../../../"                       # from Drafts/Upcoming/site-map/ to the repo root
WORK = ROOT / ".tmp" / "article_map"
CACHE = WORK / "geocode.json"
UA = "article-map-builder/1.0"          # generic on purpose: no email, no name, no site owner details
NOT_COUNTRIES = {"site-map", "media-kit"}

# card photo box (CSS px); the picker sizes files against this
CARD_W, CARD_H = 280, 150

# hand-set places: "<country>/<stem>" -> Nominatim query (str) or (lat, lon)
PLACE = {
    "armenia/monastery-day-trip": "Garni",
    "armenia/orgov-observatory": "Orgov",
    "el-salvador/7-waterfalls-hike": "Juayúa",
    "turkiye/blue-cruise": "Kekova",
    "argentina/patagonia-itinerary": "El Calafate",
    "argentina/iguazu-falls": "Puerto Iguazú",
    "brazil/iguazu-falls": "Foz do Iguaçu",
    "belgium/tomorrowland": "Boom",
    "germany/oktoberfest": "Theresienwiese",
    "egypt/nile-cruise": "Edfu",
    "egypt/cairo-giza": "Cairo",
    "australia/kgari": "K'gari",
    "australia/whitsundays": "Airlie Beach",
    "indonesia/north-bali-day-trip": "Munduk",
    "indonesia/uluwatu-south-bali": (-8.8291, 115.0849),     # Nominatim's "Uluwatu" is a place on Java
    "indonesia/canggu-seminyak": "Canggu",
    "peru/machu-picchu-inca-jungle-trek": "Machu Picchu",
    "peru/puerto-maldonado-amazon": "Puerto Maldonado",
    "philippines/coron-to-el-nido-boat-tour": "Linapacan",
    "tanzania/serengeti-ngorongoro-safari": "Serengeti",
    "chile/torres-del-paine-w-trek": "Torres del Paine",
    "colombia/santa-marta-tayrona": "Santa Marta",
    "colombia/san-bernardo-islands": "Islas de San Bernardo",
    "bosnia/jajce-travnik-day-trip": "Jajce",
    "bosnia/mostar-day-trip": "Mostar",
    "georgia/kakheti-wine-tour": "Sighnaghi",
    "georgia/kazbegi-day-trip": "Stepantsminda",
    "georgia/mtskheta-gori-day-trip": "Mtskheta",
    "georgia/svaneti": "Mestia",
    "guatemala/acatenango-hike": "Acatenango",
    "guatemala/lake-atitlan": "Panajachel",
    "slovenia/lake-bled": "Bled",
    "albania/valbona-theth-hike": "Valbonë",
    "new-zealand/abel-tasman": "Kaiteriteri",
    "new-zealand/waitomo": "Waitomo Caves",
}
# countries the search index does not know (no live page yet): slug -> (name, iso2)
EXTRA_COUNTRIES = {"new-zealand": ("New Zealand", "nz"), "tunisia": ("Tunisia", "tn"),
                   "nicaragua": ("Nicaragua", "ni")}
KIND_LABEL = {"guide": "Guide", "itinerary": "Itinerary", "top10": "Top 10", "fieldnotes": "Field Notes"}
SUFFIXES = ("-day-trip", "-boat-tour", "-wine-tour", "-tour", "-hike", "-trek", "-safari", "-guide")


def out(*a):
    s = " ".join(str(x) for x in a) + "\n"
    sys.stdout.buffer.write(s.encode("utf-8", "replace"))
    sys.stdout.flush()


def read(p):
    return io.open(p, encoding="utf-8", newline="").read()


# ---------------------------------------------------------------- what is live

def tracked_in_head():
    r = subprocess.run(["git", "ls-tree", "-r", "--name-only", "HEAD"], cwd=ROOT, capture_output=True,
                       text=True, encoding="utf-8")
    return set(r.stdout.split("\n"))


def redirected():
    p = ROOT / "_redirects"
    if not p.exists():
        return set()
    out_ = set()
    for line in read(p).splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out_.add(line.split()[0].lstrip("/"))
    return out_


def live_pages():
    import sync_guides
    head, gone = tracked_in_head(), redirected()
    pages, dropped = [], []
    for rel in sync_guides.live_articles():
        if rel in head and rel not in gone and (ROOT / rel).is_file():
            pages.append(rel)
        else:
            dropped.append(rel)
    return pages, dropped


def draft_pages(live):
    """Drafts/Upcoming/<country>/<page>.html, minus country index pages and pages already live"""
    import draft_paths as dp
    outp = []
    for p in dp.draft_pages(folders=("Upcoming",)):
        country = p.parent.name
        if country in NOT_COUNTRIES or p.name == "index.html":
            continue
        if "%s/%s" % (country, p.name) in live:
            continue
        outp.append(p.relative_to(ROOT).as_posix())
    return outp


# ---------------------------------------------------------------- countries

def countries():
    """slug -> {"name", "iso"} from the search index, FULL_GUIDES and EXTRA_COUNTRIES"""
    s = read(ROOT / "search-index.js")
    idx = json.loads(s[s.index("{"):s.rstrip().rstrip(";").rindex("}") + 1])
    c = {}
    for e in idx["countries"]:
        c[e["url"].split("/")[0]] = {"name": e["name"], "iso": e["flag"], "thumb": e.get("thumb"),
                                     "pos": e.get("pos")}
    from publish_country import FULL_GUIDES
    for name, iso, _cont, href in FULL_GUIDES:
        c[href.split("/")[0]] = {"name": name, "iso": iso}
    for slug, (name, iso) in EXTRA_COUNTRIES.items():
        c.setdefault(slug, {"name": name, "iso": iso})
    return c


# ---------------------------------------------------------------- titles, kinds

def h1_of(path):
    raw = read(ROOT / path)
    try:
        from page_variants import blank_hidden
        raw = blank_hidden(raw)
    except Exception:
        pass
    m = re.search(r"<h1[^>]*>(.*?)</h1>", raw, re.S) or re.search(r"<title>(.*?)</title>", raw, re.S)
    return clean(m.group(1)) if m else ""


def clean(s):
    s = re.sub(r"<br\s*/?>", " ", s or "")
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", _html.unescape(s)).strip()


def kind_of(stem, tag=""):
    if stem == "field-notes":
        return "fieldnotes"
    if stem.endswith("-itinerary") or tag in ("Travel Guide", "Itinerary"):
        return "itinerary"
    if stem.startswith("top-10"):
        return "top10"
    return "guide"


def country_level(stem, kind):
    return kind in ("fieldnotes", "top10", "itinerary") or stem.endswith("before-you-go")


# ---------------------------------------------------------------- photos

def posts_cards():
    """posts.html: href -> (image url, background-position) for every card"""
    raw = read(ROOT / "posts.html")
    css = read(ROOT / "styles.css")
    cards = {}
    for m in re.finditer(r'<a href="([^"]+)"><div class="card-img bg([^"]*)"([^>]*)>', raw):
        href, cls, attrs = m.groups()
        url = pos = None
        st = re.search(r'style="([^"]*)"', attrs)
        if st:
            u = re.search(r"url\('([^']+)'\)", st.group(1))
            url = u.group(1) if u else None
            p = re.search(r"background-position:([^;\"]+)", st.group(1))
            pos = p.group(1).strip() if p else None
        if not url:
            for c in cls.split():
                if c.startswith("img-"):
                    r = re.search(r"\.%s\{([^}]*)\}" % re.escape(c), css)
                    if r:
                        u = re.search(r"url\('([^']+)'\)", r.group(1))
                        url = u.group(1) if u else None
                        p = re.search(r"background-position:([^;]+)", r.group(1))
                        pos = p.group(1).strip() if p else None
        if url:
            pos = (pos or "50% 50%").replace("center", "50%")
            cards[href] = (urllib.parse.unquote(url.split("?")[0]), pos)
    return cards


def _size(p):
    from PIL import Image
    try:
        with Image.open(p) as im:
            return im.size
    except Exception:
        return None


def photo_for(url):
    """{"src", "srcset"} from the files that already exist for this card photo, or None"""
    p = ROOT / url
    d = p.parent
    if not d.is_dir():
        return None
    names = [f for f in d.iterdir()]

    def family(base):
        got = []
        for f in names:
            n = f.name
            if n.startswith(base) and re.fullmatch(r"(-(\d+w|[123]x))?\.(webp|jpe?g)", n[len(base):], flags=re.I):
                sz = _size(f)
                if sz:
                    got.append((f, sz, f.suffix.lower() == ".webp"))
        return got
    # the file's own size family first (hero-x-1499w.jpg -> hero-x-1499w-513w.webp ...), else its parent's
    base0 = re.sub(r"\.(jpe?g|webp|png)$", "", p.name, flags=re.I)
    cands = family(base0)
    if len(cands) < 2:
        cands = family(re.sub(r"-(\d+w|[123]x)$", "", base0)) or cands
    if not cands:
        return None
    # one file per width; prefer webp
    by_w = {}
    for f, (w, h), webp in cands:
        k = w
        if k not in by_w or (webp and not by_w[k][2]):
            by_w[k] = (f, (w, h), webp)
    files = sorted(by_w.values(), key=lambda t: t[1][0])

    def pick(density):
        best = None
        for f, (w, h), _ in files:
            drawn = max(CARD_W, CARD_H * w / h) * density
            r = w / drawn
            if 1.35 <= r <= 1.95:
                score = (0, w)
            elif 1.3 <= r < 1.97:
                score = (1, w)
            elif r >= 2.3:
                score = (2, w)
            elif r > 1.95:
                score = (3, w)               # on the 2x cliff: soft
            else:
                score = (4, -w)              # too small: take the biggest there is
            if best is None or score < best[0]:
                best = (score, f)
        return best[1]

    one, two = pick(1), pick(2)
    rel = lambda f: PFX + urllib.parse.quote(f.relative_to(ROOT).as_posix())
    srcset = rel(one) + " 1x" + ("" if two == one else ", " + rel(two) + " 2x")
    return {"src": rel(one), "srcset": srcset}


# ---------------------------------------------------------------- coordinates

class Geo:
    def __init__(self, enabled):
        self.enabled = enabled
        WORK.mkdir(parents=True, exist_ok=True)
        try:
            self.cache = json.loads(CACHE.read_text(encoding="utf-8"))
        except Exception:
            self.cache = {}
        self.last = 0.0
        self.calls = 0

    def save(self):
        CACHE.write_text(json.dumps(self.cache, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")

    def search(self, **params):
        key = urllib.parse.urlencode(sorted(params.items()))
        if key in self.cache:
            return self.cache[key]
        if not self.enabled:
            return None
        wait = 1.1 - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        q = dict(params, format="jsonv2", limit="1")
        url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(q)
        tmp = WORK / "_resp.json"
        if tmp.exists():
            tmp.unlink()
        ps = ("$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -UserAgent '%s' "
              "-Uri '%s' -OutFile '%s'" % (UA, url, str(tmp)))
        res = None
        try:
            if sys.platform == "win32":
                subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=60,
                               capture_output=True)
            else:                            # macOS/Linux: Python's own TLS works there; same UA, same file
                from urllib.request import Request as _Rq, urlopen as _open   # not `import urllib.x`: that makes urllib local
                with _open(_Rq(url, headers={"User-Agent": UA}), timeout=60) as r:
                    tmp.write_bytes(r.read())
            data = json.loads(tmp.read_text(encoding="utf-8-sig"))
            if data:
                res = {"lat": round(float(data[0]["lat"]), 5), "lon": round(float(data[0]["lon"]), 5),
                       "name": data[0].get("display_name", "")[:120]}
        except Exception as e:
            out("    geocode failed:", params, str(e)[:80])
            self.last = time.time()
            return None                      # not cached: try again next run
        self.last = time.time()
        self.calls += 1
        self.cache[key] = res
        self.save()
        return res


def city_map_index():
    by_slug, by_article = {}, {}
    for f in sorted((ROOT / "tools" / "city_maps").glob("*.json")):
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(c, dict):
            continue
        pt = None
        if isinstance(c.get("center"), dict) and "lat" in c["center"]:
            pt = (c["center"]["lat"], c["center"]["lon"])
        elif c.get("pois"):
            lats = [p["lat"] for p in c["pois"] if "lat" in p]
            lons = [p["lon"] for p in c["pois"] if "lon" in p]
            if lats:
                pt = (statistics.median(lats), statistics.median(lons))
        if not pt:
            continue
        by_slug[f.stem] = (pt, "city map " + f.name)
        if c.get("article"):
            by_article.setdefault(c["article"], (pt, "city map " + f.name))
    return by_slug, by_article


def route_index():
    by_page = {}
    for f in sorted((ROOT / "tools" / "itinerary_maps").glob("*.json")):
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(c, dict) or not c.get("page"):
            continue
        star = next((s for s in c.get("stops", []) if s.get("marker") == "star" and "lat" in s), None)
        if star and c["page"] not in by_page:
            by_page[c["page"]] = ((star["lat"], star["lon"]), "route map %s (%s)" % (f.name, star.get("name", "")))
    return by_page


def place_queries(stem):
    s = stem
    for suf in SUFFIXES:
        if s.endswith(suf):
            s = s[: -len(suf)]
    words = s.split("-")
    return [" ".join(words[:n]) for n in range(len(words), 0, -1) if len(" ".join(words[:n])) > 2]


def locate(rel, country, cinfo, kind, geo, cmaps, routes, anchors):
    """(lat, lon, source) for one page; rel is the live path or the Drafts/... path"""
    stem = Path(rel).stem
    key = "%s/%s" % (country, stem)
    live_rel = "%s/%s.html" % (country, stem)
    iso = cinfo.get("iso")

    def anchor():
        if country not in anchors:
            r = geo.search(q=cinfo["name"], featureType="country", **({"countrycodes": iso} if iso else {}))
            anchors[country] = (r["lat"], r["lon"], "Nominatim country point") if r else None
        return anchors[country]

    over = PLACE.get(key)
    if isinstance(over, tuple):
        return over[0], over[1], "hand-set"
    if isinstance(over, str):
        r = geo.search(q=over, **({"countrycodes": iso} if iso else {}))
        if r:
            return r["lat"], r["lon"], "Nominatim: %s (hand-set query)" % over
    if country_level(stem, kind):
        return anchor()          # never a city map: a field-notes page "owns" several cities' maps
    for k in (rel, live_rel):
        if k in routes:
            (lat, lon), src = routes[k]
            return lat, lon, src
    by_slug, by_article = cmaps
    for k in (stem, stem + "-guide"):
        if k in by_slug:
            (lat, lon), src = by_slug[k]
            return lat, lon, src
    for k in (rel, live_rel):
        if k in by_article:
            (lat, lon), src = by_article[k]
            return lat, lon, src
    for q in place_queries(stem):
        r = geo.search(q=q, **({"countrycodes": iso} if iso else {}))
        if r:
            return r["lat"], r["lon"], "Nominatim: %s" % q
    a = anchor()
    if a:
        return a[0], a[1], "FALLBACK country point"
    return None


# ---------------------------------------------------------------- page

def chrome():
    """nav, mobile drawer and footer copied from destinations.html, with links re-rooted for this folder"""
    raw = read(ROOT / "destinations.html")
    nav = re.search(r"<nav>.*?</nav>", raw, re.S).group(0)
    drawer = re.search(r'<div class="mobile-nav-drawer".*?<div class="mobile-drawer-footer">.*?</div>\s*</div>',
                       raw, re.S).group(0)
    foot = re.search(r"<footer>.*?</footer>", raw, re.S)
    foot = foot.group(0) if foot else ""

    def reroot(s):
        s = re.sub(r'\b(href|src)="(?!https?:|#|data:|/|mailto:|\.\./|javascript:)([^"]*)"',
                   lambda m: '%s="%s%s"' % (m.group(1), PFX, m.group(2)), s)
        return re.sub(r"location\.href='(?!https?:|/)([^']*)'", lambda m: "location.href='%s%s'" % (PFX, m.group(1)), s)
    return reroot(nav), reroot(drawer), reroot(foot)


def esc(s):
    return _html.escape(s or "", quote=True)


def build_page(pins, counts, n_countries):
    nav, drawer, foot = chrome()
    data = json.dumps(pins, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    live = [p for p in pins if not p["d"]]
    by_country = {}
    for p in live:
        by_country.setdefault(p["c"], []).append(p)
    order = {"itinerary": 0, "top10": 1, "guide": 2, "fieldnotes": 3}
    idx = []
    for c in sorted(by_country, key=lambda x: x.lower()):
        items = sorted(by_country[c], key=lambda p: (order[p["k"]], p["t"].lower()))
        lis = "".join('<li><a href="%s">%s</a><span class="ix-k">%s</span></li>' % (esc(p["u"]), esc(p["t"]), esc(p["lab"]))
                      for p in items)
        f = items[0]["f"]
        idx.append('<div class="ix-c"><div class="ix-h"><img src="%sImages/web/flags/%s.png" width="16" height="12" alt="">%s</div><ul>%s</ul></div>'
                   % (PFX, f, esc(c), lis))
    return (TEMPLATE.replace("{{NAV}}", nav).replace("{{DRAWER}}", drawer).replace("{{FOOTER}}", foot)
            .replace("{{PFX}}", PFX).replace("{{DATA}}", data)
            .replace("{{N_LIVE}}", str(len(live))).replace("{{N_COUNTRIES}}", str(n_countries))
            .replace("{{N_GUIDE}}", str(counts["guide"])).replace("{{N_ITIN}}", str(counts["itinerary"]))
            .replace("{{N_TOP10}}", str(counts["top10"])).replace("{{N_FN}}", str(counts["fieldnotes"]))
            .replace("{{N_DRAFT}}", str(counts["draft"])).replace("{{INDEX}}", "\n".join(idx)))


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="verify every live link after building")
    ap.add_argument("--no-geocode", action="store_true", help="never call Nominatim")
    a = ap.parse_args()

    geo = Geo(not a.no_geocode)
    cinfo = countries()
    cmaps, routes = city_map_index(), route_index()
    anchors = {}
    cards = posts_cards()
    import sync_guides
    tags = {}
    titles = {}
    from publish_country import FULL_GUIDES
    for _n, _i, _c, href in FULL_GUIDES:
        slug = href.split("/")[0]
        for c in sync_guides.country_cards(slug):
            tags["%s/%s" % (slug, c["href"])] = c["tag"]
            titles["%s/%s" % (slug, c["href"])] = clean(c["title"])

    live, dropped = live_pages()
    for d in dropped:
        out("  not live (untracked or redirected), skipped:", d)
    live_set = set(live)
    drafts = draft_pages(live_set)

    pins, missing_photo = [], []
    for rel in live + drafts:
        is_draft = rel.startswith("Drafts/")
        parts = rel.split("/")
        country = parts[-2]
        stem = Path(rel).stem
        ci = cinfo.get(country) or {"name": country.replace("-", " ").title(), "iso": ""}
        tag = tags.get(rel, "")
        kind = kind_of(stem, tag)
        if kind == "fieldnotes":
            title = "%s Field Notes" % ci["name"]
        else:
            title = titles.get(rel) or h1_of(rel) or stem.replace("-", " ").title()
        if kind == "guide":
            lab = tag if tag and (tag.endswith("Guide") or tag == "Day Trip") else "Guide"
        else:
            lab = KIND_LABEL[kind]
        loc = locate(rel, country, ci, kind, geo, cmaps, routes, anchors)
        if not loc:
            out("  NO PLACE, skipped:", rel)
            continue
        lat, lon, src = loc
        pin = {"id": rel, "t": title, "k": kind, "lab": lab, "c": ci["name"], "f": ci["iso"],
               "u": PFX + urllib.parse.quote(rel), "lat": round(lat, 5), "lon": round(lon, 5),
               "d": 1 if is_draft else 0, "src": src}
        if not is_draft:
            card = cards.get(rel)
            if not card and kind == "fieldnotes" and ci.get("thumb"):
                card = (ci["thumb"], ci.get("pos") or "50% 50%")      # the country's destination card
            ph = photo_for(card[0]) if card else None
            if ph:
                pin["img"] = ph["src"]
                pin["set"] = ph["srcset"]
                pin["pos"] = card[1]
            else:
                missing_photo.append(rel)
        pins.append(pin)

    counts = {k: sum(1 for p in pins if p["k"] == k and not p["d"]) for k in KIND_LABEL}
    counts["draft"] = sum(1 for p in pins if p["d"])
    n_countries = len({p["c"] for p in pins if not p["d"]})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    io.open(OUT, "w", encoding="utf-8", newline="\n").write(build_page(pins, counts, n_countries))
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "pins.json").write_text(json.dumps(pins, indent=1, ensure_ascii=False), encoding="utf-8")

    out("pins: %d live (%s), %d drafts, %d countries" % (
        sum(counts[k] for k in KIND_LABEL), ", ".join("%s %d" % (k, counts[k]) for k in KIND_LABEL),
        counts["draft"], n_countries))
    srcs = {}
    for p in pins:
        k = ("draft " if p["d"] else "live ") + re.sub(r"[:(].*", "", p["src"]).strip()
        srcs[k] = srcs.get(k, 0) + 1
    for k in sorted(srcs):
        out("  %-34s %d" % (k, srcs[k]))
    for p in pins:
        if "FALLBACK" in p["src"]:
            out("  fallback:", p["id"])
    if missing_photo:
        out("  no card photo:", ", ".join(missing_photo))
    out("geocode calls this run: %d" % geo.calls)
    out("wrote", OUT.relative_to(ROOT).as_posix())

    if a.check:
        head, gone = tracked_in_head(), redirected()
        bad = []
        for p in pins:
            target = urllib.parse.unquote(p["u"][len(PFX):])
            ok = (ROOT / target).is_file()
            if not p["d"]:
                ok = ok and target in head and target not in gone
            if not ok:
                bad.append(target)
            if p.get("img"):
                for u in re.findall(r"(\S+) \dx", p["set"]):
                    if not (ROOT / urllib.parse.unquote(u[len(PFX):])).is_file():
                        bad.append("photo " + u)
        html_ = read(OUT)
        for m in re.findall(r'href="(\.\./\.\./\.\./[^"#?]+)', html_):
            t = urllib.parse.unquote(m[len(PFX):])
            if not (ROOT / t).exists():
                bad.append("page link " + t)
        out("link check: %d pins, %d problems" % (len(pins), len(bad)))
        for b in bad:
            out("  BAD", b)
        return 1 if bad else 0
    return 0


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex, nofollow">
<title>Article Map (draft)</title>
<meta name="description" content="Draft: every getawayguide article on one map.">
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'><text x='50%25' y='54%25' dominant-baseline='middle' text-anchor='middle' font-family='Georgia,serif' font-style='italic' font-size='24' fill='%232D6B50'>g</text></svg>">
<link rel="stylesheet" href="{{PFX}}styles.css?v=17">
<link rel="stylesheet" href="{{PFX}}theme.css?v=6d696122">
<link rel="stylesheet" href="{{PFX}}artifact.css?v=eea0d10c">
<!-- DRAFT page built by tools/build_article_map.py. Not linked from the site; do not push. -->
<style>
a[href*="amcharts.com"]{display:none!important}
#page-artmap{--am-ink:#1C2821;--am-green:#2D6B50;--am-sage:#c8ddd5;--am-line:rgba(28,40,33,.14);--am-faint:rgba(28,40,33,.62)}
#page-artmap .page-header{border-bottom:none;grid-template-columns:1fr;padding-bottom:1.25rem}
.am-draft{display:inline-flex;align-items:center;gap:.45rem;font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:.62rem;font-weight:600;letter-spacing:.14em;text-transform:uppercase;color:#8a5a12;background:#fbf3e4;border:1px solid #ecd9b4;padding:.3rem .65rem;margin-bottom:1rem}
.am-sub{font-size:1.1rem;line-height:1.7;opacity:.7;margin-top:.75rem;max-width:44rem}
.am-wrap{padding:0 6rem 2.5rem}
.am-bar{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem;margin-bottom:.9rem}
.am-bar .filter-label{margin-right:.15rem}
.am-chip{display:inline-flex;align-items:center;gap:.45rem;font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:.68rem;font-weight:500;letter-spacing:.1em;text-transform:uppercase;padding:.42rem .8rem;border:1px solid var(--am-line);background:#fff;color:var(--am-ink);cursor:pointer;opacity:.5;transition:opacity .15s,border-color .15s;-webkit-tap-highlight-color:transparent}
.am-chip[aria-pressed="true"]{opacity:1;border-color:var(--am-ink)}
.am-chip .n{opacity:.55;font-weight:400}
.am-sw{width:11px;height:11px;border-radius:50%;flex:0 0 auto;box-sizing:border-box}
.sw-guide{background:#2D6B50}.sw-itinerary{background:#1C2821}.sw-top10{background:#C8902E}
.sw-fieldnotes{background:#fff;border:3px solid #2D6B50}.sw-draft{background:#fff;border:1.5px dashed #8b938e}
.am-sep{width:1px;height:22px;background:var(--am-line);margin:0 .3rem}
.am-legend{display:flex;flex-wrap:wrap;gap:.4rem 1.4rem;margin:.8rem 0 0;font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:.68rem;letter-spacing:.08em;text-transform:uppercase;color:var(--am-faint)}
.am-legend span{display:inline-flex;align-items:center;gap:.45rem}
.am-legend i{width:16px;height:11px;display:inline-block;border:1px solid rgba(28,40,33,.12)}
.am-shell{position:relative}
#world-map{position:relative;width:100%;height:660px;border-radius:6px;overflow:hidden;background:#f7f7f3;-webkit-tap-highlight-color:transparent}
#world-map :focus,#world-map :focus-visible{outline:none!important}
.am-reset{position:absolute;left:12px;bottom:12px;z-index:4;font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:.62rem;font-weight:600;letter-spacing:.12em;text-transform:uppercase;background:#fff;color:var(--am-ink);border:1px solid rgba(28,40,33,.25);padding:.45rem .7rem;cursor:pointer;display:none}
.am-shell.map-zoomed .am-reset{display:block}
.h-mob{display:none}
.am-hint{position:absolute;left:12px;top:10px;z-index:3;font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:.62rem;letter-spacing:.12em;text-transform:uppercase;color:var(--am-faint);pointer-events:none}
/* the card a pin opens */
.pin-card{position:absolute;z-index:6;width:280px;background:#fff;border:1px solid var(--am-ink);box-shadow:0 10px 28px rgba(28,40,33,.18);display:none}
.pin-card.open{display:block}
.pin-card a{display:block;color:var(--am-ink);text-decoration:none}
.pc-ph{width:280px;height:150px;overflow:hidden;background:#e9ece8}
.pc-ph img{width:100%;height:100%;object-fit:cover;display:block}
.pin-card.nophoto .pc-ph{display:none}
.pc-body{padding:12px 14px 13px}
.pc-meta{display:flex;align-items:center;gap:7px;font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:10px;letter-spacing:.13em;text-transform:uppercase;color:var(--am-faint)}
.pc-meta img{width:16px;height:12px;border-radius:1px;display:block}
.pc-kind{color:var(--am-green);font-weight:600}
.pc-title{font-family:Newsreader,Georgia,serif;font-weight:400;font-size:19px;line-height:1.22;margin-top:7px;letter-spacing:-.005em}
.pc-cta{margin-top:9px;font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:11px;font-weight:600;letter-spacing:.12em;text-transform:uppercase;color:var(--am-green)}
.pin-card.draft .pc-kind{color:#8a5a12}
.pc-x{position:absolute;top:6px;right:6px;z-index:2;width:28px;height:28px;border-radius:50%;border:none;background:rgba(28,40,33,.78);color:#fff;font-size:14px;line-height:28px;text-align:center;cursor:pointer;padding:0}
.pin-card.nophoto .pc-x{background:transparent;color:var(--am-ink)}
.pin-card::after{content:'';position:absolute;left:var(--tip,50%);bottom:-7px;transform:translateX(-50%);border-left:7px solid transparent;border-right:7px solid transparent;border-top:7px solid var(--am-ink)}
.pin-card.below::after{bottom:auto;top:-7px;border-top:none;border-bottom:7px solid var(--am-ink)}
/* every article as a plain list (also the no-JS fallback) */
.am-index{padding:1rem 6rem 6rem}
.am-index h2{font-family:Newsreader,Georgia,serif;font-weight:300;font-size:1.9rem;margin:0 0 1.2rem;padding-bottom:.7rem;border-bottom:1px solid var(--am-line)}
.ix-grid{columns:3 260px;column-gap:2.5rem}
.ix-c{break-inside:avoid;margin:0 0 1.3rem}
.ix-h{display:flex;align-items:center;gap:8px;font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:.7rem;font-weight:600;letter-spacing:.14em;text-transform:uppercase;margin-bottom:.4rem}
.ix-c ul{list-style:none;margin:0;padding:0}
.ix-c li{font-size:.92rem;line-height:1.35;margin:.28rem 0}
.ix-c li a{color:var(--am-ink);text-decoration:none;border-bottom:1px solid rgba(45,107,80,.3)}
.ix-k{font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:.6rem;letter-spacing:.1em;text-transform:uppercase;color:var(--am-faint);margin-left:.45rem}
@media(max-width:1024px){.am-wrap{padding:0 3rem 2rem}.am-index{padding:1rem 3rem 5rem}}
@media(max-width:768px){
  .am-sub{font-size:.98rem;line-height:1.55}
  .am-wrap{padding:0 1rem 1.5rem}
  .am-bar{flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;padding-bottom:4px;margin-right:-1rem;padding-right:1rem;scrollbar-width:none}
  .am-bar::-webkit-scrollbar{display:none}
  .am-bar .filter-label,.am-sep{display:none}
  .am-chip{flex:0 0 auto;font-size:.62rem;padding:.5rem .7rem}
  #world-map{height:380px}
  .am-hint{font-size:.56rem}
  .h-desk{display:none}.h-mob{display:inline}
  /* phones: the card docks to the bottom of the map instead of floating over the pin */
  .pin-card{left:50%!important;top:auto!important;bottom:10px;transform:translateX(-50%)}
  .pin-card::after{display:none}
  .pc-ph{height:132px}
  /* touch ownership, as on destinations.html: page scrolls over the map at rest, the map owns touches once zoomed */
  #world-map,#world-map *{touch-action:pan-y!important}
  .am-shell.map-zoomed #world-map,.am-shell.map-zoomed #world-map *{touch-action:none!important}
  .am-index{padding:.5rem 1rem 4rem}
  .am-index h2{font-size:1.5rem}
}
</style>
</head>
<body>

{{NAV}}

<!-- MOBILE NAV DRAWER -->
{{DRAWER}}

<div class="page active" id="page-artmap">
  <header class="page-header">
    <div>
      <div class="am-draft">Draft preview &middot; not linked from the site</div>
      <h1 class="page-title">Every <em>article</em>, on the map</h1>
      <p class="am-sub">{{N_LIVE}} guides, itineraries, top 10s and field notes across {{N_COUNTRIES}} countries, each pinned where it happens. Tap a pin to open its card, or a numbered circle to zoom into that group.</p>
    </div>
  </header>

  <section class="am-wrap" id="article-map">
    <div class="am-bar" role="group" aria-label="Show article types">
      <span class="filter-label">Show</span>
      <button type="button" class="am-chip" data-kind="guide" aria-pressed="true"><span class="am-sw sw-guide"></span>Guides <span class="n">{{N_GUIDE}}</span></button>
      <button type="button" class="am-chip" data-kind="itinerary" aria-pressed="true"><span class="am-sw sw-itinerary"></span>Itineraries <span class="n">{{N_ITIN}}</span></button>
      <button type="button" class="am-chip" data-kind="top10" aria-pressed="true"><span class="am-sw sw-top10"></span>Top 10s <span class="n">{{N_TOP10}}</span></button>
      <button type="button" class="am-chip" data-kind="fieldnotes" aria-pressed="true"><span class="am-sw sw-fieldnotes"></span>Field notes <span class="n">{{N_FN}}</span></button>
      <span class="am-sep"></span>
      <button type="button" class="am-chip" data-kind="drafts" aria-pressed="false"><span class="am-sw sw-draft"></span>Unlaunched drafts <span class="n">{{N_DRAFT}}</span></button>
    </div>
    <div class="am-shell" id="am-shell">
      <div id="world-map"></div>
      <div class="am-hint" id="am-hint"><span class="h-desk">Click a numbered circle to zoom in, or use + and &minus;</span><span class="h-mob">Pinch to zoom &middot; tap a pin</span></div>
      <button type="button" class="am-reset" id="am-reset">Reset view</button>
      <div class="pin-card" id="pin-card" role="dialog" aria-label="Article">
        <button type="button" class="pc-x" aria-label="Close">&#x2715;</button>
        <a class="pc-link" href="#">
          <div class="pc-ph"><img alt="" decoding="async"></div>
          <div class="pc-body">
            <div class="pc-meta"><img class="pc-flag" alt="" width="16" height="12"><span class="pc-country"></span><span>&middot;</span><span class="pc-kind"></span></div>
            <div class="pc-title"></div>
            <div class="pc-cta">Read it &rarr;</div>
          </div>
        </a>
      </div>
    </div>
    <div class="am-legend">
      <span><i style="background:#8FB9A6"></i>In-depth guide country</span>
      <span><i style="background:#D3E4DC"></i>Field notes country</span>
      <span><i style="background:#E4E4E0"></i>Not written up yet</span>
    </div>
  </section>

  <section class="am-index">
    <h2>All {{N_LIVE}} articles</h2>
    <div class="ix-grid">
{{INDEX}}
    </div>
  </section>

  {{FOOTER}}
</div>

<script>
window.__ARTICLE_PINS__ = {{DATA}};
</script>
<script>
function toggleMobileMenu(){
  var d=document.getElementById('mobile-nav-drawer'),b=document.getElementById('nav-hamburger');
  d.classList.toggle('open');b.classList.toggle('open');
  document.body.style.overflow=d.classList.contains('open')?'hidden':'';
}
document.addEventListener('click',function(e){var a=e.target.closest('#mobile-nav-drawer a');if(!a)return;var d=document.getElementById('mobile-nav-drawer'),b=document.getElementById('nav-hamburger');if(d)d.classList.remove('open');if(b)b.classList.remove('open');document.body.style.overflow='';});
</script>
<script src="https://cdn.amcharts.com/lib/4/core.js"></script>
<script src="https://cdn.amcharts.com/lib/4/maps.js"></script>
<script src="https://cdn.amcharts.com/lib/4/geodata/worldLow.js"></script>
<script src="https://cdn.amcharts.com/lib/4/themes/animated.js"></script>
<script>
(function(){
var PINS = window.__ARTICLE_PINS__;
var FLAGS = '{{PFX}}Images/web/flags/';
var COLORS = { guide:'#2D6B50', itinerary:'#1C2821', top10:'#C8902E', fieldnotes:'#FFFFFF' };
var RINGS  = { guide:'#FFFFFF', itinerary:'#FFFFFF', top10:'#FFFFFF', fieldnotes:'#2D6B50' };
var mob = window.matchMedia('(max-width: 768px)');
var el = document.getElementById('world-map');
var shell = document.getElementById('am-shell');

am4core.useTheme(am4themes_animated);
var chart = am4core.create("world-map", am4maps.MapChart);
window.__artMap = chart;
// Russia antimeridian fix, as on destinations.html
var geodata = JSON.parse(JSON.stringify(am4geodata_worldLow));
geodata.features.forEach(function(f){
  if (f.id !== "RU") return;
  var polys = f.geometry.type === "MultiPolygon" ? f.geometry.coordinates : [f.geometry.coordinates];
  polys.forEach(function(poly){ poly.forEach(function(ring){ ring.forEach(function(pt){ if (pt[0] < -90) pt[0] += 360; }); }); });
});
chart.geodata = geodata;
chart.projection = new am4maps.projections.Miller();
chart.panBehavior = "move";
chart.deltaLongitude = -10;
chart.homeGeoPoint = { latitude: 20, longitude: 15 };
chart.homeZoomLevel = 1;
chart.maxZoomLevel = 96;
function homeZoom(){ return window.matchMedia("(max-width: 768px)").matches ? 1.55 : 1; }
chart.homeZoomLevel = homeZoom();
chart.homeGeoPoint = homeZoom() > 1 ? { latitude: 28, longitude: 12 } : { latitude: 20, longitude: 15 };
chart.logo.disabled = true;
chart.background.fillOpacity = 0;
chart.mouseWheelBehavior = "none";
chart.zoomDuration = 350;

// ---- countries: grey / field notes / in-depth guide ---------------------------
var guideISO = {}, fnISO = {};
PINS.forEach(function(p){ if (p.d || !p.f) return; var iso = p.f.toUpperCase(); if (p.k === 'fieldnotes') fnISO[iso] = 1; else guideISO[iso] = 1; });
function polySeries(include, fill, hover){
  var s = chart.series.push(new am4maps.MapPolygonSeries());
  s.useGeodata = true;
  if (include) s.include = include; else s.exclude = ["AQ"];
  var t = s.mapPolygons.template;
  t.fill = am4core.color(fill); t.stroke = am4core.color("#ffffff"); t.strokeWidth = 0.4;
  t.focusable = false; t.tooltipText = "";
  t.states.create("hover").properties.fill = am4core.color(hover);
  return s;
}
polySeries(null, "#E4E4E0", "#dadad5");
polySeries(Object.keys(fnISO).filter(function(k){ return !guideISO[k]; }), "#D3E4DC", "#c6dbd1");
polySeries(Object.keys(guideISO), "#8FB9A6", "#84b09c");

// ---- pins, clusters, spider -----------------------------------------------------
function pinTemplate(series){
  var t = series.mapImages.template;
  t.propertyFields.latitude = "lat"; t.propertyFields.longitude = "lon";
  t.nonScaling = true; t.cursorOverStyle = am4core.MouseCursorStyle.pointer;
  t.tooltipText = "{tip}";
  var c = t.createChild(am4core.Circle);
  c.radius = 7; c.strokeWidth = 2;   // nonScaling sits on the MapImage only: on both, it compensates twice
  c.propertyFields.fill = "fill"; c.propertyFields.stroke = "ring";
  c.propertyFields.fillOpacity = "op"; c.propertyFields.strokeOpacity = "op";
  c.propertyFields.strokeDasharray = "dash";
  var h = t.createChild(am4core.Circle); h.radius = 14; h.fill = am4core.color("#ffffff"); h.fillOpacity = 0; h.strokeOpacity = 0;
  return t;
}
function tipStyle(series){
  var tt = series.tooltip;
  tt.getFillFromObject = false; tt.autoTextColor = false; tt.animationDuration = 0;
  tt.background.fill = am4core.color('#FFFFFF'); tt.background.stroke = am4core.color('#1C2821');
  tt.background.strokeWidth = 1; tt.background.cornerRadius = 0; tt.background.filters.clear();
  tt.label.fill = am4core.color('#1C2821'); tt.label.fontSize = 13; tt.label.padding(6, 10, 6, 10);
  tt.label.fontFamily = 'Hanken Grotesk, Helvetica, Arial, sans-serif';
}
var lineSeries = chart.series.push(new am4maps.MapLineSeries());
lineSeries.mapLines.template.stroke = am4core.color("#1C2821");
lineSeries.mapLines.template.strokeOpacity = 0.45;
lineSeries.mapLines.template.strokeWidth = 1;
lineSeries.mapLines.template.nonScalingStroke = true;
lineSeries.mapLines.template.interactionsEnabled = false;

var clusterSeries = chart.series.push(new am4maps.MapImageSeries());
(function(){
  var t = clusterSeries.mapImages.template;
  t.propertyFields.latitude = "lat"; t.propertyFields.longitude = "lon";
  t.nonScaling = true; t.cursorOverStyle = am4core.MouseCursorStyle.pointer;
  t.tooltipText = "{tip}";
  var c = t.createChild(am4core.Circle);
  c.propertyFields.radius = "r"; c.fill = am4core.color("#1C2821"); c.stroke = am4core.color("#ffffff");
  c.strokeWidth = 2; c.propertyFields.fillOpacity = "op";
  var l = t.createChild(am4core.Label);
  l.text = "{n}"; l.fill = am4core.color("#ffffff"); l.fontSize = 12; l.fontWeight = "600";
  l.fontFamily = 'Hanken Grotesk, Helvetica, Arial, sans-serif';
  l.horizontalCenter = "middle"; l.verticalCenter = "middle"; l.interactionsEnabled = false;
})();
var pinSeries = chart.series.push(new am4maps.MapImageSeries());
pinTemplate(pinSeries);
var spiderSeries = chart.series.push(new am4maps.MapImageSeries());
pinTemplate(spiderSeries);
[clusterSeries, pinSeries, spiderSeries].forEach(tipStyle);

var zc = new am4maps.ZoomControl();
chart.zoomControl = zc;
zc.align = "right"; zc.valign = "bottom"; zc.marginBottom = 14; zc.marginRight = 14;
zc.slider.disabled = true; zc.slider.hide();
[zc.plusButton, zc.minusButton].forEach(function(b){
  b.background.fill = am4core.color("#ffffff"); b.background.stroke = am4core.color("#1C2821");
  b.background.strokeWidth = 1; b.background.cornerRadius(0,0,0,0);
  b.background.states.getKey("hover").properties.fill = am4core.color("#EDEDE7");
  b.background.states.getKey("down").properties.fill = am4core.color("#dfe6e1");
  b.label.fill = am4core.color("#1C2821"); b.width = 34; b.height = 34;
});

var ACTIVE = { guide:1, itinerary:1, top10:1, fieldnotes:1 }, SHOW_DRAFTS = false;
var singles = [], clusters = [], spider = null, lastBucket = null, ready = false;
function visible(){ return PINS.filter(function(p){ return ACTIVE[p.k] && (!p.d || SHOW_DRAFTS); }); }
function tipFor(p){ return p.t + (p.d ? "  (draft)" : ""); }
function pinData(p, lat, lon){
  return { lat: lat == null ? p.lat : lat, lon: lon == null ? p.lon : lon, id: p.id,
           fill: p.d ? "#FFFFFF" : COLORS[p.k], ring: p.d ? "#7d8681" : RINGS[p.k],
           op: p.d ? 0.8 : 1, dash: p.d ? "2,2" : "", tip: tipFor(p) };
}
function px(p){ return chart.geoPointToSVG({ latitude: p.lat, longitude: p.lon }); }
function radius(){ return mob.matches ? 38 : 36; }
function recluster(force){
  if (!ready) return;
  var z = chart.zoomLevel, b = Math.round(Math.log(z) / Math.LN2 * 4);
  if (!force && b === lastBucket) return;
  lastBucket = b;
  clearSpider();
  var R = radius(), groups = [];
  var pts = visible().map(function(p){ var s = px(p); return { p: p, x: s.x, y: s.y }; });
  // live pins seed clusters first so a faint draft never becomes a group's anchor
  pts.sort(function(a, b2){ return (a.p.d - b2.p.d) || (a.p.lon - b2.p.lon); });
  pts.forEach(function(pt){
    var best = null, bd = R * R;
    for (var i = 0; i < groups.length; i++){
      var g = groups[i], dx = g.x - pt.x, dy = g.y - pt.y, d = dx * dx + dy * dy;
      if (d < bd){ bd = d; best = g; }
    }
    if (best) best.m.push(pt); else groups.push({ x: pt.x, y: pt.y, m: [pt], seed: pt.p });
  });
  singles = []; clusters = [];
  groups.forEach(function(g){
    if (g.m.length === 1){ singles.push(g.m[0].p); return; }
    var live = 0, names = {};
    g.m.forEach(function(m){ if (!m.p.d) live++; names[m.p.c] = 1; });
    var n = g.m.length;
    clusters.push({ lat: g.seed.lat, lon: g.seed.lon, n: n, r: Math.min(17, 11 + Math.sqrt(n) * 1.6),
                    op: live ? 1 : 0.45, members: g.m.map(function(m){ return m.p; }),
                    tip: n + " articles: " + Object.keys(names).slice(0, 3).join(", ") + (Object.keys(names).length > 3 ? "…" : "") });
  });
  pinSeries.data = singles.map(function(p){ return pinData(p); });
  clusterSeries.data = clusters.map(function(c, i){ return { lat: c.lat, lon: c.lon, n: c.n, r: c.r, op: c.op, tip: c.tip, idx: i }; });
  window.__clusterState = { bucket: b, singles: singles.length, clusters: clusters.length };
}
function clearSpider(){
  if (!spider) return;
  spider = null; spiderSeries.data = []; lineSeries.data = [];
}
function openSpider(c){
  closeCard();
  clearSpider();
  var ctr = chart.geoPointToSVG({ latitude: c.lat, longitude: c.lon });
  var n = c.members.length, rad = Math.max(34, n * 7.5);
  var placed = c.members.map(function(p, i){
    var a = -Math.PI / 2 + i * 2 * Math.PI / n;
    var g = chart.svgPointToGeo({ x: ctr.x + Math.cos(a) * rad, y: ctr.y + Math.sin(a) * rad });
    return { p: p, lat: g.latitude, lon: g.longitude };
  });
  spider = { c: c, placed: placed };
  spiderSeries.data = placed.map(function(s){ return pinData(s.p, s.lat, s.lon); });
  lineSeries.data = placed.map(function(s){
    return { multiGeoLine: [[{ latitude: c.lat, longitude: c.lon }, { latitude: s.lat, longitude: s.lon }]] };
  });
}
function openCluster(c){
  var pts = c.members.map(px), dmin = Infinity, span = 0;
  for (var i = 0; i < pts.length; i++) for (var j = i + 1; j < pts.length; j++){
    var d = Math.sqrt(Math.pow(pts[i].x - pts[j].x, 2) + Math.pow(pts[i].y - pts[j].y, 2));
    if (d > 0.75 && d < dmin) dmin = d;
    if (d > span) span = d;
  }
  var z = chart.zoomLevel, target = (dmin === Infinity) ? Infinity : z * (radius() * 1.35) / dmin;
  // zoom far enough to split the closest pair, but keep the whole group in view
  var view = Math.min(el.clientWidth, el.clientHeight) * 0.7;
  if (span > 0) target = Math.min(target, Math.max(z * 2, z * view / span));
  if (span < 1 || target > chart.maxZoomLevel || target < z * 1.15){ openSpider(c); return; }
  closeCard();
  chart.zoomToGeoPoint({ latitude: c.lat, longitude: c.lon }, Math.max(target, z * 1.6), true);
}
chart.events.on("zoomlevelchanged", function(){
  shell.classList.toggle('map-zoomed', chart.zoomLevel > homeZoom() * 1.05);
  if (window.requestAnimationFrame) requestAnimationFrame(function(){ recluster(false); }); else recluster(false);
});
chart.events.on("mappositionchanged", placeCard);
chart.events.on("ready", function(){ ready = true; recluster(true); });
setTimeout(function(){ if (!ready){ ready = true; recluster(true); } }, 2500);   // in case "ready" fired before we listened
// clicks and taps both resolve through hitAt() (nearest pin, spider pin or cluster); amCharts' own hit events
// were unreliable for the mouse (its seriesContainer drag handler swallowed pin clicks)

// ---- the card ---------------------------------------------------------------------
var card = document.getElementById('pin-card');
var cImg = card.querySelector('.pc-ph img'), cLink = card.querySelector('.pc-link');
var openPin = null;
function byId(id){ for (var i = 0; i < PINS.length; i++) if (PINS[i].id === id) return PINS[i]; return null; }
function shownAt(p){
  if (spider) for (var i = 0; i < spider.placed.length; i++) if (spider.placed[i].p === p) return { latitude: spider.placed[i].lat, longitude: spider.placed[i].lon };
  return { latitude: p.lat, longitude: p.lon };
}
function openCardById(id){ var p = byId(id); if (p) openCard(p); }
var openedAt = 0;
function openCard(p){
  openPin = p; openedAt = Date.now();
  [pinSeries, spiderSeries, clusterSeries].forEach(function(sr){ if (sr.tooltip) sr.tooltip.hide(0); });
  card.classList.toggle('draft', !!p.d);
  card.classList.toggle('nophoto', !p.img);
  if (p.img){ cImg.removeAttribute('src'); cImg.srcset = p.set; cImg.src = p.img; cImg.style.objectPosition = p.pos || '50% 50%'; }
  else { cImg.removeAttribute('srcset'); cImg.removeAttribute('src'); }
  card.querySelector('.pc-flag').src = FLAGS + p.f + '.png';
  card.querySelector('.pc-country').textContent = p.c;
  card.querySelector('.pc-kind').textContent = p.d ? p.lab + ' · draft' : p.lab;
  card.querySelector('.pc-title').textContent = p.t;
  card.querySelector('.pc-cta').innerHTML = p.d ? 'Open the draft &rarr;' : (p.k === 'fieldnotes' ? 'Read the field notes &rarr;' : 'Read the article &rarr;');
  cLink.href = p.u;
  card.classList.add('open');
  placeCard();
  if (mob.matches) keepPinAboveCard(p);
  window.__openCard = p.id;
}
function closeCard(){ openPin = null; card.classList.remove('open'); window.__openCard = null; }
function placeCard(){
  if (!openPin || mob.matches) return;
  var s = chart.geoPointToSVG(shownAt(openPin));
  var W = el.clientWidth, H = el.clientHeight, cw = card.offsetWidth, ch = card.offsetHeight;
  var left = Math.max(8, Math.min(W - cw - 8, s.x - cw / 2));
  var top = s.y - ch - 16, below = false;
  if (top < 8){ top = s.y + 16; below = true; }
  top = Math.max(8, Math.min(H - ch - 8, top));
  card.classList.toggle('below', below);
  card.style.left = left + 'px'; card.style.top = top + 'px';
  card.style.setProperty('--tip', Math.max(14, Math.min(cw - 14, s.x - left)) + 'px');
}
function keepPinAboveCard(p){
  var s = chart.geoPointToSVG(shownAt(p)), limit = el.clientHeight - card.offsetHeight - 30;
  if (s.y > limit){
    chart.seriesContainer.y = chart.seriesContainer.pixelY - (s.y - limit);
    clampView();
  }
}
cLink.addEventListener('click', function(e){ if (Date.now() - openedAt < 450) e.preventDefault(); });   // ghost-click guard
card.querySelector('.pc-x').addEventListener('click', function(e){ e.preventDefault(); closeCard(); });
document.addEventListener('keydown', function(e){ if (e.key === 'Escape'){ closeCard(); clearSpider(); } });
document.getElementById('am-reset').addEventListener('click', function(){ closeCard(); clearSpider(); chart.goHome(); });

// ---- filters -------------------------------------------------------------------------
Array.prototype.forEach.call(document.querySelectorAll('.am-chip'), function(b){
  b.addEventListener('click', function(){
    var k = b.getAttribute('data-kind'), on = b.getAttribute('aria-pressed') !== 'true';
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
    if (k === 'drafts') SHOW_DRAFTS = on; else ACTIVE[k] = on ? 1 : 0;
    closeCard(); recluster(true);
  });
});

// ---- tap / click resolution: nearest pin, spider pin or cluster under the point -----------
function hitAt(x, y){
  var r = el.getBoundingClientRect(), lx = x - r.left, ly = y - r.top;
  var best = null, bd = Infinity, reach = mob.matches ? 24 : 16;
  function consider(kind, obj, geo, extra){
    var s = chart.geoPointToSVG(geo), d = Math.sqrt(Math.pow(s.x - lx, 2) + Math.pow(s.y - ly, 2));
    if (d <= reach + (extra || 0) && d < bd){ bd = d; best = { kind: kind, obj: obj }; }
  }
  if (spider){ spider.placed.forEach(function(s){ consider('pin', s.p, { latitude: s.lat, longitude: s.lon }); }); if (best) return best; }
  singles.forEach(function(p){ consider('pin', p, { latitude: p.lat, longitude: p.lon }); });
  clusters.forEach(function(c){ consider('cluster', c, { latitude: c.lat, longitude: c.lon }, c.r - 7); });
  return best;
}
function doTap(x, y){
  var zcd = chart.zoomControl && chart.zoomControl.dom, node = document.elementFromPoint(x, y);
  if (zcd && node && zcd.contains(node)) return;
  var h = hitAt(x, y);
  if (!h){ closeCard(); clearSpider(); return; }
  if (h.kind === 'pin') openCard(h.obj); else openCluster(h.obj);
}
window.__mapTapAt = doTap;           // test hook
window.__mapPins = function(){       // test hook: on-screen positions of what is drawn
  var r = el.getBoundingClientRect();
  function at(geo){ var s = chart.geoPointToSVG(geo); return { x: r.left + s.x, y: r.top + s.y }; }
  return { singles: singles.map(function(p){ var a = at({latitude:p.lat,longitude:p.lon}); return { id: p.id, k: p.k, d: p.d, x: a.x, y: a.y }; }),
           clusters: clusters.map(function(c){ var a = at({latitude:c.lat,longitude:c.lon}); return { n: c.n, x: a.x, y: a.y, ids: c.members.map(function(m){ return m.id; }) }; }),
           spider: spider ? spider.placed.map(function(s){ var a = at({latitude:s.lat,longitude:s.lon}); return { id: s.p.id, x: a.x, y: a.y }; }) : [] };
};

// ---- view clamping (destinations.html) -------------------------------------------------------
var MAP_NW = { latitude: 84, longitude: -169.9 }, MAP_SE = { latitude: -55.8, longitude: 189.9 };
function clampView(){
  var W = chart.pixelWidth, H = chart.pixelHeight;
  var nw = chart.geoPointToSVG(MAP_NW), se = chart.geoPointToSVG(MAP_SE), dx = 0, dy = 0;
  if (se.x - nw.x >= W){ if (nw.x > 0) dx = -nw.x; else if (se.x < W) dx = W - se.x; } else dx = W / 2 - (nw.x + se.x) / 2;
  if (se.y - nw.y >= H){ if (nw.y > 0) dy = -nw.y; else if (se.y < H) dy = H - se.y; } else dy = H / 2 - (nw.y + se.y) / 2;
  if (dx || dy){ chart.seriesContainer.x = chart.seriesContainer.pixelX + dx; chart.seriesContainer.y = chart.seriesContainer.pixelY + dy; }
}

// ---- desktop: a mouse click that did not drag goes through the same resolver -----------------
var down = null;
el.addEventListener('pointerdown', function(e){ if (e.pointerType === 'mouse') down = { x: e.clientX, y: e.clientY }; }, true);
el.addEventListener('pointerup', function(e){
  if (e.pointerType !== 'mouse' || !down) return;
  var moved = Math.abs(e.clientX - down.x) + Math.abs(e.clientY - down.y); down = null;
  if (moved < 5) doTap(e.clientX, e.clientY);
}, true);

// ---- mobile touch handling: the destinations.html engine ---------------------------------------
// amCharts sees no touch input on phones (its pinch never zooms, its drag dies over ocean and its
// multi-pointer code fights zoomToGeoPoint). Pinch pair = the two most recently placed fingers; 16px
// edge band = palm/grip rejection; incremental zoom re-baselined every move; single-finger pan once
// zoomed, with a 6px tap slop; clampView after every step. Taps resolve pins by distance (hitAt).
function syncPanMode(){ chart.panBehavior = mob.matches ? "none" : "move"; }
syncPanMode();
window.addEventListener('resize', function(){ syncPanMode(); recluster(true); placeCard(); });
function syncTooltips(){ chart.series.each(function(s){ if (s.tooltip) s.tooltip.disabled = mob.matches; }); }
syncTooltips(); window.addEventListener('resize', syncTooltips);
function allowAmchartsTarget(t){ var z = chart.zoomControl; return z && z.dom && t && z.dom.contains(t); }
function blockTouchPointer(e){ if (!mob.matches || e.pointerType !== 'touch') return; if (allowAmchartsTarget(e.target)) return; e.stopPropagation(); }
el.addEventListener('pointerdown', blockTouchPointer, true);
el.addEventListener('pointermove', blockTouchPointer, true);
el.addEventListener('touchend', function(e){ if (mob.matches && !allowAmchartsTarget(e.target)) e.stopPropagation(); }, true);
function interactive(){ return chart.zoomLevel > homeZoom() * 1.05; }
var EDGE = 16, order = [], known = {}, hadPinch = false, multiTouch = false;
function eligible(t, r){ return t.clientX >= r.left + EDGE && t.clientX <= r.right - EDGE && t.clientY <= r.bottom - EDGE; }
function pairTouches(e){
  if (order.length < 2) return null;
  var idA = order[order.length - 2], idB = order[order.length - 1], a = null, b = null;
  for (var i = 0; i < e.touches.length; i++){ var t = e.touches[i]; if (t.identifier === idA) a = t; else if (t.identifier === idB) b = t; }
  return (a && b) ? [a, b] : null;
}
function soleTouch(e){
  if (order.length !== 1) return null;
  for (var i = 0; i < e.touches.length; i++) if (e.touches[i].identifier === order[0]) return e.touches[i];
  return null;
}
function dist(p){ var dx = p[0].clientX - p[1].clientX, dy = p[0].clientY - p[1].clientY; return Math.sqrt(dx * dx + dy * dy); }
var pinching = false, lastDist = 0, pinchZoom = 1, anchor = null, panArmed = false, panMoved = false, panStartPt = null, contStart = null;
function baselinePinch(p, keepZoom){
  lastDist = dist(p);
  if (!keepZoom) pinchZoom = chart.zoomLevel;
  var r = el.getBoundingClientRect();
  anchor = chart.svgPointToGeo({ x: (p[0].clientX + p[1].clientX) / 2 - r.left, y: (p[0].clientY + p[1].clientY) / 2 - r.top });
}
function armPan(t){ panArmed = true; panMoved = false; panStartPt = { x: t.clientX, y: t.clientY }; contStart = { x: chart.seriesContainer.pixelX, y: chart.seriesContainer.pixelY }; }
el.addEventListener('touchstart', function(e){
  if (e.touches.length === e.changedTouches.length){ order = []; known = {}; pinching = false; panArmed = false; hadPinch = false; multiTouch = false; }
  if (e.touches.length >= 2) multiTouch = true;
  var r = el.getBoundingClientRect();
  for (var i = 0; i < e.changedTouches.length; i++){
    var t = e.changedTouches[i];
    known[t.identifier] = { x: t.clientX, y: t.clientY, t: Date.now(), maxd: 0 };
    if (eligible(t, r)) order.push(t.identifier);
  }
  if (!mob.matches) return;
  var p = pairTouches(e);
  if (p){
    panArmed = false;
    var was = pinching; pinching = true; hadPinch = true;
    baselinePinch(p, was);
    e.preventDefault();
  } else if (order.length === 1 && interactive()){
    var t1 = soleTouch(e); if (t1) armPan(t1);
  }
  if (!allowAmchartsTarget(e.target)) e.stopPropagation();
}, { capture: true, passive: false });
el.addEventListener('touchmove', function(e){
  if (!mob.matches) return;
  if (e.touches.length >= 2) multiTouch = true;
  for (var mi = 0; mi < e.changedTouches.length; mi++){
    var mt = e.changedTouches[mi], mk = known[mt.identifier];
    if (mk){ var ddx = mt.clientX - mk.x, ddy = mt.clientY - mk.y, d2 = ddx * ddx + ddy * ddy; if (d2 > mk.maxd) mk.maxd = d2; }
  }
  if (!allowAmchartsTarget(e.target)) e.stopPropagation();
  if (pinching){
    var p = pairTouches(e); if (!p) return;
    var d = dist(p);
    if (d > 0 && lastDist > 0){
      pinchZoom = Math.max(chart.minZoomLevel || 1, Math.min(chart.maxZoomLevel, pinchZoom * d / lastDist));
      chart.zoomToGeoPoint(anchor, pinchZoom, false, 0);
      clampView();
    }
    lastDist = d;
    e.preventDefault();
  } else if (panArmed){
    var t = soleTouch(e); if (!t) return;
    var dx = t.clientX - panStartPt.x, dy = t.clientY - panStartPt.y;
    if (!panMoved && (dx * dx + dy * dy) > 36) panMoved = true;
    if (panMoved){
      chart.seriesContainer.x = contStart.x + dx; chart.seriesContainer.y = contStart.y + dy;
      clampView(); e.preventDefault();
    }
  }
}, { capture: true, passive: false });
function endTouch(e){
  var lifted = {};
  for (var i = 0; i < e.changedTouches.length; i++){
    var ct = e.changedTouches[i], id = ct.identifier; lifted[id] = true;
    var rec = known[id];
    if (rec && mob.matches && !hadPinch && !multiTouch && !panMoved && order.length === 1 && order[0] === id &&
        (Date.now() - rec.t) < 500 && (rec.maxd || 0) < 144){
      var mx = ct.clientX - rec.x, my = ct.clientY - rec.y;
      if ((mx * mx + my * my) < 144){
        doTap(ct.clientX, ct.clientY);
        if (e.cancelable) e.preventDefault();   // no synthesized click: the card may now sit under this finger
      }
    }
    delete known[id];
  }
  var keep = []; for (var j = 0; j < order.length; j++) if (!lifted[order[j]]) keep.push(order[j]);
  order = keep;
  if (order.length >= 2){ if (pinching){ var p = pairTouches(e); if (p) baselinePinch(p, true); } }
  else if (order.length === 1){ pinching = false; if (mob.matches && interactive()){ var t = soleTouch(e); if (t) armPan(t); } }
  else { pinching = false; panArmed = false; panMoved = false; hadPinch = false; }
}
document.addEventListener('touchend', endTouch, true);
document.addEventListener('touchcancel', endTouch, true);
window.__mapGestureState = function(){ return { order: order.slice(), pinching: pinching, pinchZoom: pinchZoom, panArmed: panArmed, panMoved: panMoved, hadPinch: hadPinch }; };
})();
</script>
<script>
(function () {
  var d = document.querySelector('.mobile-nav-drawer');
  if (!d) { return; }
  if (!d.querySelector('.gg-drawer-close')) {
    var b = document.createElement('button');
    b.className = 'gg-drawer-close'; b.setAttribute('aria-label', 'Close menu'); b.textContent = 'Close';
    b.onclick = function () { d.classList.remove('open'); document.body.classList.remove('gg-drawer-open'); };
    d.appendChild(b);
  }
  new MutationObserver(function () { document.body.classList.toggle('gg-drawer-open', d.classList.contains('open')); })
    .observe(d, { attributes: true, attributeFilter: ['class'] });
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    sys.exit(main())

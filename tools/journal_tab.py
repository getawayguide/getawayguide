"""The editor's Journal tab (Kevin, 2027-01-01: "journal tab since they're already up").

A READ-ONLY reading room for Kevin's trip journals, inside the editor. The journals are private: they live in the drafts
repo (Drafts/_state/journals/Travel Journals.html, mirrored hourly from the laptop's master copy by
tools/sync_shadow_reviewer.py; tools/paths.py JOURNALS names the first copy that exists) and this module only ever reads
them. Nothing is written, cached on disk or copied into the site repo: the file is parsed once into memory (again only when
its size or mtime changes) and served through the photo server, behind the same gate as every other tab (same machine,
or Cloudflare Access / the login cookie in remote mode: photo_editor.same_machine_only).

The export's shape (what parse() reads; anything else in the file is ignored):

  <section class="view" id="t<N>">                                one trip
    <h2 class="trip-h">Title</h2><div class="trip-w">May 2018 · 18 days</div>
    <h3 class="leg-h" id="t4l0">Leg name</h3>                   optional legs (the round-the-world year)
    <h4 class="mon-h" id="..."><span>May 2018</span>...</h4>     month headings
    <div class="entry" id="t<N>l<L>m<M>e<E>">                    one day
      <div class="when">[<b>Day 12</b> · ]Sun 13 May 2018</div>  or a range: "Fri 13 – Sat 14 Nov 2026"
      <div class="where">Place</div>
      ... the day's text: ul / li / p / b / span.note ...
    </div>

Each day also gets the photos taken that day, from the album index (Drafts/_state/photo_index/<album>.json rows with an
EXIF `time`, tools/photo_index.py): per album the count and the place most of them carry, so the tab can open the
Library on that album filtered to that place (the Library has an album + place filter, no date filter).

Routes (GET only; CORS as the rest of the photo server):

  GET /api/journal                 -> {ok, version, source, trips: [{id, title, when, days, start, end, legs: [{id, name}],
                                      entries: [{id, date, date2, label, day, place, leg, month, words, photos: [{album, n,
                                      place}]}]}]}   trips newest first, days in journal order; no text (fast)
  GET /api/journal/trip/<tid>      -> {ok, version, id, title, entries: [{id, html}]}   the trip's days, sanitized HTML
  GET /api/journal/search?q=&limit= -> {ok, q, total, hits: [{id, trip, date, label, place, snippet}]}  every word must
                                      appear (case and accents ignored); snippet = plain text with the first match in
                                      <mark>; at most `limit` (default 120, max 400)
  GET /api/journal/day?date=YYYY-MM-DD -> {ok, hits: [{id, trip, label, place}]}  the days written on a date ("jump to
                                      journal day" from an article)

Overrides for tests: JOURNAL_TAB_FILE (the HTML), JOURNAL_TAB_INDEX (the photo index folder); both read at each call.

Standalone (tests):  python tools/journal_tab.py --serve 5061
"""
import datetime as _dt
import hashlib
import html as _html
import json
import os
import re
import sys
import threading
import unicodedata
from html.parser import HTMLParser
from pathlib import Path

from flask import Blueprint, jsonify, request, send_from_directory

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import paths as _paths  # noqa: E402

bp = Blueprint("journal_tab", __name__)
_lock = threading.Lock()
_cache = {"key": None, "data": None}
_photo_cache = {"key": None, "data": None}

MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
DATE_RE = re.compile(r"(?:(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\s+)?(\d{1,2})(?:\s+([A-Za-z]{3,9}))?\s*(?:[–-]\s*(?:[A-Za-z]{3}\s+)?(\d{1,2}))?\s+([A-Za-z]{3,9})\s+(\d{4})")
ALLOWED = {"ul", "ol", "li", "p", "b", "strong", "i", "em", "br", "span", "u", "h5", "h6", "blockquote"}


# ------------------------------------------------------------------------------------- where
def journal_file():
    v = os.environ.get("JOURNAL_TAB_FILE")
    if v:
        return Path(v)
    for p in _paths.JOURNALS:
        if Path(p).is_file():
            return Path(p)
    return Path(_paths.JOURNALS_COPY)


def index_dir():
    return Path(os.environ.get("JOURNAL_TAB_INDEX") or _paths.PHOTO_INDEX)


# ------------------------------------------------------------------------------------- parsing
class _Clean(HTMLParser):
    """the day's body with only plain formatting tags kept (no attributes but span.note); text escaped"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.text, self.stack = [], [], []
        self.skip = 0                                # inside <script>/<style>: nothing kept

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
            return
        if tag not in ALLOWED:
            return
        if tag == "br":
            self.out.append("<br>")
            return
        cls = dict(attrs).get("class") or ""
        self.out.append('<span class="note">' if tag == "span" and "note" in cls.split() else "<%s>" % tag)
        self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
            return
        if tag in ALLOWED and tag != "br" and tag in self.stack:
            while self.stack:
                t = self.stack.pop()
                self.out.append("</%s>" % t)
                if t == tag:
                    break
        if tag in ("li", "p"):
            self.text.append("  ")

    def handle_data(self, data):
        if self.skip:
            return
        self.out.append(_html.escape(data, quote=False))
        self.text.append(data)

    def result(self):
        while self.stack:
            self.out.append("</%s>" % self.stack.pop())
        return "".join(self.out), re.sub(r"\s+", " ", "".join(self.text)).strip()


def clean_html(fragment):
    c = _Clean()
    c.feed(fragment)
    c.close()
    return c.result()


def _strip(s):
    return _html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def parse_when(raw):
    """'<b>Day 3</b> · Thu 25 May 2023' | 'Fri 13 – Sat 14 Nov 2026' -> (day number or None, label, iso, iso2 or None)"""
    day = None
    m = re.search(r"<b>\s*Day\s+(\d+)\s*</b>", raw or "")
    if m:
        day = int(m.group(1))
    label = _strip(re.sub(r"<b>.*?</b>\s*·?\s*", "", raw or "", flags=re.S))
    iso = iso2 = None
    d = DATE_RE.search(label)
    if d:
        _wd, d1, mon1, d2, mon, year = d.groups()
        mo = MONTHS.get((mon or "")[:3].lower())
        mo1 = MONTHS.get((mon1 or "")[:3].lower()) or mo
        try:
            if mo:
                iso = _dt.date(int(year), mo1, int(d1)).isoformat()
                if d2:
                    iso2 = _dt.date(int(year), mo, int(d2)).isoformat()
        except ValueError:
            iso = iso2 = None
    return day, label, iso, iso2


SECTION_RE = re.compile(r'<section class="view" id="(t\d+)">(.*?)</section>', re.S)
TOKEN_RE = re.compile(r'<h2 class="trip-h"[^>]*>(?P<title>.*?)</h2>|<div class="trip-w">(?P<when>.*?)</div>|'
                      r'<h3 class="leg-h" id="(?P<legid>[^"]*)">(?P<leg>.*?)</h3>|'
                      r'<h4 class="mon-h"[^>]*>\s*<span>(?P<mon>.*?)</span>|'
                      r'<div class="entry" id="(?P<eid>[^"]+)">', re.S)
ENTRY_HEAD_RE = re.compile(r'\s*<div class="when">(.*?)</div>\s*<div class="where">(.*?)</div>', re.S)


def _entry_body(s, start):
    """the entry's inner HTML from just after its opening tag to its matching </div>"""
    depth, i = 1, start
    tag = re.compile(r"<(/?)div\b[^>]*>")
    while depth:
        m = tag.search(s, i)
        if not m:
            return s[start:], len(s)
        depth += -1 if m.group(1) else 1
        i = m.end()
    return s[start:m.start()], i


def parse(text):
    trips = []
    for sm in SECTION_RE.finditer(text):
        tid, body = sm.group(1), sm.group(2)
        trip = {"id": tid, "title": "", "when": "", "legs": [], "entries": []}
        leg = month = None
        pos = 0
        while True:
            m = TOKEN_RE.search(body, pos)
            if not m:
                break
            pos = m.end()
            if m.group("title") is not None:
                trip["title"] = _strip(m.group("title"))
            elif m.group("when") is not None:
                trip["when"] = _strip(m.group("when"))
            elif m.group("leg") is not None:
                leg = m.group("legid")
                trip["legs"].append({"id": leg, "name": _strip(m.group("leg"))})
            elif m.group("mon") is not None:
                month = _strip(m.group("mon"))
            elif m.group("eid") is not None:
                inner, end = _entry_body(body, m.end())
                pos = end
                hm = ENTRY_HEAD_RE.match(inner)
                when_raw, where_raw = (hm.group(1), hm.group(2)) if hm else ("", "")
                rest = inner[hm.end():] if hm else inner
                day, label, iso, iso2 = parse_when(when_raw)
                html_out, plain = clean_html(rest)
                place = _strip(where_raw)
                trip["entries"].append({"id": m.group("eid"), "date": iso, "date2": iso2, "label": label, "day": day,
                                        "place": place, "leg": leg, "month": month, "html": html_out,
                                        "text": plain, "words": len(plain.split())})
        if not trip["entries"]:
            continue
        dates = [e["date"] for e in trip["entries"] if e["date"]] + [e["date2"] for e in trip["entries"] if e["date2"]]
        trip["start"], trip["end"] = (min(dates), max(dates)) if dates else (None, None)
        trip["days"] = len(trip["entries"])
        trips.append(trip)
    trips.sort(key=lambda t: t["start"] or "", reverse=True)          # newest first
    return trips


def fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


# ------------------------------------------------------------------------------------- photos by day
def photo_days():
    """{iso date: {album: [count, {place: n}]}} from the album index; cached on the index folder's file mtimes"""
    d = index_dir()
    try:
        files = sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in d.glob("*.json"))
    except OSError:
        files = []
    key = (str(d), tuple(files))
    if _photo_cache["key"] == key:
        return _photo_cache["data"]
    out = {}
    try:
        lst = json.loads((d / "albums.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        lst = {}
    for album, fn in (lst.get("files") or {}).items():
        try:
            doc = json.loads((d / fn).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for r in doc.get("rows") or []:
            t = (r.get("time") or "")[:10]
            if not re.match(r"^\d{4}:\d\d:\d\d$", t):
                continue
            iso = t.replace(":", "-")
            slot = out.setdefault(iso, {}).setdefault(album, [0, {}])
            slot[0] += 1
            pl = r.get("place") or ""
            if pl:
                slot[1][pl] = slot[1].get(pl, 0) + 1
    _photo_cache.update(key=key, data=out)
    return out


def _photos_for(e, days):
    dates = [e["date"]] if e["date"] else []
    if e["date"] and e["date2"]:
        a, b = _dt.date.fromisoformat(e["date"]), _dt.date.fromisoformat(e["date2"])
        dates = [(a + _dt.timedelta(days=i)).isoformat() for i in range(0, min((b - a).days, 6) + 1)]
    agg = {}
    for iso in dates:
        for album, (n, places) in (days.get(iso) or {}).items():
            s = agg.setdefault(album, [0, {}])
            s[0] += n
            for k, v in places.items():
                s[1][k] = s[1].get(k, 0) + v
    out = [{"album": a, "n": n, "place": (max(pl.items(), key=lambda kv: kv[1])[0] if pl else "")} for a, (n, pl) in agg.items()]
    out.sort(key=lambda x: -x["n"])
    return out


# ------------------------------------------------------------------------------------- the cache
def load():
    """the parsed journals, parsed once per file version"""
    f = journal_file()
    try:
        st = f.stat()
    except OSError:
        return None
    key = (str(f), st.st_mtime_ns, st.st_size)
    with _lock:
        if _cache["key"] == key:
            return _cache["data"]
        text = f.read_text(encoding="utf-8-sig", errors="replace")
        trips = parse(text)
        version = hashlib.sha1(("%s|%s|%s" % key).encode()).hexdigest()[:12]
        by_id = {}
        for t in trips:
            for e in t["entries"]:
                e["trip"] = t["id"]
                e["fold"] = fold(e["place"] + "  " + e["label"] + "  " + e["text"])
                by_id[e["id"]] = e
        data = {"version": version, "trips": trips, "by_id": by_id, "source": f.name}
        _cache.update(key=key, data=data)
        return data


def index_payload(data):
    days = photo_days()
    trips = []
    for t in data["trips"]:
        trips.append({"id": t["id"], "title": t["title"], "when": t["when"], "days": t["days"], "start": t["start"], "end": t["end"],
                      "legs": t["legs"],
                      "entries": [{"id": e["id"], "date": e["date"], "date2": e["date2"], "label": e["label"], "day": e["day"],
                                   "place": e["place"], "leg": e["leg"], "month": e["month"], "words": e["words"],
                                   "photos": _photos_for(e, days)} for e in t["entries"]]})
    return {"ok": True, "version": data["version"], "source": data["source"], "trips": trips}


def search(data, q, limit=120):
    words = [w for w in fold(q).split() if w]
    if not words:
        return {"ok": True, "q": q, "total": 0, "hits": []}
    phrase = " ".join(words)
    found = []
    for t in data["trips"]:
        for e in t["entries"]:
            if all(w in e["fold"] for w in words):
                found.append((0 if phrase in e["fold"] else 1, t, e))
    found.sort(key=lambda x: x[0])                                  # the whole phrase first, then every word anywhere; stable
    total = len(found)
    hits = [{"id": e["id"], "trip": t["id"], "trip_title": t["title"], "date": e["date"], "label": e["label"], "place": e["place"],
             "exact": rank == 0, "snippet": snippet(e["text"], phrase if rank == 0 else words[0])} for rank, t, e in found[:limit]]
    return {"ok": True, "q": q, "total": total, "hits": hits}


def snippet(text, word, width=90):
    f = fold(text)
    i = f.find(word)
    if i < 0:
        return _html.escape(text[:width * 2])
    a, b = max(0, i - width), min(len(text), i + len(word) + width)
    # the folded text keeps the original's length for the Latin text the journals are in; fall back to the plain cut if not
    if len(f) != len(text):
        return _html.escape(text[a:b])
    return (("…" if a else "") + _html.escape(text[a:i]) + "<mark>" + _html.escape(text[i:i + len(word)]) + "</mark>" +
            _html.escape(text[i + len(word):b]) + ("…" if b < len(text) else ""))


# ------------------------------------------------------------------------------------- routes
def _nocache(resp):
    resp.headers["Cache-Control"] = "no-store, private"       # private writing: never in a shared cache
    return resp


def _missing():
    return _nocache(jsonify({"ok": False, "error": "no journal file", "detail": "looked for %s" % journal_file().name})), 404


@bp.route("/api/journal", methods=["GET", "OPTIONS"])
def api_journal():
    if request.method == "OPTIONS":
        return "", 204
    data = load()
    if data is None:
        return _missing()
    return _nocache(jsonify(index_payload(data)))


@bp.route("/api/journal/trip/<tid>")
def api_trip(tid):
    data = load()
    if data is None:
        return _missing()
    t = next((t for t in data["trips"] if t["id"] == tid), None)
    if not t:
        return _nocache(jsonify({"ok": False, "error": "no such trip"})), 404
    return _nocache(jsonify({"ok": True, "version": data["version"], "id": t["id"], "title": t["title"],
                             "entries": [{"id": e["id"], "html": e["html"]} for e in t["entries"]]}))


@bp.route("/api/journal/search")
def api_search():
    data = load()
    if data is None:
        return _missing()
    q = (request.args.get("q") or "")[:200]
    try:
        limit = max(1, min(400, int(request.args.get("limit") or 120)))
    except ValueError:
        limit = 120
    return _nocache(jsonify(search(data, q, limit)))


@bp.route("/api/journal/day")
def api_day():
    data = load()
    if data is None:
        return _missing()
    d = request.args.get("date") or ""
    if not re.match(r"^\d{4}-\d\d-\d\d$", d):
        return _nocache(jsonify({"ok": False, "error": "date: YYYY-MM-DD"})), 400
    hits = [{"id": e["id"], "trip": e["trip"], "label": e["label"], "place": e["place"]}
            for e in data["by_id"].values() if e["date"] == d or (e["date2"] and e["date"] <= d <= e["date2"])]
    return _nocache(jsonify({"ok": True, "date": d, "hits": hits}))


def register(app):
    """photo_editor.py calls this: the Journal tab's API lives on the photo server"""
    app.register_blueprint(bp)


def make_app():
    from flask import Flask
    app = Flask("journal_tab")
    register(app)

    @app.after_request
    def _cors(resp):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp

    @app.route("/site/<path:rel>")
    def site(rel):
        return send_from_directory(ROOT, rel)
    return app


if __name__ == "__main__":
    if "--serve" in sys.argv:
        port = int(sys.argv[sys.argv.index("--serve") + 1])
        print("journal tab api: http://127.0.0.1:%d  file: %s" % (port, journal_file()), flush=True)
        make_app().run(port=port, debug=False, threaded=True)
    else:
        d = load()
        if d is None:
            raise SystemExit("no journal file at %s" % journal_file())
        for t in d["trips"]:
            print("%-5s %-45s %s .. %s  %3d days" % (t["id"], t["title"][:45], t["start"], t["end"], t["days"]))

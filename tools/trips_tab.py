"""The editor's Trips tab (Kevin, 2027-01-01: "planned trip tab (3 trips a year + pin showing for planned trips and I can
choose years to look at past trips) + wishlist + PTO counter with map like destinations page + Philippines planned
artifact goes in here"; then "my pto is 21 days a year and include US holidays on top for savings. I'll have 18 days at
the start of my philippines trip + 4 weeks of WFA resets in May").

One private store, JSON, read and written only through this module:

    BLOG_STATE=drafts   Drafts/_state/trips/trips.json        (the private drafts repo)
    BLOG_STATE=tmp      .tmp/trips/trips.json
    TRIPS_TAB_DIR       a folder that wins over both (tests, a scratch copy)

NOTHING personal lives in this file (the site repo is public): no trips, dates, allowance or balance. The store is created
on the first read from a seed built at run time out of what the private drafts repo already holds: the trip journals
(Drafts/_state/journals, tools/journal_tab.py parses them) and the album index (Drafts/_state/photo_index: album names
and capture dates). Every seeded trip is marked `inferred` with the reason; an album whose dates disagree with the
journal, or that has no year, is left out and listed under `unclear` for Kevin to settle (he can add it either way).
Kevin's own numbers and planned trips go in through the tab (or `--merge <file>`, which adds a JSON file's trips,
wishlist and settings to the store).

    {"v": 1, "created": iso, "seed": {"keys": [...], "removed": [...]},
     "settings": {"goal": 3, "home": "US",
                  "pto": {"annual": null|number, "accrual": "daily"|"monthly"|"yearly", "snapshot": {"date": iso, "balance": n}|null,
                          "holidays_free": true},
                  "wfa": {"days": 20|null, "reset_month": 5, "reset_day": 1, "prior": {"<period start year>": n}}},
     "trips": [{id, title, status: past|planned, start, end, countries: [ISO2], places: [{name, lat, lng}], note,
                link: {url, label, note}, days: {iso: pto|wfa|work}, leave: bool (false = its weekdays cost no PTO or
                WFA: a sabbatical, between jobs; every seeded trip starts false), inferred, why, albums: [...], seed_key}],
     "wishlist": [{id, country, note, year}],
     "unclear": [{id, title, why, options: [{label, start, end, countries}]}]}

A trip day costs nothing on a weekend or a US federal holiday (observed dates; "holidays on top"); a weekday costs one PTO
day unless the trip marks it `wfa` (work from anywhere: counts against the yearly WFA allowance, which resets on
reset_month/reset_day) or `work` (a normal workday). The PTO balance runs forward from the snapshot (the balance on that
date, before that day is taken) with annual/12 added on the 1st of every later month ("monthly"; "yearly" adds the whole
allowance each Jan 1; "daily" adds annual/365 every calendar day). No cap on carry-over is assumed.

Routes (CORS as the rest of the photo server; every write is a compare-and-swap on the version read):

  GET  /api/trips                   -> {ok, version, data, computed: {today, trips: {id: {...}}, years: {y: {...}},
                                        visited: [ISO2], written: [ISO2], wfa_periods: [...]}, path}
  POST /api/trips {version, op, ...} -> the GET payload; 409 {stale} when the version moved; 400 on a bad op
       ops: add_trip {trip} | update_trip {id, trip} | delete_trip {id} | set_days {id, from, to, mark: pto|wfa|work|null}
            add_wish {wish} | update_wish {id, wish} | delete_wish {id} | move_wish {id, to}
            wish_to_trip {id, start, end, title?} | settings {settings} | resolve {id, option: n|null} | reseed

Standalone (tests):  python tools/trips_tab.py --serve 5071 | --merge <file.json> | --seed-preview
"""
import calendar
import datetime as _dt
import hashlib
import json
import os
import re
import sys
import threading
import uuid
from pathlib import Path

from flask import Blueprint, jsonify, request, send_from_directory

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import state_paths as _state  # noqa: E402
from queue_tab import COUNTRIES, FileLock, write_bytes_atomic  # noqa: E402

bp = Blueprint("trips_tab", __name__)
_lock = threading.RLock()
MARKS = ("pto", "wfa", "work")
ISO_RE = re.compile(r"^\d{4}-\d\d-\d\d$")
CC_RE = re.compile(r"^[A-Z]{2}$")

# place words in album names -> ISO codes (generic geography, nothing personal)
_WORDS = {n.lower(): iso.upper() for _k, (n, iso) in COUNTRIES.items()}
_WORDS.update({"turkey": "TR", "türkiye": "TR", "uk": "GB", "london": "GB", "england": "GB", "scotland": "GB",
               "israel": "IL", "jordan": "JO", "paraguay": "PY", "cuba": "CU", "vietnam": "VN", "thailand": "TH",
               "bali": "ID", "tomorrowland": "BE", "munich": "DE", "cologne": "DE", "berlin": "DE", "ibiza": "ES",
               "barcelona": "ES", "madrid": "ES", "amsterdam": "NL", "utrecht": "NL", "copenhagen": "DK", "paris": "FR",
               "normandy": "FR", "french riviera": "FR", "riviera": "FR", "patagonia": "AR,CL", "bosnia": "BA",
               "macedonia": "MK", "north macedonia": "MK", "new zealand": "NZ", "el salvador": "SV", "usa": "US",
               "hawaii": "US", "nicaragua": "NI", "japan": "JP", "cambodia": "KH", "laos": "LA"})


# ------------------------------------------------------------------------------------- where
def store_dir():
    v = os.environ.get("TRIPS_TAB_DIR")
    if v:
        return Path(v)
    if _state.drafts_mode():
        return _state.state_root() / "trips"
    return ROOT / ".tmp" / "trips"


def store_path():
    return store_dir() / "trips.json"


# ------------------------------------------------------------------------------------- dates
def d(s):
    return _dt.date.fromisoformat(s)


def days_between(a, b):
    a, b = d(a), d(b)
    return [(a + _dt.timedelta(days=i)) for i in range((b - a).days + 1)] if b >= a else []


def _nth_weekday(y, m, wd, n):
    """the n-th weekday (0 = Monday) of a month; n = -1 is the last"""
    if n > 0:
        first = _dt.date(y, m, 1)
        return first + _dt.timedelta(days=(wd - first.weekday()) % 7 + 7 * (n - 1))
    last = _dt.date(y, m, calendar.monthrange(y, m)[1])
    return last - _dt.timedelta(days=(last.weekday() - wd) % 7)


def _observed(x):
    return x - _dt.timedelta(days=1) if x.weekday() == 5 else (x + _dt.timedelta(days=1) if x.weekday() == 6 else x)


_hol_cache = {}


def us_holidays(y):
    """US federal holidays of a year, as the observed weekday off: {date: name}"""
    if y in _hol_cache:
        return _hol_cache[y]
    h = {_observed(_dt.date(y, 1, 1)): "New Year's Day", _nth_weekday(y, 1, 0, 3): "Martin Luther King Jr. Day",
         _nth_weekday(y, 2, 0, 3): "Presidents' Day", _nth_weekday(y, 5, 0, -1): "Memorial Day",
         _observed(_dt.date(y, 7, 4)): "Independence Day", _nth_weekday(y, 9, 0, 1): "Labor Day",
         _nth_weekday(y, 10, 0, 2): "Columbus Day", _observed(_dt.date(y, 11, 11)): "Veterans Day",
         _nth_weekday(y, 11, 3, 4): "Thanksgiving", _observed(_dt.date(y, 12, 25)): "Christmas Day"}
    if y >= 2021:
        h[_observed(_dt.date(y, 6, 19))] = "Juneteenth"
    nxt = _observed(_dt.date(y + 1, 1, 1))              # next New Year's on a Saturday is observed on Dec 31 of this year
    if nxt.year == y:
        h[nxt] = "New Year's Day"
    _hol_cache[y] = h
    return h


def is_holiday(x):
    return us_holidays(x.year).get(x)


# ------------------------------------------------------------------------------------- the seed (built at run time)
def album_countries(name):
    base = re.sub(r"\(\d{4}\)|\b\d\.\d\b|\bIG\b", " ", name).lower()
    found = []
    for w in sorted(_WORDS, key=len, reverse=True):
        if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", base):
            for c in _WORDS[w].split(","):
                if c not in found:
                    found.append(c)
            base = re.sub(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", " ", base)
    return found


def album_span(rows):
    """the album's main run of days: capture days joined when at most 3 days apart, the run holding the most photos"""
    per = {}
    for r in rows:
        t = (r.get("time") or "")[:10]
        if re.match(r"^\d{4}:\d\d:\d\d$", t):
            per[t.replace(":", "-")] = per.get(t.replace(":", "-"), 0) + 1
    if not per:
        return None
    days = sorted(per)
    runs, cur = [], [days[0]]
    for x in days[1:]:
        if (d(x) - d(cur[-1])).days <= 3:
            cur.append(x)
        else:
            runs.append(cur)
            cur = [x]
    runs.append(cur)
    best = max(runs, key=lambda r: sum(per[x] for x in r))
    return {"start": best[0], "end": best[-1], "photos": sum(per[x] for x in best), "total": sum(per.values())}


def _overlap(a0, a1, b0, b1):
    return not (a1 < b0 or b1 < a0)


def build_seed(journal_trips=None, index_dir=None):
    """-> (trips, unclear). Journal trips first (their albums give the countries), then albums no journal covers."""
    if journal_trips is None:
        journal_trips = _journal_trips()
    albums = _albums(index_dir)
    trips, unclear, used = [], [], set()
    for jt in journal_trips:
        if not jt.get("start"):
            continue
        hit = [a for a in albums if a["span"] and _overlap(a["span"]["start"], a["span"]["end"], jt["start"], jt["end"])]
        countries = []
        for a in hit:
            used.add(a["name"])
            for c in a["countries"]:
                if c not in countries:
                    countries.append(c)
        trips.append({"title": jt["title"], "start": jt["start"], "end": jt["end"], "countries": countries,
                      "albums": [a["name"] for a in hit], "seed_key": "journal:" + jt["title"],
                      "why": "journal: %d days written, %s to %s%s" % (jt["days"], jt["start"], jt["end"],
                             "; albums " + ", ".join(a["name"] for a in hit) if hit else "; no album matches these dates"),
                      "_places": " ".join(jt.get("places", [])).lower(), "_journal": True})
    # an album no journal covers: its own trip, unless its dates are unclear
    for a in albums:
        if a["name"] in used:
            continue
        yr = re.search(r"\((\d{4})\)", a["name"])
        if not a["span"]:
            unclear.append({"title": a["name"], "why": "no capture dates in the album index", "options": []})
            continue
        if not yr:
            unclear.append({"title": a["name"], "why": "no year in the album name (a selection rather than a trip?): photos %s to %s" %
                            (a["span"]["start"], a["span"]["end"]), "options": [{"label": "As photographed (%s)" % a["span"]["start"][:4],
                            "start": a["span"]["start"], "end": a["span"]["end"], "countries": a["countries"]}]})
            continue
        # a journal trip at the same time of year, one year off, naming the album's places: the two disagree on the year
        twin = None
        words = [w for w in re.findall(r"[a-z]{4,}", a["name"].lower()) if w in _WORDS]
        for t in trips:
            if not t.get("_journal"):
                continue
            ds, js = d(a["span"]["start"]), d(t["start"])
            if abs(ds.year - js.year) == 1 and abs((ds.replace(year=js.year) - js).days) <= 20 and any(w in t["_places"] for w in words):
                twin = t
                break
        if twin:
            shift = d(a["span"]["start"]).year - d(twin["start"]).year
            trips.remove(twin)
            unclear.append({"title": "%s / %s" % (twin["title"], a["name"]),
                            "why": "the journal dates it %s to %s; the photos were taken %s to %s" % (twin["start"], twin["end"], a["span"]["start"], a["span"]["end"]),
                            "options": [{"label": "The journal's dates (%s)" % twin["start"][:4], "start": twin["start"], "end": twin["end"], "countries": a["countries"]},
                                        {"label": "The photos' dates (%s)" % a["span"]["start"][:4], "start": a["span"]["start"], "end": a["span"]["end"],
                                         "countries": a["countries"]}], "shift": shift})
            continue
        if int(yr.group(1)) != d(a["span"]["start"]).year and int(yr.group(1)) != d(a["span"]["end"]).year:
            unclear.append({"title": a["name"], "why": "the album says %s but its photos are from %s to %s" % (yr.group(1), a["span"]["start"], a["span"]["end"]),
                            "options": [{"label": "As photographed", "start": a["span"]["start"], "end": a["span"]["end"], "countries": a["countries"]}]})
            continue
        trips.append({"title": re.sub(r"\s*\(\d{4}\)\s*$", "", a["name"]), "start": a["span"]["start"], "end": a["span"]["end"],
                      "countries": a["countries"], "albums": [a["name"]], "seed_key": "album:" + a["name"],
                      "why": "album %s: %d photos from %s to %s (no journal for these dates)" % (a["name"], a["span"]["photos"], a["span"]["start"], a["span"]["end"])})
    for t in trips:
        t.pop("_places", None)
        t.pop("_journal", None)
    for u in unclear:
        u["seed_key"] = "unclear:" + u["title"]
    trips.sort(key=lambda t: t["start"])
    return trips, unclear


def _journal_trips():
    try:
        import journal_tab
        data = journal_tab.load()
    except Exception:
        data = None
    if not data:
        return []
    return [{"title": t["title"], "start": t["start"], "end": t["end"], "days": t["days"],
             "places": sorted({e["place"] for e in t["entries"]})} for t in data["trips"]]


def _albums(index_dir=None):
    try:
        import journal_tab
        idx = Path(index_dir or journal_tab.index_dir())
    except Exception:
        idx = Path(index_dir) if index_dir else None
    out = []
    if not idx:
        return out
    try:
        lst = json.loads((idx / "albums.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    for name, fn in (lst.get("files") or {}).items():
        try:
            rows = json.loads((idx / fn).read_text(encoding="utf-8")).get("rows") or []
        except (OSError, ValueError):
            continue
        out.append({"name": name, "countries": album_countries(name), "span": album_span(rows)})
    return out


def new_id(prefix="t"):
    return prefix + uuid.uuid4().hex[:8]


def empty_store():
    return {"v": 1, "created": _dt.date.today().isoformat(), "seed": {"keys": [], "removed": []},
            "settings": {"goal": 3, "home": "US",
                         "pto": {"annual": None, "accrual": "monthly", "snapshot": None, "holidays_free": True},
                         "wfa": {"days": None, "reset_month": 5, "reset_day": 1, "prior": {}}},
            "trips": [], "wishlist": [], "unclear": []}


def apply_seed(obj):
    """adds the seed's trips and unclear items that the store has never had (and Kevin never deleted)"""
    trips, unclear = build_seed()
    have = set(obj["seed"]["keys"]) | set(obj["seed"]["removed"])
    added = 0
    for t in trips:
        if t["seed_key"] in have:
            continue
        t.update(id=new_id(), status="past", places=[], note="", link=None, days={}, inferred=True, leave=False)
        obj["trips"].append(t)
        obj["seed"]["keys"].append(t["seed_key"])
        added += 1
    for u in unclear:
        if u["seed_key"] in have:
            continue
        u["id"] = new_id("u")
        obj["unclear"].append(u)
        obj["seed"]["keys"].append(u["seed_key"])
        added += 1
    return added


# ------------------------------------------------------------------------------------- reading / writing
def version_of(b):
    return hashlib.sha1(b).hexdigest()[:16]


def load():
    """-> (obj, version); the store is made from the seed on the first read"""
    p = store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(p):
        try:
            b = p.read_bytes()
        except FileNotFoundError:
            obj = empty_store()
            apply_seed(obj)
            b = _dump(obj)
            write_bytes_atomic(p, b)
        obj = json.loads(b.decode("utf-8-sig"))
    return normalize(obj), version_of(b)


def _dump(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def normalize(obj):
    base = empty_store()
    for k, v in base.items():
        obj.setdefault(k, v)
    s = obj["settings"]
    for k, v in base["settings"].items():
        s.setdefault(k, v)
    for k in ("pto", "wfa"):
        for kk, vv in base["settings"][k].items():
            s[k].setdefault(kk, vv)
    for t in obj["trips"]:
        t.setdefault("days", {})
        t.setdefault("places", [])
        t.setdefault("countries", [])
    return obj


# ------------------------------------------------------------------------------------- the numbers
def trip_days(t, settings):
    """per day of the trip: weekend | holiday | pto | wfa | work"""
    out = []
    if not (t.get("start") and t.get("end")):
        return out
    hol_free = settings["pto"].get("holidays_free", True)
    for x in days_between(t["start"], t["end"]):
        iso = x.isoformat()
        h = is_holiday(x)
        if x.weekday() >= 5:
            kind = "weekend"
        elif h and hol_free:
            kind = "holiday"
        elif t.get("leave") is False:                       # a trip that took no leave (a sabbatical, between jobs, a seeded
            kind = "off"                                     # trip from before the tab): its weekdays count nowhere
        else:
            kind = (t.get("days") or {}).get(iso) or "pto"
        out.append({"date": iso, "kind": kind, "holiday": h or None})
    return out


def wfa_period(x, s):
    """the WFA year a date falls in -> its start date"""
    rm, rd = int(s["wfa"].get("reset_month") or 5), int(s["wfa"].get("reset_day") or 1)
    start = _dt.date(x.year, rm, rd)
    return start if x >= start else _dt.date(x.year - 1, rm, rd)


def accrued(a, b, s):
    """PTO added after date a, up to and including date b"""
    annual = s["pto"].get("annual")
    if not annual:
        return 0.0
    if s["pto"].get("accrual") == "yearly":
        return float(annual) * sum(1 for y in range(a.year + 1, b.year + 1))
    if s["pto"].get("accrual") == "daily":                   # Kevin 2027-01-01: "PTO accrues per day" (annual/365 a calendar day)
        return float(annual) / 365.0 * max(0, (b - a).days)
    n, y, m = 0, a.year, a.month
    while True:
        m += 1
        if m > 12:
            y, m = y + 1, 1
        if _dt.date(y, m, 1) > b:
            break
        n += 1
    return float(annual) / 12.0 * n


def compute(obj, today=None):
    today = today or _dt.date.today()
    s = obj["settings"]
    per_trip, years, wfa = {}, {}, {}
    pto_days = []                                             # (date, trip id) for every PTO day
    visited = []

    def year(y):
        return years.setdefault(y, {"year": y, "trips": 0, "planned_trips": 0, "past_trips": 0, "goal": s.get("goal") or 3,
                                    "pto_used": 0, "pto_planned": 0, "wfa_used": 0, "wfa_planned": 0, "holidays_saved": 0,
                                    "holiday_names": []})
    for t in obj["trips"]:
        days = trip_days(t, s)
        c = {"pto": 0, "wfa": 0, "work": 0, "holiday": 0, "weekend": 0, "off": 0}
        by_year = {}
        for dd in days:
            c[dd["kind"]] += 1
            x = d(dd["date"])
            yy = by_year.setdefault(x.year, {"pto": 0, "wfa": 0, "holiday": 0})
            future = x >= today
            Y = year(x.year)
            if dd["kind"] == "pto":
                yy["pto"] += 1
                Y["pto_planned" if future else "pto_used"] += 1
                pto_days.append((x, t["id"]))
            elif dd["kind"] == "wfa":
                yy["wfa"] += 1
                Y["wfa_planned" if future else "wfa_used"] += 1
                P = wfa.setdefault(wfa_period(x, s).isoformat(), {"used": 0, "planned": 0})
                P["planned" if future else "used"] += 1
            elif dd["kind"] == "holiday" and t.get("leave") is not False:
                yy["holiday"] += 1
                Y["holidays_saved"] += 1
                if dd["holiday"] not in Y["holiday_names"]:
                    Y["holiday_names"].append(dd["holiday"])
        per_trip[t["id"]] = {"days": days, "counts": c, "by_year": by_year, "nights": max(0, len(days) - 1),
                             "future": bool(t.get("start")) and d(t["start"]) >= today}
        if t.get("start"):
            Y = year(d(t["start"]).year)
            Y["trips"] += 1
            Y["planned_trips" if t.get("status") == "planned" else "past_trips"] += 1
        if t.get("status") != "planned" or (t.get("end") and d(t["end"]) < today):
            for cc in t.get("countries") or []:
                if cc not in visited:
                    visited.append(cc)
    # the PTO balance, forward from the snapshot
    snap = s["pto"].get("snapshot") or None
    if snap and snap.get("date") and snap.get("balance") is not None:
        s0, b0 = d(snap["date"]), float(snap["balance"])

        def balance_before(x):                               # the balance on the morning of day x (x >= snapshot)
            used = sum(1 for (dx, _i) in pto_days if s0 <= dx < x)
            return b0 + accrued(s0, x, s) - used

        def balance_through(x):                              # the balance at the end of day x
            used = sum(1 for (dx, _i) in pto_days if s0 <= dx <= x)
            return b0 + accrued(s0, x, s) - used
        for t in obj["trips"]:
            pt = per_trip[t["id"]]
            if t.get("start") and d(t["start"]) >= s0:
                st = d(t["start"])
                pt["balance_before"] = round(balance_before(st), 2)
                pt["balance_after"] = round(balance_through(d(t["end"])), 2)
        for y, Y in years.items():
            end = _dt.date(y, 12, 31)
            if end >= s0:
                Y["balance_end"] = round(balance_through(end), 2)
                Y["accrued"] = round(accrued(max(s0, _dt.date(y, 1, 1) - _dt.timedelta(days=1)), end, s), 2)
        if today >= s0:
            cur, est = balance_before(today), False
        else:                                                # before the snapshot: back out the accruals in between
            cur = b0 - accrued(today, s0, s) + sum(1 for (dx, _i) in pto_days if today <= dx < s0)
            est = True
        balance = {"snapshot": snap, "today": round(cur, 2), "today_estimated": est}
    else:
        balance = None
    # WFA periods
    allow = s["wfa"].get("days")
    prior = s["wfa"].get("prior") or {}
    periods = []
    ys = sorted(years) or [today.year]
    for y in range(min(ys) - 1, max(ys) + 1):
        st = _dt.date(y, int(s["wfa"].get("reset_month") or 5), int(s["wfa"].get("reset_day") or 1))
        k = st.isoformat()
        P = wfa.get(k, {"used": 0, "planned": 0})
        pre = float(prior.get(str(y)) or 0)
        nxt = _dt.date(y + 1, st.month, st.day)
        periods.append({"start": k, "end": (nxt - _dt.timedelta(days=1)).isoformat(), "resets": nxt.isoformat(), "allowance": allow,
                        "used": P["used"] + pre, "planned": P["planned"], "prior": pre,
                        "left": (allow - P["used"] - pre - P["planned"]) if allow is not None else None})
    return {"today": today.isoformat(), "trips": per_trip, "years": {str(k): v for k, v in years.items()},
            "visited": visited, "written": written_countries(), "balance": balance, "wfa_periods": periods,
            "holidays": {str(y): {k.isoformat(): v for k, v in sorted(us_holidays(y).items())} for y in range(min(ys), max(ys) + 2)}}


def written_countries():
    """the live site's country folders that hold a page (public information: the destinations page lists them)"""
    out = []
    for k, (_n, iso) in COUNTRIES.items():
        f = ROOT / k
        if f.is_dir() and (any(f.glob("*.html"))):
            out.append(iso.upper())
    return out


# ------------------------------------------------------------------------------------- operations
def _clean_str(v, n=300):
    return re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(v or ""))[:n].strip()


def _clean_trip(src, old=None):
    t = dict(old or {})
    if "title" in src:
        t["title"] = _clean_str(src["title"], 120) or "Trip"
    for k in ("start", "end"):
        if k in src:
            v = src[k] or None
            if v is not None and not ISO_RE.match(str(v)):
                raise ValueError("%s: YYYY-MM-DD" % k)
            if v:
                d(v)
            t[k] = v
    if t.get("start") and t.get("end") and t["end"] < t["start"]:
        raise ValueError("the trip ends before it starts")
    if "status" in src:
        if src["status"] not in ("past", "planned"):
            raise ValueError("status: past or planned")
        t["status"] = src["status"]
    if "countries" in src:
        cs = [str(c).upper() for c in (src["countries"] or [])]
        if any(not CC_RE.match(c) for c in cs) or len(cs) > 40:
            raise ValueError("countries: ISO 3166 two-letter codes")
        t["countries"] = list(dict.fromkeys(cs))
    if "places" in src:
        ps = []
        for p in (src["places"] or [])[:30]:
            try:
                lat, lng = float(p.get("lat")), float(p.get("lng"))
            except (TypeError, ValueError):
                raise ValueError("places: {name, lat, lng}")
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                raise ValueError("places: lat/lng out of range")
            ps.append({"name": _clean_str(p.get("name"), 80), "lat": lat, "lng": lng})
        t["places"] = ps
    if "note" in src:
        t["note"] = _clean_str(src["note"], 2000)
    if "link" in src:
        lk = src["link"]
        if lk:
            url = _clean_str(lk.get("url"), 500)
            if not re.match(r"^https://", url):
                raise ValueError("link: an https:// address")
            t["link"] = {"url": url, "label": _clean_str(lk.get("label"), 120), "note": _clean_str(lk.get("note"), 400)}
        else:
            t["link"] = None
    if "leave" in src:
        t["leave"] = bool(src["leave"])
    if "days" in src:
        dd = {}
        for k, v in (src["days"] or {}).items():
            if not ISO_RE.match(k) or v not in MARKS:
                raise ValueError("days: {YYYY-MM-DD: pto|wfa|work}")
            if v != "pto":
                dd[k] = v
        t["days"] = dd
    t.setdefault("title", "Trip")
    t.setdefault("status", "planned")
    t.setdefault("countries", [])
    t.setdefault("places", [])
    t.setdefault("note", "")
    t.setdefault("link", None)
    t.setdefault("days", {})
    t.setdefault("leave", True)
    t["inferred"] = bool(old.get("inferred")) if old and "inferred" not in src else bool(src.get("inferred", False))
    return t


def _clean_wish(src, old=None):
    w = dict(old or {})
    if "country" in src:
        c = str(src["country"] or "").upper()
        if not CC_RE.match(c):
            raise ValueError("country: an ISO 3166 two-letter code")
        w["country"] = c
    if "note" in src:
        w["note"] = _clean_str(src["note"], 400)
    if "year" in src:
        y = src["year"]
        if y in (None, ""):
            w["year"] = None
        else:
            y = int(y)
            if not 2000 <= y <= 2100:
                raise ValueError("year: 2000 to 2100")
            w["year"] = y
    if "country" not in w:
        raise ValueError("a wish needs a country")
    w.setdefault("note", "")
    w.setdefault("year", None)
    return w


def _find(lst, i):
    for x in lst:
        if x.get("id") == i:
            return x
    raise ValueError("no such id %r" % i)


def _num(v, lo, hi, name, allow_none=True):
    if v in (None, "") and allow_none:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError("%s: a number" % name)
    if not lo <= f <= hi:
        raise ValueError("%s: %s to %s" % (name, lo, hi))
    return int(f) if f == int(f) else f


def apply_op(obj, body):
    op = body.get("op")
    if op == "add_trip":
        t = _clean_trip(body.get("trip") or {})
        t["id"] = new_id()
        obj["trips"].append(t)
        return {"id": t["id"]}
    if op == "update_trip":
        t = _find(obj["trips"], body.get("id"))
        src = dict(body.get("trip") or {})
        src.setdefault("inferred", False)                   # an edited trip is his now
        obj["trips"][obj["trips"].index(t)] = _clean_trip(src, t) | {"id": t["id"]}
        return {}
    if op == "delete_trip":
        t = _find(obj["trips"], body.get("id"))
        obj["trips"].remove(t)
        if t.get("seed_key"):
            obj["seed"]["removed"].append(t["seed_key"])
        return {}
    if op == "set_days":
        t = _find(obj["trips"], body.get("id"))
        a, b, mark = body.get("from"), body.get("to") or body.get("from"), body.get("mark")
        if not (ISO_RE.match(str(a or "")) and ISO_RE.match(str(b or ""))) or (mark not in MARKS and mark is not None):
            raise ValueError("set_days: from, to (YYYY-MM-DD), mark pto|wfa|work")
        for x in days_between(a, b):
            k = x.isoformat()
            if mark in (None, "pto"):
                t["days"].pop(k, None)
            else:
                t["days"][k] = mark
        return {}
    if op == "add_wish":
        w = _clean_wish(body.get("wish") or {})
        w["id"] = new_id("w")
        obj["wishlist"].append(w)
        return {"id": w["id"]}
    if op == "update_wish":
        w = _find(obj["wishlist"], body.get("id"))
        obj["wishlist"][obj["wishlist"].index(w)] = _clean_wish(body.get("wish") or {}, w) | {"id": w["id"]}
        return {}
    if op == "delete_wish":
        obj["wishlist"].remove(_find(obj["wishlist"], body.get("id")))
        return {}
    if op == "move_wish":
        w = _find(obj["wishlist"], body.get("id"))
        to = int(body.get("to"))
        obj["wishlist"].remove(w)
        obj["wishlist"].insert(max(0, min(len(obj["wishlist"]), to)), w)
        return {}
    if op == "wish_to_trip":
        w = _find(obj["wishlist"], body.get("id"))
        from_intl = body.get("title") or ""
        t = _clean_trip({"title": from_intl or w.get("note") or w["country"], "status": "planned", "start": body.get("start"),
                         "end": body.get("end"), "countries": [w["country"]], "note": w.get("note") or ""})
        if not (t.get("start") and t.get("end")):
            raise ValueError("a planned trip needs start and end dates")
        t["id"] = new_id()
        obj["trips"].append(t)
        obj["wishlist"].remove(w)
        return {"id": t["id"]}
    if op == "settings":
        src = body.get("settings") or {}
        s = obj["settings"]
        if "goal" in src:
            s["goal"] = int(_num(src["goal"], 0, 20, "goal", False))
        p = src.get("pto") or {}
        if "annual" in p:
            s["pto"]["annual"] = _num(p["annual"], 0, 100, "annual PTO")
        if "accrual" in p:
            if p["accrual"] not in ("daily", "monthly", "yearly"):
                raise ValueError("accrual: daily, monthly or yearly")
            s["pto"]["accrual"] = p["accrual"]
        if "holidays_free" in p:
            s["pto"]["holidays_free"] = bool(p["holidays_free"])
        if "snapshot" in p:
            sn = p["snapshot"]
            if sn:
                if not ISO_RE.match(str(sn.get("date") or "")):
                    raise ValueError("snapshot date: YYYY-MM-DD")
                s["pto"]["snapshot"] = {"date": sn["date"], "balance": _num(sn.get("balance"), -100, 500, "balance", False)}
            else:
                s["pto"]["snapshot"] = None
        wf = src.get("wfa") or {}
        if "days" in wf:
            s["wfa"]["days"] = _num(wf["days"], 0, 366, "WFA days")
        if "reset_month" in wf:
            s["wfa"]["reset_month"] = int(_num(wf["reset_month"], 1, 12, "reset month", False))
        if "reset_day" in wf:
            s["wfa"]["reset_day"] = int(_num(wf["reset_day"], 1, 28, "reset day", False))
        if "prior" in wf:
            pr = {}
            for k, v in (wf["prior"] or {}).items():
                if not re.match(r"^\d{4}$", str(k)):
                    raise ValueError("prior: {year: days}")
                v = _num(v, 0, 366, "prior WFA days")
                if v:
                    pr[str(k)] = v
            s["wfa"]["prior"] = pr
        return {}
    if op == "resolve":
        u = _find(obj["unclear"], body.get("id"))
        opt = body.get("option")
        out = {}
        if opt is not None:
            o = (u.get("options") or [])[int(opt)]
            part = u["title"].split(" / ")
            name = part[-1] if o.get("label", "").startswith("The photos'") else part[0]    # the album's name goes with its dates
            t = _clean_trip({"title": re.sub(r"\s*\(\d{4}\)\s*$", "", name), "status": "past", "start": o["start"],
                             "end": o["end"], "countries": o.get("countries") or [], "leave": False,
                             "note": "You picked: %s. %s" % (o["label"], u["why"])})
            t["id"] = new_id()
            obj["trips"].append(t)
            out["id"] = t["id"]
        obj["unclear"].remove(u)
        return out
    if op == "reseed":
        return {"added": apply_seed(obj)}
    raise ValueError("unknown op %r" % op)


def payload(obj, version):
    return {"ok": True, "version": version, "data": obj, "computed": compute(obj), "path": _rel(store_path())}


def _rel(p):
    try:
        return str(Path(p).resolve().relative_to(ROOT.resolve())).replace("\\", "/")
    except ValueError:
        return Path(p).name


def write_op(body):
    p = store_path()
    load()                                                  # makes the store on a first write too
    with FileLock(p):
        b = p.read_bytes()
        ver = version_of(b)
        obj = normalize(json.loads(b.decode("utf-8-sig")))
        if body.get("version") and body["version"] != ver:
            return None, obj, ver, {}
        extra = apply_op(obj, body)
        nb = _dump(obj)
        write_bytes_atomic(p, nb)
        return True, obj, version_of(nb), extra


def merge_file(path):
    """--merge: add a JSON file's trips and wishes (new ids) and its settings to the store"""
    src = json.loads(Path(path).read_text(encoding="utf-8"))
    load()
    p = store_path()
    with FileLock(p):
        obj = normalize(json.loads(p.read_bytes().decode("utf-8-sig")))
        for t in src.get("trips") or []:
            if any(x.get("title") == t.get("title") and x.get("start") == t.get("start") for x in obj["trips"]):
                continue
            apply_op(obj, {"op": "add_trip", "trip": t})
        for w in src.get("wishlist") or []:
            apply_op(obj, {"op": "add_wish", "wish": w})
        if src.get("settings"):
            apply_op(obj, {"op": "settings", "settings": src["settings"]})
        # answers to `unclear` items: {"title": part of its title, "pick": "photos"|"journal"} (Kevin 2027-01-01, Copenhagen,
        # Amsterdam and London: "trust the photos"). An answer whose item isn't there (already settled) is skipped.
        for r in src.get("resolve") or []:
            want = (r.get("title") or "").lower()
            for u in list(obj["unclear"]):
                if want and want in u["title"].lower():
                    labels = [o.get("label", "") for o in u.get("options") or []]
                    key = "the photos'" if r.get("pick") == "photos" else "the journal's"
                    i = next((k for k, l in enumerate(labels) if l.lower().startswith(key)), None)
                    if i is None and r.get("pick") == "photos" and len(labels) == 1:
                        i = 0                                  # "As photographed" is the only option
                    if i is not None:
                        apply_op(obj, {"op": "resolve", "id": u["id"], "option": i})
        write_bytes_atomic(p, _dump(obj))
    return obj


# ------------------------------------------------------------------------------------- routes
def _nocache(resp):
    resp.headers["Cache-Control"] = "no-store, private"
    return resp


@bp.route("/api/trips", methods=["GET", "POST", "OPTIONS"])
def api_trips():
    if request.method == "OPTIONS":
        return "", 204
    try:
        if request.method == "GET":
            obj, ver = load()
            return _nocache(jsonify(payload(obj, ver)))
        body = request.get_json(force=True, silent=True)
        if not isinstance(body, dict):
            return _nocache(jsonify({"ok": False, "error": "a JSON object"})), 400
        with _lock:
            ok, obj, ver, extra = write_op(body)
        if ok is None:
            out = payload(obj, ver)
            out.update(ok=False, stale=True, error="the trips changed since you read them; here they are again")
            return _nocache(jsonify(out)), 409
        out = payload(obj, ver)
        out["result"] = extra
        return _nocache(jsonify(out))
    except (ValueError, KeyError, IndexError, TypeError) as e:
        return _nocache(jsonify({"ok": False, "error": str(e)})), 400
    except RuntimeError as e:
        return _nocache(jsonify({"ok": False, "error": str(e)})), 503


def register(app):
    """photo_editor.py calls this: the Trips tab's API lives on the photo server"""
    app.register_blueprint(bp)


def make_app():
    from flask import Flask
    app = Flask("trips_tab")
    register(app)

    @app.after_request
    def _cors(resp):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        return resp

    @app.route("/site/<path:rel>")
    def site(rel):
        return send_from_directory(ROOT, rel)
    return app


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["--serve"]:
        port = int(a[1])
        print("trips tab api: http://127.0.0.1:%d  store: %s" % (port, store_path()), flush=True)
        make_app().run(port=port, debug=False, threaded=True)
    elif a[:1] == ["--merge"]:
        o = merge_file(a[1])
        print("merged into %s: %d trips, %d wishes" % (store_path(), len(o["trips"]), len(o["wishlist"])))
    elif a[:1] == ["--seed-preview"]:
        tr, un = build_seed()
        for t in tr:
            print("%s .. %s  %-40s %s" % (t["start"], t["end"], t["title"][:40], ",".join(t["countries"])))
        for u in un:
            print("UNCLEAR  %s: %s" % (u["title"], u["why"]))
    else:
        print(__doc__)

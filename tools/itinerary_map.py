"""
Build a stylised itinerary map (numbered stops, route, transport + day
annotations) from a small JSON config.

    py tools/itinerary_map.py tools/itinerary_maps/el-salvador.json
    py tools/itinerary_map.py tools/itinerary_maps/el-salvador.json --shot

Pins are placed at real lat/lon using the SAME equirectangular projection as
tools/country_outline.py, so they land geographically accurately on an outline
generated from Natural Earth data (10m if available, else 50m). The coastline
is optionally smoothed with a Catmull-Rom spline for a clean, organic look.

Outputs (into .tmp/previews/):
    <slug>-map.svg     the standalone SVG (embed this in an article)
    <slug>-map.html    a preview wrapper (open in a browser)
    <slug>-map.png     rendered PNG (only with --shot; needs playwright)

CONFIG SCHEMA (see tools/itinerary_maps/el-salvador.json for a full example):
    iso3            ISO-3 country code, e.g. "SLV"
    slug            output filename stem
    country_width   px width of the country outline (default 780)
    margins         {l,r,t,b} px around the country for labels
    simplify        outline point target (default 150); smooth (bool)
    hub_detail      "full": the country at the dataset's own detail, unsmoothed, so it meets a neighbor layer
                    (itinerary_geo.py --points 0) with no gap at the shared border (2026-11-11)
    palette         optional colour overrides (bg/land/pin/ink/route/muted/chip)
    stops[]         {n,name,lat,lon,days,anchor,dx,dy}  (anchor label offsets)
    dots[]          {name,lat,lon,anchor,dx,dy}  small un-numbered markers
    airport         {name,lat,lon,anchor,dx,dy}  optional ✈ marker
    airports[]      several ✈ markers (same fields); "air" legs use the first one; "icon_dx"/"icon_dy"
                    move the ✈ off its dot (an airport beside a hub star, where the glyph sat on a route)
    legs[]          {a,b,label,dash,chip_off,chip_side}  a/b index stops or "air"
                    sailing legs: "via":[[lat,lon],...] sea waypoints and/or "bow":0.3
                    a trail map (2026-10-19): "outline_file": rings [[lon,lat],...] from tools/osm_coast_land.py
                    instead of the country (a 20 km box is a few vertices in Natural Earth); per-leg "color";
                    "legend": {"pos": "tl|tr|bl|br", "items": [{"label", "color", "dash"}], "dx", "dy"}
                    (dx/dy move the box from its corner, in window units; the map editor writes them)
                    draw a smooth curve that stays on the water (blue-cruise.json)
    a lake map (2026-11-02, Lake Ohrid boat tour): "frame_fill" paints the whole window (the
                    neighbor country) under the outline; "layers": [{"file", "fill", "stroke", "width",
                    "dash"}] draws more ring files ([[lon,lat],...]) on top in order (lakes, islands,
                    the border as a dashed stroke of the outline_file); "country_labels": [{"name",
                    "lat", "lon", "size", "dx", "dy"}] sets country names in spaced muted caps
                    (+ "weight", "ls", "color"; "North|Macedonia" sets two lines)
    min_lat         drop landmasses wholly south of this latitude (Spain: 34 drops the Canaries, keeps the Balearics)
    a fixed-shape map (2026-11-02): "aspect" grows the window to exactly that w/h (no height cap);
                    "mobile": {...} keys laid over the config for a phone build (<slug>-mob-map.svg),
                    with "stops": {"<i>": {anchor, dx, dy}} patching single entries; "embed_width"
                    fixes the figure width; a layer with "under": true draws beneath the country

Label dx/dy are hand-tuned per map (good placement depends on geography); use
--shot to iterate quickly.
"""
import html
import json, math, os, sys, io, subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import country_outline as co

DATA_10M = os.path.join(ROOT, ".tmp", "ne_10m_countries.geojson")
URL_10M = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/"
           "master/geojson/ne_10m_admin_0_countries.geojson")

DEFAULT_PALETTE = {
    "bg":    "#F7F7F3",   # --cream
    "land":  "#C9E0D2",   # light sage tint of the brand green
    "pin":   "#2D6B50",   # --terra (brand green)
    "ink":   "#1C2821",   # --ink
    "route": "#4F7A64",   # muted green
    "muted": "#7C9488",   # green-grey
    "chip":  "#D8E5DC",   # chip border
}


_GEOJSON_CACHE = None


def airport_list(cfg):
    """The map's ✈ markers: `airports` (a list) if given, else the single `airport`."""
    if cfg.get("airports"):
        return list(cfg["airports"])
    return [cfg["airport"]] if cfg.get("airport") else []


def load_geojson():
    """Prefer the higher-detail 10m dataset; download once, else fall back.
    Cached in memory so a long-lived process (the map editor, which rebuilds a
    map many times per interaction) parses the ~13 MB file only once."""
    global _GEOJSON_CACHE
    if _GEOJSON_CACHE is not None:
        return _GEOJSON_CACHE
    if os.path.exists(DATA_10M):
        _GEOJSON_CACHE = json.load(io.open(DATA_10M, encoding="utf-8"))
        return _GEOJSON_CACHE
    try:
        print("Downloading Natural Earth 10m dataset (one-time, ~13 MB)...", file=sys.stderr)
        os.makedirs(os.path.dirname(DATA_10M), exist_ok=True)
        subprocess.run(["curl", "-s", "--ssl-no-revoke", "--max-time", "120",
                        URL_10M, "-o", DATA_10M], check=True)
        _GEOJSON_CACHE = json.load(io.open(DATA_10M, encoding="utf-8"))
        return _GEOJSON_CACHE
    except Exception as e:
        print(f"  10m unavailable ({e}); using 50m fallback", file=sys.stderr)
        _GEOJSON_CACHE = co.load_dataset()
        return _GEOJSON_CACHE


_OUTLINES = {}
_LAKES_CACHE = None


def _outline_file(path):
    """(K, projected rings) from a JSON list of rings [[lon, lat], ...] (tools/osm_coast_land.py), no simplifying"""
    rings = json.load(open(path, encoding="utf-8"))
    lats = [pt[1] for r in rings for pt in r]
    K = math.cos(math.radians((max(lats) + min(lats)) / 2.0))
    return K, [[(pt[0] * K, -pt[1]) for pt in r] for r in rings]


def _outline(iso3, keep, kc, simplify, min_lat=None):
    """(K, simplified rings) for a country outline: the costly part of a build (77 s of a 78 s Australia
    render was Douglas-Peucker), cached in memory and in .tmp/outline_cache/ by everything that shapes it
    and the dataset's own time, so a re-render or a map editor drag never simplifies the same coast twice."""
    import hashlib
    src = DATA_10M if os.path.exists(DATA_10M) else None
    stamp = os.path.getmtime(src) if src and os.path.exists(src) else 0
    key = hashlib.sha1(json.dumps([iso3.upper(), keep, kc, simplify, stamp] + ([min_lat] if min_lat is not None else [])).encode()).hexdigest()[:16]
    if key in _OUTLINES:
        return _OUTLINES[key]
    disk = os.path.join(ROOT, ".tmp", "outline_cache", key + ".json")
    if os.path.exists(disk):
        try:
            d = json.load(open(disk, encoding="utf-8"))
            _OUTLINES[key] = (d["K"], [[tuple(pt) for pt in r] for r in d["rings"]])
            return _OUTLINES[key]
        except Exception:
            pass
    gj = load_geojson()
    feat = co.find_feature(gj, iso3)
    rings = co.extract_rings(feat)
    areas = [co.ring_area(r) for r in rings]
    big = max(areas)
    rings = [r for r, a in zip(rings, areas) if a >= big * keep]
    # keep_containing: [lat, lon] — keep only the island whose bbox holds this
    # point (drops every other landmass, e.g. show Bali alone within IDN).
    if kc:
        klat, klon = kc
        sel = [r for r in rings
               if min(p[0] for p in r) <= klon <= max(p[0] for p in r)
               and min(p[1] for p in r) <= klat <= max(p[1] for p in r)]
        rings = sel or rings
    # min_lat: drop every landmass lying wholly south of this latitude (Spain's Canary Islands, 2026-11-21:
    # they sat far off the mainland and shrank it to a third of the window; keep_containing would also drop
    # the Balearics, which are stops).
    if min_lat is not None:
        rings = [r for r in rings if max(p[1] for p in r) >= min_lat] or rings
    lats = [pt[1] for r in rings for pt in r]
    K = math.cos(math.radians((max(lats) + min(lats)) / 2.0))
    pr = [[(pt[0] * K, -pt[1]) for pt in r] for r in rings]
    if simplify:                                  # None = "hub_detail": "full", the dataset's own vertices
        pr = co.simplify_rings(pr, simplify)
    _OUTLINES[key] = (K, pr)
    try:
        os.makedirs(os.path.dirname(disk), exist_ok=True)
        json.dump({"K": K, "rings": pr}, open(disk, "w", encoding="utf-8"))
    except Exception:
        pass
    return K, pr


def build(cfg):
    P = dict(DEFAULT_PALETTE, **cfg.get("palette", {}))
    country_w = cfg.get("country_width", 780)
    m = cfg.get("margins", {})
    ML, MR, MT, MB = m.get("l", 250), m.get("r", 250), m.get("t", 130), m.get("b", 140)
    simplify = cfg.get("simplify", 150)
    smooth = cfg.get("smooth", True)
    # "hub_detail": "full" (Kevin, 2026-11-11, on the Belgrade day-trip map: "border around serbia doesn't quite
    # match the other borders - you can see some gaps"). The hub was simplified to ~150 points and smoothed while
    # the neighbor layer kept its own vertices, so the two edges parted by a few px and the neighbor's border
    # stroke showed beside the hub's edge. Full detail, no smoothing: the shared border is the same Natural
    # Earth line in both, so they meet exactly. Pair it with neighbor files cut by itinerary_geo.py --points 0.
    if cfg.get("hub_detail") == "full":
        simplify, smooth = None, False

    keep = cfg.get("area_keep", co.AREA_KEEP_RATIO)  # lower to keep small islands
    kc = cfg.get("keep_containing")
    if cfg.get("outline_file"):
        K, pr = _outline_file(os.path.join(ROOT, cfg["outline_file"]))
    else:
        K, pr = _outline(cfg["iso3"], keep, kc, simplify, cfg.get("min_lat"))

    xs = [p[0] for r in pr for p in r]; ys = [p[1] for r in pr for p in r]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    PAD = co.PAD
    # focus_span: auto-pick country_width so the stops/dots/airport span ~this many
    # units after scaling — removes per-country zoom tuning for focus maps.
    fs = cfg.get("focus_span")
    if fs:
        pll = [(s["lat"], s["lon"]) for s in cfg["stops"]]
        pll += [(d["lat"], d["lon"]) for d in cfg.get("dots", [])]
        for ap in airport_list(cfg):
            pll.append((ap["lat"], ap["lon"]))
        sx = [lon * K for _, lon in pll]; sy = [-lat for lat, _ in pll]
        ext = max(max(sx) - min(sx), max(sy) - min(sy)) or 1e-6
        country_w = fs / ext * (maxx - minx) + 2 * PAD
    scale = (country_w - 2 * PAD) / (maxx - minx)
    country_h = round((maxy - miny) * scale + 2 * PAD)
    CW, CH = ML + country_w + MR, MT + country_h + MB

    def T(lat, lon):
        return ((lon * K - minx) * scale + PAD + ML,
                (-lat - miny) * scale + PAD + MT)

    def to_canvas(r):
        return [((x - minx) * scale + PAD + ML, (y - miny) * scale + PAD + MT) for x, y in r]

    def densify(pts, max_len):
        """Insert collinear midpoints on long edges so Catmull-Rom keeps
        straight (political) borders straight instead of bowing them."""
        out = []
        n = len(pts)
        for i in range(n):
            a = pts[i]; b = pts[(i + 1) % n]
            out.append(a)
            dist = math.hypot(b[0] - a[0], b[1] - a[1])
            if dist > max_len:
                k = int(dist // max_len)
                for j in range(1, k + 1):
                    t = j / (k + 1)
                    out.append((a[0] + (b[0]-a[0]) * t, a[1] + (b[1]-a[1]) * t))
        return out

    def smooth_closed(pts):
        n = len(pts)
        d = f"M {pts[0][0]:.1f} {pts[0][1]:.1f} "
        for i in range(n):
            p0, p1, p2, p3 = pts[(i-1) % n], pts[i], pts[(i+1) % n], pts[(i+2) % n]
            c1x = p1[0] + (p2[0]-p0[0])/6; c1y = p1[1] + (p2[1]-p0[1])/6
            c2x = p2[0] - (p3[0]-p1[0])/6; c2y = p2[1] - (p3[1]-p1[1])/6
            d += f"C {c1x:.1f} {c1y:.1f} {c2x:.1f} {c2y:.1f} {p2[0]:.1f} {p2[1]:.1f} "
        return d + "Z"

    seg = cfg.get("max_seg", 26)

    # full-detail outlines are clipped to the final window (not known until the end), so a route map's
    # whole-country neighbors (Italy, Ukraine) don't ship thousands of off-screen vertices: placeholders here
    CLIP = [] if cfg.get("hub_detail") == "full" else None

    def path_d(rings):
        out = []
        for r in rings:
            pts = r[:-1] if r[0] == r[-1] else r
            cv = to_canvas(pts)
            if CLIP is not None:
                CLIP.append(cv)
                out.append(f"@@CLIP{len(CLIP) - 1}@@")
            elif smooth:
                out.append(smooth_closed(densify(cv, seg)))
            else:
                out.append("M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in cv) + " Z")
        return " ".join(out)

    # ---- annotation scale (AFS): pins/labels/pills are drawn as constant-size
    # "stamps" scaled by AFS about their geographic anchor. render() sets AFS>1
    # for tall countries so that, after the embed height-cap shrinks the map,
    # the annotations still render at the SAME px size on every map (only the
    # country outline shrinks). AFS=1 for normal maps and in the editor. ----
    AFS = cfg.get("_afs", 1.0)
    def stamp_tf(x, y):
        s = "" if abs(AFS - 1.0) < 1e-6 else f" scale({AFS:.4f})"
        return f'translate({x:.1f} {y:.1f}){s}'

    def pin_body(num):
        body = ('M0 0 C-3.6 -8.4 -8.4 -12 -8.4 -18.6 '
                'A8.4 8.4 0 1 1 8.4 -18.6 C8.4 -12 3.6 -8.4 0 0 Z')
        # num=None → plain marker with a small filled dot instead of a number
        inner = (f'<circle cx="0" cy="-18.6" r="3" fill="{P["pin"]}"/>' if num is None else
                 f'<text x="0" y="-18.6" text-anchor="middle" dominant-baseline="central" '
                 f'font-weight="600" font-size="9" fill="{P["pin"]}">{num}</text>')
        return (f'<path d="{body}" fill="{P["pin"]}"/>'
                f'<circle cx="0" cy="-18.6" r="6.2" fill="{P["bg"]}"/>{inner}')

    # ---- edit mode: wrap each draggable label/pill so the map editor
    # (tools/map_editor.py) can drag it and map the drag back to dx/dy.
    # The editor always builds with AFS=1, so drag deltas map straight to dx/dy. ----
    EDIT = cfg.get("_edit")
    def wrap(inner, **data):
        if not EDIT:
            return inner
        attrs = " ".join(f'data-{k.replace("_","-")}="{v}"' for k, v in data.items())
        return f'<g class="eh" {attrs}>{inner}</g>'

    # ---- content bbox tracking, so we can auto-crop the viewBox tight ----
    # BB = everything (geometry + annotations); AB = annotations only, so that a
    # crop_bounds window can still be widened to keep labels from being clipped.
    BB = [1e9, 1e9, -1e9, -1e9]
    AB = [1e9, 1e9, -1e9, -1e9]
    def ex(x, y):
        BB[0] = min(BB[0], x); BB[1] = min(BB[1], y)
        BB[2] = max(BB[2], x); BB[3] = max(BB[3], y)
    def exa(x, y):  # annotation extent — counts toward BB and AB
        ex(x, y)
        AB[0] = min(AB[0], x); AB[1] = min(AB[1], y)
        AB[2] = max(AB[2], x); AB[3] = max(AB[3], y)
    def ex_text(x, y, s, fs, anchor, ls=0.0):
        w = len(s) * fs * 0.62 + max(0, len(s) - 1) * ls
        if anchor == "middle":  x0, x1 = x - w / 2, x + w / 2
        elif anchor == "end":   x0, x1 = x - w, x
        else:                   x0, x1 = x, x + w
        exa(x0, y - fs * 0.85); exa(x1, y + fs * 0.25)

    B = []
    land = f'<path d="{path_d(pr)}" fill="{P["land"]}"/>'
    # layers draw on top of the country in order; "under": true puts one beneath it instead (a neighbor
    # country: the smoothed outline then covers their shared border, so the two never leave a gap)
    lys = cfg.get("layers", [])
    for ly in [l for l in lys if l.get("under")] + [None] + [l for l in lys if not l.get("under")]:
        if ly is None:
            B.append(land)
            continue
        lk, lrings = _outline_file(os.path.join(ROOT, ly["file"]))
        lrings = [[(x / lk * K, y) for x, y in r] for r in lrings]     # into THIS map's projection (its K)
        dsh = f' stroke-dasharray="{ly["dash"]}"' if ly.get("dash") else ""
        stroke = (f' stroke="{ly["stroke"]}" stroke-width="{ly.get("width", 1.2) * AFS:.2f}"{dsh} '
                  f'stroke-linejoin="round"') if ly.get("stroke") else ""
        B.append(f'<path d="{path_d(lrings)}" fill="{ly.get("fill", "none")}"{stroke}/>')
    # lakes: named Natural Earth 10m lakes drawn on the land ("lakes": ["Lake Sevan"]).
    # The outline is a country, so a big inland lake was simply absent (Kevin, 2026-09-27).
    LAKES = os.path.join(ROOT, ".tmp", "ne_10m_lakes.geojson")
    _lake_rings = {}
    if cfg.get("lakes") and os.path.exists(LAKES):
        want = {n.lower() for n in cfg["lakes"]}
        global _LAKES_CACHE
        if _LAKES_CACHE is None:                  # 5 MB: parsed once per process, not once per build
            _LAKES_CACHE = json.load(open(LAKES, encoding="utf-8"))["features"]
        for f in _LAKES_CACHE:
            if (f["properties"].get("name") or "").lower() not in want:
                continue
            g = f["geometry"]
            polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
            rings = [[(lon * K, -lat) for lon, lat in poly[0]] for poly in polys]
            _lake_rings[f["properties"]["name"].lower()] = rings
            # a lake's islands are its inner rings: cut them out (evenodd) so the island shows as land, not
            # water (Kevin, 2026-12-30: Ometepe has to sit visibly in Lake Nicaragua). No other lake in use has any.
            holes = [[(lon * K, -lat) for lon, lat in ring] for poly in polys for ring in poly[1:]]
            rule = ' fill-rule="evenodd"' if holes else ""
            B.append(f'<path d="{path_d(rings + holes)}" fill="{P.get("water", "#A9CBD6")}"{rule}/>')
    # water labels: "water_labels": [{"name": "Lake Sevan", "lat": .., "lon": .., "size": 13}]
    # set on the water in a light blue, spaced caps like the stop labels but lighter
    for wi, wl in enumerate(cfg.get("water_labels", [])):
        if "lat" in wl:
            wx, wy = T(wl["lat"], wl["lon"])
        else:                                   # the centroid of the lake's largest ring (shoelace)
            ring = max(_lake_rings.get(wl["name"].lower(), [[(0, 0)]]), key=len)
            pts = to_canvas(ring); A = cx = cy = 0.0
            for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
                c = x1 * y2 - x2 * y1; A += c; cx += (x1 + x2) * c; cy += (y1 + y2) * c
            if not A:                             # no such lake loaded (name, or the geojson is missing): no label
                continue
            wx, wy = cx / (3 * A), cy / (3 * A)
        wx += wl.get("dx", 0) * AFS; wy += wl.get("dy", 0) * AFS
        fs = wl.get("size", 12)
        # the map editor drags a water label too (Kevin, 2026-11-07): dx/dy are the override it writes
        wtxt = (f'<text x="0" y="0" text-anchor="middle" font-size="{fs}" '
                f'font-weight="500" font-style="italic" letter-spacing="2" fill="{P.get("water_ink", "#5F93A8")}">'
                f'{html.escape(wl["name"].upper())}</text>')
        B.append(f'<g transform="{stamp_tf(wx, wy)}">{wrap(wtxt, kind="water", idx=wi, dx=wl.get("dx", 0), dy=wl.get("dy", 0))}</g>')
        if wl.get("href") and not EDIT:
            B[-1] = f'<a class="imap-link" href="{wl["href"]}">{B[-1]}</a>'
    for ci, cl in enumerate(cfg.get("country_labels", [])):
        cx_, cy_ = T(cl["lat"], cl["lon"])
        cx_ += cl.get("dx", 0) * AFS; cy_ += cl.get("dy", 0) * AFS
        # "North|Macedonia" sets two lines; "weight" / "ls" (letter-spacing) make a label more prominent
        cfs = cl.get("size", 11)
        txt = "".join(f'<text x="0" y="{k * cfs * 1.2:.1f}" text-anchor="{cl.get("anchor", "middle")}" '
                      f'font-size="{cfs}" font-weight="{cl.get("weight", 600)}" letter-spacing="{cl.get("ls", 3)}" '
                      f'fill="{cl.get("color", P["muted"])}">{html.escape(ln.upper())}</text>'
                      for k, ln in enumerate(cl["name"].split("|")))
        # draggable in the map editor (Kevin, 2026-11-07: "fix the map editor so I can drag these myself"): the
        # stamp is translated by dx/dy, so a drag in its local units IS the change to dx/dy
        B.append(f'<g transform="{stamp_tf(cx_, cy_)}">{wrap(txt, kind="country", idx=ci, dx=cl.get("dx", 0), dy=cl.get("dy", 0))}</g>')
    # In "focus" mode the viewBox crops to the stops/labels only (the country
    # outline extends beyond, giving a zoomed regional view) — for trips that
    # cluster in one part of a big country. Otherwise crop includes the whole country.
    if not (cfg.get("focus") or cfg.get("focus_span")):
        for r in pr:
            for x, y in to_canvas(r[:-1] if r[0] == r[-1] else r):
                ex(x, y)

    stops = cfg["stops"]
    airports = airport_list(cfg)
    airport = airports[0] if airports else None

    def leg_pt(key):
        if key == "air":
            return T(airport["lat"], airport["lon"])
        if isinstance(key, str) and key.startswith("dot:"):
            d = next(d for d in cfg.get("dots", []) if d["name"] == key[4:])
            return T(d["lat"], d["lon"])
        return T(stops[key]["lat"], stops[key]["lon"])

    for li, leg in enumerate(cfg.get("legs", [])):
        x1, y1 = leg_pt(leg["a"]); x2, y2 = leg_pt(leg["b"])
        dash = f' stroke-dasharray="{2*AFS:.1f} {5*AFS:.1f}"' if leg.get("dash") else ""
        lc = leg.get("color") or P["route"]                   # a trail map colors each segment
        if leg.get("via") or leg.get("bow"):
            # a sailing leg: a smooth curve that stays on the water. "via" = [[lat,lon],...]
            # sea waypoints it passes through; "bow" alone = a single arc bowed sideways by
            # that fraction of the leg's length (positive = left of the a->b direction).
            pts = [(x1, y1)] + [T(la, lo) for la, lo in leg.get("via", [])] + [(x2, y2)]
            if len(pts) == 2:
                L0 = math.hypot(x2 - x1, y2 - y1) or 1
                k = leg["bow"]
                pts.insert(1, ((x1 + x2) / 2 + (y2 - y1) * k, (y1 + y2) / 2 - (x2 - x1) * k))
                d = (f'M {x1:.1f} {y1:.1f} Q {2*pts[1][0]-(x1+x2)/2:.1f} {2*pts[1][1]-(y1+y2)/2:.1f} '
                     f'{x2:.1f} {y2:.1f}')
            else:
                d = f'M {pts[0][0]:.1f} {pts[0][1]:.1f}'
                for i in range(len(pts) - 1):          # Catmull-Rom through every point -> cubic Beziers
                    p0 = pts[i - 1] if i else pts[i]
                    p1, p2 = pts[i], pts[i + 1]
                    p3 = pts[i + 2] if i + 2 < len(pts) else p2
                    c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
                    c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
                    d += f' C {c1[0]:.1f} {c1[1]:.1f} {c2[0]:.1f} {c2[1]:.1f} {p2[0]:.1f} {p2[1]:.1f}'
            for px_, py_ in pts:
                ex(px_, py_)
            B.append(f'<path d="{d}" fill="none" stroke="{lc}" stroke-width="{(leg.get("width") or 1.6)*AFS:.2f}"{dash} '
                     f'stroke-linecap="round" stroke-linejoin="round"/>')
            pick_d = d
        else:
            B.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                     f'stroke="{lc}" stroke-width="{(leg.get("width") or 1.6)*AFS:.2f}"{dash} stroke-linecap="round"/>')
            pick_d = f'M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}'
        if EDIT:
            # the route pen (tools/map_editor.py): click the leg to add a waypoint, drag a waypoint, double-click
            # it to remove it. Handles are placed by lat/lon, so the editor maps a drag back through data-proj.
            B.append(f'<path class="legpick" data-idx="{li}" d="{pick_d}" fill="none" stroke="transparent" stroke-width="18" '
                     f'stroke-linecap="round" stroke-linejoin="round"/>')
            for k, (la, lo) in enumerate(leg.get("via", [])):
                vx_, vy_ = T(la, lo)
                B.append(f'<g class="eh vh" data-kind="via" data-idx="{li}" data-k="{k}" data-x="{vx_:.1f}" data-y="{vy_:.1f}" '
                         f'transform="translate({vx_:.1f} {vy_:.1f})"><circle r="6" fill="#fff" stroke="{P["route"]}" stroke-width="1.6"/></g>')
        lab = (leg.get("label") or "").upper()
        if not lab:
            continue  # connector line only, no transport pill
        mx, my = (x1+x2)/2, (y1+y2)/2
        dx, dy = x2-x1, y2-y1
        L = math.hypot(dx, dy) or 1
        off = leg.get("chip_off", 14 if L > 90 else 34)
        sgn = leg.get("chip_side", 1)
        px, py = -dy/L*off*sgn, dx/L*off*sgn
        # optional absolute nudge (screen coords) to decouple from the perpendicular
        px += leg.get("chip_dx", 0); py += leg.get("chip_dy", 0)
        wt = 700 if leg.get("bold") else 500
        w = len(lab) * (5.9 if leg.get("bold") else 5.6) + 14
        # pill drawn at local (px,py) inside a stamp anchored at the leg midpoint;
        # the drag handle wraps the inner group so its local units == the chip offset
        inner_pill = (f'<g transform="translate({px:.1f} {py:.1f})">'
                      f'<rect x="{-w/2:.1f}" y="-9" width="{w:.1f}" height="18" rx="9" '
                      f'fill="{P["bg"]}" stroke="{P["chip"]}" stroke-width="1"/>'
                      f'<text x="0" y="1" text-anchor="middle" dominant-baseline="central" '
                      f'font-size="8" font-weight="{wt}" letter-spacing="1.2" '
                      f'fill="{P["muted"]}">{lab}</text></g>')
        B.append(f'<g transform="{stamp_tf(mx, my)}">'
                 f'{wrap(inner_pill, kind="leg", idx=li, ox=round(px, 1), oy=round(py, 1))}</g>')
        exa(mx+(px-w/2)*AFS, my+(py-9)*AFS); exa(mx+(px+w/2)*AFS, my+(py+9)*AFS)

    for ai, airport in enumerate(airports):
        ax, ay = T(airport["lat"], airport["lon"])
        adx, ady, aanc = airport.get("dx", 14), airport.get("dy", 20), airport.get("anchor", "start")
        alabel = (f'<text x="{adx}" y="{ady}" text-anchor="{aanc}" font-size="9" '
                  f'font-weight="500" letter-spacing="1" fill="{P["muted"]}">'
                  f'{airport["name"].upper()}</text>')
        B.append(f'<g transform="{stamp_tf(ax, ay)}">'
                 f'<circle r="3" fill="{P["muted"]}"/>'
                 f'<text x="{airport.get("icon_dx", 0)}" y="{-7 + airport.get("icon_dy", 0)}" text-anchor="middle" '
                 f'font-size="13" fill="{P["muted"]}">✈</text>'
                 f'{wrap(alabel, kind="airport", idx=ai, dx=adx, dy=ady)}</g>')
        exa(ax, ay - 20 * AFS)
        ex_text(ax + adx * AFS, ay + ady * AFS, airport["name"].upper(), 9 * AFS, aanc, 1 * AFS)

    for i, dot in enumerate(cfg.get("dots", [])):
        x, y = T(dot["lat"], dot["lon"])
        ddx, ddy, danc = dot.get("dx", 12), dot.get("dy", 4), dot.get("anchor", "start")
        dlabel = (f'<text x="{ddx}" y="{ddy}" text-anchor="{danc}" '
                  f'font-size="10.5" font-style="italic" fill="{P["muted"]}">{html.escape(dot["name"])}</text>')
        if dot.get("href") and not EDIT:          # a dot can link too (a city with its own guide)
            dlabel = f'<a class="imap-link" href="{dot["href"]}">{dlabel}</a>'
        # "icon": "ferry" draws a ferry badge instead of the small dot: an off-map ferry port parked at the
        # map's edge (Tunis routes, 2026-12-05: "go to a ferry icon at the edge of the map"); "color" tints it
        if dot.get("icon") == "ferry":
            fc = dot.get("color") or "#5E93A3"
            mark = (f'<circle r="10" fill="{fc}" stroke="{P["bg"]}" stroke-width="1.6"/>'
                    '<path d="M -6.2 0.2 L 6.2 0.2 L 4.4 4 L -4.6 4 Z" fill="#fff"/>'
                    '<path d="M -3.6 0.2 L -3.6 -2.6 L 2.6 -2.6 L 3.8 0.2 Z" fill="#fff"/>'
                    '<rect x="-1.6" y="-5.6" width="2" height="3.2" rx="0.4" fill="#fff"/>')
        else:
            mark = f'<circle r="3" fill="{P["pin"]}" fill-opacity="0.55"/>'
        B.append(f'<g transform="{stamp_tf(x, y)}">'
                 f'{mark}'
                 f'{wrap(dlabel, kind="dot", idx=i, dx=ddx, dy=ddy)}</g>')
        if dot.get("icon"):
            exa(x - 11 * AFS, y - 11 * AFS); exa(x + 11 * AFS, y + 11 * AFS)
        ex_text(x + ddx * AFS, y + ddy * AFS, dot["name"], 10.5 * AFS, danc, 0)

    single = len(stops) == 1   # a lone stop needs no number — "1." is meaningless
    for i, s in enumerate(stops):
        x, y = T(s["lat"], s["lon"])
        no_num = single or s.get("no_number")
        num = None if no_num else s["n"]
        # "marker": "star" on a stop draws the city-guide star (the Yerevan guide's
        # country map) instead of the numbered pin; the label offsets work the same
        STAR = ('<path d="M 0 -9.5 L 2.24 -2.94 L 9.03 -2.94 L 3.54 1.12 L 5.59 7.69 L 0 3.65 '
                'L -5.59 7.69 L -3.54 1.12 L -9.03 -2.94 L -2.24 -2.94 Z" '
                f'fill="{P["pin"]}" stroke="{P["bg"]}" stroke-width="1.4" stroke-linejoin="round"/>')
        # pin_scale (config, default 1): bigger pins for a short loop with few stops
        psc = cfg.get("pin_scale", 1)
        ptf = f' transform="scale({psc})"' if psc != 1 else ""
        inner = f'<g class="imap-pin"{ptf}>{STAR if s.get("marker") == "star" else pin_body(num)}</g>'   # hovering the stop lifts this (see styles.css)
        if s.get("name"):
            dx, dy = s.get("dx", 16), s.get("dy", 4)
            anc = s.get("anchor", "start")
            prefix = "" if no_num else f'{s["n"]}. '
            lines = s["name"].upper().split("|")        # "Sevanavank|Monastery" wraps onto two lines
            lines[0] = prefix + lines[0]
            name = max(lines, key=len)
            lbl = "".join(f'<text x="{dx}" y="{dy + 16*k}" text-anchor="{anc}" font-size="14" '
                          f'font-weight="600" letter-spacing="1.5" fill="{P["ink"]}">{html.escape(ln)}</text>' for k, ln in enumerate(lines))
            dd = 16 * (len(lines) - 1)                  # the days lines sit under the last name line
            if s.get("days"):
                lbl += (f'<text x="{dx}" y="{dy+dd+15}" text-anchor="{anc}" font-size="10" '
                        f'font-weight="500" letter-spacing="1.5" fill="{P["pin"]}">'
                        f'{s["days"].upper()}</text>')
            if s.get("days2"):                    # a second line under days ("end · 6 p.m.")
                lbl += (f'<text x="{dx}" y="{dy+dd+27}" text-anchor="{anc}" font-size="10" '
                        f'font-weight="500" letter-spacing="1.5" fill="{P["pin"]}">'
                        f'{s["days2"].upper()}</text>')
            # optional link: the stop label jumps to a section on the article page.
            # class "imap-link" is enabled on desktop but pointer-events:none on mobile
            # (styles.css) so a tap can't interfere with scrolling/zooming the map.
            # Skipped in edit mode so the editor can drag the label without navigating.
            href = s.get("href")
            if href and not EDIT:
                lbl = f'<a class="imap-link" href="{href}">{lbl}</a>'
            inner += wrap(lbl, kind="stop", idx=i, dx=dx, dy=dy)
            for k, ln in enumerate(lines):
                ex_text(x + dx * AFS, y + (dy + 16 * k) * AFS, ln, 14 * AFS, anc, 1.5 * AFS)
            if s.get("days"):
                ex_text(x + dx * AFS, y + (dy + dd + 15) * AFS, s["days"].upper(), 10 * AFS, anc, 1.5 * AFS)
            if s.get("days2"):
                ex_text(x + dx * AFS, y + (dy + 27) * AFS, s["days2"].upper(), 10 * AFS, anc, 1.5 * AFS)
        # "pin_dx"/"pin_dy" (Japan, 2026-12-30: Kyoto, Nara and Osaka are ~40 km apart and their pins sat on top of
        # each other at country scale): the pin and its label move off the true point by that many annotation units,
        # and a thin leader runs from a small dot at the true point (where the route meets) to the pin's tip.
        # 0/absent = drawn exactly as before.
        pdx, pdy = s.get("pin_dx", 0), s.get("pin_dy", 0)
        lead = ""
        if pdx or pdy:
            inner = f'<g transform="translate({pdx} {pdy})">{inner}</g>'
            lead = (f'<line x1="0" y1="0" x2="{pdx}" y2="{pdy}" stroke="{P["pin"]}" stroke-width="1.2" stroke-opacity=".7"/>'
                    f'<circle r="2.6" fill="{P["pin"]}"/>')
            for k, ln in enumerate(lines if s.get("name") else []):
                ex_text(x + (dx + pdx) * AFS, y + (dy + pdy + 16 * k) * AFS, ln, 14 * AFS, anc, 1.5 * AFS)
            if s.get("name") and s.get("days"):
                ex_text(x + (dx + pdx) * AFS, y + (dy + pdy + dd + 15) * AFS, s["days"].upper(), 10 * AFS, anc, 1.5 * AFS)
        B.append(f'<g class="imap-stop" transform="{stamp_tf(x, y)}">{lead}<g class="imap-lift">{inner}</g></g>')
        exa(x - 9 * AFS, y - 28 * AFS); exa(x + 9 * AFS, y + 2 * AFS)
        if pdx or pdy:
            exa(x + (pdx - 9) * AFS, y + (pdy - 28) * AFS); exa(x + (pdx + 9) * AFS, y + (pdy + 2) * AFS)

    # explicit crop window [minlon, minlat, maxlon, maxlat] — overrides the
    # content/country bbox so the viewBox shows exactly this lat/lon region
    cb = cfg.get("crop_bounds")
    if cb:
        (ax, ay), (bx, by) = T(cb[1], cb[0]), T(cb[3], cb[2])
        BB = [min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)]
        # keep the geographic window as the minimum, but widen it to include any
        # labels/pills that extend past it so they're never clipped
        if AB[0] < 1e9:
            BB = [min(BB[0], AB[0]), min(BB[1], AB[1]),
                  max(BB[2], AB[2]), max(BB[3], AB[3])]
    pad = cfg.get("crop_pad", 44 if (cfg.get("focus") or cfg.get("focus_span")) else 26)
    vx, vy = BB[0] - pad, BB[1] - pad
    vw, vh = (BB[2] - BB[0]) + 2 * pad, (BB[3] - BB[1]) + 2 * pad
    # "aspect": w/h of the window, grown about its center to exactly that shape (the boat-tour map takes the
    # city maps' 760x470 on desktop and their 0.72 portrait on phones, Kevin 2026-11-02: "same size / shape")
    asp = cfg.get("aspect")
    if asp:
        if vw / vh < asp:
            nw = vh * asp; vx -= (nw - vw) / 2; vw = nw
        else:
            nh = vw / asp; vy -= (nh - vh) / 2; vh = nh
    lg = cfg.get("legend")
    if lg and lg.get("items"):
        # a box of line samples + labels in a corner of the window, at the annotation size (a stamp)
        items = lg["items"]
        k = lg.get("scale", 1)                    # "scale": 0.75 shrinks the box to fit a corner (Krushevo, 2026-10-30)
        fs, row, sw = 13 * k, 19 * k, 24 * k      # bigger than the day labels: a legend is read, not glanced at
        tw = max(len(it.get("label", "")) for it in items) * fs * 0.58
        bw, bh = sw + 10 + tw + 20, row * len(items) + 14
        pos = lg.get("pos", "tl")
        lx = (vx + 12) if "l" in pos else (vx + vw - 12 - bw * AFS)
        ly = (vy + 12) if "t" in pos else (vy + vh - 12 - bh * AFS)
        # "dx"/"dy": the box moved from its corner, in window units (the map editor writes them when the legend is
        # dragged, 2026-11-07); "dy": -40 lifts the box and the window grows upward to keep it in frame
        lx += lg.get("dx", 0); ly += lg.get("dy", 0)
        if ly < vy + 8:
            vh += (vy + 8) - ly; vy = ly - 8
        L = [f'<g transform="translate({lx:.1f} {ly:.1f}) scale({AFS:.3f})">',
             f'<g class="eh" data-kind="legend" data-idx="0" data-dx="{lg.get("dx", 0)}" data-dy="{lg.get("dy", 0)}">' if EDIT else "",
             f'<rect x="0" y="0" width="{bw:.1f}" height="{bh:.1f}" rx="5" fill="{P["bg"]}" fill-opacity=".93" stroke="{P["chip"]}" stroke-width="1"/>']
        for i, it in enumerate(items):
            yy = 7 + row * i + row / 2
            dsh = ' stroke-dasharray="2 5"' if it.get("dash") else ""
            L.append(f'<line x1="10" y1="{yy:.1f}" x2="{10 + sw}" y2="{yy:.1f}" stroke="{it.get("color") or P["route"]}" '
                     f'stroke-width="{it.get("width") or 2.4}"{dsh} stroke-linecap="round"/>')
            L.append(f'<text x="{sw + 20}" y="{yy + fs * 0.36:.1f}" font-size="{fs}" fill="{P["ink"]}" font-weight="500">{it.get("label", "")}</text>')
        L.append('</g></g>' if EDIT else '</g>')
        B += [x for x in L if x]
    proj = f' data-proj="{minx} {miny} {scale} {PAD + ML} {PAD + MT} {K}"' if EDIT else ""
    head = (f'<svg viewBox="{vx:.0f} {vy:.0f} {vw:.0f} {vh:.0f}"{proj} '
            f'xmlns="http://www.w3.org/2000/svg" font-family="Hanken Grotesk,Helvetica,Arial,sans-serif">')
    bg = f'<rect x="{vx:.0f}" y="{vy:.0f}" width="{vw:.0f}" height="{vh:.0f}" fill="{cfg.get("frame_fill") or P["bg"]}"/>'
    svg = "\n".join([head, bg] + B + ["</svg>"])
    if CLIP is not None:
        box = (vx - 12, vy - 12, vx + vw + 12, vy + vh + 12)
        import re as _re
        svg = _re.sub(r"@@CLIP(\d+)@@", lambda m: _clip_d(CLIP[int(m.group(1))], box), svg)
        svg = _re.sub(r' d="\s*"', ' d="M 0 0"', svg)
    return svg, round(vw), round(vh)


def _clip_d(pts, box):
    """SVG subpath for one ring clipped to box (Sutherland-Hodgman on the rectangle), points closer than 0.25
    units to the last kept one dropped. Empty when the ring is wholly outside. For hub_detail "full"."""
    x0, y0, x1, y1 = box
    edges = ((lambda p: p[0] >= x0, lambda a, b: (x0, a[1] + (b[1] - a[1]) * (x0 - a[0]) / (b[0] - a[0]))),
             (lambda p: p[0] <= x1, lambda a, b: (x1, a[1] + (b[1] - a[1]) * (x1 - a[0]) / (b[0] - a[0]))),
             (lambda p: p[1] >= y0, lambda a, b: (a[0] + (b[0] - a[0]) * (y0 - a[1]) / (b[1] - a[1]), y0)),
             (lambda p: p[1] <= y1, lambda a, b: (a[0] + (b[0] - a[0]) * (y1 - a[1]) / (b[1] - a[1]), y1)))
    poly = list(pts)
    for inside, cut in edges:
        if not poly:
            break
        out = []
        for i, cur in enumerate(poly):
            prev = poly[i - 1]
            if inside(cur):
                if not inside(prev):
                    out.append(cut(prev, cur))
                out.append(cur)
            elif inside(prev):
                out.append(cut(prev, cur))
        poly = out
    kept = []
    for p in poly:
        if not kept or abs(p[0] - kept[-1][0]) + abs(p[1] - kept[-1][1]) >= 0.25:
            kept.append(p)
    if len(kept) < 3:
        return ""
    return "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in kept) + " Z"


MAX_VH = 531   # Egypt's viewBox height — the constant-font / max-height standard.
               # A map taller than this is embedded narrower (height-capped to
               # Egypt's ~404px); render() scales its annotations up by the same
               # factor so, after that cap, the text renders at Egypt's size.


def render(cfg):
    """Build the final SVG. For a country taller than MAX_VH, iterate an
    annotation-scale factor (AFS = vh/MAX_VH) to its fixed point so that after
    the embed height-cap the annotations render at exactly Egypt's px size
    (only the country outline shrinks). AFS=1 for normal maps and the editor."""
    svg, vw, vh = build(cfg)
    if cfg.get("_edit") or vh <= MAX_VH or cfg.get("aspect"):   # a fixed-shape map is sized by its embed, not capped
        return svg, vw, vh
    afs = vh / MAX_VH
    for _ in range(5):
        svg, vw, vh = build({**cfg, "_afs": afs})
        nxt = vh / MAX_VH
        if abs(nxt - afs) < 0.005:
            break
        afs = nxt
    return svg, vw, vh


def main():
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(1)
    cfg_path = sys.argv[1]
    shot = "--shot" in sys.argv
    cfg = json.load(io.open(cfg_path, encoding="utf-8"))
    slug = cfg.get("slug", os.path.splitext(os.path.basename(cfg_path))[0])

    outdir = os.path.join(ROOT, ".tmp", "previews")
    os.makedirs(outdir, exist_ok=True)
    # "mobile": a second build for phones (<slug>-mob-map.svg), which embed_itinerary_map.py puts in the same
    # figure and swaps in at the city maps' 700 px breakpoint
    variants = [(slug, cfg)] + ([(slug + "-mob", mobile_cfg(cfg))] if cfg.get("mobile") else [])
    for name, vcfg in variants:
        svg, CW, CH = render(vcfg)
        svg_path = os.path.join(outdir, f"{name}-map.svg")
        html_path = os.path.join(outdir, f"{name}-map.html")
        io.open(svg_path, "w", encoding="utf-8").write(svg)
        maxw = 1180 if name == slug else 480
        html = (f'<!doctype html><meta charset="utf-8">'
                f'<style>body{{margin:0;background:#e9e4da;display:flex;justify-content:center;'
                f'padding:24px;font-family:Hanken Grotesk,Helvetica,Arial,sans-serif}}'
                f'.wrap{{width:100%;max-width:{maxw}px;box-shadow:0 8px 40px rgba(0,0,0,.1);'
                f'border-radius:6px;overflow:hidden}}svg{{width:100%;height:auto;display:block}}</style>'
                f'<div class="wrap">{svg}</div>')
        io.open(html_path, "w", encoding="utf-8").write(html)
        print("wrote", svg_path)
        print("wrote", html_path, f"({CW}x{CH})")

        if shot:
            from playwright.sync_api import sync_playwright
            import pathlib
            png = os.path.join(outdir, f"{name}-map.png")
            with sync_playwright() as p:
                b = p.chromium.launch()
                pg = b.new_page(viewport={"width": maxw + 40, "height": max(400, int(maxw * CH / CW) + 60)},
                                device_scale_factor=2)
                pg.goto(pathlib.Path(html_path).resolve().as_uri())
                import xplat                    # macOS/Linux: the fonts Windows picks (nothing on Windows)
                if xplat.font_parity_css():
                    pg.add_style_tag(content=xplat.font_parity_css())
                pg.wait_for_timeout(600)
                pg.screenshot(path=png)
                b.close()
            print("wrote", png)


def mobile_cfg(cfg):
    """The phone build: the config with its "mobile" block laid over it. A top-level key replaces the
    desktop one; "stops"/"dots"/"water_labels"/"country_labels" given as {"<index>": {...}} instead patch
    those entries (a label's anchor/dx/dy), so the places themselves are written once."""
    mob = cfg["mobile"]
    out = {k: v for k, v in cfg.items() if k != "mobile"}
    for k, v in mob.items():
        if isinstance(v, dict) and isinstance(out.get(k), list):
            out[k] = [dict(it, **v.get(str(i), {})) for i, it in enumerate(out[k])]
        else:
            out[k] = v
    return out


if __name__ == "__main__":
    main()

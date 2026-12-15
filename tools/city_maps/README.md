# City maps

Reusable "everything in the city" POI maps, built by `tools/city_map.py` from a
JSON config in this folder. Two variants come out of one config:

- **Desktop** — landscape street map + a floating category key, hover-synced.
- **Mobile** — portrait gesture map: drag to pan, pinch to zoom, tap a pin for
  its name, double-tap to open it in Google Maps. Fixed title + instructions
  overlay; no key. The base street layer is rasterised to a PNG and the pins are
  a light vector overlay on top, so it always paints.

## Build

```bash
python tools/city_map.py tools/city_maps/<slug>.json            # build PNGs + standalone preview (.tmp/previews/<slug>-city.html)
python tools/city_map.py tools/city_maps/<slug>.json --embed    # also embed into cfg["article"] between its markers
python tools/city_map.py tools/city_maps/<slug>.json --demo 7   # preview auto-opens pin #7's name bubble (handy for screenshots)
```

PNGs are written to `Images/web/city-maps/<slug>.png` and `<slug>-mobile.png`.

## Config fields

| field | notes |
|-------|-------|
| `slug` | output basename (`riga` → `riga.png`, `riga-mobile.png`) |
| `kicker`, `city` | title overlay, e.g. `LATVIA` / `Riga` |
| `osm` | path (repo-relative) to a pre-fetched Overpass export — see below |
| `article` | page to resolve pin links from + (with `--embed`) to embed into |
| `embed.pre` / `embed.post` | exact strings; the map replaces whatever is between them |
| `district_label` | optional faint neighborhood/district label baked onto the map `{text,lat,lon,fixed?}` (`fixed: true` = never nudged off water, for an island name such as RHODES) — add one whenever the article names a district (old town, downtown); place it in that district but clear of the top-right key |
| `hint` | mobile instruction lines (array; joined with `<br>`) |
| `desktop` / `mobile` | framing knobs only (see below) |
| `pois[]` | `{name, lat, lon, cat: see\|eat\|stay, match, href?}` in article order (earlier = lower number, drawn on top). `match` finds the pin's Google-Maps link in the article by link text; `href` overrides. `cat` = the article sub-section (What to Do→see, Where to Eat→eat, Where to Stay→stay). Pick up bullet subjects + named places listed inside a top-level bullet; skip incidental links buried in a sub-bullet's prose. |

STANDARD SIZE is fixed in the script (desktop 760×470, mobile 660×820 portrait,
`dar` 0.72, `pin_scale` 1.6 — see the `DESK_*`/`MOB_*` constants in `city_map.py`);
w/h/dar/pin_scale in a config are ignored. Configs set only the **framing**:
- `desktop`: `{ pad }`  — `pad` >1 adds margin, higher = more zoomed out
- `mobile`:  `{ pad, init_w, init_x, init_y }` — opening view: `init_w` = fraction of
  base width shown, `init_x`/`init_y` = 0–1 center position

Tune `pad`/`init_*` per city with `--demo` screenshots so the key cluster fills the
opening view and outliers are reachable by panning.

GROUPING: by default pins group into ATTRACTIONS / RESTAURANTS & BARS / ACCOMMODATION
via each POI's `cat`. To organize by **neighborhood** instead (like a big city's
article), add a `groups` list of `{key, label, color}` and give each POI a `group`
(a group's key) in place of `cat`. Neighborhood-map rules: **fold eat/stay POIs into
their neighborhood group** (no separate eat/stay groups — assign each by area), and
**add a faint neighborhood-NAME label per area** via `district_labels`. See
`buenos-aires.json` (PALERMO / RECOLETA & MONSERRAT / SAN TELMO / LA BOCA, plus five
`district_labels`). Colours must be dark enough for white pin numbers. Tall legends
on big cities can cover the opposite-corner cluster — shift the frame with `center`.

DISTRICT / ORIENTATION LABELS: `district_labels` is a list of `{text, lat, lon}` faint
uppercase place names baked on the map (a single `district_label` still works). Place
them clear of the title (top-left) and the key (top-right). **Every map should carry a
DOWNTOWN (or CBD / CENTRO) label plus one label per named neighborhood/area the article
discusses** (BONDI/CBD/MANLY, ST KILDA, SURFERS PARADISE, NOOSA NATIONAL PARK, SOUTH BANK…)
so readers can orient and know where to base. **A broad AREA name is a label, never a pin**
— pins are for specific places, so move area names (South Bank, Surfers Paradise) out of `pois`.
Phone-only placement: `district_labels[].mobile` = `{lat, lon}` puts a label on its own spot on
the phone base (or `false` leaves it off the phone), and on an orientation map `pois[].lab_mobile`
= `n|e|s|w` is the name's side on the phone alone (the phone's pins are 1.6x). The map editor's
Phone view writes both: drag the label or click the name while in Phone view.

STACKED PINS: `pois[].shift` = `[dx, dy]` (desktop px) and `pois[].shift_mobile` = `[dx, dy]` (phone base px)
draw a pin a few pixels off its spot so a tight cluster fans out instead of hiding a pin (lower numbers are
drawn on top, and their tails cover a pin just below them). Phone pins scale WITH the phone's zoom, so a stack
there never comes apart by zooming in; it needs its own `shift_mobile`. Keep shifts small (Medellín's El Poblado
fan tops out at 20 px desktop). Added 2026-11-15 for "Fix map pins cut off on phones"; the framing and fan values
on 24 maps were computed by a scratch framer (max scale with every pin inside the phone's opening view, clear of
the title overlay and zoom buttons, then eased to 0.85 and centered) and written as `proj_lock` + `init_*`.
A tall key that overruns the 470 px map gets 15 px rows through `extra_css` (Tbilisi, Stockholm, Antigua, Cusco);
on a page whose map style was adopted into `<head>` (re-embed replaces the figure only) add that CSS to the head
by hand.

DAY TRIPS: `day_trips` is a list of `{name, time, match?, href?}` rendered as a final
legend-only **DAY TRIPS** section — a dash "–" marker (no number = clearly NOT on the map)
and a `(time)` estimate ("Half Day"/"Full Day"). Use it for the article's day-trip / far
nature spots that are too far to plot (reef & Daintree for Cairns, Blue Mountains for
Sydney, Great Ocean Road for Melbourne, Mostar for Sarajevo…). `match` finds the article's
Google-Maps link like a POI does.

CREDIT: the "© OpenStreetMap · getawayguide" line sits in the bottom corner OPPOSITE the key: bottom-left on
both variants (the desktop key hangs top-right and on a big map runs the full height; the phone's zoom buttons
sit bottom-right), bottom-right on the desktop when `extra_css` moves the key to the left (Star Wars Sites).
Until 2026-11-30 it was bottom-right everywhere and the key covered it on Tunis and Yerevan, and the zoom
buttons covered it on every phone map. On the PHONE the credit is no longer in the base at all (2026-12-01): the phone
opens zoomed into the base, so the base's corner was usually off screen and the credit read "enStreetMap" or was
missing on 136 maps. It is a fixed overlay, `<div class="cm-cr">` after `.cm-ov`, pinned bottom-left of the window
(the zoom buttons are bottom-right, the title top-left), styled by the `.cm-cr` rule next to `.cm-ov-hint`.

PHONE OPENING VIEW: nothing that matters may sit under the title overlay's text or be cut by the window's edge when
the phone map opens. `check_map_overlaps.py` reports both (pins cut by the edge are listed but do not fail: outliers
are a pan away). Fix with `mobile.init_w/x/y`. A pin in the base's top-left corner can never leave the overlay (the
base cannot be panned past its edge), so such a map needs a wider phone base: raise `mobile.pad` (keep the opening
view's area by lowering `init_w` in proportion) and rebuild with fresh OSM data (Buenos Aires, Sarajevo, Cappadocia,
Delhi, Ghent, Meteora, Atitlán, Rainbow Beach and Ruta de las Flores, 2026-12-01).

LABELS VS PINS: a district label must not sit under a pin, on desktop OR phone (the phone's pins are 1.6x, so
a label clear on desktop can be under one there; use `district_labels[].mobile`). Move the LABEL, never the pin.
`python tools/check_map_overlaps.py [page ...]` measures both (credit vs key / zoom buttons / title overlay, label
boxes vs pin boxes) on every map page at desktop, tablet and phone widths (2026-11-30).
When moving a label by hand (23 maps on 2026-12-01): a label is wider than its letter count suggests when it has
W/M/O/D in it (DOWNTOWN draws ~11 px per letter on desktop, ARASHIYAMA ~9.3), so estimate per glyph or leave a few px
spare; a `fixed: true` label was put partly on water on purpose (GAMLA STAN, SULTANAHMET, CLOUD 9), so move it the
few px off the pin rather than onto dry land a district away; and on the phone keep it out from under the zoom buttons
and title overlay at the opening view (the checker's `--json` has both rects).
OLDER EMBEDS (2026-12-01, 37 maps): a figure whose labels are plain `<text ... fill="#9DAAA0">` with no `cmdl` class was
built before `district_labels` placement existed, so its labels live only in the page: move them by editing the label's
x/y in the figure (desktop 760-wide svg and phone 660-wide svg separately), never by re-embedding the whole figure. Both
copies of a map (field notes + draft) usually carry the same figure; change them together. The phone's 1.6x pins leave
no room on dense clusters (Cartagena's walled city, Budapest's Buda side, Lucerne's old-town strip between the Musegg
wall and the Reuss): measure the label at its real size (Hanken Grotesk caps draw ~0.9x of the per-glyph estimate) and
let it sit just beside the cluster, on the district's own side of any river, rather than a district away. A label that opens
off screen may be a framing problem, not a label problem: Port Barton's phone opened on empty land west of town
(`init_x` 0.0), so the fix was `init_x` 1.0, not moving MAIN TOWN into the empty land.

LEGEND: long labels wrap to two lines automatically. The whole legend must still fit the
470px map — keep pins + day-trips + headers to **≈24–25 rows**; if it overflows, trim the
least-essential pins. Store `&` (not `&amp;`) in POI names — the tool escapes once.

Render note: the DESKTOP base map is a plain `<img>` (browsers/editors keep it);
MOBILE keeps the base inside the SVG so gestures move base+pins together. HTML editors
can strip the mobile pin overlay — if a page's mobile map shows the base with no pins,
just re-run `--embed` to regenerate it.

**Fixing a map that is already in a draft, from the cloud (2026-12-15):** uploads to R2's web folder are
create-only, so a rebuilt map can't reuse its old file names. Give the config a new slug (`djerba` became
`djerba-v2`), rename `city-maps/<old>.png` to `city-maps/<new>.png` in the page, then run `--embed`: it finds
the new name and replaces the figure in place, with no markers needed. Upload the four new files with
`Drafts/cloud/tools/r2_web_put.py put`.

## Fetching OSM street data

**First choice, on any machine with Python (the Mac, a cloud session):**
`python Drafts/cloud/tools/fetch_osm.py tools/city_maps/<slug>.json`. It takes the box from `--bbox`, fetches
from OpenStreetMap's own API in tiles (Overpass mirrors as a fallback) and writes `cfg["osm"]` in the shape this
tool reads. The PowerShell route below is from the Windows laptop, whose Bash tool had no network.


**Always fetch a bbox that's generously bigger than the frame** so the map stays
filled when you zoom out or nudge `pad`/`center` later (a tight fetch shows blank
land off the edge). Don't eyeball it — the tool computes the right box from the
config (covers BOTH variants at their current pad + margin):

```bash
python tools/city_map.py tools/city_maps/<slug>.json --bbox   # prints S,W,N,E
```

Then fetch (Overpass returns 406 without a real User-Agent and a form body; it
also 429/504s on big/dense boxes — retry with backoff, `-TimeoutSec 300`):

```powershell
$bbox = (& python tools/city_map.py tools/city_maps/<slug>.json --bbox).Trim()  # or paste an S,W,N,E
$q = @"
[out:json][timeout:240];
(
  way["highway"]($bbox);
  way["natural"="water"]($bbox);
  way["waterway"]($bbox);
  way["natural"="coastline"]($bbox);
  way["leisure"~"park|garden"]($bbox);
  way["landuse"="recreation_ground"]($bbox);
  way["natural"="wood"]($bbox);
  relation["natural"="wood"]($bbox);
  way["landuse"="forest"]($bbox);
  relation["landuse"="forest"]($bbox);
  relation["natural"="water"]($bbox);
  way["man_made"="pier"]($bbox);
  relation["man_made"="pier"]($bbox);
);
out geom;
"@
$r = Invoke-WebRequest -Uri "https://overpass-api.de/api/interpreter" -Method Post `
       -Body @{data=$q} -UserAgent "getawayguide-citymap/1.0 (+https://getawayguide.io)"
$r.Content | Out-File -Encoding utf8 .tmp/<slug>_osm.json
```

`out geom;` inlines node coordinates so the tool can project them offline.

Piers (`man_made=pier`) are drawn on the water in a land tone (added 2026-11-01: Ohrid's Old Swimming Court
pin sat in open water because the dock was never fetched). An export made before that date has no piers;
refetch it if the city has docks or jetties that pins sit on.

### When Overpass times out, or you don't need new streets (2026-09-29)

- **Only pins, links or the key changed and the frame did not** (same `--bbox` output): skip OSM
  entirely and re-embed on the published PNGs with `--keep-base`.
- **Dense or busy boxes 504**: fetch in tiles and merge. `tools/fetch_citymap_osm_tiled.ps1 <slug> <N>`
  splits the bbox N×N (2 for a small city, 4 for Bangkok/Tokyo); `python tools/merge_osm_tiles.py <slug>`
  dedupes the tiles into `.tmp/<slug>_osm.json`. Mirrors that answered: overpass-api.de and
  maps.mail.ru; kumi.systems and private.coffee timed out.
- **Check the links after any rebuild**: `python tools/check_map_links.py [slug ...]` flags a key link
  more than 3 km from its pin. The builder no longer reads links out of the map's own previous embed
  (that is how wrong links copied themselves forward); a bare `match` like "mar" can still hit the
  wrong link text in the same section, so give such pins an explicit `href`.

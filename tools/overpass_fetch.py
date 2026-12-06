"""Fetch a city map's OSM extract from Overpass in Python: the macOS/Linux twin of
tools/fetch_citymap_osm.ps1 and of the map editor's PowerShell fetch (Blog Cloud Plan, 2026-11-30).

    python tools/overpass_fetch.py <slug> [S,W,N,E]      -> .tmp/<slug>_osm.json

Without a bbox the config's own generous box is used (city_map.fetch_bbox, as `--bbox` prints it).
The query, the User-Agent, the mirrors and the "a real answer is over 1000 bytes" test are the
PowerShell script's. On the XPS keep using the .ps1 (Python's TLS is broken there); this file is
what the map editor calls on every other OS.
"""
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

UA = "getawayguide-citymap/1.0 (+https://getawayguide.io)"     # the site, never a person
MIRRORS = ["https://overpass-api.de/api/interpreter",
           "https://overpass.kumi.systems/api/interpreter",
           "https://overpass.private.coffee/api/interpreter",
           "https://lz4.overpass-api.de/api/interpreter"]

QUERY = """[out:json][timeout:240];
(
  way["highway"]({bbox});
  way["natural"="water"]({bbox});
  way["waterway"]({bbox});
  way["natural"="coastline"]({bbox});
  way["leisure"~"park|garden"]({bbox});
  way["landuse"="recreation_ground"]({bbox});
  way["natural"="wood"]({bbox});
  relation["natural"="wood"]({bbox});
  way["landuse"="forest"]({bbox});
  relation["landuse"="forest"]({bbox});
  relation["natural"="water"]({bbox});
);
out geom;"""


def fetch(bbox, out, mirrors=MIRRORS, rounds=2, log=print):
    """POST the query to each mirror in turn (then again, with a growing pause) until one answers 200 with a
    real body; write it to `out` as UTF-8 without a BOM. Returns the byte count; raises when all fail."""
    data = urllib.parse.urlencode({"data": QUERY.format(bbox=bbox)}).encode("utf-8")
    delay, errs = 5, []
    for rnd in range(rounds):
        for m in mirrors:
            try:
                rq = urllib.request.Request(m, data=data, headers={"User-Agent": UA}, method="POST")
                with urllib.request.urlopen(rq, timeout=300) as r:
                    body = r.read()
                if r.status == 200 and len(body) > 1000:
                    Path(out).parent.mkdir(parents=True, exist_ok=True)
                    tmp = Path(str(out) + ".part")
                    tmp.write_bytes(body)
                    os.replace(tmp, out)
                    log("mirror: %s" % m)
                    return len(body)
                errs.append("%s: %s bytes" % (m, len(body)))
            except (urllib.error.URLError, OSError) as e:
                errs.append("%s failed: %s" % (m, e))
                log(errs[-1])
        if rnd + 1 < rounds:
            time.sleep(delay)
            delay *= 2
    raise RuntimeError("every Overpass mirror failed: " + "; ".join(errs[-4:]))


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    slug = argv[1]
    if len(argv) > 2:
        bbox = argv[2]
    else:
        import city_map as cm
        bbox = "%.4f,%.4f,%.4f,%.4f" % cm.fetch_bbox(str(ROOT / "tools" / "city_maps" / (slug + ".json")))
    out = ROOT / ".tmp" / (slug + "_osm.json")
    n = fetch(bbox, out)
    print("fetched %s -> %s (%d bytes)" % (bbox, out.relative_to(ROOT).as_posix(), n))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

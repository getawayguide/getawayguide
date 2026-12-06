"""Every embedded city map, measured in a real browser: is the © OpenStreetMap credit covered (by the desktop
key, the phone zoom buttons or the phone title overlay), and does any district label (.cmdl) sit under a pin?

Usage:
  python tools/check_map_overlaps.py                       every page with a city map (live + Drafts, not .Archive)
  python tools/check_map_overlaps.py armenia/yerevan.html  just these pages
  python tools/check_map_overlaps.py --json out.json ...   also keep the raw rects

Pages are read from the photo server (http://127.0.0.1:5003/site/), images and off-site requests blocked (the rects
come from the width/height attributes). Widths: desktop 1280, tablet 768, phone 393 at the opening view AND zoomed
all the way out (where the whole base, and its bottom corners, are on screen). Boxes: the label's text box against
the pin's teardrop box (no margin), so a hit is a real overlap. Takes the shared browser lock
(.tmp/away/browser.lock) and waits while C: has under 8.5 GB free. Built 2026-11-30 (Tunis/Yerevan credit under the
key, labels under pins on Yerevan/Tunis/Star Wars); see tools/city_maps/README.md (CREDIT, LABELS VS PINS)."""
import datetime, json, os, re, shutil, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / ".tmp" / "away" / "browser.lock"
BASE = "http://127.0.0.1:5003/site/"

MEASURE = r"""() => {
  const R = e => { const r = e.getBoundingClientRect(); return {x:r.x, y:r.y, w:r.width, h:r.height}; };
  const out = [];
  document.querySelectorAll('.citymap').forEach(cm => {
    if (cm.offsetParent === null || getComputedStyle(cm).display === 'none') return;
    const base = cm.querySelector('.cmbase'), src = base ? (base.getAttribute('src') || '') : '';
    const m = src.match(/city-maps\/([^"\/]+?)(?:-1x|-mobile)?\.(?:png|webp)/);
    const svg = cm.querySelector('.cmmap svg');
    let credit = null;
    svg && svg.querySelectorAll('text').forEach(t => { if (t.textContent.includes('OpenStreetMap')) credit = R(t); });
    const cc = cm.querySelector('.cm-cr'); if (cc) credit = R(cc);   // the phone credit is a fixed overlay since 2026-12-01
    // district labels: class cmdl, or the older embeds' plain faint text (same fill, no class; 38 maps on 2026-12-01)
    const labels = [...cm.querySelectorAll('.cmmap text.cmdl, .cmmap text[fill="#9DAAA0"]')].map(t => Object.assign({text: t.textContent}, R(t)));
    const pins = [...cm.querySelectorAll('.cmmap .cmpin')].map(g => {
      const p = g.querySelectorAll('path')[1] || g.querySelector('path');
      return Object.assign({i: g.getAttribute('data-i'), name: g.getAttribute('data-name')}, R(p)); });
    const key = cm.querySelector('.cmkey'), zoom = cm.querySelector('.cmzoom'), ov = cm.querySelector('.cm-ov');
    // the overlay's TEXT lines (kicker, title, hint), not its box: a pin beside a short line is not covered
    const ovl = []; ov && ov.querySelectorAll('div').forEach(d => { const rg = document.createRange(); rg.selectNodeContents(d);
      [...rg.getClientRects()].forEach(r => { if (r.width > 1) ovl.push({x: r.x - 2, y: r.y - 2, w: r.width + 4, h: r.height + 4}); }); });
    out.push({slug: m ? m[1] : src, credit, labels, pins, ovl,
              key: key && getComputedStyle(key).display !== 'none' ? R(key) : null,
              zoom: zoom ? R(zoom) : null, ov: ov ? R(ov) : null, view: R(cm.querySelector('.cmmap'))});
  });
  return out; }"""
ZOOMOUT = r"""() => document.querySelectorAll('.citymap.mob .cmzoom').forEach(z => {
  const bs = z.querySelectorAll('button'), out = bs[bs.length - 1];
  for (let k = 0; k < 40 && !out.disabled; k++) out.click(); })"""


def _route(r):
    q = r.request
    sub = False
    try: sub = q.resource_type == "document" and q.frame.parent_frame is not None
    except Exception: pass
    if q.resource_type in ("image", "media", "websocket", "eventsource") or sub or not q.url.startswith(BASE[:22]):
        return r.abort()
    return r.continue_()


def _lock():
    while shutil.disk_usage(ROOT.anchor or "/").free / 1e9 < 8.5:     # the repo's drive (C: on the XPS, / elsewhere)
        print("%s under 8.5 GB free, waiting 120 s" % (ROOT.anchor or "/"), flush=True); time.sleep(120)
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"check_map_overlaps {datetime.datetime.now().isoformat()}".encode()); os.close(fd); return
        except FileExistsError:
            if time.time() - LOCK.stat().st_mtime > 1200: LOCK.unlink(missing_ok=True); continue
            print("browser lock held, waiting 60 s", flush=True); time.sleep(60)


def map_pages():
    out = []
    for p in ROOT.rglob("*.html"):
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith((".tmp/", "archive/", "tools/", "Drafts/_state/")) or "/.Archive/" in rel or rel == "editor.html": continue
        if any(part.startswith(".") for part in p.relative_to(ROOT).parts): continue
        if 'class="citymap-fig"' in p.read_text(encoding="utf-8", errors="replace"): out.append(rel)
    return sorted(out)


def measure(pages):
    from playwright.sync_api import sync_playwright
    res = {}
    _lock()
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            for vw, vh, tag in ((1280, 900, "desktop"), (768, 1024, "tablet"), (393, 852, "phone")):
                ctx = b.new_context(viewport={"width": vw, "height": vh}, is_mobile=tag == "phone", has_touch=tag == "phone")
                ctx.route("**/*", _route); pg = ctx.new_page()
                for p in pages:
                    try:
                        pg.goto(BASE + p.replace(" ", "%20"), wait_until="domcontentloaded", timeout=60000)
                        pg.evaluate("document.fonts.ready"); pg.wait_for_timeout(200)
                        res.setdefault(p, {})[tag] = pg.evaluate(MEASURE)
                        if tag == "phone":
                            pg.evaluate(ZOOMOUT); pg.wait_for_timeout(120)
                            res[p]["phone zoomed out"] = pg.evaluate(MEASURE)
                    except Exception as e:
                        res.setdefault(p, {})[tag] = {"error": str(e)[:200]}
                ctx.close()
            b.close()
    finally:
        LOCK.unlink(missing_ok=True)
    return res


def inter(a, b):
    if not a or not b: return 0.0
    w = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    h = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    return w * h if w > 0 and h > 0 else 0.0


def inside(a, b, tol=0.5):
    return a["x"] >= b["x"] - tol and a["y"] >= b["y"] - tol and a["x"] + a["w"] <= b["x"] + b["w"] + tol and a["y"] + a["h"] <= b["y"] + b["h"] + tol


def report(res):
    credit, labels, errors = {}, {}, []
    for page, tags in res.items():
        for tag, maps in tags.items():
            if isinstance(maps, dict): errors.append(f"{page} [{tag}]: {maps.get('error')}"); continue
            for m in maps:
                c = m["credit"]
                for what, name in (("key", "key"), ("zoom", "zoom buttons"), ("ov", "title overlay")):
                    a = inter(c, m.get(what))
                    if a > 0: credit.setdefault((m["slug"], name), set()).add(f"{tag} {round(a / (c['w'] * c['h']) * 100)}%")
                for lab in m["labels"]:
                    for p in m["pins"]:
                        a = inter(lab, p)
                        if a > 0:
                            k = (m["slug"], lab["text"], p["i"], p["name"])
                            labels.setdefault(k, {})[tag] = max(labels.get(k, {}).get(tag, 0), round(a / (p["w"] * p["h"]) * 100))
    cut, under_ov, clipped = {}, {}, {}
    for page, tags in res.items():
        for tag, maps in tags.items():
            if isinstance(maps, dict): continue
            for m in maps:
                v, c = m.get("view"), m["credit"]
                if v and c and not inside(c, v): cut.setdefault(m["slug"], set()).add(tag)
                if tag != "phone" or not v: continue      # the overlay and the edges matter at the phone's OPENING view
                ovl = m.get("ovl") or ([m["ov"]] if m.get("ov") else [])
                for lab in m["labels"]:
                    if any(inter(lab, r) > 0 for r in ovl): under_ov.setdefault(m["slug"], set()).add(f"label {lab['text']}")
                    if inter(lab, v) > 0 and not inside(lab, v): clipped.setdefault(m["slug"], set()).add(f"label {lab['text']}")
                for p in m["pins"]:
                    if any(inter(p, r) > 0 for r in ovl): under_ov.setdefault(m["slug"], set()).add(f"pin {p['i']} {p['name']}")
                    if inter(p, v) > 0 and not inside(p, v): clipped.setdefault(m["slug"], set()).add(f"pin {p['i']} {p['name']}")
    print(f"CREDIT CUT OFF (not wholly inside the map): {len(cut)}")
    for slug, v in sorted(cut.items()): print(f"  {slug} ({', '.join(sorted(v))})")
    print()
    print(f"UNDER THE PHONE TITLE OVERLAY at the opening view: {len(under_ov)}")
    for slug, v in sorted(under_ov.items()): print(f"  {slug}: {', '.join(sorted(v))}")
    print()
    print(f"CUT BY THE EDGE of the phone's opening view: {len(clipped)}")
    for slug, v in sorted(clipped.items()): print(f"  {slug}: {', '.join(sorted(v))}")
    print()
    print(f"CREDIT COVERED: {len(credit)}")
    for (slug, name), v in sorted(credit.items()): print(f"  {slug}: under the {name} ({', '.join(sorted(v))})")
    print(f"\nLABEL UNDER A PIN: {len(labels)}")
    for (slug, text, i, name), v in sorted(labels.items()):
        print(f"  {slug}: {text} under pin {i} {name} (" + ", ".join(f"{t} {pct}% of the pin" for t, pct in v.items()) + ")")
    for e in errors: print("  ERROR", e)
    # a pin cut by the edge of the opening view is reported but does not fail the check (the phone opens on the
    # main cluster on purpose; outliers are a pan away). A cut LABEL or a credit/overlay problem does.
    return not credit and not labels and not cut and not under_ov and not any(x.startswith("label") for v in clipped.values() for x in v)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    js = None
    if "--json" in args:
        i = args.index("--json"); js = args[i + 1]; del args[i:i + 2]
    pages = args or map_pages()
    print(len(pages), "pages", flush=True)
    res = measure(pages)
    if js: json.dump(res, open(js, "w", encoding="utf-8"))
    sys.exit(0 if report(res) else 1)


if __name__ == "__main__":
    main()

"""The Launch tab's render check: load each page the way a visitor does, at phone, tablet and desktop
width, and report broken images, sideways scroll and script errors. Pages come from the photo
server's /site/ route, so drafts render with their real relative paths.

    python tools/prelaunch_render.py [--site http://127.0.0.1:5003/site/] "Drafts/Upcoming/armenia/gyumri.html" [...]

--site is the server the pages are loaded from: the Launch tab passes its own address, so a server on another port
renders its own tree, not :5003's (stress test 2026-11-15). Without it: $PRELAUNCH_SITE, then $PHOTO_EDITOR_PORT, then :5003.
A page the server does not answer with 200 for is reported as "Did not load" (a 404 page used to measure as clean).

Prints one JSON line: {rel: {width: {"broken": [...], "overflow": px, "wide": "...", "errors": [...]}}}"""
import json
import os
import sys
from urllib.parse import quote

from playwright.async_api import async_playwright

SITE = os.environ.get("PRELAUNCH_SITE") or "http://127.0.0.1:%s/site/" % (os.environ.get("PHOTO_EDITOR_PORT") or "5003")
# at the screen densities people read on; 1440 at 1x is an external monitor, where Kevin saw Armenia's
# photos go soft (2026-09-30) and the 2x/3x passes saw nothing
WIDTHS = [(393, 852, 3), (820, 1180, 2), (1440, 900, 2), (1440, 900, 1)]

# every lazy image loads, then the page is measured; the widest element names the overflow
PROBE = """async () => {
  document.querySelectorAll('img[loading="lazy"]').forEach(i => { i.loading = 'eager'; });
  const imgs = [...document.images];
  await Promise.race([Promise.all(imgs.map(i => i.complete ? 0 : new Promise(r => { i.onload = i.onerror = r; }))),
                      new Promise(r => setTimeout(r, 12000))]);
  const first = imgs.filter(i => i.complete && i.naturalWidth === 0 && (i.currentSrc || i.src) && !/^data:/.test(i.src));
  const again = await Promise.all(first.map(i => new Promise(res => {
    const u = i.currentSrc || i.src, t = new Image(), done = ok => res(ok ? null : u);
    t.onload = () => done(t.naturalWidth > 0); t.onerror = () => done(false); setTimeout(() => done(false), 10000);
    t.src = u + (u.includes('?') ? '&' : '?') + 'retry=' + Date.now();
  })));
  const broken = again.filter(Boolean).map(u => decodeURIComponent(u.split('?')[0].split('/').pop()));
  const W = document.documentElement.clientWidth, over = document.documentElement.scrollWidth - W;
  let wide = '';
  if (over > 1) {
    let best = null;
    for (const e of document.body.querySelectorAll('*')) {
      const r = e.getBoundingClientRect();
      if (r.right > W + 1 && (!best || r.right > best.r)) best = { r: r.right, e };
    }
    if (best) wide = best.e.tagName.toLowerCase() + (best.e.id ? '#' + best.e.id : '') + (best.e.className && typeof best.e.className === 'string' ? '.' + best.e.className.trim().split(/\\s+/).slice(0, 2).join('.') : '');
  }
  // soft: a body photo whose chosen file is narrower than it is drawn (cover draws it at the wider of
  // frame width and frame height x aspect), at this screen's density (Kevin, 2026-09-30: blurry photos)
  const dpr = window.devicePixelRatio || 1, soft = [];
  for (const i of imgs) {
    if (!i.currentSrc || i.closest('section') || i.closest('nav') || !i.complete || !i.naturalWidth) continue;
    const r = i.getBoundingClientRect(); if (r.width < 60) continue;
    const real = await new Promise(res => { const t = new Image(); t.onload = () => res([t.naturalWidth, t.naturalHeight]); t.onerror = () => res(null); t.src = i.currentSrc; });
    if (!real) continue;
    const need = Math.max(r.width, r.height * real[0] / real[1]) * dpr, k = real[0] / need;
    const name = i.alt || decodeURIComponent(i.currentSrc.split('/').pop());
    if (k < 0.85) soft.push(name + ' (' + real[0] + ' px file, drawn ' + Math.round(need) + ')');
    // Chrome halves a photo (a mipmap) and resamples the rest bilinearly, so a file just over 1x or
    // 2x the drawn width is resampled by a fraction of a pixel: the softest result there is, and it
    // shows on a 1x screen (measured: .tmp/tier_sweep.py; the cure is tools/fit_image_tiers.py)
    else if (dpr < 1.5 && Math.abs(real[0] - need) >= 0.01 && (k < 1.3 || (k >= 1.97 && k < 2.3))) soft.push(name + ' (' + real[0] + ' px file drawn ' + Math.round(need) + ': ' + k.toFixed(2) + 'x is resampled soft on a 1x screen)');
  }
  return { broken: [...new Set(broken)], overflow: over > 1 ? over : 0, wide, soft };
}"""


PARALLEL = 3          # pages at once: about 3x faster, and light enough for the photo server beside the editor


def main(rels, site=None):
    import asyncio
    site = (site or SITE).rstrip("/") + "/"
    out, done = {}, [0]

    async def one(b, sem, rel):
        async with sem:
            res = {}
            for w, h, dpr in WIDTHS:
                pg = await b.new_page(viewport={"width": w, "height": h}, device_scale_factor=dpr)
                errs = []
                pg.on("pageerror", lambda e, errs=errs: errs.append(str(e)))
                try:
                    resp = await pg.goto(site + quote(rel), wait_until="load", timeout=60000)
                    status = resp.status if resp is not None else 0
                    if status != 200:
                        # the server's 404 page loads "clean": no broken image, no overflow, no error. It is not the
                        # article, so it is not a pass (stress test 2026-11-15)
                        raise RuntimeError("the server answered %s for this page, not 200" % (status or "nothing"))
                    await pg.wait_for_timeout(800)
                    r = await pg.evaluate(PROBE)
                    r["errors"] = errs
                except Exception as e:
                    r = {"error": str(e).splitlines()[0]}
                res[str(w) + ("@1x" if dpr == 1 else "")] = r
                await pg.close()
            out[rel] = res
            done[0] += 1
            sys.stderr.write("PROGRESS %d/%d %s\n" % (done[0], len(rels), rel))
            sys.stderr.flush()

    async def run():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            sem = asyncio.Semaphore(PARALLEL)
            await asyncio.gather(*(one(b, sem, rel) for rel in rels))
            await b.close()

    asyncio.run(run())
    sys.stdout.write(json.dumps({rel: out[rel] for rel in rels if rel in out}, ensure_ascii=True) + "\n")


if __name__ == "__main__":
    argv, site = sys.argv[1:], None
    if "--site" in argv:
        i = argv.index("--site")
        site = argv[i + 1] if i + 1 < len(argv) else None
        argv = argv[:i] + argv[i + 2:]
    main(argv, site)

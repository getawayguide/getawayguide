"""The editor-side efficiency fixes of 2026-11-21 (editor-perf agent) must not change what the editor does. This opens real
articles (read from disk, never written: the save lands in the page through a stub handle) in the editor as it is now
and, when the reference copy exists, in the editor as it was before the fixes, does the same things in both, and compares:

  E1  the canvas after the open (the article's DOM, the drawn contents box, the outline, the word count)
  E2  a save with no edit (forced), byte for byte
  E3  an edit made through the DOM, then a save, byte for byte
  E4  typing with the keyboard into a paragraph, then a save, byte for byte; and the undo history depth
  E5  Ctrl+Z after the typing: the same canvas in both

    python tools/test_editor_perf_ui.py                 (the photo server on :5003, or PHOTO_EDITOR_PORT=<test port>;
                                                         only GETs reach it: every POST is answered here)
The reference is .tmp/editor_perf/editor.before-perf.html (the editor before the fixes). Without it, the run still checks
that each save is stable (a second save writes the same bytes) and that nothing throws.
"""
import os
import pathlib
import re
import sys

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
PORT = os.environ.get("PHOTO_EDITOR_PORT", "5003")
REF_SRC = ROOT / ".tmp" / "editor_perf" / "editor.before-perf.html"
ARTICLES = ["Drafts/Upcoming/new-zealand/new-zealand-itinerary.html", "greece/thessaloniki.html", "turkiye/antalya.html",
            "armenia/yerevan.html", "armenia/field-notes.html", "el-salvador/top-10-el-salvador.html", "el-salvador/el-tunco.html",
            "north-macedonia/skopje.html"]
ARTICLES = [a for a in ARTICLES if (ROOT / a).is_file()]
checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:500]), flush=True)


OPEN = """async ([rel, text]) => { folderHandle = null; window.__disk = null;
  await window.loadFile({ kind: 'file', name: rel.split('/').pop(),
    getFile: async () => new File([window.__disk == null ? text : window.__disk], rel.split('/').pop(), { type: 'text/html' }),
    createWritable: async () => ({ write: async h => { window.__disk = h; }, close: async () => {} }) }); return true; }"""

CANVAS = r"""() => {
  const ed = document.getElementById('editor');
  const norm = s => s.replace(/blob:[^"')\s]+/g, 'blob:').replace(/data-ed-src-id="[^"]*"/g, '');
  const ol = document.getElementById('outline-list');
  return { ed: norm(ed.innerHTML), toc: (ed.querySelector('.ed-toc') || {}).outerHTML || '', outline: ol ? ol.innerText : '',
           words: (document.getElementById('word-count') || {}).textContent || '' };     // the save status is left out: autosave runs on a clock
}"""

EDIT = """() => { const ps = [...document.querySelectorAll('#editor p')].filter(p => p.textContent.trim().length > 80);
  const p = ps[Math.min(2, ps.length - 1)]; if (!p) return false; p.appendChild(document.createTextNode(' PERFTEST')); setDirty(true); return true; }"""

CARET = """() => { const ps = [...document.querySelectorAll('#editor p')].filter(p => p.textContent.length > 120 && p.firstChild && p.firstChild.nodeType === 3
    && p.firstChild.length > 20 && !p.closest('.fn-legend, [contenteditable="false"], [aria-hidden], [data-ed-ro], figure, .img-caption, li'));
  const p = ps[Math.floor(ps.length / 2)]; if (!p) return false; p.scrollIntoView({ block: 'center' });
  const r = document.createRange(); r.setStart(p.firstChild, Math.min(15, p.firstChild.length)); r.collapse(true);
  const s = getSelection(); s.removeAllRanges(); s.addRange(r); document.getElementById('editor').focus(); return true; }"""

SAVE = "async () => { await saveFile({ force: true }); return window.__disk; }"


def make_ref():
    """the reference editor, beside editor.html so its scripts and sheets resolve the same way; removed at the end"""
    if not REF_SRC.is_file():
        return None
    dst = ROOT / "editor.perf-ref.tmp.html"
    dst.write_bytes(REF_SRC.read_bytes())
    return dst


def session(b, editor_path):
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
    cors = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Access-Control-Allow-Methods": "*"}

    def to_server(route):
        req = route.request
        if req.method == "OPTIONS":
            return route.fulfill(status=204, headers=cors)
        if req.method != "GET":                      # nothing reaches a store: every write is answered here
            return route.fulfill(status=200, json={"ok": True}, headers=cors)
        try:
            route.fulfill(response=route.fetch(url=req.url.replace("127.0.0.1:5003", "127.0.0.1:" + PORT), timeout=60000))
        except Exception:
            try:
                route.abort()
            except Exception:
                pass
    ctx.route(re.compile(r"^http://127\.0\.0\.1:5003/.*"), to_server)
    ctx.route(re.compile(r"^http://(127\.0\.0\.1|localhost):(5002|5004|5009)/.*"), lambda r: r.fulfill(status=200, body="", headers=cors))
    ctx.route(re.compile(r"^https?://(?!127\.0\.0\.1).*"), lambda r: r.abort())
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
    pg.goto(editor_path.as_uri() + "#editor")
    pg.wait_for_timeout(2500)
    return ctx, pg, errs


def run_article(pg, rel):
    text = (ROOT / rel).read_text(encoding="utf-8")
    out = {}
    pg.evaluate(OPEN, [rel, text]); pg.wait_for_timeout(3000)
    out["canvas"] = pg.evaluate(CANVAS)
    out["save0"] = pg.evaluate(SAVE)
    out["save0b"] = pg.evaluate(SAVE)                 # a second save of the same canvas
    pg.evaluate(OPEN, [rel, text]); pg.wait_for_timeout(2500)
    out["edit_ok"] = pg.evaluate(EDIT)
    out["save1"] = pg.evaluate(SAVE)
    pg.evaluate(OPEN, [rel, text]); pg.wait_for_timeout(2500)
    # the spelling walk that starts with every open moves the caret block by block for a few seconds and ends at the
    # first key or click; a click ends it here, so the typing lands where the test put the caret
    pg.evaluate("() => document.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))")
    pg.wait_for_timeout(200)
    out["caret"] = pg.evaluate(CARET)
    pg.wait_for_timeout(300)
    # each burst well under the history's 1.5 s and followed by a pause past its 450 ms coalescing, so the number of
    # undo steps does not depend on how fast the machine types
    pg.keyboard.type("Quick test words", delay=20)
    pg.wait_for_timeout(1200)
    pg.keyboard.press("Enter")
    pg.keyboard.type("A new line.", delay=20)
    pg.wait_for_timeout(1500)
    out["typed_canvas"] = pg.evaluate(CANVAS)
    out["depth"] = pg.evaluate("() => window.__History ? window.__History.depth() : null")
    out["save2"] = pg.evaluate(SAVE)
    pg.keyboard.press("Control+z"); pg.wait_for_timeout(800)
    out["undo_canvas"] = pg.evaluate(CANVAS)
    return out


def main():
    ref = make_ref()
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            res = {}
            for name, path in (("new", ROOT / "editor.html"), ("ref", ref)):
                if path is None:
                    continue
                ctx, pg, errs = session(b, path)
                res[name] = {rel: run_article(pg, rel) for rel in ARTICLES}
                res[name]["_errs"] = errs
                ctx.close()
            b.close()
    finally:
        if ref is not None:
            try:
                ref.unlink()
            except OSError:
                pass
    new = res["new"]
    ok("no page errors in the editor as it is now", not new["_errs"], new["_errs"][:3])
    for rel in ARTICLES:
        n = new[rel]
        ok(f"{rel}: a second save writes the same bytes", n["save0"] == n["save0b"] and n["save0"], len(n["save0"] or ""))
        ok(f"{rel}: the edit and the typing reached the saved file", "PERFTEST" in (n["save1"] or "") and "Quick test words" in (n["save2"] or ""),
           (n["edit_ok"], n["caret"]))
    if "ref" not in res:
        print("(no reference editor: the old-vs-new comparisons were skipped)")
        return
    r = res["ref"]
    ok("(reference) no page errors in the editor as it was", not r["_errs"], r["_errs"][:3])
    for rel in ARTICLES:
        a, b = r[rel], new[rel]
        for k, label in (("canvas", "E1 the canvas after the open"), ("save0", "E2 a save with no edit"), ("save1", "E3 an edit, then a save"),
                         ("save2", "E4 typing, then a save"), ("typed_canvas", "E4 the canvas after typing"), ("depth", "E4 the undo history depth"),
                         ("undo_canvas", "E5 the canvas after Ctrl+Z")):
            same = a[k] == b[k]
            info = ""
            if not same and isinstance(a[k], str) and isinstance(b[k], str):
                i = next((j for j in range(min(len(a[k]), len(b[k]))) if a[k][j] != b[k][j]), min(len(a[k]), len(b[k])))
                info = (i, a[k][max(0, i - 80):i + 80], b[k][max(0, i - 80):i + 80])
            elif not same and isinstance(a[k], dict):
                info = {kk: (str(a[k][kk])[:120], str(b[k][kk])[:120]) for kk in a[k] if a[k][kk] != b[k].get(kk)}
            else:
                info = (str(a[k])[:200], str(b[k])[:200])
            ok(f"{label}, the same as before: {rel}", same, info)


main()
bad = [c for c in checks if not c[1]]
print(f"\n{len(checks) - len(bad)}/{len(checks)} checks passed")
sys.exit(1 if bad else 0)

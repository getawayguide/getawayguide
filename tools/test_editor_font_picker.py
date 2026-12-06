"""The editor's font picker (the ⋯ menu's "Font" list), 2026-11-23. Kevin's reskin list (item 5) had four of its five
options doing nothing: execCommand('fontName') wrote <font>, which cleanArtifacts() unwraps on save. The classes that
replaced it (artifact.css "THE EDITOR'S TYPE CLASSES") still never reached the file, because a direct DOM change fires
no input event: the article never went unsaved, so Ctrl+S wrote nothing and autosave never ran. Each option writes the
class the site draws, never an inline font-family (the save strips that from everything but a caption's own style):

    Body            <span class="t-body">       saved as is
    Body bold       <strong class="t-body">     saved as <b class="t-body">
    Display         <span class="t-display">    saved as is
    Display italic  <i class="t-display">       saved as is (an <em> drew upright and bold: artifact.css "p > em:first-child")
    (the first entry, "Font", is the label and does nothing)

Headless, nothing on disk is written: a page's TEXT is handed to window.loadFile through a stub handle whose save lands
in window.__disk. The photo server is only read from; with PHOTO_EDITOR_PORT set, every request the editor makes to
:5003 goes to that spare server instead.

  P1  the menu holds the five entries; "Font" changes nothing and leaves the article clean
  P2  each of the four options, picked the way a click picks it (mousedown, then change), wraps exactly the selected
      words in its tag and class, draws in its face in the editor, keeps them selected, marks the article unsaved,
      and puts the menu back on "Font"
  P3  one Ctrl+Z takes one option off again
  P4  the save writes the four wrappers as the site expects (strong/em as b/i, the class kept), no <font>, no inline
      font-family; every other line of the file is byte-identical to a save of the same page with no edit
  P5  the saved file, opened as a page on the site, draws each wrapper in its face (Newsreader / Hanken Grotesk,
      italic, bold)
  P6  a selection from one paragraph into the next gets one wrapper per paragraph, no block inside a <span>
  P7  picking a face over text that already has one replaces it, no nesting; picking it again further along joins
  P8  inside a photo caption: the words get the class, the caption's own attributes are saved unchanged
  P9  a selection running over a map figure or the sign-up slot leaves the read-only block untouched
  P10 field notes (.fn-section): an option applies, saves and draws on the site the same way

The first run (2026-11-23) found two faults in the picker, fixed in editor.html: a selection inside one text node
wrapped nothing (fontWrapRuns' inside() test), and Display italic as an <em> drew upright and bold wherever the
paragraph had no element before it. It also corrected three faults in this file: the site check wrote its page three
folders deep, so ../artifact.css missed and every face read as Times; the "only the edited lines changed" checks
counted the old side of each edited line as a stray; P9 looked at the first figure only.

    python tools/test_editor_font_picker.py                          (reads from the photo server on :5003)
    PHOTO_EDITOR_PORT=5031 python tools/test_editor_font_picker.py   (a spare one: PHOTO_EDITOR_PORT=5031 python tools/photo_editor.py)
"""
import difflib
import html as htmlmod
import json
import os
import pathlib
import re
import sys

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "tools"))
from editor_stub_server import photo_api  # noqa: E402
# only read from: PHOTO_EDITOR_PORT's spare, :5003 with EDITOR_STUB_API=0, else the read-only stand-in serving this checkout
# (tools/editor_stub_server.py; 2026-12-06: the push checks timed out on a busy :5003, and the cloud has none)
SPARE = photo_api().base
# 2026-12-06 (launch test 2, M3): every browser context of this suite refuses the laptop's servers (:5002-:5004, :5009,
# :5017) unless a route of its own answered; the last check proves no request reached them (tools/editor_stub_server.py)
from editor_stub_server import laptop_guard  # noqa: E402
GUARD = laptop_guard(SPARE)
LIVE_RE = re.compile(r"^http://127\.0\.0\.1:5003(/.*)$")
OUT = ROOT / ".tmp" / "qa" / "fontpicker"
OUT.mkdir(parents=True, exist_ok=True)
REL = ".tmp/qa/fontpicker/page.html"          # a path no real article has: comments and rounds are stubbed below
GUIDE = (ROOT / "armenia" / "yerevan.html").read_text(encoding="utf-8", newline="")
FN = (ROOT / "el-salvador" / "field-notes.html").read_text(encoding="utf-8", newline="")
SELQ = "#tb-more select[title='Font family']"
OPTS = [("__body__", "span", "t-body", "b-span"), ("__body-bold__", "strong", "t-body", "b"),
        ("__display__", "span", "t-display", "span"), ("__display-italic__", "i", "t-display", "i")]

checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


OPEN = """async ([text, name]) => { folderHandle = null; window.__disk = text; window.__writes = 0; window.__saved = null;
  const bytes = new TextEncoder().encode(text);
  const h = { kind: 'file', name, getFile: async () => new File([bytes], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async d => { window.__disk = d; window.__saved = d; window.__writes++; }, close: async () => {} }) };
  return await window.loadFile(h); }"""

# the prose paragraphs a test may select in: long, outside any read-only block, a first text node of plain words
PARAS = """() => [...document.querySelectorAll('#editor p')].filter(p => !p.closest('[contenteditable=false], figure, .img-caption') &&
  p.firstChild && p.firstChild.nodeType === 3 && /^[A-Za-z][A-Za-z ,.]{50,}/.test(p.firstChild.nodeValue))"""

# select words [a, b) of paragraph i's first text node (snapped to word ends)
SELECT = """([i, a, b]) => { const p = (%s)()[i]; if (!p) return null; const t = p.firstChild, v = t.nodeValue;
  while (a > 0 && v[a - 1] !== ' ') a--; while (b < v.length && /[A-Za-z]/.test(v[b])) b++;
  document.getElementById('editor').focus();
  const r = document.createRange(); r.setStart(t, a); r.setEnd(t, b); const s = getSelection(); s.removeAllRanges(); s.addRange(r);
  return v.slice(a, b); }""" % PARAS

FOUND = """([t, tag, cls]) => { const el = [...document.querySelectorAll('#editor .' + cls)].find(x => x.textContent === t);
  if (!el) return null; const cs = getComputedStyle(el), s = getSelection();
  return { tag: el.tagName.toLowerCase(), cls: el.className, attrs: el.attributes.length, ff: cs.fontFamily, fs: cs.fontStyle, fw: cs.fontWeight,
    selected: s.toString() === t, inner: el.innerHTML, nested: el.querySelectorAll('.t-body, .t-display').length,
    outerFont: !!(el.parentElement && el.parentElement.closest('#editor .t-body, #editor .t-display')),
    dirty: isDirty, menu: document.querySelector("%s").value }; }""" % SELQ


def new_page(b):
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
    pg.on("dialog", lambda d: d.dismiss())
    H = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}

    def handler(route):
        req = route.request
        u = req.url
        if req.method == "OPTIONS":
            return route.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Access-Control-Allow-Methods": "*"})
        if req.resource_type == "image" and "/site/" in u:
            return route.fulfill(status=200, body=b"", headers={"Content-Type": "image/png", "Access-Control-Allow-Origin": "*"})
        if "/comments/" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps({"threads": []}), headers=H)
        if "/review/for" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps({"changes": [], "comments": {"threads": []}, "comments_key": "fontpicker__page",
                                                              "decided": [], "decisions": {}, "slug": None}), headers=H)
        if req.method == "POST":
            return route.fulfill(status=200, body='{"ok":true,"queued":[],"threads":[],"decisions":{},"kept":[],"warn":[],"why":[]}', headers=H)
        m = LIVE_RE.match(u)
        if m:
            return route.continue_(url=SPARE + m.group(1))
        return route.fallback()
    pg.route(re.compile(r"^http://127\.0\.0\.1:(5003|%s)/.*" % SPARE.rsplit(":", 1)[1]), handler)
    pg.goto(SPARE + "/browser", wait_until="domcontentloaded")
    pg.wait_for_timeout(1500)
    return ctx, pg, errs


def open_text(pg, text, name):
    pg.evaluate("r => { window.review.state.relOverride = r; }", REL)
    pg.evaluate(OPEN, [text, name])
    pg.wait_for_timeout(4000)
    pg.evaluate("() => { try { _spellWalkToken++; } catch (e) {} }")
    pg.evaluate("setDirty(false)")


def pick(pg, value):
    """the way a click picks: the menu opens, mousedown on the list saves the selection, then the change"""
    if not pg.evaluate("document.getElementById('tb-more').classList.contains('open')"):
        pg.click("#tb-more-btn")
    pg.dispatch_event(SELQ, "mousedown")
    pg.select_option(SELQ, value)
    pg.wait_for_timeout(250)
    pg.evaluate("document.getElementById('tb-more').classList.remove('open')")


def save(pg, dirty=False):
    if dirty:
        pg.evaluate("setDirty(true)")
    pg.evaluate("window.__saved = null")
    pg.evaluate("window.saveFile()")
    pg.wait_for_timeout(1500)
    return pg.evaluate("window.__saved")


def changed_lines(a, b):
    nl = "\r\n" if "\r\n" in a else "\n"
    return [l for l in difflib.unified_diff(a.split(nl), (b or "").split(nl), lineterm="", n=0) if l[:1] in "+-" and l[:3] not in ("+++", "---")]


WRAP = re.compile(r'<(span|b|i) class="t-(?:display|body)">(.*?)</\1>')


def only_wrapped(diff):
    """the lines a diff changes, past the ones explained by a font wrapper: each removed line must come back as an
    added line that is the same text with t-display / t-body wrappers in it"""
    bare = {WRAP.sub(r"\2", l[1:]) for l in diff if l[:1] == "+"}
    return [l for l in diff if (l[:1] == "-" and l[1:] not in bare) or (l[:1] == "+" and "t-display" not in l and "t-body" not in l)]


def site_fonts(b, text, probes):
    """write the saved text to .tmp/qa/fontpicker/page.html and read each probe's computed font on the site"""
    # one folder deep, like armenia/yerevan.html and el-salvador/field-notes.html, so the page's ../artifact.css resolves:
    # the file sits in the suites' scratch folder (the only part of .tmp/ that /site/ serves to a test, 2026-11-30) and a
    # <base> one folder under /site/ resolves its relative paths as if it were a live article
    f = ROOT / ".tmp" / "qa" / "fontpicker" / "site.html"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(re.sub(r"(<head[^>]*>)", r'\1<base href="/site/fontpicker-depth/">', text, count=1), encoding="utf-8", newline="")
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()
    pg.route(re.compile(r".*google-analytics.*|.*googletagmanager.*"), lambda r: r.abort())
    pg.goto(SPARE + "/site/.tmp/qa/fontpicker/site.html", wait_until="load")
    pg.wait_for_timeout(800)
    res = pg.evaluate("""ps => ps.map(([sel, t]) => { const el = [...document.querySelectorAll(sel)].find(x => x.textContent === t);
      if (!el) return null; const cs = getComputedStyle(el); return { ff: cs.fontFamily, fs: cs.fontStyle, fw: cs.fontWeight }; })""", probes)
    ctx.close()
    return res


def esc(t):
    return htmlmod.escape(t, quote=False)


with sync_playwright() as p:
    b = p.chromium.launch()
    ctx, pg, errs = new_page(b)
    ok("the editor loads without a script error", not errs, errs[:2])

    # ---- the baseline: the guide opened and saved with no edit ----
    open_text(pg, GUIDE, "yerevan.html")
    base = save(pg, dirty=True)
    ok("baseline: a dirty save with no edit is written", bool(base))

    # ---- P1 the menu ----
    open_text(pg, GUIDE, "yerevan.html")
    opts = pg.evaluate("[...document.querySelectorAll(\"%s option\")].map(o => [o.value, o.textContent.trim()])" % SELQ)
    # + "Default font" last, which takes the picker's font off (Fable's stress test 2026-11-23, O10; tools/test_editor_bugs_1125.py)
    ok("P1 the menu holds Font + the four faces + Default font", [o[0] for o in opts] == ["", "__body__", "__body-bold__", "__display__", "__display-italic__", "__default__"], opts)
    before = pg.evaluate("document.getElementById('editor').innerHTML")
    pg.evaluate(SELECT, [0, 5, 30])
    pick(pg, "__body__")                   # a real option first, so the menu's value really changes back to ""
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(300)
    pg.evaluate("setDirty(false)")
    pg.evaluate(SELECT, [0, 5, 30])
    pg.evaluate("applyFontFamily(document.querySelector(\"%s\"), '')" % SELQ)
    pg.wait_for_timeout(200)
    after = pg.evaluate("document.getElementById('editor').innerHTML")
    ok("P1 \"Font\" changes nothing and leaves the article clean", not pg.evaluate("isDirty") and before == after)

    # ---- P2 each option ----
    picked = []
    for i, (val, tag, cls, _k) in enumerate(OPTS):
        pg.evaluate("setDirty(false)")
        t = pg.evaluate(SELECT, [i + 1, 10, 34])
        pick(pg, val)
        st = pg.evaluate(FOUND, [t, tag, cls])
        picked.append((val, tag, cls, t))
        ok(f"P2 {val}: the words are wrapped in <{tag} class=\"{cls}\">", st and st["tag"] == tag and st["cls"] == cls and st["attrs"] == 1
           and st["inner"] == esc(t), (t, st))
        face = "Newsreader" if cls == "t-display" else "Hanken Grotesk"
        ok(f"P2 {val}: drawn in {face} in the editor", st and face in st["ff"].split(",")[0], st and st["ff"])
        if val == "__display-italic__":
            ok("P2 display italic: italic", st and st["fs"] == "italic", st)
        if val == "__body-bold__":
            ok("P2 body bold: bold", st and int(st["fw"]) >= 600, st)
        ok(f"P2 {val}: the words stay selected, the article is unsaved, the menu shows Font again",
           st and st["selected"] and st["dirty"] and st["menu"] == "", st)

    # ---- P3 one Ctrl+Z takes one option off ----
    pg.evaluate("setDirty(false)")
    t = pg.evaluate(SELECT, [5, 10, 30])
    pick(pg, "__display__")
    had = pg.evaluate(FOUND, [t, "span", "t-display"])
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(300)
    gone = pg.evaluate(FOUND, [t, "span", "t-display"])
    still = all(pg.evaluate(FOUND, [tt, tag, cls]) for _v, tag, cls, tt in picked)
    ok("P3 one Ctrl+Z takes the last option off, the earlier four stay", had and not gone and still, (bool(had), gone, still))

    # ---- P4 the save ----
    out = save(pg)
    ok("P4 the font change alone is written by a save (Ctrl+S with the article unsaved)", bool(out))
    out = out or ""
    for val, tag, cls, t in picked:
        stag = {"strong": "b", "em": "i"}.get(tag, tag)
        ok(f"P4 {val} is saved as <{stag} class=\"{cls}\">", f'<{stag} class="{cls}">{esc(t)}</{stag}>' in out, t)
    ok("P4 no <font> and no inline font-family is written by the picker", "<font" not in out.lower()
       and not re.search(r'<(?:span|b|i)\b[^>]*style="[^"]*font-family', out[out.find('<div class="article-body"'):]))
    diff = changed_lines(base, out)
    words = [t for *_x, t in picked]
    stray = [l for l in diff if not any(esc(w) in l for w in words)]
    ok("P4 every other line is byte-identical to a save with no edit", not stray and len(diff) == 2 * len(picked), stray[:4] or diff[:8])

    # ---- P5 the site draws each wrapper in its face ----
    probes = [(f'.article-body {({"strong": "b", "em": "i"}.get(tag, tag))}.{cls}', t) for _v, tag, cls, t in picked]
    fonts = site_fonts(b, out, probes)
    for (val, tag, cls, t), f in zip(picked, fonts):
        face = "Newsreader" if cls == "t-display" else "Hanken Grotesk"
        extra = (f and f["fs"] == "italic") if tag in ("em", "i") else (f and int(f["fw"]) >= 600) if tag == "strong" else True
        ok(f"P5 on the site {val} draws in {face}", f and face in f["ff"].split(",")[0] and extra, f)

    # ---- P6 across two paragraphs ----
    open_text(pg, GUIDE, "yerevan.html")
    pp = pg.evaluate("""() => { const ps = (%s)(); for (let i = 0; i < ps.length - 1; i++) {
        let n = ps[i].nextElementSibling; if (n === ps[i + 1]) { window.__fpA = ps[i]; window.__fpB = ps[i + 1];
          const t1 = ps[i].lastChild, t2 = ps[i + 1].firstChild; if (t1.nodeType !== 3 || t1.nodeValue.length < 20) continue;
          document.getElementById('editor').focus();
          const r = document.createRange(); r.setStart(t1, t1.nodeValue.length - 12); r.setEnd(t2, 15);
          getSelection().removeAllRanges(); getSelection().addRange(r); return [t1.nodeValue.slice(-12), t2.nodeValue.slice(0, 15)]; } }
        return null; }""" % PARAS)
    if not pp:
        ok("P6 found two adjacent prose paragraphs", False)
    else:
        pick(pg, "__display__")
        sh = pg.evaluate("""() => { const a = window.__fpA, b = window.__fpB;
          const w = x => [...x.querySelectorAll('.t-display')].map(s => [s.tagName, s.textContent]);
          return { a: a && w(a), b: b && w(b), blockInSpan: document.querySelectorAll('#editor span p, #editor span li, #editor span div, #editor em p').length,
                   aNext: a && a.nextElementSibling === b, aParent: a && a.parentElement === b.parentElement }; }""")
        ok("P6 one wrapper at the end of the first paragraph, one at the start of the next",
           sh["a"] == [["SPAN", pp[0]]] and sh["b"] == [["SPAN", pp[1]]], (pp, sh))
        ok("P6 the paragraphs stay two siblings, no block inside a wrapper", sh["aNext"] and sh["aParent"] and sh["blockInSpan"] == 0, sh)

    # ---- P7 a face over a face; picking it again further along ----
    t = pg.evaluate(SELECT, [3, 10, 40])
    pick(pg, "__body__")
    # select the wrapper's own words again
    pg.evaluate("""t => { const el = [...document.querySelectorAll('#editor .t-body')].find(x => x.textContent === t);
      const r = document.createRange(); r.selectNodeContents(el); getSelection().removeAllRanges(); getSelection().addRange(r); }""", t)
    pick(pg, "__display__")
    st = pg.evaluate(FOUND, [t, "span", "t-display"])
    nb = pg.evaluate("t => [...document.querySelectorAll('#editor .t-body')].filter(x => x.textContent === t).length", t)
    ok("P7 Display over Body replaces it: one <span class=\"t-display\">, no t-body left, no nesting",
       st and st["nested"] == 0 and not st["outerFont"] and nb == 0, (st, nb))
    # extend: the words right after it, picked Display again, join the same span
    ext = pg.evaluate("""t => { const el = [...document.querySelectorAll('#editor .t-display')].find(x => x.textContent === t);
      const n = el.nextSibling; if (!n || n.nodeType !== 3) return null; let e = n.nodeValue.indexOf(' ', 2); if (e < 0) e = n.nodeValue.length;
      const r = document.createRange(); r.setStart(n, 0); r.setEnd(n, e); getSelection().removeAllRanges(); getSelection().addRange(r); return t + n.nodeValue.slice(0, e); }""", t)
    pick(pg, "__display__")
    st2 = pg.evaluate(FOUND, [ext, "span", "t-display"])
    ok("P7 picking Display on the words right after joins them to the same span", ext and st2 and st2["nested"] == 0, (ext, st2))

    # ---- P8 inside a caption ----
    cap = pg.evaluate("""() => { const c = [...document.querySelectorAll('#editor .img-caption')].find(c => c.firstChild && c.firstChild.nodeType === 3 && c.firstChild.nodeValue.length > 12);
      if (!c) return null; window.__fpCap = c; const t = c.firstChild; let e = t.nodeValue.indexOf(' ', 6); if (e < 0) e = t.nodeValue.length;
      document.getElementById('editor').focus(); const r = document.createRange(); r.setStart(t, 0); r.setEnd(t, e);
      getSelection().removeAllRanges(); getSelection().addRange(r); return t.nodeValue.slice(0, e); }""")
    cap_open = re.search(r'<div class="img-caption"[^>]*>' + re.escape(esc(cap or "@@")), GUIDE)
    pick(pg, "__display-italic__")
    cst = pg.evaluate("""() => { const c = window.__fpCap; const e = c && c.querySelector('i.t-display');
      return e ? { t: e.textContent, ff: getComputedStyle(e).fontFamily } : null; }""")
    ok("P8 in a caption the words get <i class=\"t-display\"> and draw in Newsreader", cst and cst["t"] == cap and "Newsreader" in cst["ff"], cst)

    # ---- P9 over a read-only block ----
    ro = pg.evaluate("""() => { const sides = blk => {
        let pv = blk.previousElementSibling; while (pv && pv.tagName !== 'P') pv = pv.previousElementSibling;
        let nx = blk.nextElementSibling; while (nx && nx.tagName !== 'P') nx = nx.nextElementSibling;
        return pv && nx && pv.lastChild && nx.firstChild && pv.lastChild.nodeType === 3 && nx.firstChild.nodeType === 3 ? [pv.lastChild, nx.firstChild] : null; };
      const blk = [...document.querySelectorAll('#editor figure, #editor .gg-su')].find(sides);
      if (!blk) return null;
      const [t1, t2] = sides(blk);
      window.__fpRo = blk; window.__roHtml = blk.innerHTML;
      document.getElementById('editor').focus(); const r = document.createRange(); r.setStart(t1, Math.max(0, t1.nodeValue.length - 8)); r.setEnd(t2, 6);
      getSelection().removeAllRanges(); getSelection().addRange(r); return blk.tagName + '.' + blk.className; }""")
    if not ro:
        ok("P9 found a read-only block between two paragraphs", False)
    else:
        pick(pg, "__body__")
        same = pg.evaluate("() => { const b = window.__fpRo; return b.innerHTML === window.__roHtml && !b.querySelector('.t-body'); }")
        ok(f"P9 a selection over {ro} leaves the block untouched", same)

    out2 = save(pg)
    ok("P6-P9 the save is written", bool(out2))
    out2 = out2 or ""
    ok("P6 saved: no <p> inside a <span>", not re.search(r'<span class="t-display">[^<]*<p', out2))
    ok("P7 saved: one span, no t-body inside", f'<span class="t-display">{esc(ext or "@@")}</span>' in out2, ext)
    if cap_open:
        ok("P8 saved: the caption keeps its own attributes, the words in <i class=\"t-display\">",
           (cap_open.group(0).replace(esc(cap), f'<i class="t-display">{esc(cap)}</i>')) in out2, cap_open.group(0))
    ok("P8-P9 the rest of the file only changes on the edited lines", not only_wrapped(changed_lines(base, out2)), only_wrapped(changed_lines(base, out2))[:4])

    # ---- P10 field notes ----
    open_text(pg, FN, "field-notes.html")
    fbase = save(pg, dirty=True)
    open_text(pg, FN, "field-notes.html")
    tf = pg.evaluate("""() => { const p = [...document.querySelectorAll('#editor .fn-section li, #editor .fn-section p')].find(x => !x.closest('[contenteditable=false]')
        && x.firstChild && x.firstChild.nodeType === 3 && /^[A-Za-z][A-Za-z ,.]{30,}/.test(x.firstChild.nodeValue));
      if (!p) return null; const t = p.firstChild; let e = t.nodeValue.indexOf(' ', 12); document.getElementById('editor').focus();
      const r = document.createRange(); r.setStart(t, 0); r.setEnd(t, e); getSelection().removeAllRanges(); getSelection().addRange(r); return t.nodeValue.slice(0, e); }""")
    pick(pg, "__display__")
    fst = pg.evaluate(FOUND, [tf or "@@", "span", "t-display"])
    ok("P10 field notes: Display wraps the words and draws in Newsreader", fst and "Newsreader" in fst["ff"].split(",")[0] and fst["dirty"], (tf, fst))
    fout = save(pg) or ""
    ok("P10 field notes: saved as <span class=\"t-display\">, nothing else changed",
       f'<span class="t-display">{esc(tf or "@@")}</span>' in fout and not only_wrapped(changed_lines(fbase, fout)),
       [l for l in changed_lines(fbase, fout)][:4])
    ff = site_fonts(b, fout, [(".fn-section span.t-display", tf)])
    ok("P10 field notes: on the site it draws in Newsreader", ff and ff[0] and "Newsreader" in ff[0]["ff"].split(",")[0], ff)

    pg.screenshot(path=str(OUT / "editor-fontpicker-1440.png"))
    ok("no page errors through the checks", not errs, errs[:3])
    ctx.close()
    ok(*GUARD.check())
    b.close()

bad = [c for c in checks if not c[1]]
print("\n%d checks, %d failed" % (len(checks), len(bad)))
sys.exit(1 if bad else 0)

"""The email sign-up's slot in the editor (2026-11-21; feedback_new_blocks_in_editor: every new page element ships with
its editor block). The file holds an empty <div class="gg-su" data-su="guide"></div> after the "Last updated" line
(tools/newsletter_signup.py); signup.js fills it on the site once Kevin pastes his Kit form's URL. The editor draws it
from signup.js's own markup as ONE read-only block and saves the file's own line back.

Headless, nothing on disk is written: the live Yerevan guide's TEXT is handed to window.loadFile through a stub handle
whose save lands in window.__disk. The photo server is only read from (/browser, /site/*); with PHOTO_EDITOR_PORT set,
every request the editor makes to :5003 (its API is fixed there) goes to that spare server instead.

  S1  it is drawn: the label (hidden on the site until the Kit URL), the guide block from signup.js, the form as an inert
      <div>, the cover as a background (no <img>, no <form> in the article); the slot is contenteditable=false +
      data-ed-ro, paired with its source line; the article opens clean
  S2  it cannot be typed into: a click selects it whole (toolbar), typing / Enter change nothing; a caret forced inside
      types nothing
  S3  Delete at the end of the paragraph above it (twice) and Backspace from the block below leave it alone
  S4  Delete with it selected asks ("email sign-up"); Cancel keeps it, OK removes it, Ctrl+Z restores it
  S5  Move: click-to-place puts it before the paragraph above; the saved file has the slot line byte-identical there
  S6  a dirty save with no edit: the slot line comes back byte-identical, and the whole file is exactly what the same
      save gives for the page WITHOUT the slot, plus that one line (the slot changes nothing else)
  S7  a review round changing the paragraph beside it anchors, is accepted and saved; a comment beside it anchors
  S8  switched ON (signup.js served with a dummy Kit URL): the editor still shows only its drawing (labeled live),
      signup.js does not fill the slot itself, and the save is still byte-identical
  S9  screenshots at 1440 (.tmp/qa/signup/)

    python tools/test_editor_signup_block.py                          (reads from the photo server on :5003)
    PHOTO_EDITOR_PORT=5023 python tools/test_editor_signup_block.py   (a spare one: PHOTO_EDITOR_PORT=5023 python tools/photo_editor.py)
"""
import difflib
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
REL = ".tmp/qa/signup/page.html"           # a path no real article has: comments and rounds are stubbed below
OUT = ROOT / ".tmp" / "qa" / "signup"
OUT.mkdir(parents=True, exist_ok=True)
PAGE = ROOT / "armenia" / "yerevan.html"
TEXT = PAGE.read_text(encoding="utf-8", newline="")          # read only; every save lands in window.__disk
NL = "\r\n" if "\r\n" in TEXT else "\n"
LINE = next(l for l in TEXT.split(NL) if '<div class="gg-su"' in l)
SRC = LINE.strip()
assert SRC == '<div class="gg-su" data-su="guide"></div>', SRC
TEXT_NOSLOT = TEXT.replace(LINE + NL, "", 1)
SIGNUP_JS = (ROOT / "signup.js").read_text(encoding="utf-8")
SIGNUP_ON = re.sub(r"^var KIT_FORM_ACTION = '[^']*';", "var KIT_FORM_ACTION = 'https://example.invalid/forms/0/subscriptions';",
                   SIGNUP_JS, count=1, flags=re.M)
assert SIGNUP_ON != SIGNUP_JS

checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


OPEN = """async ([text, name]) => { folderHandle = null; window.__disk = text; window.__writes = 0; window.__saved = null;
  const bytes = new TextEncoder().encode(text);
  const h = { kind: 'file', name, getFile: async () => new File([bytes], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async d => { window.__disk = d; window.__saved = d; window.__writes++; }, close: async () => {} }) };
  return await window.loadFile(h); }"""
BARE = """() => { const c = document.querySelector('#editor .gg-su'); if (!c) return null; const k = c.cloneNode(true);
  k.querySelectorAll('[data-chrome]').forEach(x => x.remove()); ['contenteditable', 'data-ed-ro', 'data-ed-src-id'].forEach(a => k.removeAttribute(a)); return k.outerHTML; }"""
STATE = """() => { const c = document.querySelector('#editor .gg-su'); if (!c) return { n: 0 }; const ed = c.querySelector(':scope > .gg-su-ed');
  const cs = x => getComputedStyle(x); const cov = ed && ed.querySelector('.su-cover');
  return { n: document.querySelectorAll('#editor .gg-su').length, ce: c.getAttribute('contenteditable'), ro: c.getAttribute('data-ed-ro'),
    srcId: c.getAttribute('data-ed-src-id'), drawn: !!ed, chrome: ed && ed.getAttribute('data-chrome'),
    tag: ed ? (ed.querySelector('.su-ed-tag') || {}).textContent : null, off: ed ? ed.classList.contains('su-ed-off') : null,
    head: ed ? (ed.querySelector('.su-h') || {}).textContent : null, aside: ed ? !!ed.querySelector('aside.gg-signup--guide') : false,
    forms: document.querySelectorAll('#editor form').length, imgs: c.querySelectorAll('img').length,
    cover: cov ? cs(cov).backgroundImage : null, coverH: cov ? Math.round(cov.getBoundingClientRect().height) : 0,
    inputs: ed ? [...ed.querySelectorAll('input')].map(i => [i.readOnly, i.tabIndex]) : [],
    inert: ed ? cs(ed).pointerEvents : null, h: Math.round(c.getBoundingClientRect().height),
    filledBySite: !!c.querySelector(':scope > .gg-signup'), pad: ed && ed.querySelector('.gg-signup') ? cs(ed.querySelector('.gg-signup')).paddingLeft : null,
    tagBottom: ed ? Math.round(ed.querySelector('.su-ed-tag').getBoundingClientRect().bottom) : 0, blockTop: ed && ed.querySelector('.gg-signup') ? Math.round(ed.querySelector('.gg-signup').getBoundingClientRect().top) : 0, dirty: typeof isDirty !== 'undefined' ? isDirty : null,
    loaded: !!window.ggSignup, on: window.ggSignup ? window.ggSignup.on : null }; }"""


def new_page(b, threads=None, review=None, images=False, signup_on=False):
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
    dialogs = {"accept": False, "seen": []}

    def on_dialog(d):
        dialogs["seen"].append(d.message)
        d.accept() if dialogs["accept"] else d.dismiss()
    pg.on("dialog", on_dialog)
    H = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}

    def handler(route):
        req = route.request
        u = req.url
        if req.method == "OPTIONS":
            return route.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Access-Control-Allow-Methods": "*"})
        if "/site/signup.js" in u:
            return route.fulfill(status=200, body=SIGNUP_ON if signup_on else SIGNUP_JS, headers={"Content-Type": "application/javascript", "Access-Control-Allow-Origin": "*"})
        if req.resource_type == "image" and "/site/" in u and not images:
            return route.fulfill(status=200, body=b"", headers={"Content-Type": "image/png", "Access-Control-Allow-Origin": "*"})
        if "/comments/" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps({"threads": threads or []}), headers=H)
        if "/review/for" in u and req.method == "GET":
            r = {"changes": [], "comments": {"threads": threads or []}, "comments_key": "signup__page", "decided": [], "decisions": {}, "slug": None}
            if review:
                r.update(review)
            return route.fulfill(status=200, body=json.dumps(r), headers=H)
        if req.method == "POST":
            return route.fulfill(status=200, body='{"ok":true,"queued":[],"threads":[],"decisions":{},"kept":[],"warn":[],"why":[]}', headers=H)
        m = LIVE_RE.match(u)
        if m:                                   # the editor's fixed :5003 -> the spare server
            return route.continue_(url=SPARE + m.group(1))
        return route.fallback()                 # the laptop guard next
    pg.route(re.compile(r"^http://127\.0\.0\.1:(5003|%s)/.*" % SPARE.rsplit(":", 1)[1]), handler)
    pg.goto(SPARE + "/browser", wait_until="domcontentloaded")
    pg.wait_for_timeout(1500)
    return ctx, pg, errs, dialogs


def open_text(pg, text=TEXT, wait=4000):
    pg.evaluate("r => { window.review.state.relOverride = r; }", REL)
    pg.evaluate(OPEN, [text, "yerevan.html"])
    pg.wait_for_timeout(wait)
    pg.evaluate("() => { try { _spellWalkToken++; } catch (e) {} }")


def save(pg, dirty=True, force=False, wait=1500):
    if dirty:
        pg.evaluate("setDirty(true)")
    pg.evaluate("window.saveFile(%s)" % ("{ force: true }" if force else ""))
    pg.wait_for_timeout(wait)
    return pg.evaluate("window.__saved")


DATE_LINE = re.compile(r'dateModified|modified_time|Last updated|datePublished|"lastmod"|class="hero-date|Oct \d+, 2026|Nov \d+, 2026', re.I)


def diffs(a, b):
    d = [l for l in difflib.unified_diff(a.split(NL), (b or "").split(NL), lineterm="", n=0) if l[:1] in "+-" and l[:3] not in ("+++", "---")]
    return [l for l in d if not DATE_LINE.search(l)]


def click_block(pg):
    box = pg.evaluate("() => { const c = document.querySelector('#editor .gg-su'); c.scrollIntoView({ block: 'center' }); const r = c.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }")
    pg.mouse.click(box[0], box[1])
    pg.wait_for_timeout(300)
    return pg.evaluate("() => ({ sel: !!window.__roSelected(), tb: document.getElementById('ro-toolbar').style.display !== 'none', whole: (() => { const s = getSelection(); if (!s.rangeCount || s.isCollapsed) return false; return s.getRangeAt(0).intersectsNode(document.querySelector('#editor .gg-su')); })() })")


LAST_P = """(where) => { const c = document.querySelector('#editor .gg-su'); let p = c.previousElementSibling;
  while (p && !p.matches('p')) p = p.previousElementSibling;
  const w = document.createTreeWalker(p, NodeFilter.SHOW_TEXT); let t, first = null, last = null; while ((t = w.nextNode())) if (t.nodeValue.trim()) { if (!first) first = t; last = t; }
  const r = document.createRange(); if (where === 'end') r.setStart(last, last.nodeValue.length); else r.setStart(first, 0); r.collapse(true);
  document.getElementById('editor').focus(); const s = getSelection(); s.removeAllRanges(); s.addRange(r); return p.textContent.length; }"""


# --------------------------------------------------------------------------------------------- the checks
def t_S1(pg):
    open_text(pg)
    st = pg.evaluate(STATE)
    ok("S1 signup.js loads in the editor from the photo server, switched OFF", st["loaded"] and st["on"] is False, st)
    ok("S1 the slot is drawn as the guide block, labeled hidden on the site", st["n"] == 1 and st["drawn"] and st["chrome"] == "signup" and st["aside"] and st["off"]
       and "hidden on the site" in (st["tag"] or "") and "Get the next guide by email" == st["head"], st)
    ok("S1 no <form> and no <img> in the article: inert inputs, the cover (if any) a background", st["forms"] == 0 and st["imgs"] == 0 and all(r and t == -1 for r, t in st["inputs"]), st)
    ok("S1 read-only (contenteditable=false, data-ed-ro), paired with its source line, inert to the pointer, not filled by signup.js",
       st["ce"] == "false" and st["ro"] == "1" and st["srcId"] is not None and st["inert"] == "none" and not st["filledBySite"], st)
    ok("S1 it has height in the editor (visible) and the article opens clean", st["h"] > 150 and st["dirty"] is False, st)
    ok("S1 drawn with the site's spacing (40px left padding) and the label above the block, not over it", st["pad"] == "40px" and st["tagBottom"] <= st["blockTop"], st)
    ok("S1 the block as the file would get it is exactly the file's line", pg.evaluate(BARE) == SRC, pg.evaluate(BARE))


def t_S2(pg):
    r = click_block(pg)
    ok("S2 a click selects the block whole and shows its toolbar", r["sel"] and r["tb"] and r["whole"], r)
    ok("S2 the toolbar names it \"Email sign-up\"", pg.evaluate("document.getElementById('ro-name').textContent") == "Email sign-up", pg.evaluate("document.getElementById('ro-name').textContent"))
    pg.keyboard.type("ZZ"); pg.wait_for_timeout(120)
    pg.keyboard.press("Enter"); pg.wait_for_timeout(120)
    pg.keyboard.type("q"); pg.wait_for_timeout(200)
    st = pg.evaluate(STATE)
    ok("S2 typing and Enter with it selected change nothing", st["n"] == 1 and pg.evaluate(BARE) == SRC and not pg.evaluate("document.getElementById('editor').textContent.includes('ZZ')"), st)
    pg.evaluate("() => { const t = document.querySelector('#editor .gg-su .su-p').firstChild; const r = document.createRange(); r.setStart(t, 3); r.collapse(true); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }")
    pg.keyboard.type("YY"); pg.wait_for_timeout(200)
    ok("S2 a caret forced inside the drawing types nothing", pg.evaluate(BARE) == SRC and not pg.evaluate("document.getElementById('editor').textContent.includes('YY')"))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(100)


def t_S3(pg):
    n0 = pg.evaluate(LAST_P, "end")
    pg.keyboard.press("Delete"); pg.keyboard.press("Delete"); pg.wait_for_timeout(200)
    st = pg.evaluate(STATE)
    ok("S3 Delete at the end of the last paragraph above (twice) leaves the block alone", st["n"] == 1 and pg.evaluate(BARE) == SRC, st)
    # the footnote line right above the slot: a caret at its end, Delete twice. On a fresh copy: the Deletes above can
    # merge the footnote line into the paragraph (the editor's own behavior with that line, the slot or not)
    open_text(pg)
    pg.evaluate("() => { const u = document.querySelector('#editor .gg-updated'); if (!u) return; const t = u.lastChild; const r = document.createRange(); r.setStart(t, t.nodeValue.length); r.collapse(true); document.getElementById('editor').focus(); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }")
    pg.keyboard.press("Delete"); pg.keyboard.press("Delete"); pg.wait_for_timeout(200)
    st = pg.evaluate(STATE)
    ok("S3 Delete at the end of the footnote line right above leaves it alone", st["n"] == 1 and pg.evaluate(BARE) == SRC and pg.evaluate("!!document.querySelector('#editor .gg-updated')"), st)
    # Backspace with the caret right after the block (start of what follows)
    pg.evaluate("() => { const c = document.querySelector('#editor .gg-su'); const r = document.createRange(); r.setStartAfter(c); r.collapse(true); document.getElementById('editor').focus(); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }")
    pg.keyboard.press("Backspace"); pg.wait_for_timeout(150)
    pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
    ok("S3 Backspace from right after it does not take it without asking", pg.evaluate(STATE)["n"] == 1 and pg.evaluate("!!document.querySelector('#editor section.xm')"))


def t_S4(pg, dialogs):
    click_block(pg)
    dialogs["seen"].clear(); dialogs["accept"] = False
    pg.keyboard.press("Delete"); pg.wait_for_timeout(300)
    ok("S4 Delete with it selected asks first (naming the email sign-up); Cancel keeps it", len(dialogs["seen"]) == 1 and "email sign-up" in dialogs["seen"][0] and pg.evaluate(STATE)["n"] == 1, dialogs["seen"])
    click_block(pg)
    dialogs["seen"].clear(); dialogs["accept"] = True
    pg.keyboard.press("Delete"); pg.wait_for_timeout(300)
    ok("S4 OK removes it and the article is unsaved", len(dialogs["seen"]) == 1 and pg.evaluate(STATE)["n"] == 0 and pg.evaluate("isDirty"), dialogs["seen"])
    pg.keyboard.press("Control+z"); pg.wait_for_timeout(400)
    st = pg.evaluate(STATE)
    ok("S4 Ctrl+Z puts it back, drawn", st["n"] == 1 and st["drawn"] and pg.evaluate(BARE) == SRC, st)
    dialogs["accept"] = False
    click_block(pg); dialogs["seen"].clear()
    pg.click("#ro-remove"); pg.wait_for_timeout(300)
    ok("S4 the toolbar's Remove asks too (cancelled here)", len(dialogs["seen"]) == 1 and pg.evaluate(STATE)["n"] == 1, dialogs["seen"])


def t_S5(pg):
    open_text(pg)
    r = click_block(pg)
    assert r["sel"], r
    mv = pg.evaluate("() => { const b = document.getElementById('ro-move'); const r = b.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }")
    pg.mouse.click(mv[0], mv[1]); pg.wait_for_timeout(250)
    tgt = pg.evaluate("() => { let p = document.querySelector('#editor .gg-su').previousElementSibling; while (p && !p.matches('p')) p = p.previousElementSibling; const r = p.getBoundingClientRect(); p.scrollIntoView({block:'center'}); const q = p.getBoundingClientRect(); return [q.x + q.width / 2, q.y + Math.min(8, q.height / 4)]; }")
    pg.mouse.click(tgt[0], tgt[1]); pg.wait_for_timeout(400)
    pos = pg.evaluate("() => { const c = document.querySelector('#editor .gg-su'); return { n: document.querySelectorAll('#editor .gg-su').length, nextIsP: !!(c.nextElementSibling && c.nextElementSibling.matches('p')), style: c.getAttribute('style'), drawn: !!c.querySelector(':scope > .gg-su-ed'), dirty: isDirty }; }")
    ok("S5 click-to-place moves it above the paragraph, drawn, no style attribute left", pos["n"] == 1 and pos["nextIsP"] and pos["style"] is None and pos["drawn"] and pos["dirty"], pos)
    out = save(pg, dirty=False)
    ok("S5 the saved file holds the slot line byte-identical, once, before the paragraph",
       out and out.count(SRC) == 1 and out.index(SRC) < out.index("scary Russian dude") and (NL + "  " + SRC + NL) in out, (out or "")[:0])
    ok("S5 no editor residue", out and not re.search(r'gg-su-ed|su-ed-tag|data-chrome|contenteditable|data-ed-|gg-signup|127\.0\.0\.1', out),
       re.findall(r'.{40}(?:gg-su-ed|data-chrome|contenteditable|data-ed-|gg-signup).{40}', out or "")[:3])


def t_S6(pg, base_save):
    open_text(pg)
    n0 = pg.evaluate("window.__writes")
    pg.evaluate("window.saveFile()"); pg.wait_for_timeout(700)
    ok("S6 Ctrl+S with nothing dirty writes nothing", pg.evaluate("window.__writes") == n0)
    out = save(pg)
    ok("S6 a dirty save gives the slot line back byte-identical (indent, line ending)", out and (LINE + NL) in out and out.count(SRC) == 1)
    rest = diffs(base_save, out.replace(LINE + NL, "", 1) if out else out)
    if rest:
        (OUT / "diff-rest.txt").write_text("\n".join(rest), encoding="utf-8")
    ok("S6 the save is exactly the slot-less page's save plus the slot line (the slot changes nothing else)", out and not rest, rest[:6])
    ok("S6 no residue", out and not re.search(r'gg-su-ed|data-chrome|contenteditable|data-ed-|gg-signup', out))


def t_S7(b):
    find, repl = "in the middle of the night!", "in the middle of the night, too!"
    assert TEXT.count(find) == 1
    review = {"slug": "yerevan", "changes": [{"id": "q1", "kind": "grammar", "find": find, "replace": repl, "why": "test"}]}
    threads = [{"id": "cmX", "author": "Kevin", "text": "beside the sign-up", "created": "2026-11-21T00:00:00Z", "resolved": False, "replies": [],
                "anchor": {"quote": "scary Russian dude", "before": "woke up with a ", "after": " standing over me"}}]
    ctx, pg, errs, dialogs = new_page(b, threads=threads, review=review)
    open_text(pg, wait=6000)
    st = pg.evaluate("() => { const s = window.review.state; return { ids: s.changes.map(c => c.id), hidden: s.hidden, mark: !!document.querySelector('#editor [data-id=\"q1\"]'), cm: !!document.querySelector('#editor mark.cm[data-cm=\"cmX\"]'), block: document.querySelectorAll('#editor .gg-su').length, drawn: !!document.querySelector('#editor .gg-su > .gg-su-ed') }; }")
    ok("S7 the round's change beside the block is marked and the comment beside it anchors", st["ids"] == ["q1"] and not st["hidden"] and st["mark"] and st["cm"] and st["block"] == 1 and st["drawn"], st)
    pg.evaluate("window.review.decide('q1', true)"); pg.wait_for_timeout(300)
    out = save(pg, force=True, wait=2500)
    ok("S7 accepted and saved: new text in, the slot line byte-identical beside it, no marks or residue",
       out and repl in out and find not in out and (LINE + NL) in out and not re.search(r'class="rl|gg-su-ed|data-chrome|contenteditable|data-ed-|data-cm=', out),
       re.findall(r'.{30}(?:class="rl|gg-su-ed|data-chrome|contenteditable|data-ed-|data-cm=).{30}', out or "")[:3])
    ok("S7 no page errors", not errs, errs[:3])
    ctx.close()


def t_S8(b):
    ctx, pg, errs, dialogs = new_page(b, signup_on=True)
    open_text(pg)
    st = pg.evaluate(STATE)
    ok("S8 switched ON: labeled live, only the editor's drawing (signup.js did not fill the slot), no <form>",
       st["on"] is True and st["drawn"] and not st["off"] and "live on the site" in (st["tag"] or "") and not st["filledBySite"] and st["forms"] == 0, st)
    out = save(pg)
    ok("S8 switched ON: the save still gives the slot line back byte-identical, no residue",
       out and (LINE + NL) in out and not re.search(r'gg-su-ed|gg-signup|data-chrome|example\.invalid', out))
    ok("S8 no page errors", not errs, errs[:3])
    ctx.close()


def t_S9(b):
    ctx, pg, errs, dialogs = new_page(b, images=True)
    open_text(pg, wait=5000)
    pg.evaluate("() => document.querySelector('#editor .gg-su').scrollIntoView({ block: 'center' })")
    pg.wait_for_timeout(700)
    pg.screenshot(path=str(OUT / "editor-signup-1440.png"))
    click_block(pg); pg.wait_for_timeout(300)
    pg.screenshot(path=str(OUT / "editor-signup-selected-1440.png"))
    ok("S9 screenshots written", (OUT / "editor-signup-1440.png").exists())
    ctx.close()


ONLY = sys.argv[1:]
want = lambda name: not ONLY or any(name.endswith(o) for o in ONLY)
with sync_playwright() as p:
    b = p.chromium.launch()
    # the baseline: the same page with no slot, opened and saved the same way
    ctx, pg, errs, dialogs = new_page(b)
    ok("the editor loads without a script error", not errs, errs[:2])
    base_save = None
    if want("t_S6"):
        open_text(pg, TEXT_NOSLOT)
        base_save = save(pg)
    for fn in (t_S1, t_S2, t_S3, t_S4, t_S5):
        if want(fn.__name__):
            try:
                fn(pg, dialogs) if fn is t_S4 else fn(pg)
            except Exception as e:
                ok(fn.__name__ + " ran", False, repr(e)[:400])
    if want("t_S6"):
        try:
            t_S6(pg, base_save)
        except Exception as e:
            ok("t_S6 ran", False, repr(e)[:400])
    ok("no page errors through the editor checks", not errs, errs[:3])
    ctx.close()
    for fn in (t_S7, t_S8, t_S9):
        if want(fn.__name__):
            try:
                fn(b)
            except Exception as e:
                ok(fn.__name__ + " ran", False, repr(e)[:400])
    ok(*GUARD.check())
    b.close()
bad = [c for c in checks if not c[1]]
print("\n%d checks, %d failed" % (len(checks), len(bad)))
sys.exit(1 if bad else 0)

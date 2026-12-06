"""Regression checks for the editor fixes of the 2026-11-15 Fable stress test. Headless; nothing on disk is written:
every article is a small synthetic page handed to window.loadFile through a stub handle whose save lands in
window.__disk, the review round and the comments store are stubs, and every POST to the photo server is answered here.

  M1  the merge of last resort (photo_editor._merge_blocks): an article the editor reformats on its first save merges
      cleanly with an outside edit to another passage; the same passage is still a clash; white-space-only outside
      changes are ignored; the result keeps the editor's formatting
  M2  /api/merge3 keeps the file's line ends (CRLF, LF, the dominant one of a mixed file)          [needs the new server]
  R6  /queue.js and /social.js are served from the server root                                     [needs the new server]
  F3  Find / Replace All never reaches into a route map, a guide card, the Explore More block or a decorative span
  J4  a jump to a change whose first mark is hidden (the Final view) scrolls to the change
  A5  Accept all and Reject all are one undo step each
  C7  Ctrl+A selects the article's own text (never a caret in a decorative span); a key typed with the caret in an
      aria-hidden span lands after it, and the save keeps the span empty
  D8  a comment draft's buttons stay clickable above the "not found in the open text" footer
  N1  under 700 px the sidebar starts hidden, and the review sheet still opens there

    python tools/test_stress_1115.py [M1 F3 ...]      (needs the photo server on :5003; PHOTO_EDITOR_PORT for another)

M2 and R6 test the SERVER's code. While :5003 still runs the code from before the fix they are reported as SKIP, not
as failures: the Editor Suite shortcut loads the new code.
"""
import json
import os
import pathlib
import re
import sys
import urllib.request

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
API = "http://127.0.0.1:" + os.environ.get("PHOTO_EDITOR_PORT", "5003")
REL = ".tmp/qa/test1115/page.html"           # a path no real article has
SLUG, KEY = "zz-test-1115", "test1115__page"
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Access-Control-Allow-Methods": "*"}
checks, skipped = [], []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


# ----------------------------------------------------------------------------- fixtures
def sentence(i):
    return ("Paragraph %02d talks about the harbor and the old town at some length, so that the page is tall enough "
            "to scroll and every paragraph has its own words: marker%02d sits here." % (i, i))


def page(body):
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>T</title>\n'
            '<link rel="stylesheet" href="../../../styles.css">\n</head>\n'
            '<body><main><div class="article-body" style="max-width:825px">\n' + body + '\n</div></main>\n</body></html>\n')


PROSE = "\n".join("  <p>%s</p>" % sentence(i) for i in range(1, 61))
LONG = page('  <h2 class="article-h2" id="s1">One section</h2>\n' + PROSE)
CHANGES = [{"id": "g%02d" % i, "kind": "grammar", "section": "One section", "find": "marker%02d sits" % i, "replace": "marker%02d stands" % i, "count": 1, "note": "synthetic"}
           for i in (3, 9, 22, 35, 48, 57)]
CHANGES.append({"id": "g99", "kind": "grammar", "section": "One section", "find": "this phrase is nowhere in the page zz", "replace": "x", "count": 1, "note": "not found"})

BLOCKS = page(
    '  <div class="fn-legend">\n    <div><b><span class="fn-dot" aria-hidden="true"></span>Bullets and Map pins</b>Tap a place name by the harbor.</div>\n  </div>\n'
    '  <h2 class="article-h2" id="s1">The harbor</h2>\n'
    '  <p>The harbor is where the day starts, and the Harbor cafe opens first.</p>\n'
    '  <figure class="itinerary-map" data-map="zz"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><text x="1" y="5">harbor stop</text></svg><figcaption>Route past the harbor</figcaption></figure>\n'
    '  <p>Walk from the harbor to the old town.</p>\n'
    '  <a class="gb-card" href="harbor-guide.html"><span class="gb-t">Read the harbor guide</span></a><!-- /gb-card -->\n'
    '  <ul>\n    <li>A bullet about the harbor wall.</li>\n  </ul>\n'
    '  <section class="xm measure"><h2>Explore more</h2><a class="xm-card" href="a.html"><span class="dot"></span>A night at the harbor</a></section><!-- /explore-more -->\n'
    '  <p>The last word on the harbor.</p>')

OPEN = """async ([text, name]) => { folderHandle = null; window.__disk = text; window.__saved = null;
  const h = { kind: 'file', name, getFile: async () => new File([new TextEncoder().encode(window.__disk)], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async d => { window.__disk = d; window.__saved = d; }, close: async () => {} }) };
  return await window.loadFile(h); }"""


def new_page(b, changes=None, width=1500, height=1000):
    ctx = b.new_context(viewport={"width": width, "height": height})
    ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
    pg.on("dialog", lambda d: d.accept())
    fx = {"slug": SLUG if changes else None, "comments_key": KEY, "comments": {"threads": []}, "changes": changes or [], "decisions": {}, "decided": []}

    def handler(route):
        req, u = route.request, route.request.url
        if req.method == "OPTIONS":
            return route.fulfill(status=204, headers=CORS)
        if req.resource_type == "image" and "/site/" in u:
            return route.fulfill(status=200, body=b"", headers={"Content-Type": "image/png", **CORS})
        if "/review/for" in u:
            return route.fulfill(status=200, json=fx, headers=CORS)
        if "/comments/" in u and req.method == "GET":
            return route.fulfill(status=200, json={"threads": []}, headers=CORS)
        if req.method == "POST":                     # no write of the page ever reaches a server
            return route.fulfill(status=200, json={"ok": True, "queued": [], "threads": [], "decisions": {}, "kept": [], "warn": [], "why": []}, headers=CORS)
        return route.continue_()
    pg.route(re.compile(r"^http://127\.0\.0\.1:5003/.*"), handler)
    if API != "http://127.0.0.1:5003":
        pg.route(re.compile("^" + re.escape(API) + r"/(?!browser|review\.js|fonts|assets|launch\.js|social\.js|queue\.js|Images).*"), handler)
    pg.goto(API + "/browser", wait_until="domcontentloaded")
    pg.wait_for_timeout(1200)
    return ctx, pg, errs


def open_text(pg, text, wait=2500):
    pg.evaluate("r => { window.review.state.relOverride = r; }", REL)
    pg.evaluate(OPEN, [text, "page.html"])
    pg.wait_for_timeout(wait)
    pg.evaluate("() => { try { _spellWalkToken++; } catch (e) {} }")


def save(pg, wait=900):
    pg.evaluate("setDirty(true)")
    pg.evaluate("saveFile()")
    pg.wait_for_timeout(wait)
    return pg.evaluate("window.__saved")


IDS = "[...new Set([...document.querySelectorAll('#editor [data-id]')].map(m => m.dataset.id))].sort()"
TEXT = "document.getElementById('editor').textContent.replace(/\\s+/g, ' ')"


# ----------------------------------------------------------------------------- M1: the block merge, straight from the source
def merge_fns():
    src = (ROOT / "tools" / "photo_editor.py").read_text(encoding="utf-8")
    a, z = src.index("# ---- the merge of last resort"), src.index('@app.route("/api/merge3"')
    ns = {"re": re}
    exec(src[a:z], ns)
    return ns


def reformat(t):
    """roughly what a first save does to a page the editor has never saved: every line re-indented, a bullet's text on
    its own line, blank lines gone"""
    out = []
    for l in t.split("\n"):
        s = l.strip()
        if not s:
            continue
        m = re.match(r"^(<li[^>]*>)(.+)(</li>)$", s)
        out += ["      " + m.group(1), "        " + m.group(2), "      " + m.group(3)] if m else ["       " + s]
    return "\n".join(out) + "\n"


def t_M1():
    ns = merge_fns()
    mb = ns["_merge_blocks"]
    base = page('  <h2 class="article-h2" id="s1">One section</h2>\n' + PROSE + "\n\n  <ul>\n    <li>One bullet about the wall.</li>\n    <li>Another bullet.</li>\n  </ul>")
    sq = lambda t: re.sub(r"\s+", "", t)
    ed = lambda t, i, w: t.replace("marker%02d sits" % i, "marker%02d %s sits" % (i, w))
    mine = ed(reformat(base), 5, "EDITOR")
    units = ns["_merge_units"](mine)
    ok("M1 cutting a file into blocks loses nothing", "".join(u.text for u in units) == mine and len(units) > 60, len(units))
    m = mb(mine, base, ed(base, 40, "OUTSIDE"))
    ok("M1 reformatted by the editor + an outside edit far away merge cleanly, both edits in", m is not None and sq(m) == sq(ed(mine, 40, "OUTSIDE")), None if m is None else len(m))
    ok("M1 the merged file keeps the editor's formatting (only the one line differs)", m is not None and [a for a, b in zip(m.split("\n"), mine.split("\n")) if a != b] == [l for l in m.split("\n") if "OUTSIDE" in l]
       and len(m.split("\n")) == len(mine.split("\n")), None)
    m = mb(mine, base, ed(base, 6, "OUTSIDE"))
    ok("M1 the paragraph right after the editor's edit merges too", m is not None and "OUTSIDE" in m and "EDITOR" in m)
    ok("M1 both sides edit the SAME paragraph: a clash", mb(mine, base, ed(base, 5, "OUTSIDE")) is None)
    ok("M1 the outside change removed the paragraph the editor edited: a clash", mb(mine, base, base.replace("  <p>%s</p>\n" % sentence(5), "")) is None)
    added = base.replace("  <p>%s</p>" % sentence(40), "  <p>A NEW OUTSIDE PARAGRAPH.</p>\n  <p>%s</p>" % sentence(40))
    m = mb(mine, base, added)
    ok("M1 a paragraph added outside, far away: in once, nothing else changed", m is not None and m.count("A NEW OUTSIDE PARAGRAPH.") == 1 and sq(m).replace(sq("<p>A NEW OUTSIDE PARAGRAPH.</p>"), "") == sq(mine))
    ok("M1 the same edit on both sides is no clash", (mb(ed(reformat(base), 5, "SAME"), base, ed(base, 5, "SAME")) or "").count("SAME") == 1)
    ok("M1 an outside change of white space only: the editor's copy stands", mb(mine, base, "\n".join(" " + l for l in base.split("\n"))) == mine)
    m = mb(mine, base, base.replace("<title>T</title>", "<title>T OUTSIDE</title>"))
    ok("M1 an outside change in the head + an editor edit in the body merge", m is not None and "T OUTSIDE" in m and "EDITOR" in m)
    m = mb(mine, base, base.replace("<li>Another bullet.</li>", "<li>Another OUTSIDE bullet.</li>"))
    ok("M1 an outside edit to a bullet the editor re-wrapped merges", m is not None and "Another OUTSIDE bullet." in m and "EDITOR" in m)


# ----------------------------------------------------------------------------- M2 / R6: the server
def server_new():
    try:
        req = urllib.request.Request(API + "/api/merge3", data=json.dumps({"base": "a\n", "mine": "a\n", "theirs": "a\n"}).encode(), headers={"Content-Type": "application/json"})
        return "how" in json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8"))
    except Exception:
        return False


def merge3(base, mine, theirs):
    req = urllib.request.Request(API + "/api/merge3", data=json.dumps({"base": base, "mine": mine, "theirs": theirs}).encode("utf-8"), headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=60).read().decode("utf-8"))


def t_M2():
    if not server_new():
        skipped.append("M2"); print("SKIP M2: the photo server on %s still runs the code from before the fix (re-click the Editor Suite)" % API); return
    crlf = lambda t: t.replace("\n", "\r\n")
    bare = lambda t: len(re.findall(r"(?<!\r)\n", t))
    ed = lambda t, i, w: t.replace("marker%02d sits" % i, "marker%02d %s sits" % (i, w))
    r = merge3(crlf(LONG), crlf(ed(LONG, 5, "EDITOR")), crlf(ed(LONG, 40, "OUTSIDE")))
    ok("M2 a CRLF file stays CRLF through a merge", r["conflicts"] == 0 and bare(r["merged"]) == 0 and r["merged"].count("\r\n") == crlf(LONG).count("\r\n"), (r["conflicts"], bare(r.get("merged") or "")))
    r = merge3(crlf(LONG), crlf(ed(reformat(LONG), 5, "EDITOR")), crlf(ed(LONG, 40, "OUTSIDE")))
    ok("M2 ... also when the merge is by blocks", r["conflicts"] == 0 and r.get("how") == "blocks" and bare(r["merged"]) == 0, (r["conflicts"], r.get("how")))
    r = merge3(LONG, ed(LONG, 5, "EDITOR"), ed(LONG, 40, "OUTSIDE"))
    ok("M2 an LF file stays LF", r["conflicts"] == 0 and "\r" not in r["merged"])
    ls = LONG.split("\n"); k = len(ls) * 3 // 4
    mixed = "\r\n".join(ls[:k]) + "\r\n" + "\n".join(ls[k:])
    r = merge3(mixed, ed(mixed, 5, "EDITOR"), ed(mixed, 40, "OUTSIDE"))
    ok("M2 a mixed file gets the line end it has more of", r["conflicts"] == 0 and bare(r["merged"]) == 0)
    r = merge3(crlf(LONG), ed(LONG, 5, "EDITOR"), crlf(ed(LONG, 40, "OUTSIDE")))
    ok("M2 the line ends of the file on disk win over the editor's copy", r["conflicts"] == 0 and bare(r["merged"]) == 0)


def t_R6():
    if not server_new():
        skipped.append("R6"); print("SKIP R6: the photo server on %s still runs the code from before the fix (re-click the Editor Suite)" % API); return
    for name in ("queue.js", "social.js", "review.js", "launch.js"):
        try:
            r = urllib.request.urlopen(API + "/" + name, timeout=30)
            good = r.status == 200 and "javascript" in (r.headers.get("Content-Type") or "") and r.read() == (ROOT / name).read_bytes()
        except Exception as e:
            good = False
        ok("R6 /%s is served from the server root" % name, good)


# ----------------------------------------------------------------------------- the browser checks
def t_F3(b):
    ctx, pg, errs = new_page(b)
    open_text(pg, BLOCKS)
    first = save(pg)
    RO = "[...document.querySelectorAll('#editor figure.itinerary-map, #editor a.gb-card, #editor section.xm, #editor .fn-dot')].map(e => e.textContent).join('|')"
    ro0 = pg.evaluate(RO)
    pg.keyboard.press("Control+h"); pg.wait_for_timeout(300)
    pg.fill("#find-q", "harbor"); pg.wait_for_timeout(400)
    label = pg.evaluate("document.getElementById('find-count').textContent")
    inside = pg.evaluate("document.querySelectorAll('#editor figure mark.find-hit, #editor a.gb-card mark.find-hit, #editor section.xm mark.find-hit, #editor [aria-hidden] mark.find-hit').length")
    ok("F3 Find counts the prose hits only (7 of the 11 on the page)", label == "1/7" and inside == 0, (label, inside))
    pg.fill("#find-r", "port"); pg.click("#find-repall"); pg.wait_for_timeout(400)
    ok("F3 Replace All leaves the map, the guide card and the Explore More block as they were", pg.evaluate(RO) == ro0, pg.evaluate(RO))
    prose = pg.evaluate("[...document.querySelectorAll('#editor > p, #editor li, #editor h2.article-h2, #editor .fn-legend')].map(e => e.textContent).join(' ')")
    ok("F3 ... and replaces every hit in the prose, keeping the case", "harbor" not in prose.lower() and "The port is where" in prose and "the Port cafe" in prose, prose[:300])
    out = save(pg) or ""
    keep = [l for l in (first or "").split("\n") if re.search(r"itinerary-map|gb-card|explore-more|fn-dot", l) and "fn-legend" not in l]
    ok("F3 the saved file has the tool blocks byte for byte", len(keep) >= 3 and all(l in out.split("\n") or "Tap a place" in l for l in keep), [l[:120] for l in keep if l not in out.split("\n")])
    pg.keyboard.press("Control+z"); pg.wait_for_timeout(500)
    ok("F3 one Ctrl+Z takes Replace All back", pg.evaluate("document.getElementById('editor').textContent.toLowerCase().split('harbor').length - 1") >= 11)
    ok("F3 no page errors", not errs, errs[:3])
    ctx.close()


def t_J4(b):
    ctx, pg, errs = new_page(b, CHANGES)
    open_text(pg, LONG, wait=3500)
    pg.evaluate("review.toggle(true)"); pg.wait_for_timeout(600)
    ok("J4 (setup) the round's changes are marked", pg.evaluate(IDS) == ["g03", "g09", "g22", "g35", "g48", "g57"], pg.evaluate(IDS))
    VIS = """id => { const sc = document.querySelector('.editor-scroll').getBoundingClientRect(); const ms = [...document.querySelectorAll('#editor [data-id="' + id + '"]')];
      const first = ms[0].getBoundingClientRect(); const seen = ms.map(m => m.getBoundingClientRect()).filter(r => r.width || r.height);
      return { firstHidden: !(first.width || first.height), onScreen: seen.some(r => r.top >= sc.top && r.bottom <= sc.bottom) }; }"""
    pg.evaluate("() => { review.state.clean = true; document.getElementById('editor').classList.add('rl-final'); }")
    res = []
    for cid, top in (("g57", 0), ("g03", 99999), ("g35", 0)):
        pg.evaluate("t => { document.querySelector('.editor-scroll').scrollTop = t; }", top); pg.wait_for_timeout(200)
        pg.evaluate("id => review.jump(id)", cid); pg.wait_for_timeout(450)
        res.append((cid, pg.evaluate(VIS, cid)))
    ok("J4 (setup) in the Final view a change's first mark is hidden", all(r[1]["firstHidden"] for r in res), res)
    ok("J4 the jump still brings the change on screen", all(r[1]["onScreen"] for r in res), res)
    pg.evaluate("() => { review.state.clean = false; document.getElementById('editor').classList.remove('rl-final'); }")
    pg.evaluate("document.querySelector('.editor-scroll').scrollTop = 0"); pg.wait_for_timeout(200)
    pg.evaluate("review.jump('g57')"); pg.wait_for_timeout(450)
    ok("J4 the ordinary jump still works", pg.evaluate(VIS, "g57")["onScreen"])
    ok("J4 no page errors", not errs, errs[:3])
    ctx.close()


def t_A5(b):
    ctx, pg, errs = new_page(b, CHANGES)
    open_text(pg, LONG, wait=3500)
    pg.evaluate("review.toggle(true)"); pg.wait_for_timeout(600)
    for which, btn in (("Accept all", "rv-all-yes"), ("Reject all", "rv-all-no")):
        before, text0 = pg.evaluate(IDS), pg.evaluate(TEXT)
        pg.evaluate("document.getElementById('%s').click()" % btn); pg.wait_for_timeout(900)
        ok("A5 %s decides every marked change" % which, len(before) == 6 and pg.evaluate(IDS) == [], (before, pg.evaluate(IDS)))
        pg.evaluate("document.getElementById('editor').focus()"); pg.keyboard.press("Control+z"); pg.wait_for_timeout(900)
        ok("A5 one Ctrl+Z takes %s back as a whole" % which, pg.evaluate(IDS) == before and pg.evaluate(TEXT) == text0, pg.evaluate(IDS))
        pg.keyboard.press("Control+y"); pg.wait_for_timeout(800)
        ok("A5 one Ctrl+Y does %s again" % which, pg.evaluate(IDS) == [], pg.evaluate(IDS))
        pg.keyboard.press("Control+z"); pg.wait_for_timeout(800)
        ok("A5 ... and Ctrl+Z restores the marks again (%s)" % which, pg.evaluate(IDS) == before)
    ok("A5 no page errors", not errs, errs[:3])
    ctx.close()


def t_C7(b):
    ctx, pg, errs = new_page(b)
    open_text(pg, BLOCKS)
    first = save(pg)
    pg.evaluate("document.getElementById('editor').focus()"); pg.keyboard.press("Control+a"); pg.wait_for_timeout(250)
    s = pg.evaluate("""() => { const s = getSelection(); const el = n => n.nodeType === 1 ? n : n.parentElement;
      return { collapsed: s.isCollapsed, startDeco: !!el(s.getRangeAt(0).startContainer).closest('[aria-hidden]'), start: s.getRangeAt(0).startContainer.textContent.slice(0, 20), end: s.getRangeAt(0).endContainer.textContent.slice(-40), len: s.toString().length }; }""")
    ok("C7 Ctrl+A selects the article's text, from its first word to its last", not s["collapsed"] and not s["startDeco"] and s["start"].startswith("Bullets and Map pins") and s["end"].endswith("The last word on the harbor.") and s["len"] > 200, s)
    pg.keyboard.type("x"); pg.wait_for_timeout(300)
    ok("C7 typing over that selection is refused (it holds read-only blocks) and nothing lands in the dot", pg.evaluate("document.querySelector('#editor .fn-dot').textContent") == "" and "The last word on the harbor." in pg.evaluate(TEXT))
    pg.evaluate("() => { const d = document.querySelector('#editor .fn-dot'); const r = document.createRange(); r.setStart(d, 0); r.collapse(true); document.getElementById('editor').focus(); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }")
    pg.keyboard.type("Qz"); pg.wait_for_timeout(300)
    ok("C7 with the caret in the decorative dot a typed word lands after the dot", pg.evaluate("document.querySelector('#editor .fn-dot').textContent") == "" and pg.evaluate("document.querySelector('#editor .fn-legend b').textContent") == "QzBullets and Map pins",
       pg.evaluate("document.querySelector('#editor .fn-legend').innerHTML"))
    pg.keyboard.press("Control+z"); pg.wait_for_timeout(700)
    pg.keyboard.press("Control+z"); pg.wait_for_timeout(500)
    out = save(pg) or ""
    ok("C7 the save keeps the dot empty", '<span class="fn-dot" aria-hidden="true"></span>' in out and out.count("fn-dot") == 1, re.findall(r"<span class=\"fn-dot\"[^>]*>[^<]*", out))
    ok("C7 no page errors", not errs, errs[:3])
    ctx.close()


def t_D8(b):
    ctx, pg, errs = new_page(b, CHANGES)
    open_text(pg, LONG, wait=3500)
    pg.evaluate("review.toggle(true)"); pg.wait_for_timeout(600)
    foot = pg.evaluate("(document.querySelector('#rv-canvas > .rv-note') || {}).textContent || ''")
    ok("D8 (setup) the not-found footer shows in the margin", "not found" in foot, foot)
    pg.evaluate("""() => { const p = document.querySelectorAll('#editor p')[30]; p.scrollIntoView({ block: 'center' }); const t = document.createTreeWalker(p, NodeFilter.SHOW_TEXT).nextNode();
      const r = document.createRange(); r.setStart(t, 0); r.setEnd(t, 12); document.getElementById('editor').focus(); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }""")
    pg.wait_for_timeout(250)
    pg.keyboard.press("Control+Alt+m"); pg.wait_for_timeout(700)
    ok("D8 (setup) a comment draft on a selection is open", pg.evaluate("!!document.querySelector('#rv-canvas .rv-cm.draft') && !!document.querySelector('#editor mark.cm.draft')"))
    BTN = """() => { const c = document.querySelector('#rv-canvas .rv-cm.draft'), n = document.querySelector('#rv-canvas > .rv-note'); if (!c || !n) return null; const cr = c.getBoundingClientRect(), nr = n.getBoundingClientRect();
      return { card: [Math.round(cr.top), Math.round(cr.bottom)], foot: Math.round(nr.top),
        btns: [...c.querySelectorAll('button')].filter(b => b.offsetParent).map(b => { const r = b.getBoundingClientRect(); const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return [b.textContent.trim(), at === b || b.contains(at)]; }) }; }"""
    PLACE = """off => { const sc = document.querySelector('.editor-scroll'), s = sc.getBoundingClientRect(); const r = document.querySelector('#editor mark.cm.draft').getBoundingClientRect(); sc.scrollTop += r.top - (s.bottom + off); }"""
    for label, off in (("on the last line of the view", -22), ("scrolled off below", 300), ("scrolled off above", -2500)):
        pg.evaluate(PLACE, off); pg.wait_for_timeout(700)
        st = pg.evaluate(BTN)
        ok("D8 draft with its text %s: the card ends above the footer and every button can be clicked" % label,
           bool(st) and st["card"][1] <= st["foot"] + 1 and len(st["btns"]) >= 2 and all(x[1] for x in st["btns"]), st)
    pg.evaluate(PLACE, -22); pg.wait_for_timeout(700)
    try:
        pg.locator("#rv-canvas .rv-cm.draft button", has_text=re.compile("Cancel", re.I)).first.click(timeout=3000)
    except Exception:
        pass
    pg.wait_for_timeout(400)
    ok("D8 a real click on Cancel, with the draft at the bottom of the margin, closes it", pg.evaluate("!document.querySelector('#rv-canvas .rv-cm.draft') && !review.state.draft"))
    ok("D8 no page errors", not errs, errs[:3])
    ctx.close()


def t_N1(b):
    GEO = """() => { const e = document.getElementById('editor').getBoundingClientRect(), hd = document.getElementById('ed-side-handle').getBoundingClientRect();
      return { collapsed: document.body.classList.contains('ed-side-collapsed'), editorW: Math.round(e.width), handle: [Math.round(hd.left), Math.round(hd.width)], over: document.documentElement.scrollWidth - innerWidth, stored: localStorage.getItem('side:editor') }; }"""
    for width in (393, 699):
        ctx, pg, errs = new_page(b, None, width=width, height=800)
        open_text(pg, LONG, wait=3000)
        g = pg.evaluate(GEO)
        ok("N1 %d px: the sidebar starts hidden, the article has the window, the arrow is on screen, nothing is stored" % width,
           g["collapsed"] and g["editorW"] >= width - 140 and g["over"] <= 1 and 0 <= g["handle"][0] <= width - 20 and g["handle"][1] > 0 and g["stored"] is None, g)
        if width == 393:
            pg.evaluate("review.toggle(true)"); pg.wait_for_timeout(700)
            rv = pg.evaluate("(() => { const r = document.getElementById('rv-body').getBoundingClientRect(), e = document.getElementById('editor').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height), Math.round(r.top), Math.round(e.width)]; })()")
            ok("N1 393 px: with the sidebar hidden the review sheet opens under the article (neither is squeezed away)", rv[0] >= 300 and rv[1] > 60 and rv[2] < 800 and rv[3] >= 250, rv)
        ok("N1 %d px: no page errors" % width, not errs, errs[:3])
        ctx.close()
    for stored, want in ((None, False), ("1", True)):
        ctx = b.new_context(viewport={"width": 1440, "height": 900})
        if stored:
            ctx.add_init_script("try { localStorage.setItem('side:editor', '%s'); } catch (e) {}" % stored)
        pg = ctx.new_page(); pg.goto(API + "/browser", wait_until="domcontentloaded"); pg.wait_for_timeout(1200)
        ok("N1 1440 px, stored choice %s: the sidebar is %s" % (stored, "hidden" if want else "shown"), pg.evaluate("document.body.classList.contains('ed-side-collapsed')") == want)
        ctx.close()


ONLY = sys.argv[1:]                       # e.g. "python tools/test_stress_1115.py F3 A5" runs those alone
run = lambda k: not ONLY or k in ONLY
if run("M1"): t_M1()
if run("M2"): t_M2()
if run("R6"): t_R6()
if any(run(k) for k in ("F3", "J4", "A5", "C7", "D8", "N1")):
    with sync_playwright() as p:
        b = p.chromium.launch()
        for k, fn in (("F3", t_F3), ("J4", t_J4), ("A5", t_A5), ("C7", t_C7), ("D8", t_D8), ("N1", t_N1)):
            if run(k):
                fn(b)
        b.close()
bad = [c for c in checks if not c[1]]
print("\n%d checks, %d failed%s" % (len(checks), len(bad), (" (%s skipped: old server code)" % ", ".join(skipped)) if skipped else ""))
for n, _, i in bad:
    print("  FAIL", n)
sys.exit(1 if bad else 0)

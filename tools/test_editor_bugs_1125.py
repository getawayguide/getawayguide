"""The offline editor's fixes for Fable's stress test of 2026-11-23 (.tmp/editor_qa/fable_1123/report.md), one check
group per bug. Headless; nothing on disk is written: every article is TEXT handed to window.loadFile through a stub handle
whose save lands in the page, every POST to the photo server is answered here except /api/merge3 (pure compute), and the
comments store is a stub. The photo server is only read from; with PHOTO_EDITOR_PORT set every request the editor makes
to :5003 goes to that spare server instead.

  O1  opening another article while this one is unsaved saves it first (the same bytes a Ctrl+S writes), through the
      Open Article list and through Browse files; a clean article is not written; when the save clashes with an
      outside change the article stays open with the edits, the other one is not opened, and a notice says why
  O3  Ctrl+Z right after a Bullet List takes the whole list away, even when a checkpoint came within 0.5 s of typing
      (no <p><ul> snapshot, no empty paragraphs left behind)
  O4  dictation's green flash never reaches the file: a save inside the 4 s, a dictation undone and redone, the
      at-cursor mode; the flash itself is still drawn
  O5  "scratch that" drops the whole sentence around prices and abbreviations ($12.50, 5.50, 9 a.m., St. George);
      "a new paragraph about..." mid-sentence is words, not a command; the old cases come out as before
  O8  British spellings are marked in bullets, headings, captions, quotes and table cells too, exactly what
      americanize.find finds in the same blocks (the test page and real drafts); the em dash only in paragraphs;
      the editor's dash rule is prose_rules.em_dash_is_separator on every <p> dash of the live pages and drafts;
      the four early-sentence dashes on live pages are marked, the "<a>Kantar Hostel</a> — ..." label is not
  O10 "Default font" takes the picker's font off a selection (a whole span, the middle of one, an italic, Body after
      Display) and a save then writes the bytes of the untouched page; a thread id with a quote or a bracket in it
      draws its mark and card with no selector error

    python tools/test_editor_bugs_1125.py
    PHOTO_EDITOR_PORT=5043 python tools/test_editor_bugs_1125.py
    OLD_EDITOR=<editor.html> OLD_REVIEW_JS=<review.js> python tools/test_editor_bugs_1125.py   (the checks against older
        copies: to show they fail on the code before the fixes)
    ONLY=O1,O5 python tools/test_editor_bugs_1125.py
"""
import json
import os
import pathlib
import re
import subprocess
import sys

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "tools"))
import americanize  # noqa: E402
import prose_rules  # noqa: E402

SPARE = "http://127.0.0.1:" + os.environ.get("PHOTO_EDITOR_PORT", "5003")     # only read from
LIVE_RE = re.compile(r"^http://127\.0\.0\.1:5003(/.*)$")
OLD_EDITOR = os.environ.get("OLD_EDITOR")
OLD_REVIEW = os.environ.get("OLD_REVIEW_JS")
ONLY = set(filter(None, os.environ.get("ONLY", "").split(",")))
REL = ".tmp/qa/bugs1125/page.html"            # a path no real article has
GUIDE = (ROOT / "armenia" / "yerevan.html").read_text(encoding="utf-8", newline="")
NL = "\r\n" if "\r\n" in GUIDE else "\n"
checks = []
want = lambda g: not ONLY or g in ONLY


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:900]), flush=True)


def page_with(block):
    i = GUIDE.index("</p>", GUIDE.index('<div class="article-body"')) + 4
    return GUIDE[:i] + NL + NL.join(block) + GUIDE[i:]


OPEN = """async ([text, name, real]) => { folderHandle = null; window.__disk = text; window.__writes = 0; window.__saved = null;
  const h = { kind: 'file', name, __realDisk: !!real, getFile: async () => new File([new TextEncoder().encode(window.__disk)], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async d => { window.__disk = d; window.__saved = d; window.__writes++; }, close: async () => {} }) };
  window.__hA = h; return await window.loadFile(h); }"""
# a second article with a disk of its own
MAKE_B = """([text, name]) => { window.__diskB = text; window.__writesB = 0;
  window.__hB = { kind: 'file', name, getFile: async () => new File([new TextEncoder().encode(window.__diskB)], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async d => { window.__diskB = d; window.__writesB++; }, close: async () => {} }) }; }"""
COMMENTS = {"threads": []}


def new_page(b, autosave=False):
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1, accept_downloads=True)
    ctx.add_init_script("try { localStorage.setItem('editorAutosave', '%s'); localStorage.removeItem('pl-proof-ignore'); } catch (e) {}"
                        % ("on" if autosave else "off"))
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
        path = re.sub(r"^http://127\.0\.0\.1:\d+", "", u)
        if OLD_EDITOR and path.split("?")[0] == "/browser":
            return route.fulfill(status=200, body=pathlib.Path(OLD_EDITOR).read_bytes(), headers={"Content-Type": "text/html; charset=utf-8"})
        if OLD_REVIEW and re.match(r"^/review\.js(\?|$)", path):
            return route.fulfill(status=200, body=pathlib.Path(OLD_REVIEW).read_bytes(), headers={"Content-Type": "application/javascript"})
        if req.resource_type == "image" and "/site/" in u:
            return route.fulfill(status=200, body=b"", headers={"Content-Type": "image/png", "Access-Control-Allow-Origin": "*"})
        if "/comments/" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps(COMMENTS), headers=H)
        if "/review/for" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps({"changes": [], "comments": COMMENTS, "comments_key": "bugs1125__page",
                                                              "decided": [], "decisions": {}, "slug": None}), headers=H)
        if req.method in ("POST", "DELETE", "PUT"):
            if path.startswith("/api/merge3"):
                m = LIVE_RE.match(u)
                return route.continue_(url=SPARE + m.group(1)) if m else route.continue_()
            return route.fulfill(status=200, body='{"ok":true,"queued":[],"threads":[],"decisions":{},"kept":[],"warn":[],"why":[]}', headers=H)
        m = LIVE_RE.match(u)
        if m:
            return route.continue_(url=SPARE + m.group(1))
        return route.continue_()
    pg.route(re.compile(r"^http://127\.0\.0\.1:(5003|%s)/.*" % SPARE.rsplit(":", 1)[1]), handler)
    for attempt in range(3):                       # the loopback freeze: a stalled load is retried, never a failure
        try:
            pg.goto(SPARE + "/browser", wait_until="commit", timeout=30000)
            pg.wait_for_function("document.readyState === 'complete' && typeof window.loadFile === 'function' && !!window.review", timeout=30000)
            break
        except Exception as e:
            print("(the editor's load stalled: %s)" % str(e).splitlines()[0][:120], flush=True)
            if attempt == 2:
                raise
    pg.wait_for_timeout(1500)
    return ctx, pg, errs


def open_text(pg, text, name="a.html", real=False, wait=3500):
    pg.evaluate("r => { window.review.state.relOverride = r; }", REL)
    pg.evaluate(OPEN, [text, name, real])
    pg.wait_for_timeout(wait)
    pg.evaluate("() => { try { _spellWalkToken++; } catch (e) {} }")


def save(pg, dirty=False):
    if dirty:
        pg.evaluate("setDirty(true)")
    pg.evaluate("window.__saved = null")
    pg.evaluate("window.saveFile()")
    try:
        pg.wait_for_function("window.__saved !== null", timeout=8000)
    except Exception:
        pass
    pg.wait_for_timeout(200)
    return pg.evaluate("window.__saved")


def caret_end(pg, starts):
    return pg.evaluate("""s => { const p = [...document.querySelectorAll('#editor p, #editor li')].find(p => p.textContent.startsWith(s));
      if (!p) return false; p.scrollIntoView({ block: 'center' }); const r = document.createRange(); r.selectNodeContents(p); r.collapse(false);
      document.getElementById('editor').focus(); getSelection().removeAllRanges(); getSelection().addRange(r); return true; }""", starts)


def select_words(pg, starts, a, b_):
    return pg.evaluate("""([s, a, b]) => { const p = [...document.querySelectorAll('#editor p')].find(p => p.textContent.startsWith(s));
      const w = document.createTreeWalker(p, NodeFilter.SHOW_TEXT); let n, pos = 0, sn, so, en, eo;
      while ((n = w.nextNode())) { const L = n.data.length; if (sn == null && a < pos + L) { sn = n; so = a - pos; } if (b <= pos + L) { en = n; eo = b - pos; break; } pos += L; }
      const r = document.createRange(); r.setStart(sn, so); r.setEnd(en, eo); document.getElementById('editor').focus();
      getSelection().removeAllRanges(); getSelection().addRange(r); saveSelection(); return r.toString(); }""", [starts, a, b_])


PARA_HTML = "s => { const p = [...document.querySelectorAll('#editor p, #editor li')].find(p => p.textContent.startsWith(s)); return p ? p.innerHTML : null; }"
B_MARK = "ZZ-B-ARTICLE-MARKER"
B_TEXT = page_with(["  <p>%s second article.</p>" % B_MARK])
FONT_LINE = "Plain words for the font picker, then a second sentence here."

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader"])

    # ================================================================ O1 switching articles saves first
    if want("O1"):
        ctx, pg, errs = new_page(b, autosave=True)
        A = GUIDE
        # the control: the bytes a Ctrl+S writes for the same edit
        open_text(pg, A, "a.html")
        caret_end(pg, "The city is one of the oldest")
        pg.keyboard.type(" UNSAVED WORDS.", delay=5)
        pg.wait_for_timeout(400)
        control = save(pg)
        ok("O1 control: Ctrl+S of the edit writes the words", control and "UNSAVED WORDS." in control)

        # Browse files (the picker) while unsaved
        open_text(pg, A, "a.html")
        pg.evaluate(MAKE_B, [B_TEXT, "b.html"])
        pg.evaluate("() => { window.showOpenFilePicker = async () => [window.__hB]; }")
        caret_end(pg, "The city is one of the oldest")
        pg.keyboard.type(" UNSAVED WORDS.", delay=5)
        pg.wait_for_timeout(400)
        st = pg.evaluate("document.getElementById('save-status').textContent")
        pg.evaluate("window.openWithPicker()")
        pg.wait_for_function("document.getElementById('editor').textContent.includes('%s')" % B_MARK, timeout=15000)
        pg.wait_for_timeout(500)
        r = pg.evaluate("({ w: window.__writes, disk: window.__disk, wb: window.__writesB, dirty: isDirty })")
        ok("O1 Browse files while unsaved (%s): the first article is saved first, then the other opens" % st.strip(),
           r["w"] == 1 and "UNSAVED WORDS." in r["disk"] and r["wb"] == 0 and not r["dirty"], {k: v for k, v in r.items() if k != "disk"})
        ok("O1 ... with exactly the bytes a Ctrl+S writes", r["disk"] == control)

        # the Open Article list (apOpen), with a stub connected folder
        open_text(pg, A, "a.html")
        pg.evaluate(MAKE_B, [B_TEXT, "b.html"])
        caret_end(pg, "The city is one of the oldest")
        pg.keyboard.type(" UNSAVED WORDS.", delay=5)
        pg.wait_for_timeout(400)
        pg.evaluate("""() => { const dir = { kind: 'directory', getDirectoryHandle: async () => dir, getFileHandle: async () => window.__hB };
          folderHandle = { kind: 'directory', name: 'Travel Blog', _checked: true, queryPermission: async () => 'granted', requestPermission: async () => 'granted',
            getDirectoryHandle: async () => dir, getFileHandle: async () => window.__hB, resolve: async () => null };
          window.__apOpen('zz/qa/b.html'); }""")
        pg.wait_for_function("document.getElementById('editor').textContent.includes('%s')" % B_MARK, timeout=15000)
        pg.wait_for_timeout(500)
        r = pg.evaluate("({ w: window.__writes, disk: window.__disk, wb: window.__writesB })")
        pg.evaluate("folderHandle = null")
        ok("O1 the Open Article list while unsaved: saved first with the Ctrl+S bytes, then the other opens",
           r["w"] == 1 and r["disk"] == control and r["wb"] == 0, {k: v for k, v in r.items() if k != "disk"})

        # a clean article: nothing written
        open_text(pg, A, "a.html")
        pg.evaluate(MAKE_B, [B_TEXT, "b.html"])
        pg.evaluate("() => { window.showOpenFilePicker = async () => [window.__hB]; }")
        pg.evaluate("window.openWithPicker()")
        pg.wait_for_function("document.getElementById('editor').textContent.includes('%s')" % B_MARK, timeout=15000)
        ok("O1 a clean article is not written when another opens", pg.evaluate("window.__writes") == 0)

        # a clash: the same paragraph changed outside -> stays open, nothing lost, nothing written, a notice
        open_text(pg, A, "a.html", real=True)
        pg.evaluate(MAKE_B, [B_TEXT, "b.html"])
        pg.evaluate("() => { window.showOpenFilePicker = async () => [window.__hB]; }")
        caret_end(pg, "The city is one of the oldest")
        pg.keyboard.type(" EDITOR WORDS.", delay=5)
        pg.wait_for_timeout(400)
        pg.evaluate("""() => { const i = window.__disk.indexOf('The city is one of the oldest'); const j = window.__disk.indexOf('</p>', i);
          window.__disk = window.__disk.slice(0, j) + ' OUTSIDE WORDS.' + window.__disk.slice(j); }""")
        disk0 = pg.evaluate("window.__disk")
        pg.evaluate("window.openWithPicker()")
        pg.wait_for_function("!!document.getElementById('notice-switch') || document.getElementById('editor').textContent.includes('%s')" % B_MARK, timeout=30000)
        pg.wait_for_timeout(800)
        r = pg.evaluate("""() => ({ b: document.getElementById('editor').textContent.includes('%s'), words: document.getElementById('editor').textContent.includes('EDITOR WORDS.'),
            disk: window.__disk, notice: (document.getElementById('notice-switch') || {}).textContent || '', modal: !!document.getElementById('disk-clash-modal'), dirty: isDirty })""" % B_MARK)
        ok("O1 a clash: the article stays open with the edits and the other one is not opened",
           not r["b"] and r["words"] and r["dirty"], {k: v for k, v in r.items() if k != "disk"})
        ok("O1 a clash: nothing is written over the outside change", r["disk"] == disk0)
        ok("O1 a clash: a notice says why (and the clash dialog is up)", "still open" in r["notice"] and "outside" in r["notice"] and r["modal"], r["notice"])
        ok("O1 no page errors", not errs, errs[:3])
        ctx.close()

    # ================================================================ O3 Ctrl+Z after a list
    if want("O3"):
        ctx, pg, errs = new_page(b)
        LI = "() => [...document.querySelectorAll('#editor li')].some(l => l.textContent.startsWith('The city is one of the oldest'))"
        POS = """s => { const c = [...document.querySelectorAll('#editor p')].find(p => p.textContent.startsWith(s)); c.scrollIntoView({ block: 'center' });
          const r = c.getBoundingClientRect(); return { x: r.left + 30, y: r.top + 10 }; }"""
        res = []
        for trial in range(3):
            open_text(pg, GUIDE, "yerevan.html", wait=4500)
            pos = pg.evaluate(POS, "The city is one of the oldest")
            pg.wait_for_timeout(200)
            pos = pg.evaluate(POS, "The city is one of the oldest")
            pg.mouse.click(pos["x"], pos["y"])
            pg.wait_for_timeout(300)
            pg.keyboard.type("x"); pg.wait_for_timeout(100)
            pg.evaluate("window.__History.checkpoint()")
            pg.keyboard.press("Backspace"); pg.wait_for_timeout(100)
            pg.evaluate("window.__History.checkpoint()")
            pg.wait_for_timeout(2500)
            before = pg.evaluate("document.getElementById('editor').innerHTML")
            pg.click("#toolbar button[title='Bullet List']")
            pg.wait_for_timeout(2500)
            made = pg.evaluate(LI)
            snap = pg.evaluate("window.__History.peek()")["snap"] or ""
            pg.keyboard.press("Control+z")
            pg.wait_for_timeout(700)
            gone = not pg.evaluate(LI)
            empties = pg.evaluate("[...document.querySelectorAll('#editor > p')].filter(p => !p.textContent.trim() && !p.children.length).length")
            res.append({"made": made, "p_ul": "<p><ul>" in snap, "gone": gone, "empties": empties,
                        "back": pg.evaluate("document.getElementById('editor').innerHTML") == before})
        ok("O3 a checkpoint within 0.5 s of typing, then Bullet List: one Ctrl+Z takes the list away, no empty paragraphs (3 trials)",
           all(r["made"] and r["gone"] and not r["empties"] and not r["p_ul"] for r in res), res)
        ok("O3 ... and the paragraph is back exactly as it was", all(r["back"] for r in res), res)
        ok("O3 no page errors", not errs, errs[:3])
        ctx.close()

    # ================================================================ O4 the dictation flash never reaches the file
    if want("O4"):
        ctx, pg, errs = new_page(b)
        open_text(pg, GUIDE, "yerevan.html")
        base = save(pg, dirty=True)
        caret_end(pg, "The city is one of the oldest")
        pg.evaluate("window.__dictation.remember()")
        pg.evaluate("window.__dictation.place('Dictated words about the bazaar.', [])")
        flash = pg.evaluate("[...document.querySelectorAll('#editor .dictated')].map(x => x.textContent)")
        ok("O4 the green flash is still drawn on the dictated paragraph", flash == ["Dictated words about the bazaar."], flash)
        s1 = save(pg)
        ok("O4 a save inside the 4 s of the flash writes the words and no class=\"dictated\"",
           s1 and "Dictated words about the bazaar." in s1 and "dictated" not in s1.replace("Dictated words", ""), (s1 or "")[:0])
        ok("O4 ... and only the new paragraph's line changed", s1 and len([l for l in s1.split(NL) if l not in base.split(NL)]) == 1)
        pg.wait_for_timeout(4500)
        pg.evaluate("document.getElementById('editor').focus()")
        pg.keyboard.press("Control+z"); pg.wait_for_timeout(500)
        gone = not pg.evaluate("document.getElementById('editor').textContent.includes('Dictated words about the bazaar.')")
        pg.keyboard.press("Control+y"); pg.wait_for_timeout(500)
        cls = pg.evaluate("document.querySelectorAll('#editor .dictated').length")
        s2 = save(pg, dirty=True)
        ok("O4 dictate, Ctrl+Z, Ctrl+Y: the words are back, the flash class is not, and the save has no \"dictated\"",
           gone and cls == 0 and s2 and "Dictated words about the bazaar." in s2 and "dictated" not in s2.replace("Dictated words", ""), [gone, cls])
        # the at-cursor mode flashes the paragraph it went into
        open_text(pg, GUIDE, "yerevan.html")
        caret_end(pg, "The city is one of the oldest")
        pg.evaluate("window.__dictation.remember()")
        pg.evaluate("window.__dictation.placeInline(['and inline words'])")
        s3 = save(pg)
        ok("O4 the at-cursor mode: a save inside the flash has the words and no \"dictated\"",
           s3 and "inline words" in s3 and "dictated" not in s3, pg.evaluate("document.querySelectorAll('#editor .dictated').length"))
        # the word itself in the text is untouched by the history filter
        open_text(pg, GUIDE, "yerevan.html")
        caret_end(pg, "The city is one of the oldest")
        pg.keyboard.type(" He dictated a class=\"dictated\" note.", delay=5)
        pg.wait_for_timeout(700)
        pg.evaluate("window.__History.checkpoint()")
        pg.keyboard.press("Control+z"); pg.wait_for_timeout(400)
        pg.keyboard.press("Control+y"); pg.wait_for_timeout(400)
        ok("O4 the word \"dictated\" typed in the text survives an undo and a redo",
           pg.evaluate("document.getElementById('editor').textContent.includes('He dictated a class=\"dictated\" note.')"))
        ok("O4 no page errors", not errs, errs[:3])
        ctx.close()

    # ================================================================ O5 spoken commands
    if want("O5"):
        ctx, pg, errs = new_page(b)
        cases = [
            ("It cost 5.50 dollars. Scratch that, it cost 6.", ["It cost 6."]),
            ("We paid $12.50 for the bus. Scratch that. We paid $13.", ["We paid $13."]),
            ("The ticket was 300 dinars. Scratch that. It was 350 dinars.", ["It was 350 dinars."]),
            ("I stayed at the St. George Hotel. Scratch that. I stayed at Balkan Soul.", ["I stayed at Balkan Soul."]),
            ("It opens at 9 a.m. Scratch that. It opens at 10.", ["It opens at 10."]),
            ("We left at 9 a.m. The bus was late. Scratch that. The louage was late.", ["We left at 9 a.m. The louage was late."]),
            ("Dr. Smith said it opens at 9 a.m. and closes at noon. Scratch that. It never closes.", ["It never closes."]),
            ("Hello there scratch that goodbye", ["Goodbye."]),
            ("We reached Kairouan before lunch. New paragraph. The medina was quiet in the afternoon. The bus was late. Scratch that. The louage was late.",
             ["We reached Kairouan before lunch.", "The medina was quiet in the afternoon. The louage was late."]),
            ("I wrote a new paragraph about the bazaar", ["I wrote a new paragraph about the bazaar"]),
            ("The next paragraph is about the food.", ["The next paragraph is about the food."]),
            ("The bus was late. Scratch that new paragraph the medina was quiet.", ["The medina was quiet."]),
            ("No commands here at all, just 3.5 km of road.", ["No commands here at all, just 3.5 km of road."]),
        ]
        got = {c: pg.evaluate("c => window.__dictation.commands(c)", c) for c, _ in cases}
        for c, want_ in cases:
            ok("O5 %r -> %r" % (c[:60], want_), got[c] == want_, got[c])
        ok("O5 no page errors", not errs, errs[:3])
        ctx.close()

    # ================================================================ O8 the marks
    if want("O8"):
        ctx, pg, errs = new_page(b)
        BLOCK = [
            "  <p>The colour of the water at dusk was my favourite thing in the neighbourhood — it was quiet.</p>",
            '  <h2 class="article-h2">Where the harbour is — a heading</h2>',
            "  <h3>The theatre and the centre</h3>",
            "  <ul>",
            "    <li>The colour of the harbour — a bullet, it was grey</li>",
            "    <li><b>Bus station</b> — the fastest way in, travelling light</li>",
            "  </ul>",
            '  <div class="img-caption">The harbour colour — a caption</div>',
            "  <blockquote><p>A grey harbour — a quote, it was</p></blockquote>",
            "  <table><tr><td>Metres of colour</td><th>Kilometres</th></tr></table>",
            "  <p>Viaduct Harbour and Centre Pompidou keep their names, and so do the Works of Defence.</p>",
            "  <p><b>Bus station</b> — the fastest way in, and the cheapest.</p>",
        ]
        open_text(pg, page_with(BLOCK), "marks.html", wait=5000)
        PARITY = """() => { const out = []; const blocks = [...document.querySelectorAll('#editor p, #editor li, #editor h2, #editor h3, #editor .img-caption, #editor blockquote, #editor td, #editor th')]
          .filter(b => !b.closest('.ed-toc, [contenteditable="false"], pre, code') && !b.querySelector('p, li'));
          const iss = window.__proof.issues();
          return { blocks: blocks.map(b => b.outerHTML), issues: iss }; }"""
        d = pg.evaluate(PARITY)
        brit = [i for i in d["issues"] if i["kind"] == "brit"]
        where = {(i["block"], i["text"]) for i in brit}
        need = {("H2", "harbour"), ("H3", "theatre"), ("H3", "centre"), ("LI", "colour"), ("LI", "harbour"), ("LI", "grey"), ("LI", "travelling"),
                ("DIV", "harbour"), ("DIV", "colour"), ("TD", "Metres"), ("TD", "colour"), ("TH", "Kilometres")}
        ok("O8 British spellings are marked in a heading, a bullet, a caption, a quote and a table cell too", need <= where, sorted(need - where))
        ok("O8 the names (Viaduct Harbour, Centre Pompidou) and KEEP (Works of Defence) are still not marked",
           not ({"Harbour", "Centre", "Defence"} & {i["text"] for i in brit if i["text"][0].isupper() and i["block"] == "P"}), sorted(where))
        dashes = [i for i in d["issues"] if i["kind"] == "dash"]
        ok("O8 the em dash is still marked in paragraph prose only (one: the first paragraph's)", len(dashes) == 1 and dashes[0]["block"] == "P", dashes)

        def parity_of(dd):
            exp = []
            for h in dd["blocks"]:
                exp += [(old, new) for s, e, new, old in americanize.find(h)]
            got_ = [(i["text"], i["fix"]) for i in dd["issues"] if i["kind"] == "brit"]
            return exp, got_
        exp, got_ = parity_of(d)
        ok("O8 parity: the marks are americanize.find on the same blocks (test page, %d)" % len(exp), sorted(exp) == sorted(got_),
           [sorted(set(exp) - set(got_)), sorted(set(got_) - set(exp))])
        # real pages: the drafts and live pages carry no British spelling any more (americanize runs before a launch), so
        # these show the marks add nothing americanize would not; Chile's field notes hold Grey Glacier (a name)
        drafts = [(0, ROOT / r) for r in ("chile/field-notes.html", "Drafts/Upcoming/sweden/stockholm.html", "armenia/yerevan.html")
                  if (ROOT / r).is_file()]
        for n, f in drafts[:3]:
            open_text(pg, f.read_text(encoding="utf-8", newline=""), f.name, wait=6000)
            pg.evaluate("window.__proof.run && window.__proof.run()")
            pg.wait_for_timeout(1500)
            dd = pg.evaluate(PARITY)
            exp, got_ = parity_of(dd)
            ok("O8 parity on %s: the marks are americanize.find on the same blocks (%d)" % (f.relative_to(ROOT).as_posix(), len(exp)),
               sorted(exp) == sorted(got_), [sorted(set(exp) - set(got_))[:8], sorted(set(got_) - set(exp))[:8]])
        # the dash rule: the editor's mirror against prose_rules on every <p> dash of the live pages and drafts
        files = [l for l in subprocess.run(["git", "ls-files", "*.html"], capture_output=True, text=True, cwd=ROOT).stdout.splitlines()
                 if "/" in l and not l.startswith(("tools/", "archive/"))]
        files += [q.relative_to(ROOT).as_posix() for q in (ROOT / "Drafts").rglob("*.html") if ".Archive" not in q.parts]
        cases = []
        for f in files:
            try:
                t = (ROOT / f).read_text(encoding="utf-8")
            except Exception:
                continue
            m = re.search(r'class="(?:article-body|artbody)', t)
            if not m:
                continue
            for pm in re.finditer(r"(<p\b[^>]*>)(.*?)</p>", t[m.start():], re.S):
                for dm in re.finditer("—", pm.group(2)):
                    cases.append((pm.group(1), pm.group(2)[:dm.start()]))
        cases += [("<p>", 'The Santa Ana Volcano '), ("<p>", '<a href="x">Kantar Hostel</a> '), ("<p>", "<b>Bus</b> "),
                  ("<p>", '<a href="x">Name</a> <i>(4 km)</i> '), ("<p>", "It was late. "), ("<p>", ""), ("<p>", "<span></span> "),
                  ("<p>", "<b>Breakfast, lunch and dinner "), ("<p>", "Some words <b>bold</b> and more ")]
        py = [prose_rules.em_dash_is_separator(o + h) for o, h in cases]
        js = pg.evaluate("cs => cs.map(c => window.__proof.dashSep(c, true))", [h for o, h in cases])
        diff = [(cases[i][1][-80:], py[i], js[i]) for i in range(len(cases)) if py[i] != js[i]]
        ok("O8 the editor's dash rule equals prose_rules.em_dash_is_separator on %d paragraph dashes" % len(cases), not diff, diff[:5])
        ok("O8 \"The Santa Ana Volcano — known locally as Ilamatepec — is\" and \"Buy your tickets well in advance —\" are prose, "
           "\"<a>Kantar Hostel</a> —\" and \"<b>Bus</b> —\" are labels",
           not prose_rules.em_dash_is_separator("<p>The Santa Ana Volcano ") and not prose_rules.em_dash_is_separator("<p>The Santa Ana Volcano — known locally as Ilamatepec ")
           and not prose_rules.em_dash_is_separator("<p>One of the seven wonders. Buy your tickets well in advance ")
           and prose_rules.em_dash_is_separator('<p><a href="x">Kantar Hostel</a> ') and prose_rules.em_dash_is_separator("<p><b>Bus</b> ")
           and prose_rules.em_dash_is_separator("<p><b>Breakfast, lunch and dinner ")
           and prose_rules.em_dash_is_separator("<li>Getting there ") and prose_rules.em_dash_is_separator("<li>The Santa Ana Volcano ")
           # 2027-01-01: a pronunciation with a clause word inside a hyphenated syllable ("is-mi") is still a label;
           # a real clause word after the bold still makes it prose
           and prose_rules.em_dash_is_separator("<li><b>Ismi...</b> (is-mi...) ", paragraph=False)
           and not prose_rules.em_dash_is_separator("<li><b>Ismi</b> which is what you say ", paragraph=False))
        # early-sentence dashes are marked in the editor. The live pages that had them (Santa Ana, Peru) were cleaned under
        # Kevin's no-em-dash rule (2026-12), so a test page carries them now, beside the label shapes that stay unmarked.
        open_text(pg, page_with([
            "  <p>The Santa Ana Volcano — known locally as Ilamatepec — is the highest in the country.</p>",
            "  <p>One of the seven wonders. Buy your tickets well in advance — they sell out.</p>",
            '  <p><a href="x">Kantar Hostel</a> — a quiet place near the center.</p>',
            "  <p><b>Bus</b> — the cheapest way in.</p>"]), "dashes.html", wait=6000)
        pg.evaluate("window.__proof.run && window.__proof.run()")
        pg.wait_for_timeout(1500)
        fixture = pg.evaluate("""() => window.__proof.issues().filter(i => i.kind === 'dash').length""")
        ok("O8 early-sentence dashes are marked on a test page (Santa Ana x2, 'in advance' x1) and the two labels are not",
           fixture == 3, fixture)
        # the live pages: what's left is labels only, so nothing is marked
        live = {}
        for f in ("el-salvador/top-10-el-salvador.html", "peru/field-notes.html", "armenia/yerevan.html"):
            open_text(pg, (ROOT / f).read_text(encoding="utf-8", newline=""), f.split("/")[-1], wait=6000)
            pg.evaluate("window.__proof.run && window.__proof.run()")
            pg.wait_for_timeout(1500)
            live[f] = pg.evaluate("""() => window.__proof.issues().map((i, n) => i).filter(i => i.kind === 'dash').length""")
            live[f + " ctx"] = pg.evaluate("""() => { const out = []; for (const p of document.querySelectorAll('#editor p')) if (p.textContent.includes('—')) out.push(p.textContent.slice(0, 40)); return out.length; }""")
        ok("O8 the live pages (Santa Ana, Peru, Yerevan): no dash is marked (their prose dashes are gone; Yerevan's paragraph dashes are labels)",
           all(live[f] == 0 for f in ("el-salvador/top-10-el-salvador.html", "peru/field-notes.html", "armenia/yerevan.html"))
           and live["armenia/yerevan.html ctx"] > 0, live)
        ok("O8 no page errors", not errs, errs[:3])
        ctx.close()

    # ================================================================ O10 Default font; thread ids in selectors
    if want("O10"):
        ctx, pg, errs = new_page(b)
        PAGE = page_with(["  <p>" + FONT_LINE + "</p>"])
        open_text(pg, PAGE, "font.html")
        base = save(pg, dirty=True)
        orig = pg.evaluate(PARA_HTML, "Plain words")
        has_opt = pg.evaluate("!!document.querySelector('#tb-more option[value=\"__default__\"]')")
        ok("O10 the font menu has \"Default font\"", has_opt)

        def font(v):
            pg.evaluate("v => applyFontFamily(null, v)", v)
            pg.wait_for_timeout(150)
        # a whole Display span, then Default over the same words
        select_words(pg, "Plain words", 6, 11)
        font("__display__")
        disp = pg.evaluate(PARA_HTML, "Plain words")
        select_words(pg, "Plain words", 6, 11)
        font("__default__")
        r1 = pg.evaluate(PARA_HTML, "Plain words")
        ok("O10 Display on a word, then Default: the paragraph is back as it was", "t-display" in disp and r1 == orig, [disp, r1])
        s = save(pg, dirty=True)
        ok("O10 ... and the save writes the bytes of the untouched page", s == base)
        # the middle of a Display run
        open_text(pg, PAGE, "font.html")
        select_words(pg, "Plain words", 0, 40)
        font("__display__")
        select_words(pg, "Plain words", 12, 15)
        font("__default__")
        r2 = pg.evaluate(PARA_HTML, "Plain words")
        ok("O10 Default on the middle of a Display run: that word plain, the words either side still Display",
           r2.count('class="t-display"') == 2 and re.search(r'</span>for<span class="t-display">', r2) is not None, r2)
        # Display italic: the italic stays, the font goes
        open_text(pg, PAGE, "font.html")
        select_words(pg, "Plain words", 6, 11)
        font("__display-italic__")
        select_words(pg, "Plain words", 6, 11)
        font("__default__")
        r3 = pg.evaluate(PARA_HTML, "Plain words")
        ok("O10 Display italic, then Default: an <i> without the font", "<i>words</i>" in r3 and "t-display" not in r3, r3)
        # Body after Display (what Fable saw leave span.t-body), then Default
        open_text(pg, PAGE, "font.html")
        select_words(pg, "Plain words", 6, 11)
        font("__display__")
        select_words(pg, "Plain words", 6, 11)
        font("__body__")
        select_words(pg, "Plain words", 6, 11)
        font("__default__")
        r4 = pg.evaluate(PARA_HTML, "Plain words")
        ok("O10 Body after Display, then Default: no font class left", r4 == orig, r4)
        # plain text: nothing to take off
        open_text(pg, PAGE, "font.html")
        pg.evaluate("setDirty(false)")
        select_words(pg, "Plain words", 6, 11)
        font("__default__")
        ok("O10 Default on text with no font changes nothing and leaves the article saved",
           pg.evaluate(PARA_HTML, "Plain words") == orig and not pg.evaluate("isDirty"))
        ok("O10 no page errors (fonts)", not errs, errs[:3])
        ctx.close()

        # a thread id with a quote and a bracket in it
        q = "The city is one of the oldest"
        para = re.sub(r"<[^>]+>", "", GUIDE[GUIDE.index(q):GUIDE.index("</p>", GUIDE.index(q))])
        COMMENTS["threads"] = [{"id": 'zz"q]1', "author": "Kevin", "created": "2026-11-25T10:00:00.000Z", "text": "a comment with an odd id",
                                "replies": [], "resolved": False, "anchor": {"quote": para[4:30], "before": para[:4], "after": para[30:60]}},
                               {"id": "zz-plain-2", "author": "Kevin", "created": "2026-11-25T10:01:00.000Z", "text": "a plain one",
                                "replies": [], "resolved": False, "anchor": {"quote": para[40:70], "before": para[30:40], "after": para[70:90]}}]
        ctx, pg, errs = new_page(b)
        open_text(pg, GUIDE, "yerevan.html", wait=6000)
        pg.evaluate("() => { try { window.review.layout(); } catch (e) {} }")
        pg.wait_for_timeout(800)
        info = pg.evaluate("""() => ({ marks: [...document.querySelectorAll('#editor mark.cm')].map(m => m.dataset.cm),
            cards: [...document.querySelectorAll('#rv-canvas .rv-card[data-cm]')].map(x => x.dataset.cm) })""")
        ok("O10 a thread id with a quote and a bracket draws its mark and its card",
           'zz"q]1' in info["marks"] and 'zz"q]1' in info["cards"] and "zz-plain-2" in info["marks"], info)
        card = pg.evaluate("""() => { const c = [...document.querySelectorAll('#rv-canvas .rv-card[data-cm]')].find(x => x.dataset.cm === 'zz"q]1');
          if (!c) return false; c.click(); return true; }""")
        pg.wait_for_timeout(600)
        ok("O10 clicking that card selects it with no selector error", card and not errs, errs[:3])
        COMMENTS["threads"] = []
        ctx.close()
    b.close()

bad = [c for c in checks if not c[1]]
print("\n%d checks, %d failed" % (len(checks), len(bad)))
sys.exit(1 if bad else 0)

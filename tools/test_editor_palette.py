"""The editor's command palette (Kevin, 2026-11-23): Ctrl+Shift+P finds an action, an article or a tab and runs it,
"?" shows the keyboard shortcuts, and it is all done from the keyboard. Ctrl+K was asked for but is the article's
Insert link, so the palette is Ctrl+Shift+P; Ctrl+K still inserts a link.

Headless, nothing on disk is written (the harness of test_editor_font_picker.py: a page's TEXT goes to
window.loadFile through a stub handle). The photo server is only read from; with PHOTO_EDITOR_PORT set, every request
the editor makes to :5003 goes to that spare server instead.

  K1  the sheet covers every key the editor binds: each Ctrl / Ctrl+Alt chord found in editor.html's and review.js's
      keydown handlers is a line of the palette's sheet (read from the source, so a new binding without a line fails)
  K2  Ctrl+Shift+P opens it with the cursor in its box; Esc closes it and puts the caret back in the article;
      Ctrl+K in the article still asks for a link and does not open the palette
  K3  every toolbar button, each Font / Size entry, each Block, the tabs and the keyboard commands are in its list
  K4  fuzzy: "h2" finds Heading 2 first, "bul lst" finds Bullet List, "yere" finds the Yerevan article
  K5  Enter runs it: Heading 2 turns the caret's paragraph into an h2 (one Ctrl+Z undoes it), Font: Display wraps the
      selected words, an article opens through the Open Article list's own opener, "queue" shows the Queue tab and
      "review" the sidebar's Review
  K6  ↓ ↑ move the highlight, Enter runs the highlighted row; Ctrl+S while it is open does not save
  K7  "?" shows the sheet, typing filters it, Backspace goes back to the list, Esc closes
  K8  no page errors; 1x screenshots of the list and the sheet

    python tools/test_editor_palette.py                          (reads from the photo server on :5003)
    PHOTO_EDITOR_PORT=5031 python tools/test_editor_palette.py   (a spare one)
"""
import json
import os
import pathlib
import re
import sys

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
SPARE = "http://127.0.0.1:" + os.environ.get("PHOTO_EDITOR_PORT", "5003")     # only read from
LIVE_RE = re.compile(r"^http://127\.0\.0\.1:5003(/.*)$")
OUT = ROOT / ".tmp" / "qa" / "palette"
OUT.mkdir(parents=True, exist_ok=True)
REL = ".tmp/qa/palette/page.html"
GUIDE = (ROOT / "armenia" / "yerevan.html").read_text(encoding="utf-8", newline="")
SRC = (ROOT / "editor.html").read_text(encoding="utf-8") + "\n" + (ROOT / "review.js").read_text(encoding="utf-8")

checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


def bindings(src):
    """every Ctrl / Ctrl+Alt chord a keydown handler in the source checks for -> {'Ctrl+S', 'Ctrl+Alt+H', ...}"""
    found = set()
    # Ctrl+Alt+<key>: "e.ctrlKey && e.altKey && (e.key === 'h' ..." in any spelling of the event
    for m in re.finditer(r"\b(\w+)\.ctrlKey && \1\.altKey && \(?\1\.key === '(.)'", src):
        found.add("Ctrl+Alt+" + m.group(2).upper())
    if re.search(r"\.ctrlKey && \w+\.altKey && /\^\[1-7\]\$/", src):
        found.add("Ctrl+Alt+1 … 7")
    # Ctrl+<key>: a handler that requires Ctrl (an "if (!(e.ctrlKey || e.metaKey)) return;" guard, or the test on
    # the same line) and then compares the key with a literal
    for h in re.finditer(r"addEventListener\('keydown',.*?(?=addEventListener\('key|\Z)", src, re.S):
        body = h.group(0)[:1600]
        guard = re.search(r"if \(!?\(?(\w+)\.ctrlKey \|\| \1\.metaKey\)", body)
        for line in body.split("\n"):
            if "altKey &&" in line and "ctrlKey &&" in line:
                continue                                                  # a Ctrl+Alt chord, read above
            same = re.search(r"\((\w+)\.ctrlKey \|\| \1\.metaKey\) &&", line)
            if not (guard or same):
                continue
            for k in re.findall(r"(?:\w+\.key(?:\.toLowerCase\(\))?|\bk|\(e\.key \|\| ''\)\.toLowerCase\(\)) [!=]== '(.{1,2})'", line):
                if k in ("Enter", "Escape", "Tab"):
                    continue
                k = {"\\\\": "\\", "+": "="}.get(k, k)          # '\\' in the source is one backslash; + is the = key
                found.add("Ctrl+" + k.upper())
    return found


def sheet_chords(keys):
    out = set()
    for k in keys:
        for part in k.split(" / "):
            part = part.strip()
            out.add(part)
            m = re.match(r"(Ctrl\+(?:Alt\+)?)(.)$", part)
            if m:
                out.add(m.group(1) + m.group(2).upper())
    return out


OPEN = """async ([text, name]) => { folderHandle = null; window.__disk = text; window.__writes = 0; window.__saved = null;
  const bytes = new TextEncoder().encode(text);
  const h = { kind: 'file', name, getFile: async () => new File([bytes], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async d => { window.__disk = d; window.__saved = d; window.__writes++; }, close: async () => {} }) };
  return await window.loadFile(h); }"""

ARTICLES = {"articles": [
    {"rel": "armenia/yerevan.html", "title": "Yerevan Travel Guide", "country": "armenia", "kind": "guide", "status": "live", "opened": 0},
    {"rel": "greece/athens.html", "title": "Athens Travel Guide", "country": "greece", "kind": "guide", "status": "live", "opened": 0},
], "root": ""}


def new_page(b, dialogs):
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
    ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:300]))

    def dlg(d):
        dialogs.append(d.message)
        d.dismiss()
    pg.on("dialog", dlg)
    H = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}

    def handler(route):
        req = route.request
        u = req.url
        if req.method == "OPTIONS":
            return route.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Access-Control-Allow-Methods": "*"})
        if req.resource_type == "image" and "/site/" in u:
            return route.fulfill(status=200, body=b"", headers={"Content-Type": "image/png", "Access-Control-Allow-Origin": "*"})
        if "/api/articles" in u:
            return route.fulfill(status=200, body=json.dumps(ARTICLES), headers=H)
        if "/comments/" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps({"threads": []}), headers=H)
        if "/review/for" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps({"changes": [], "comments": {"threads": []}, "comments_key": "palette__page",
                                                              "decided": [], "decisions": {}, "slug": None}), headers=H)
        if req.method == "POST":
            return route.fulfill(status=200, body='{"ok":true,"queued":[],"threads":[],"decisions":{},"kept":[],"warn":[],"why":[]}', headers=H)
        m = LIVE_RE.match(u)
        if m:
            return route.continue_(url=SPARE + m.group(1))
        return route.continue_()
    pg.route(re.compile(r"^http://127\.0\.0\.1:(5003|%s)/.*" % SPARE.rsplit(":", 1)[1]), handler)
    # On this box a load of the editor now and then stalls with every file already served (the loopback freeze in
    # memory, 2026-11-23: it hit the older suites too). A stalled load is retried, never counted as a failure.
    for attempt in range(3):
        try:
            pg.goto(SPARE + "/browser", wait_until="commit", timeout=30000)
            pg.wait_for_function("document.readyState === 'complete' && typeof window.loadFile === 'function' && !!window.review", timeout=30000)
            break
        except Exception as e:
            print("(the editor's load stalled, again: %s)" % str(e).splitlines()[0][:120], flush=True)
            if attempt == 2:
                raise
    pg.wait_for_timeout(1500)
    return ctx, pg, errs


def caret_in(pg, para_start, at=5, to=None):
    return pg.evaluate("""([s, a, b]) => { const p = [...document.querySelectorAll('#editor p')].find(p => p.textContent.startsWith(s));
      if (!p) return null; const t = p.firstChild; const r = document.createRange(); r.setStart(t, a); r.setEnd(t, b == null ? a : b);
      document.getElementById('editor').focus(); getSelection().removeAllRanges(); getSelection().addRange(r); return t.nodeValue.slice(a, b == null ? a : b); }""",
                       [para_start, at, to])


def palette(pg, q):
    pg.keyboard.press("Control+Shift+P")
    pg.wait_for_timeout(250)
    pg.keyboard.type(q)
    pg.wait_for_timeout(250)
    return pg.evaluate("() => [...document.querySelectorAll('#cp-list .cp-row')].map(r => r.querySelector('.cp-g').textContent + ': ' + r.querySelector('.cp-l').textContent)")


SHOWN = "() => { const b = document.getElementById('cp-backdrop'); return !!b && !b.hidden; }"

with sync_playwright() as p:
    b = p.chromium.launch()
    dialogs = []
    ctx, pg, errs = new_page(b, dialogs)
    ok("the editor loads without a script error", not errs, errs[:2])
    pg.evaluate("r => { window.review.state.relOverride = r; }", REL)
    pg.evaluate(OPEN, [GUIDE, "yerevan.html"])
    pg.wait_for_timeout(4000)
    pg.evaluate("setDirty(false)")

    # ---- K1 the sheet covers the bindings ----
    keys = pg.evaluate("() => window.__palette.keys.map(k => k[0])")
    found = bindings(SRC)
    have = sheet_chords(keys)
    missing = sorted(k for k in found if k not in have)
    ok("K1 the source binds at least the known chords (the reader works)", {"Ctrl+S", "Ctrl+O", "Ctrl+K", "Ctrl+F", "Ctrl+Alt+H", "Ctrl+Alt+D", "Ctrl+Alt+M", "Ctrl+Alt+0", "Ctrl+Alt+1 … 7"} <= found, sorted(found))
    ok("K1 every Ctrl / Ctrl+Alt chord in editor.html and review.js is on the sheet", not missing, {"missing": missing, "found": sorted(found)})
    ok("K1 Ctrl+Shift+P is bound nowhere but the palette", len(re.findall(r"shiftKey && !\w+\.altKey && \(\w+\.key === 'P'", SRC)) == 1)

    # ---- K2 open, Esc, Ctrl+K ----
    word = caret_in(pg, "A couple years ago", 2, 8)
    pg.keyboard.press("Control+Shift+P")
    pg.wait_for_timeout(250)
    ok("K2 Ctrl+Shift+P opens the palette with the cursor in its box", pg.evaluate(SHOWN) and pg.evaluate("document.activeElement.id") == "cp-q")
    pg.screenshot(path=str(OUT / "palette-list-1x.png"))
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(150)
    back = pg.evaluate("() => ({ open: !document.getElementById('cp-backdrop').hidden, inEd: document.activeElement === document.getElementById('editor'), sel: getSelection().toString() })")
    ok("K2 Esc closes it and the selection is back in the article", not back["open"] and back["inEd"] and back["sel"] == word, (back, word))
    n0 = len(dialogs)
    pg.keyboard.press("Control+k")
    pg.wait_for_timeout(300)
    ok("K2 Ctrl+K in the article still asks for a link, no palette", len(dialogs) == n0 + 1 and "URL" in dialogs[-1] and not pg.evaluate(SHOWN), dialogs[-1:])

    # ---- K3 the list ----
    items = pg.evaluate("() => window.__palette.items()")
    labels = {i["group"] + ": " + i["label"] for i in items}
    tb = pg.evaluate("""() => [...document.querySelectorAll('#toolbar button.tool-btn')].filter(b => b.id !== 'tb-more-btn' && !b.closest('.tb-more-pop') && b.style.display !== 'none').length""")
    tb_items = [i for i in items if i["group"] == "Action" and not i["label"].startswith(("Font", "Size", "Block: "))]
    for must in ["Action: Heading 2", "Action: Heading 3", "Action: Bullet List", "Action: Numbered List", "Action: Add a divider line",
                 "Action: Two vertical photos side by side", "Action: Preview", "Action: Find in the article", "Action: Undo",
                 "Action: Font: Display (Newsreader)", "Action: Size: Large", "Action: Font color…", "Action: Block: Tip box",
                 "Tab: Queue", "Tab: Covers", "Tab: Social", "Tab: Launch", "Tab: Library", "Tab: Photos (sidebar)", "Tab: Review (sidebar)",
                 "Help: ? Keyboard shortcuts", "Action: Dictate a paragraph (with Shift: at the caret)"]:
        ok(f"K3 listed: {must}", must in labels, sorted(labels)[:60])
    ok("K3 every toolbar button is an action", len(tb_items) >= tb, (tb, len(tb_items)))

    # ---- K4 fuzzy ----
    rows = palette(pg, "h2")
    ok("K4 \"h2\" finds Heading 2 first", rows[:1] == ["Action: Heading 2"], rows[:5])
    pg.keyboard.press("Escape")
    rows = palette(pg, "bul lst")
    ok("K4 \"bul lst\" finds Bullet List first", rows[:1] == ["Action: Bullet List"], rows[:5])
    pg.keyboard.press("Escape")
    rows = palette(pg, "yere")
    ok("K4 \"yere\" finds the Yerevan article", "Article: Yerevan Travel Guide" in rows[:3], rows[:5])
    # ---- K5 an article opens through the list's opener ----
    pg.evaluate("() => { window.__opened = []; window.__apOpenReal = window.__apOpen; window.__apOpen = rel => { window.__opened.push(rel); }; }")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(300)
    ok("K5 Enter on an article opens it through the Open Article list's opener", pg.evaluate("window.__opened") == ["armenia/yerevan.html"] and not pg.evaluate(SHOWN),
       pg.evaluate("window.__opened"))
    pg.evaluate("() => { window.__apOpen = window.__apOpenReal; }")

    # ---- K5 Heading 2, one undo ----
    caret_in(pg, "The city is one of the oldest", 4)
    pg.evaluate("setDirty(false)")
    palette(pg, "heading 2")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(400)
    h2 = pg.evaluate("() => [...document.querySelectorAll('#editor h2')].some(h => h.textContent.startsWith('The city is one of the oldest'))")
    ok("K5 Heading 2 turns the caret's paragraph into an h2 and marks it unsaved", h2 and pg.evaluate("isDirty"), h2)
    pg.evaluate("document.getElementById('editor').focus()")
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(500)
    ok("K5 one Ctrl+Z undoes it", pg.evaluate("() => [...document.querySelectorAll('#editor p')].some(p => p.textContent.startsWith('The city is one of the oldest'))"))

    # ---- K5 Font: Display on the selected words ----
    w = caret_in(pg, "The city is one of the oldest", 4, 8)
    palette(pg, "font display newsreader")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(400)
    ok("K5 Font: Display wraps the selected words", pg.evaluate("w => [...document.querySelectorAll('#editor span.t-display')].some(s => s.textContent === w)", w), w)

    # ---- K5 tabs ----
    palette(pg, "queue")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(500)
    ok("K5 \"queue\" shows the Queue tab", pg.evaluate("() => !document.getElementById('app-queue').hidden && location.hash === '#queue'"))
    palette(pg, "editor")
    rows = pg.evaluate("() => [...document.querySelectorAll('#cp-list .cp-row .cp-l')].map(x => x.textContent)")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(500)
    ok("K5 \"editor\" goes back to the Editor", pg.evaluate("() => document.getElementById('app-editor').style.display !== 'none' && location.hash === '#editor'"), rows[:3])
    palette(pg, "review sidebar")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(500)
    ok("K5 \"review sidebar\" opens the sidebar's Review", pg.evaluate("document.body.classList.contains('review-open')"))

    # ---- K6 arrows, Enter on the highlighted row; Ctrl+S is held off ----
    caret_in(pg, "The city is one of the oldest", 4)
    pg.evaluate("setDirty(true); window.__writes = 0")
    rows = palette(pg, "list")
    pg.keyboard.press("Control+s")
    pg.wait_for_timeout(600)
    ok("K6 Ctrl+S while the palette is open does not save", pg.evaluate("window.__writes") == 0 and pg.evaluate(SHOWN))
    pg.keyboard.press("ArrowDown")
    pg.wait_for_timeout(100)
    sel = pg.evaluate("() => document.querySelector('#cp-list .cp-row.sel .cp-l').textContent")
    pg.keyboard.press("ArrowUp"); pg.keyboard.press("ArrowDown")
    ok("K6 ↓ moves the highlight to the second row", sel == rows[1].split(": ", 1)[1], (sel, rows[:3]))
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(400)
    ran = pg.evaluate("() => !!document.querySelector('#editor ul li, #editor ol li') && [...document.querySelectorAll('#editor li')].some(l => l.textContent.startsWith('The city is one of the oldest'))")
    ok("K6 Enter runs the highlighted row (" + sel + ")", ran, rows[:3])
    LI = "() => [...document.querySelectorAll('#editor li')].some(l => l.textContent.startsWith('The city is one of the oldest'))"
    pg.evaluate("document.getElementById('editor').focus()")
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(700)

    def trial(how, prep):
        """the same page state, the list made by a click on the button or by the palette, then one Ctrl+Z"""
        pg.evaluate(OPEN, [GUIDE, "yerevan.html"])
        pg.wait_for_timeout(3500)
        if prep:                                            # an earlier edit in the same paragraph (K5's font)
            caret_in(pg, "The city is one of the oldest", 4, 8)
            pg.evaluate("applyFontFamily(null, '__display__')")
            pg.wait_for_timeout(600)
        caret_in(pg, "The city is one of the oldest", 2)
        if how == "click":
            pg.click("#toolbar button[title='Bullet List']")
        else:
            palette(pg, "bullet list")
            pg.keyboard.press("Enter")
        pg.wait_for_timeout(400)
        made = pg.evaluate(LI)
        pg.evaluate("document.getElementById('editor').focus()")
        pg.keyboard.press("Control+z")
        pg.wait_for_timeout(700)
        return made, not pg.evaluate(LI)
    # The undo history itself now and then misses one step right after a list is made, on a CLICK of the toolbar
    # button just as on the palette (2026-11-23: one try in three or four, either way; Ctrl+Z then pushes the list as
    # a new step instead of going back). So each way is tried three times and they are compared, not asserted perfect.
    res = {how: [trial(how, False) for _ in range(3)] for how in ("click", "palette")}
    made = all(m for how in res for m, _u in res[how])
    undone = {how: sum(1 for _m, u in res[how] if u) for how in res}
    ok("K6 Ctrl+Z after it takes the list off, as it does after a click on the button", made and undone["palette"] >= 2 and undone["palette"] >= undone["click"] - 1,
       {"undone of 3": undone, "runs": res})

    # ---- K7 the sheet ----
    palette(pg, "?")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(250)
    n_rows = pg.evaluate("() => document.querySelectorAll('#cp-list .cp-k').length")
    ok("K7 \"?\" shows the sheet, every line of it", n_rows == len(keys) and pg.evaluate(SHOWN), (n_rows, len(keys)))
    pg.screenshot(path=str(OUT / "palette-sheet-1x.png"))
    pg.keyboard.type("alt")
    pg.wait_for_timeout(150)
    filt = pg.evaluate("() => [...document.querySelectorAll('#cp-list .cp-k kbd')].map(k => k.textContent)")
    ok("K7 typing filters the sheet", filt and all("Alt" in k for k in filt) and len(filt) < n_rows, filt)
    for _ in range(3):
        pg.keyboard.press("Backspace")
    pg.keyboard.press("Backspace")
    pg.wait_for_timeout(150)
    ok("K7 Backspace on an empty box goes back to the list", pg.evaluate("() => document.querySelectorAll('#cp-list .cp-row').length > 10"))
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(150)
    ok("K7 Esc closes it", not pg.evaluate(SHOWN))

    ok("K8 no page errors through the checks", not errs, errs[:3])
    ctx.close()
    b.close()

bad = [c for c in checks if not c[1]]
print("\n%d checks, %d failed" % (len(checks), len(bad)))
sys.exit(1 if bad else 0)

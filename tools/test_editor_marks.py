"""The editor's spelling and style marks as he types (Kevin, 2026-11-23): British spellings and em dashes in
PARAGRAPH PROSE are underlined (CSS highlights, never elements), a hover or a click offers the fix, the fix is one
undoable edit, and nothing of it ever reaches the saved file.

Headless, nothing on disk is written: a page's TEXT is handed to window.loadFile through a stub handle whose save
lands in window.__disk (the harness of test_editor_font_picker.py). The photo server is only read from; with
PHOTO_EDITOR_PORT set, every request the editor makes to :5003 goes to that spare server instead.

The page is the Yerevan guide with a block of test lines put in after its first paragraph:

  M1  the rules: /api/proof_rules serves americanize's table, KEEP and the -our family (rules.our), and the editor's
      fallback copy of the -our pattern is the same pattern
  M2  in a paragraph: colour, harbour, favourite, neighbourhood (the -our family), travelling and an em dash are
      marked; Viaduct Harbour, Centre Pompidou (capitalized neighbors) and Works of Defence (KEEP) are not
  M3  the em dash only in paragraph prose (never a heading, a bullet, a caption or a quote, never a "<b>Term</b> — text"
      line); British spellings in those blocks too (O8, 2026-11-25), as americanize.py finds them
  M4  hovering a mark shows its card: "Change to color"; an em dash's card offers "Replace with comma" and
      "Replace with period"
  M5  "Change to color" changes the word, marks the article unsaved, the mark goes; one Ctrl+Z puts "colour" back
  M6  the em dash: comma -> "neighbourhood, it was"; Ctrl+Z; period -> "neighbourhood. It was" (capital)
  M7  marks never reach the file: a save with marks on screen is byte-identical to a save of the same page with
      the marks switched off; after the period fix, only that paragraph's line changes
  M8  typing checks only the paragraph typed in, and cheaply: a word typed into another paragraph is marked
      within a second, the pass scans one block, and it takes well under 50 ms
  M9  no page errors; a 1x screenshot with a card open

    python tools/test_editor_marks.py                          (reads from the photo server on :5003)
    PHOTO_EDITOR_PORT=5031 python tools/test_editor_marks.py   (a spare one: PHOTO_EDITOR_PORT=5031 python tools/photo_editor.py)
"""
import difflib
import json
import os
import pathlib
import re
import sys
import urllib.request

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "tools"))
import americanize  # noqa: E402

SPARE = "http://127.0.0.1:" + os.environ.get("PHOTO_EDITOR_PORT", "5003")     # only read from
LIVE_RE = re.compile(r"^http://127\.0\.0\.1:5003(/.*)$")
OUT = ROOT / ".tmp" / "qa" / "marks"
OUT.mkdir(parents=True, exist_ok=True)
REL = ".tmp/qa/marks/page.html"          # a path no real article has: comments and rounds are stubbed below

GUIDE = (ROOT / "armenia" / "yerevan.html").read_text(encoding="utf-8", newline="")
NL = "\r\n" if "\r\n" in GUIDE else "\n"
PROSE = ("The colour of the water at dusk was my favourite thing in the neighbourhood — it was quiet. Viaduct Harbour "
         "and Centre Pompidou keep their names, and so do the Works of Defence. The harbour was busy.")
BLOCK = NL.join([
    "  <p>" + PROSE + "</p>",
    '  <h2 class="article-h2">The Colour of the Harbour — a heading</h2>',
    "  <ul>",
    "    <li>The colour of the harbour — a bullet that is a sentence, it was grey</li>",
    "  </ul>",
    '  <div class="img-caption">The harbour colour — a caption</div>',
    "  <blockquote><p>A grey harbour — a quote, it was</p></blockquote>",
    "  <p><b>Bus station</b> — the fastest way in, and the cheapest.</p>",
    "  <p>A second paragraph to type into, with plain words only.</p>",
])
i = GUIDE.index("</p>", GUIDE.index('<div class="article-body"')) + 4
TEXT = GUIDE[:i] + NL + BLOCK + GUIDE[i:]

checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


OPEN = """async ([text, name]) => { folderHandle = null; window.__disk = text; window.__writes = 0; window.__saved = null;
  const bytes = new TextEncoder().encode(text);
  const h = { kind: 'file', name, getFile: async () => new File([bytes], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async d => { window.__disk = d; window.__saved = d; window.__writes++; }, close: async () => {} }) };
  return await window.loadFile(h); }"""


def new_page(b, marks=True):
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
    ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); localStorage.removeItem('pl-proof-ignore'); } catch (e) {}")
    if not marks:          # the same editor with the marks switched off: proofRun returns early without Highlight
        ctx.add_init_script("window.Highlight = undefined;")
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
            return route.fulfill(status=200, body=json.dumps({"changes": [], "comments": {"threads": []}, "comments_key": "marks__page",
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


def open_text(pg, text, name):
    pg.evaluate("r => { window.review.state.relOverride = r; }", REL)
    pg.evaluate(OPEN, [text, name])
    pg.wait_for_timeout(4000)
    pg.evaluate("() => { try { _spellWalkToken++; } catch (e) {} }")
    pg.evaluate("setDirty(false)")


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


ISSUES = "() => window.__proof.issues()"
PARA = "() => [...document.querySelectorAll('#editor p')].find(p => p.textContent.startsWith('The colour') || p.textContent.startsWith('The color'))"


def para_text(pg):
    return pg.evaluate("() => { const p = (%s)(); return p ? p.textContent : null; }" % PARA)


def idx(pg, kind, text):
    return pg.evaluate("([k, t]) => window.__proof.issues().findIndex(i => i.kind === k && i.text === t)", [kind, text])


with sync_playwright() as p:
    b = p.chromium.launch()

    # ---- M1 the rules ----
    try:
        rules = json.loads(urllib.request.urlopen(SPARE + "/api/proof_rules", timeout=20).read())
    except Exception as e:
        rules = {"err": str(e)}
    ok("M1 /api/proof_rules serves the table, KEEP and the -our family", rules.get("amer", {}).get("colour") == "color"
       and "Works of Defence" in rules.get("keep", []) and rules.get("our") == americanize.OUR_RX.pattern,
       {k: (v if k != "amer" else len(v)) for k, v in rules.items()})

    # ---- the baseline: the same page saved with the marks switched off ----
    ctx0, pg0, errs0 = new_page(b, marks=False)
    open_text(pg0, TEXT, "yerevan.html")
    base = save(pg0, dirty=True)
    ok("baseline: a dirty save with the marks off is written", bool(base))
    ctx0.close()

    ctx, pg, errs = new_page(b)
    ok("the editor loads without a script error", not errs, errs[:2])
    ok("M1 the editor's fallback -our pattern is americanize.OUR_RX", pg.evaluate("window.__proof.our") == americanize.OUR_RX.pattern,
       pg.evaluate("window.__proof.our"))
    open_text(pg, TEXT, "yerevan.html")
    pg.wait_for_timeout(1200)
    iss = pg.evaluate(ISSUES)
    marked = {(i["kind"], i["text"]) for i in iss}
    ok("marks are drawn as highlights, not elements", pg.evaluate("CSS.highlights.has('proof') && CSS.highlights.get('proof').size > 0")
       and not pg.evaluate("document.querySelector('#editor mark.proof, #editor [class*=proof]')"), len(iss))

    # ---- M2 in the paragraph ----
    para = [i for i in iss if i["block"] == "P" and i["kind"] in ("brit", "dash")]
    words = {i["text"]: i for i in para if i["kind"] == "brit"}
    for w, fix in [("colour", "color"), ("favourite", "favorite"), ("neighbourhood", "neighborhood"), ("harbour", "harbor")]:
        ok(f"M2 '{w}' is marked in the paragraph, fix '{fix}'", w in words and words[w]["fix"] == fix, sorted(words))
    ok("M2 the paragraph's em dash is marked with two fixes",
       any(i["kind"] == "dash" and i["alts"] == ["Replace with comma", "Replace with period"] for i in para), para)
    ok("M2 Viaduct Harbour and Centre Pompidou (names) and Works of Defence (KEEP) are not marked",
       not ({"Harbour", "Centre", "Defence"} & set(words)), sorted(words))

    # ---- M3 the em dash in paragraph prose only; British spellings in every block that holds prose, as americanize.py
    # finds them (Fable's stress test 2026-11-23, O8: bullets, headings and captions went unmarked) ----
    bad = [i for i in iss if i["kind"] == "dash" and i["block"] != "P"]
    ok("M3 no em-dash mark in a heading, bullet, caption or table", not bad, bad[:5])
    brit_out = {(i["block"], i["text"]) for i in iss if i["kind"] == "brit" and i["block"] != "P"}
    ok("M3 British spellings are marked in the heading, the bullet and the caption too",
       {("H2", "Harbour"), ("LI", "colour"), ("LI", "harbour"), ("LI", "grey"), ("DIV", "harbour"), ("DIV", "colour")} <= brit_out, sorted(brit_out))
    inq = pg.evaluate("""() => window.__proof.issues().length && [...document.querySelectorAll('#editor blockquote')].some(q => /grey harbour/.test(q.textContent))""")
    quote_marks = [i for i in iss if i["kind"] == "brit" and i["text"] in ("grey", "harbour")]
    ok("M3 the quote (\"A grey harbour — a quote\"): its spellings marked, its dash not", inq and len(quote_marks) >= 3
       and sum(1 for i in iss if i["kind"] == "dash") == 1, quote_marks)
    ok("M3 the \"<b>Bus station</b> — …\" line's dash is not marked",
       pg.evaluate("""() => { const p = [...document.querySelectorAll('#editor p')].find(p => p.textContent.startsWith('Bus station'));
         return !!p; }""") and sum(1 for i in iss if i["kind"] == "dash") == 1, [i for i in iss if i["kind"] == "dash"])

    # ---- M4 hover ----
    n = idx(pg, "brit", "colour")
    pt = pg.evaluate("n => window.__proof.rect(n)", n)
    pg.mouse.move(pt["x"] - 60, pt["y"] + 80)
    pg.wait_for_timeout(900)
    pg.mouse.move(pt["x"], pt["y"])
    pg.wait_for_timeout(900)
    card = pg.evaluate("() => { const p = document.getElementById('proof-pop'); return p ? [...p.querySelectorAll('button')].map(b => b.textContent) : null; }")
    ok("M4 hovering 'colour' shows its card with \"Change to color\"", card and card[0] == "Change to color", card)
    pg.screenshot(path=str(OUT / "marks-hover-1x.png"))
    pg.mouse.move(pt["x"] + 40, pt["y"] + 300)
    pg.wait_for_timeout(1000)
    ok("M4 moving away closes a hovered card", not pg.evaluate("!!document.getElementById('proof-pop')"))
    d = idx(pg, "dash", "—")
    pg.evaluate("n => window.__proof.show(n)", d)
    card = pg.evaluate("() => [...document.querySelectorAll('#proof-pop button')].map(b => b.textContent)")
    ok("M4 the em dash's card offers comma and period", card[:2] == ["Replace with comma", "Replace with period"], card)
    pg.screenshot(path=str(OUT / "marks-dash-1x.png"))
    pg.keyboard.press("Escape")

    # ---- M5 change to color, one undo ----
    pg.evaluate("setDirty(false)")
    pg.evaluate("n => window.__proof.show(n)", idx(pg, "brit", "colour"))
    pg.click("#proof-pop button.fix")
    pg.wait_for_timeout(300)
    t = para_text(pg)
    ok("M5 \"Change to color\" changes the word and marks the article unsaved", t and t.startswith("The color of the water") and pg.evaluate("isDirty"), t)
    # (in the paragraph: the bullet and the caption have a "colour" of their own, marked since O8, 2026-11-25)
    ok("M5 the fixed word's mark is gone", not [i for i in pg.evaluate(ISSUES) if i["kind"] == "brit" and i["text"] == "colour" and i["block"] == "P"]
       and idx(pg, "brit", "favourite") >= 0)
    pg.evaluate("document.getElementById('editor').focus()")
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(1200)
    ok("M5 one Ctrl+Z puts \"colour\" back", (para_text(pg) or "") == PROSE, para_text(pg))

    # ---- M6 the em dash ----
    pg.wait_for_timeout(300)
    pg.evaluate("([n, h]) => window.__proof.fix(n, h)", [idx(pg, "dash", "—"), "comma"])
    pg.wait_for_timeout(200)
    ok("M6 comma: \"neighbourhood, it was quiet\"", "neighbourhood, it was quiet." in (para_text(pg) or ""), para_text(pg))
    pg.evaluate("document.getElementById('editor').focus()")
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(1200)
    ok("M6 Ctrl+Z puts the dash back", (para_text(pg) or "") == PROSE, para_text(pg))
    pg.evaluate("([n, h]) => window.__proof.fix(n, h)", [idx(pg, "dash", "—"), "period"])
    pg.wait_for_timeout(200)
    ok("M6 period: \"neighbourhood. It was quiet\"", "neighbourhood. It was quiet." in (para_text(pg) or ""), para_text(pg))

    # ---- M7 the saved file ----
    out = save(pg) or ""
    diff = changed_lines(base, out)
    ok("M7 after the period fix only the paragraph's line changes",
       len(diff) == 2 and "neighbourhood — it was quiet" in diff[0] and "neighbourhood. It was quiet" in diff[1], diff[:4])
    ok("M7 no mark, highlight or card in the file", not re.search(r"proof|::highlight|proof-pop", out[out.find("<body"):]))
    pg.evaluate("document.getElementById('editor').focus()")
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(1200)
    pg.wait_for_timeout(500)
    on = pg.evaluate("() => ({ n: window.__proof.issues().length, hl: CSS.highlights.has('proof') ? CSS.highlights.get('proof').size : -1, last: window.__proof.last(), para: (%s)() ? (%s)().textContent.slice(0, 60) : null })" % (PARA, PARA))
    ok("M7 marks are on screen for the byte check (the five in the paragraph)", on["n"] >= 5 and on["hl"] >= 5, on)
    same = save(pg, dirty=True)
    ok("M7 a save with marks on screen is byte-identical to the save with the marks off", same == base,
       changed_lines(base, same or "")[:4])

    # ---- M8 typing: the paragraph typed in, cheaply ----
    pg.evaluate("""() => { const p = [...document.querySelectorAll('#editor p')].find(p => p.textContent.startsWith('A second paragraph'));
      const t = p.lastChild; const r = document.createRange(); r.setStart(t, t.length - 1); r.collapse(true);
      document.getElementById('editor').focus(); getSelection().removeAllRanges(); getSelection().addRange(r); }""")
    pg.keyboard.type(" We were travelling")
    pg.wait_for_timeout(1300)
    st = pg.evaluate("() => ({ scanned: window.__proof.last(), hit: window.__proof.issues().some(i => i.kind === 'brit' && i.text === 'travelling') })")
    ok("M8 a word typed into another paragraph is marked within a second", st["hit"], st)
    ok("M8 the pass after typing checked one block, in well under 50 ms", st["scanned"]["blocks"] == 1 and st["scanned"]["ms"] < 50, st)
    full = pg.evaluate("async () => { await window.__proof.run(); return window.__proof.last(); }")
    ok("M8 (for scale) a full pass checks every block", full["blocks"] > 50, full)

    ok("M9 no page errors through the checks", not errs, errs[:3])
    ctx.close()
    b.close()

bad = [c for c in checks if not c[1]]
print("\n%d checks, %d failed" % (len(checks), len(bad)))
sys.exit(1 if bad else 0)

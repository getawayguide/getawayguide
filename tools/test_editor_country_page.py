"""A country page opens in the editor and saves only what was typed (Kevin, 2026-12-30: "we should build the ability to view
that country page in the editor so I can edit directly").

A country page (<country>/index.html, Drafts/<folder>/<country>/index.html) has no .article-body, so loadFile alerted
"Only article pages can be edited here" and nothing opened. It now opens as a view of its own (editor.html, "the country
page"): the hero's title and subtitle in the masthead, the Places to visit row, and every article card with its photo at
its crop. A card's tag and title take typing; a save puts each changed text back by its place among the cards and the
hero by the head's line patch, so every other byte stays as the file has it.

Headless, nothing on disk is written: the live Armenia country page's TEXT is handed to window.loadFile through a stub
handle whose save lands in window.__saved. The photo server is only read from (tools/editor_stub_server.py). The checks
run again on the same page mis-nested the way Tunisia's draft was on 2026-12-30 (a retired card's body left without its
card, and a closing tag too many that puts the cards after it outside the grid), and, where the drafts repo is linked in,
on Tunisia's draft as it is now.

  C0  redline names the comments of a draft country page tunisia__index
  C1  the page opens: no alert, the masthead has the title and subtitle, every card is drawn, its tag and title editable
  C2  the cards show their photos at the page's crop, from the photo server, with the file name, the crops and Open article
  C3  a save with nothing typed writes nothing
  C4  a new subtitle: only that line of the file changes
  C5  a new tag on the third of three "Day Trip Guide" cards (or the page's last card): only that line changes; "&" is
      written as &amp;; the onclick, style and data-bgfit of every card are byte-for-byte as the file had them
  C6  a second edit after a save compares with what was written (the field's text then, not at the open)
  C7  Enter leaves the field and a pasted line break comes in as a space: the file keeps one line per field
  C8  an emptied title is refused: nothing is written, and a notice says why
  C9  an article opened next is an article again: canvas editable, the country note gone
  C10 (the mis-nested page) the card body without its card is drawn and named in the note, its text is not editable, and a save
      elsewhere leaves the fragment and the stray closing tag exactly as they are

    python tools/test_editor_country_page.py                          (the read-only stand-in server)
    PHOTO_EDITOR_PORT=5023 python tools/test_editor_country_page.py   (a spare photo server)
"""
import difflib
import html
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
from editor_stub_server import photo_api, laptop_guard  # noqa: E402
import redline  # noqa: E402
SPARE = photo_api().base
GUARD = laptop_guard(SPARE)
LIVE_RE = re.compile(r"^http://127\.0\.0\.1:5003(/.*)$")
ARMENIA = (ROOT / "armenia" / "index.html").read_text(encoding="utf-8", newline="")


def mis_nested(text, after=3):
    """the page as Tunisia's draft had it on 2026-12-30, after its Star Wars card was retired by hand: the card's opening
    tag gone, its overlay and body left in the grid, and its closing tag left too, which ends the grid early, so every
    card after it sits outside the grid on the published page"""
    ends = [m.end() for m in re.finditer(r'      <div class="country-article-card"[^>]*>\n[\s\S]*?\n      </div>\n', text)]
    at = ends[after - 1]
    frag = ('      <div class="country-article-card-overlay"></div>\n        <div class="country-article-card-body">\n'
            '          <div class="country-article-card-tag">Experience Guide</div>\n'
            '          <h3 class="country-article-card-title">A Retired Card \u2014 Left Behind</h3>\n        </div>\n      </div>\n')
    return text[:at] + frag + text[at:]


PAGES = [("armenia/index.html", ARMENIA), ("Drafts/Upcoming/qa/index.html", mis_nested(ARMENIA).replace("'../Images/", "'../../../Images/"))]   # a draft is 3 deep
TUN = ROOT / "Drafts" / "Upcoming" / "tunisia" / "index.html"
if TUN.is_file():                                  # where the drafts repo is linked in: Tunisia's draft as it is now
    PAGES.append(("Drafts/Upcoming/tunisia/index.html", TUN.read_text(encoding="utf-8", newline="")))
ARTICLE = (ROOT / "armenia" / "yerevan.html").read_text(encoding="utf-8", newline="")

checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


OPEN = """async ([text, name, rel]) => { folderHandle = null; window.__disk = text; window.__saved = null;
  const h = { kind: 'file', name, __rel: rel, getFile: async () => new File([new TextEncoder().encode(window.__disk)], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async d => { window.__disk = d; window.__saved = d; }, close: async () => {} }) };
  return await window.loadFile(h); }"""
VIEW = """() => { const ed = document.getElementById('editor'), m = document.getElementById('ed-masthead');
  const n = document.getElementById('notice-country');
  return { country: !!window.__countryOpen, cards: ed.querySelectorAll('.country-article-card').length,
    editable: ed.querySelectorAll('[data-cp-k][contenteditable]').length, fields: ed.querySelectorAll('[data-cp-k]').length,
    edCE: ed.contentEditable, title: m && !m.hidden ? (m.querySelector('[data-mh=title]') || {}).textContent : null,
    lead: m && !m.hidden ? (m.querySelector('[data-mh=lead]') || {}).textContent : null,
    note: n ? n.textContent : '', places: ed.querySelectorAll('.country-places-row .country-place-btn').length,
    bgs: [...ed.querySelectorAll('.country-article-card')].map(c => c.style.background || c.getAttribute('style')),
    chips: [...ed.querySelectorAll('.cp-chip')].map(c => c.textContent), opens: [...ed.querySelectorAll('[data-cp-open]')].map(b => b.getAttribute('data-cp-open')),
    broken: [...ed.querySelectorAll('.cp-broken [data-cp-k]')].map(e => [e.textContent, e.isContentEditable]),
    brokenK: [...ed.querySelectorAll('.cp-broken [data-cp-k]')].map(e => +e.getAttribute('data-cp-k')),
    dirty: isDirty, status: document.getElementById('save-status').textContent }; }"""
TYPE = """([sel, k, val]) => { const el = sel === 'lead' ? document.querySelector('#ed-masthead [data-mh=lead]')
    : sel === 'title' ? document.querySelector('#ed-masthead [data-mh=title]') : document.querySelector('#editor [data-cp-k="' + k + '"]');
  el.focus(); const r = document.createRange(); r.selectNodeContents(el); const s = getSelection(); s.removeAllRanges(); s.addRange(r);
  document.execCommand('insertText', false, val); return el.textContent; }"""


def new_page(b):
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
    pg = ctx.new_page()
    errs, dialogs, asked = [], [], []
    pg.on("pageerror", lambda e: errs.append(str(e)[:300]))

    def on_dialog(d):
        dialogs.append(d.message)
        d.dismiss()
    pg.on("dialog", on_dialog)
    H = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}

    def handler(route):
        req = route.request
        u = req.url
        if req.method == "OPTIONS":
            return route.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Access-Control-Allow-Methods": "*"})
        if req.resource_type == "image" and "/site/" in u:
            asked.append(u)
            return route.fulfill(status=200, body=b"", headers={"Content-Type": "image/png", "Access-Control-Allow-Origin": "*"})
        if "/comments/" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps({"threads": []}), headers=H)
        if "/review/for" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps({"changes": [], "comments": {"threads": []}, "comments_key": "qa__index", "decided": [], "decisions": {}, "slug": None}), headers=H)
        if req.method == "POST":
            return route.fulfill(status=200, body='{"ok":true,"queued":[],"threads":[],"decisions":{},"kept":[],"warn":[],"why":[]}', headers=H)
        m = LIVE_RE.match(u)
        if m:
            return route.continue_(url=SPARE + m.group(1))
        return route.fallback()
    pg.route(re.compile(r"^http://127\.0\.0\.1:(5003|%s)/.*" % SPARE.rsplit(":", 1)[1]), handler)
    pg.goto(SPARE + "/browser", wait_until="domcontentloaded")
    pg.wait_for_timeout(1500)
    return ctx, pg, errs, dialogs, asked


def open_text(pg, text, name, rel, wait=2500):
    pg.evaluate("r => { window.review.state.relOverride = r; }", rel)
    pg.evaluate(OPEN, [text, name, rel])
    pg.wait_for_timeout(wait)


def save(pg, wait=1500):
    pg.evaluate("() => { window.__saved = null; return window.saveFile(); }")
    pg.wait_for_timeout(wait)
    return pg.evaluate("window.__saved")


def changed_lines(a, b):
    """the lines that differ between two texts, as (old, new) pairs"""
    al, bl = a.split("\n"), b.split("\n")
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, al, bl, autojunk=False).get_opcodes():
        if op != "equal":
            out.append(("\n".join(al[i1:i2]), "\n".join(bl[j1:j2])))
    return out


CARD_TAG_RE = re.compile(r'<div class="country-article-card"[^>]*>')
FIELD_RE = re.compile(r'<(div|h3)\b[^>]*\bclass="country-article-card-(tag|title)"[^>]*>([^<]*)</\1>')


def run_page(pg, dialogs, asked, rel, text):
    short = rel.split("/")[-2]
    fields = [(m.group(2), m.group(3)) for m in FIELD_RE.finditer(text)]
    cards = CARD_TAG_RE.findall(text)
    del dialogs[:], asked[:]
    open_text(pg, text, "index.html", rel)
    v = pg.evaluate(VIEW)
    ok("C1 %s opens as a country page, no alert" % short, v["country"] and not dialogs and v["edCE"] == "false", (dialogs, v["country"], v["edCE"]))
    h1 = re.search(r'<h1 class="country-hero-title">([^<]*)</h1>', text).group(1)
    ok("C1 %s: the masthead has the title and the subtitle" % short, v["title"] == h1 and v["lead"] and len(v["lead"]) > 40, (v["title"], (v["lead"] or "")[:80]))
    orphans = len(re.findall(r'</div>\s*<div class="country-article-card-overlay"></div>', text))
    ok("C1 %s: every card is drawn (%d) and the Places row is there" % (short, len(cards)), v["cards"] == len(cards) + orphans and v["places"] >= 1, (v["cards"], len(cards), orphans, v["places"]))
    want_edit = len(fields) - 2 * orphans
    ok("C1 %s: every card's tag and title is editable (%d)" % (short, want_edit), v["editable"] == want_edit and v["fields"] == len(fields), (v["editable"], v["fields"], len(fields)))
    first = cards[0]
    m = re.search(r"url\('([^']+\.jpg)'\)\s*([^/;]*)", first)
    shown = m.group(1).replace("../", "").split("/")[-1] if m else ""
    ok("C2 %s: card photos come from the photo server at the page's crop" % short,
       m and shown in v["bgs"][0] and "/site/Images/web/" in v["bgs"][0] and m.group(2).strip().split()[0] in v["bgs"][0], (v["bgs"][:1], first[:200]))
    ok("C2 %s: each card names its photo and crop and offers Open article" % short,
       shown in v["chips"][0] and "card " in v["chips"][0] and len(v["opens"]) == len(cards) and all(o.endswith(".html") for o in v["opens"]), (v["chips"][:2], v["opens"][:3]))
    ok("C2 %s: Open article points into the page's own folder" % short, v["opens"][0].startswith(rel.rsplit("/", 1)[0] + "/"), v["opens"][:2])
    ok("C3 %s: a save with nothing typed writes nothing" % short, save(pg) is None)

    # C4 the subtitle
    pg.evaluate(TYPE, ["lead", 0, "A new subtitle for the test, with a comma, and an apostrophe: it's here."])
    s1 = save(pg) or ""
    ch = changed_lines(text, s1)
    ok("C4 %s: a new subtitle changes that one line only" % short, len(ch) == 1 and "country-hero-desc" in ch[0][0] and "it's here." in ch[0][1], ch[:3])

    # C5 a tag on a repeated value
    tags = [i for i, (k, t) in enumerate(fields) if k == "tag"]
    vals = [fields[i][1] for i in tags]
    rep = next((t for t in vals if vals.count(t) >= 3), None) or next((t for t in vals if vals.count(t) >= 2), None)
    k = [i for i in tags if fields[i][1] == rep][-1] if rep else tags[-1]
    if v["broken"]:                                  # a tag of a whole card, not the body that lost its card
        bad = set(v["brokenK"])
        k = [i for i in tags if (fields[i][1] == rep or not rep) and i not in bad][-1]
    pg.evaluate(TYPE, ["field", k, "Tag & Test"])
    s2 = save(pg) or ""
    ch = changed_lines(s1, s2)
    ok("C5 %s: a new tag on a repeated value (%r) changes that one line only, & as &amp;" % (short, rep),
       len(ch) == 1 and ch[0][1].strip() == '<div class="country-article-card-tag">Tag &amp; Test</div>' and (rep or "") in ch[0][0], ch[:3])
    ok("C5 %s: every card's opening tag (onclick, style, data-bgfit) is byte-for-byte the file's" % short, CARD_TAG_RE.findall(s2) == cards)
    # C6 a second edit compares with what was written
    pg.evaluate(TYPE, ["field", k, "Tag Again"])
    s3 = save(pg) or ""
    ch = changed_lines(s2, s3)
    ok("C6 %s: a second edit after a save changes that line again, from what was written" % short,
       len(ch) == 1 and "Tag &amp; Test" in ch[0][0] and "Tag Again" in ch[0][1], ch[:3])
    # C7 Enter and a pasted break
    pg.evaluate("""k => { const el = document.querySelector('#editor [data-cp-k="' + k + '"]'); el.focus();
      const r = document.createRange(); r.selectNodeContents(el); r.collapse(false); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }""", k)
    pg.keyboard.press("Enter")
    pg.evaluate("""k => { const el = document.querySelector('#editor [data-cp-k="' + k + '"]'); el.focus();
      const r = document.createRange(); r.selectNodeContents(el); r.collapse(false); const s = getSelection(); s.removeAllRanges(); s.addRange(r);
      const dt = new DataTransfer(); dt.setData('text/plain', ' line one\\nline two'); el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true })); }""", k)
    s4 = save(pg) or ""
    ch = changed_lines(s3, s4)
    ok("C7 %s: Enter adds no line; a pasted break comes in as a space" % short,
       len(ch) == 1 and ch[0][1].strip() == '<div class="country-article-card-tag">Tag Again line one line two</div>', ch[:3])
    # C8 an emptied title
    t_k = next(i for i, (kk, t) in enumerate(fields) if kk == "title" and i > k - 2)
    pg.evaluate(TYPE, ["field", t_k, ""])
    s5 = save(pg)
    note = pg.evaluate("() => { const n = document.getElementById('notice-country-save'); return n ? n.textContent : ''; }")
    ok("C8 %s: an emptied card title is refused, nothing written, and a notice says why" % short, s5 is None and "left empty" in note and pg.evaluate("isDirty"), (s5 and s5[:80], note))
    pg.evaluate(TYPE, ["field", t_k, html.unescape(fields[t_k][1])])
    s6 = save(pg) or ""
    ok("C8 %s: typed back as it was, the save writes the file unchanged (its entities kept), and the notice goes" % short, changed_lines(s4, s6) == [] and s6 == s4 and not pg.evaluate("() => !!document.getElementById('notice-country-save')"),
       changed_lines(s4, s6)[:2])
    if v["broken"]:
        ok("C10 %s: the card body without its card is drawn, read-only, and named in the note" % short,
           all(not e for _, e in v["broken"]) and "no card around it" in v["note"] and "outside the card grid" in v["note"], (v["broken"], v["note"][:300]))
        frag = re.search(r'      </div>\n      <div class="country-article-card-overlay"></div>[\s\S]*?</div>\n      </div>\n', text.replace("\r\n", "\n"))
        ok("C10 %s: after the saves, the fragment and the stray closing tag are exactly as the file had them" % short, frag and frag.group(0) in s6, frag and frag.group(0)[:120])
    return text


def main():
    ok("C0 redline names a draft country page's comments tunisia__index", redline.comments_key("Drafts/Upcoming/tunisia/index.html") == "tunisia__index",
       redline.comments_key("Drafts/Upcoming/tunisia/index.html"))
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx, pg, errs, dialogs, asked = new_page(b)
        for rel, text in PAGES:
            try:
                run_page(pg, dialogs, asked, rel, text)
            except Exception as e:
                ok("checks on " + rel + " ran", False, repr(e)[:500])
        open_text(pg, ARTICLE, "yerevan.html", "armenia/yerevan.html", wait=3000)
        st = pg.evaluate("""() => ({ country: !!window.__countryOpen, ce: document.getElementById('editor').contentEditable,
          note: !!document.getElementById('notice-country'), view: !!document.querySelector('#editor .cp-view') })""")
        ok("C9 an article opened next is an article again: canvas editable, the country note gone", not st["country"] and st["ce"] == "true" and not st["note"] and not st["view"], st)
        ok("no page errors through the checks", not errs, errs[:3])
        ok("no alert through the checks", not dialogs, dialogs[:3])
        ctx.close()
        ok(*GUARD.check())
        b.close()
    failed = [c for c in checks if not c[1]]
    print("\n%d checks, %d failed" % (len(checks), len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

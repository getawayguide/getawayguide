"""A cover picked in Covers reaches a page whose banner is not a hero photo yet (2026-12-16).

Covers (tools/hero_picker.py) builds the hero files and posts {type:'heroes-saved', ...} to the editor, which writes the
new hero into the page (originalHTML) and marks the article unsaved. A new country's drafts start on a placeholder
banner (Images/web/dest-cards/<country>.jpg), and the branch that handles it (2026-12-01, Tunis) never ran: the \\b word
boundaries of its regular expression had been written into editor.html as raw backspace characters (0x08), so the
banner was never found. Kevin's picks for Bizerte (12-15) and Djerba (12-16) ended in an alert() and were lost
("I added a cover to Djerba last night, what happened to it?", "have fable fix this").

Headless, nothing on disk is written: the live Yerevan guide's TEXT (its banner changed in memory) is handed to
window.loadFile through a stub handle whose save lands in window.__saved, and the picker's message is dispatched from
the Covers origin, as the frame would post it. The photo server is only read from (tools/editor_stub_server.py).

  H0  editor.html holds no raw control characters (a \\b or \\u0001 typed as the character itself)
  H1  a placeholder banner (dest-cards/<country>.jpg): the pick is written in (banner URL, crop position, crop rules),
      the article is unsaved, no alert; the save writes it
  H2  a banner on a plain archive photo (Bizerte's case): the same
  H3  a page that already has a hero: its files are renamed to the new slug, as before
  H4  a page with no banner photo at all: nothing changes, and it says so in a notice that stays on screen, not an alert
  H5  a hero built for another article is still refused (notice), and the page is left alone
  H6  a later pick that goes in clears the "not in this article" notice

    python tools/test_editor_hero_placeholder.py                          (the read-only stand-in server)
    PHOTO_EDITOR_PORT=5023 python tools/test_editor_hero_placeholder.py   (a spare photo server)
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
sys.path.insert(0, str(ROOT / "tools"))
from editor_stub_server import photo_api, laptop_guard  # noqa: E402
SPARE = photo_api().base
GUARD = laptop_guard(SPARE)
LIVE_RE = re.compile(r"^http://127\.0\.0\.1:5003(/.*)$")
REL = "armenia/yerevan.html"
PAGE = ROOT / "armenia" / "yerevan.html"
TEXT = PAGE.read_text(encoding="utf-8", newline="")          # read only; every save lands in window.__saved
OLD = "../Images/web/Armenia/hero-yerevan.jpg"
BANNER = "class=\"article-hero gg-banner\" style=\"background:url('%s')" % OLD
assert TEXT.count(BANNER) == 1, "the Yerevan guide's banner is not the one this test was written on"
NEW = "../Images/web/Armenia/hero-qa-pick"                   # what Covers would have built: web + '/hero-' + slug
MSG = {"type": "heroes-saved", "rel": REL, "slug": "qa-pick", "web": "Images/web/Armenia", "country": "Armenia", "scrim": 62,
       "positions": {"desktop": "50% 48.3%", "laptop": "50% 50%", "phone": "50% 53.4%"}, "angle": 0, "flip": ""}


def no_hero(text, banner_url):
    """the page as a new draft has it: no hero-tiers rules, no hero-* file anywhere, the banner on banner_url (None: no photo)"""
    t = re.sub(r'<style id="hero-tiers">[\s\S]*?</style>\n?', "", text, count=1)
    t = t.replace(BANNER, "class=\"article-hero gg-banner\" style=\"background:url('%s')" % banner_url if banner_url
                  else "class=\"article-hero gg-banner\" style=\"background:#22312b", 1)
    t = t.replace("hero-yerevan", "qa-none")                 # the band rules, og:image and the like: no hero-* name is left
    assert "hero-yerevan" not in t
    return t


checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


OPEN = """async ([text, name]) => { folderHandle = null; window.__disk = text; window.__saved = null;
  const bytes = new TextEncoder().encode(text);
  const h = { kind: 'file', name, getFile: async () => new File([new TextEncoder().encode(window.__disk)], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async d => { window.__disk = d; window.__saved = d; }, close: async () => {} }) };
  return await window.loadFile(h); }"""
# the picker's message, from the Covers origin (the frame's own; under the cloud editor that is the editor's origin)
PICK = """([msg, rel]) => { window.__articleRel = rel;
  const H = window.__COVERS_ORIGIN || 'http://127.0.0.1:5004';
  const origin = (() => { try { return new URL(H, location.href).origin; } catch (e) { return H; } })();
  window.dispatchEvent(new MessageEvent('message', { origin, data: msg })); }"""
STATE = """() => { const h = window.__getOriginalHTML(); const n = document.getElementById('notice-hero');
  const tag = (/<[^>]*class="article-hero gg-banner"[^>]*>/.exec(h) || [''])[0];
  return { tag: tag.slice(0, 260), dirty: isDirty, status: document.getElementById('save-status').textContent, slug: window.__heroSlugOf(h),
    rules: /crop positions from the hero picker/.test(h), cards: (h.match(/dest-cards/g) || []).length,
    notice: n ? n.textContent : null, noticeShown: !!n && n.getBoundingClientRect().height > 0, html: h.length }; }"""


def new_page(b):
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
    pg = ctx.new_page()
    errs, dialogs = [], []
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
            return route.fulfill(status=200, body=b"", headers={"Content-Type": "image/png", "Access-Control-Allow-Origin": "*"})
        if "/comments/" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps({"threads": []}), headers=H)
        if "/review/for" in u and req.method == "GET":
            return route.fulfill(status=200, body=json.dumps({"changes": [], "comments": {"threads": []}, "comments_key": "qa__hero", "decided": [], "decisions": {}, "slug": None}), headers=H)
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


def open_text(pg, text, wait=3000):
    pg.evaluate("r => { window.review.state.relOverride = r; }", ".tmp/qa/hero/page.html")
    pg.evaluate("() => { if (window.editorNotice) editorNotice('hero', ''); }")
    pg.evaluate(OPEN, [text, "yerevan.html"])
    pg.wait_for_timeout(wait)
    pg.evaluate("() => { try { _spellWalkToken++; } catch (e) {} }")


def pick(pg, msg=MSG, rel=REL):
    pg.evaluate(PICK, [msg, rel])
    pg.wait_for_timeout(500)
    return pg.evaluate(STATE)


def save(pg, wait=1500):
    pg.evaluate("window.saveFile()")
    pg.wait_for_timeout(wait)
    return pg.evaluate("window.__saved") or ""


# --------------------------------------------------------------------------------------------- the checks
def t_H0():
    src = (ROOT / "editor.html").read_text(encoding="utf-8", newline="")
    bad = [(i + 1, repr(m.group(0)), l.strip()[:90]) for i, l in enumerate(src.split("\n")) for m in [re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", l.rstrip("\r"))] if m]
    ok("H0 editor.html holds no raw control characters (write \\b and \\u0001 as escapes)", not bad, bad[:5])


def swapped(st, saved, dialogs, name):
    want = "background:url('" + NEW + ".jpg') 50% 48.3%/cover"
    ok(name + ": the banner is the new hero at the picked crop", want in st["tag"] and st["slug"] == "qa-pick", st)
    ok(name + ": the crop rules are in and the article is unsaved", st["rules"] and st["dirty"] and "hero updated" in st["status"], st)
    ok(name + ": no alert and no \"not in this article\" notice", not dialogs and not st["notice"], (dialogs, st["notice"]))
    ok(name + ": the save writes the hero", want in saved and "crop positions from the hero picker" in saved, len(saved))


def t_H1(pg, dialogs):
    open_text(pg, no_hero(TEXT, "../Images/web/dest-cards/armenia.jpg"))
    before = pg.evaluate(STATE)
    ok("H1 the page opens on the placeholder card with no hero", before["slug"] == "" and before["cards"] >= 1 and not before["dirty"], before)
    st = pick(pg)
    saved = save(pg)
    swapped(st, saved, dialogs, "H1 placeholder banner")
    ok("H1 the banner's card is gone from the saved page", "dest-cards/armenia.jpg" not in saved[saved.find('class="article-hero gg-banner"'):][:3000])


def t_H2(pg, dialogs):
    del dialogs[:]
    open_text(pg, no_hero(TEXT, "../Images/Armenia/Yerevan/IMG_0001.jpg"))
    before = pg.evaluate(STATE)
    ok("H2 the page opens on a plain photo with no hero", before["slug"] == "" and "IMG_0001.jpg" in before["tag"], before)
    st = pick(pg)
    saved = save(pg)
    swapped(st, saved, dialogs, "H2 archive-photo banner")
    ok("H2 the old photo is out of the banner", "IMG_0001.jpg" not in st["tag"], st)


def t_H3(pg, dialogs):
    del dialogs[:]
    open_text(pg, TEXT)
    before = pg.evaluate(STATE)
    st = pick(pg)
    h = pg.evaluate("window.__getOriginalHTML()")
    ok("H3 a page with a hero: every file of it is renamed to the new slug", before["slug"] == "yerevan" and st["slug"] == "qa-pick"
       and "hero-yerevan" not in h and "hero-qa-pick-mob" in h and st["dirty"] and not dialogs and not st["notice"], (before, st, dialogs))


def t_H4(pg, dialogs):
    del dialogs[:]
    open_text(pg, no_hero(TEXT, None))
    was = pg.evaluate("window.__getOriginalHTML()")
    st = pick(pg)
    ok("H4 no banner photo: the page is left alone and stays clean", pg.evaluate("window.__getOriginalHTML()") == was and not st["dirty"] and st["slug"] == "", st)
    ok("H4 it says so in a notice that stays on screen, not an alert", not dialogs and st["noticeShown"] and "not in this article" in (st["notice"] or "")
       and "hero-qa-pick.jpg" in st["notice"], (dialogs, st))
    pg.wait_for_timeout(6000)
    ok("H4 the notice is still there six seconds on", pg.evaluate("() => !!document.getElementById('notice-hero')"))


def t_H5(pg, dialogs):
    del dialogs[:]
    open_text(pg, no_hero(TEXT, "../Images/web/dest-cards/armenia.jpg"))
    st = pick(pg, rel="armenia/dilijan.html")
    ok("H5 a hero built for another article is refused in a notice and the page is left alone", not dialogs and not st["dirty"] and st["slug"] == ""
       and "yerevan.html" in (st["notice"] or ""), (dialogs, st))
    st = pick(pg)
    ok("H6 the pick for this article goes in and clears the notice", st["slug"] == "qa-pick" and st["dirty"] and not st["notice"] and not dialogs, (dialogs, st))


ONLY = sys.argv[1:]
want = lambda name: not ONLY or any(name.endswith(o) for o in ONLY)
if want("t_H0"):
    t_H0()
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx, pg, errs, dialogs = new_page(b)
    ok("the editor loads without a script error", not errs, errs[:2])
    for fn in (t_H1, t_H2, t_H3, t_H4, t_H5):
        if want(fn.__name__):
            try:
                fn(pg, dialogs)
            except Exception as e:
                ok(fn.__name__ + " ran", False, repr(e)[:400])
    ok("no page errors through the checks", not errs, errs[:3])
    ctx.close()
    ok(*GUARD.check())
    b.close()
bad = [c for c in checks if not c[1]]
print("\n%d checks, %d failed" % (len(checks), len(bad)))
sys.exit(1 if bad else 0)

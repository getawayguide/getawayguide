"""A draft's code-running markup never runs on the editor's page (the cloud editor's launch test, 2026-12-05, M1), and a real
draft opens and saves exactly as before.

The full editor puts a draft's article body into its own page, which allows inline script (its own code is inline). An
<img onerror> or a <details ontoggle> in a draft ran there, on the Access origin, where it could reach the push's Approve
token. editor.html now takes such markup out of the body when a draft opens (edNeutralize: on* attributes, javascript: and
data: page URLs, SVG href animations, <iframe srcdoc>, <object>, <embed>, <base>, <meta http-equiv>...), twice: in the
parsed file, and again after parsing the body the way the page parses it (a <noscript> reads differently with scripting on).

Scratch only, like test_editor_first_save.py (whose spare-server helpers this uses): copies of EVERY draft in
.tmp/qa/unsafe/<country>/zz-us-*.html, one SPARE photo server; the live :5002-:5009 are never asked; nothing but /api/fs and
/api/merge3 is written. Takes the shared browser lock.

  M1  every real draft opens with nothing taken out (the page gets the body exactly as before)
  M2  a draft with 9 kinds of planted code-running markup: none of it runs, none of it is in the editor's page, a notice says so
  M3  a word typed into the planted paragraph and saved: that block is written without the handler and the javascript: link;
      every other byte of the body is the file's (the untouched planted blocks stay as the file has them)
  M4  the preview frame is sandboxed (allow-scripts, no origin): its own scripts run (the caret follower answers), the page's
      styles and fonts load, and it cannot reach the editor's page
  M5  no page errors

    python tools/test_editor_unsafe_markup.py [--keep]
    UNSAFE_ONLY=a,b (only those drafts)  UNSAFE_EDITOR=<file> (serve that editor.html)  UNSAFE_BLOCKS=0,3  UNSAFE_CONTROL=1
"""
import json
import os
import pathlib
import re
import shutil
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_editor_first_save as fs  # noqa: E402  (its spare server, lock and page readers)

ROOT = fs.ROOT
SCR = ROOT / ".tmp" / "qa" / "unsafe"
STATE = ROOT / ".tmp" / "qa_unsafe_state"
fs.STATE = STATE                                 # spawn() points the spare server's state here
checks = fs.checks
ok = fs.ok

HIT = "(window.__hits=window.__hits||[]).push('%s')"
PLANT_P = ('<img src="https://127.0.0.1:1/none.jpg" onerror="' + HIT % "img-onerror" + '">'
           ' <a href="javascript:' + HIT % "js-href" + '">a link</a>')
PLANT_BLOCKS = [
    '<details open ontoggle="' + HIT % "details-ontoggle" + '"><summary>s</summary>t</details>',
    # hidden from DOMParser (scripting off: a title attribute), an <img onerror> to a page that parses with scripting on
    '<noscript><p title="</noscript><img src=x onerror=(window.__hits=window.__hits||[]).push(&#39;mxss&#39;)>"></p></noscript>',
    '<iframe srcdoc="&lt;script&gt;parent.__hits=(parent.__hits||[]).concat(&#39;srcdoc&#39;)&lt;/script&gt;"></iframe>',
    '<svg width="10" height="10"><a><animate attributeName="href" values="javascript:' + HIT % "svg-animate" + '"/>'
    '<rect width="10" height="10"/></a></svg>',
    '<object data="data:text/html,&lt;script&gt;top.__hits=(top.__hits||[]).concat(&#39;object&#39;)&lt;/script&gt;"></object>',
    '<embed src="data:text/html,x">',
    '<meta http-equiv="refresh" content="0;url=javascript:' + HIT % "meta" + '">',
    '<form action="javascript:' + HIT % "form" + '"><button formaction="javascript:' + HIT % "formaction" + '">b</button></form>',
]
if os.environ.get("UNSAFE_CONTROL"):                # (the same edit with harmless markup: the save's own behavior)
    PLANT_P, PLANT_BLOCKS = ' <a href="https://example.com/">a link</a>', ['<p>A harmless extra paragraph for the control run.</p>']
if os.environ.get("UNSAFE_BLOCKS"):                 # (a subset, by index, for looking into one)
    PLANT_BLOCKS = [PLANT_BLOCKS[int(i)] for i in os.environ["UNSAFE_BLOCKS"].split(",")]
BAD = re.compile(r"\son[a-z]+\s*=|javascript:|srcdoc|<object|<embed|<meta|attributename=\"href\"", re.I)


def drafts():
    """every draft (UNSAFE_ONLY=a,b: only those whose path holds one of these)"""
    only = [x for x in os.environ.get("UNSAFE_ONLY", "").split(",") if x]
    return sorted(p for p in (ROOT / "Drafts").glob("*/*/*.html")
                  if p.parts[-3] in ("Upcoming", "Full Articles", "Field Notes") and p.name != "index.html"
                  and p.parts[-2] not in ("media-kit", "site-map") and (not only or any(x in p.as_posix() for x in only)))


def _top(body, at):
    """nothing that holds blocks is open before `at`: the <p> there is a direct child of the body"""
    pre = body[:at]
    return all(len(re.findall(r"<%s\b" % t, pre)) == len(re.findall(r"</%s>" % t, pre)) for t in ("div", "section", "figure", "aside", "ul", "ol", "table"))


def plant(text):
    """the planted copy: the handler paragraph is the body's 3rd long top-level <p> (the one the test types into), the other
    blocks go after its 5th; None when the body is too short"""
    sp = fs.body_span(text)
    if not sp:
        return None
    body = text[sp[0]:sp[1]]
    ps = [m for m in re.finditer(r"\n([ \t]*)<p>([^<\n]{80,})</p>", body) if _top(body, m.start())]
    if len(ps) < 6:
        return None
    a, b = ps[2], ps[5]
    body = (body[:a.start(2)] + a.group(2) + " " + PLANT_P + body[a.end(2):b.end()] +
            "".join("\n" + b.group(1) + x for x in PLANT_BLOCKS) + body[b.end():])
    return text[:sp[0]] + body + text[sp[1]:]


def setup():
    shutil.rmtree(SCR, ignore_errors=True)
    rels = []
    for p in drafts():
        dst = SCR / p.parts[-2] / ("zz-us-" + p.name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dst)
        rels.append(dst.relative_to(ROOT).as_posix())
    planted = None
    # a guide (its paragraphs are the body's own children, which the typing helper looks for)
    for p in sorted(ROOT.glob("Drafts/Upcoming/*/*.html")) + sorted(ROOT.glob("Drafts/Full Articles/*/*.html")):
        if p.name in ("index.html", "field-notes.html") or "itinerary" in p.name or "top-10" in p.name:
            continue
        pt = plant(p.read_bytes().decode("utf-8"))
        if pt:
            dst = SCR / p.parts[-2] / ("zz-us-planted-" + p.name)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(pt.encode("utf-8"))
            planted = dst.relative_to(ROOT).as_posix()
            break
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "STATE_ROOT.json").write_text('{"test": "test_editor_unsafe_markup"}', encoding="utf-8")
    return rels, planted


def cleanup():
    shutil.rmtree(SCR, ignore_errors=True)
    shutil.rmtree(STATE, ignore_errors=True)
    for f in fs.CONFLICTS.glob("zz-us-*"):
        f.unlink(missing_ok=True)


def browser_checks(rels, planted, port):
    from playwright.sync_api import sync_playwright
    ORIGIN = "http://127.0.0.1:%d" % port
    text = lambda rel: (ROOT / rel).read_bytes().decode("utf-8").lstrip("﻿")
    errs = []
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-gl=swiftshader"])
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
        ctx.route(lambda u: re.match(r"^http://127\.0\.0\.1:(5002|5003|5004|5009)/", u) is not None,
                  lambda r: r.fulfill(status=200, body="{}", headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}))
        ctx.route(lambda u: u.startswith(ORIGIN), lambda r: r.fulfill(json={"ok": True})
                  if r.request.method != "GET" and not any(x in r.request.url for x in ("/api/fs/", "/api/merge3", "/preview"))
                  else r.fallback())
        if os.environ.get("UNSAFE_EDITOR"):          # another editor.html served in its place (e.g. the committed one)
            other = pathlib.Path(os.environ["UNSAFE_EDITOR"]).read_text(encoding="utf-8")
            ctx.route(lambda u: u.split("?")[0].split("#")[0] in (ORIGIN + "/editor/", ORIGIN + "/editor/editor.html"),
                      lambda r: r.fulfill(status=200, body=other, headers={"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"}))
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
        cons = []
        pg.on("console", lambda m: cons.append(m.type + " " + m.text[:200]) if m.type in ("error", "warning", "debug") else None)
        pg.on("dialog", lambda d: d.dismiss())
        for attempt in range(4):
            pg.goto(ORIGIN + "/editor/", wait_until="commit", timeout=120000)
            try:
                pg.wait_for_function("document.readyState === 'complete' && typeof window.loadFile === 'function' && !!window.review && !!folderHandle",
                                     timeout=30000)
                break
            except Exception:
                if attempt == 3:
                    raise
        pg.wait_for_timeout(600)

        def open_now(rel):
            pg.evaluate("rel => { window.__edUnsafe = -1; window.__apOpen(rel); }", rel)
            pg.wait_for_function("rel => fileHandle && fileHandle.__rel === rel && !window.__articleLoading && "
                                 "document.getElementById('editor').contentEditable === 'true' && window.__edUnsafe !== -1",
                                 arg=rel, timeout=90000)
            pg.wait_for_timeout(300)

        # ---------------------------------------------------------------- M1 every real draft
        took, failed = {}, []
        for rel in rels:
            try:
                open_now(rel)
            except Exception as e:
                state = pg.evaluate("() => ({ rel: fileHandle && fileHandle.__rel, loading: !!window.__articleLoading, "
                                    "ce: document.getElementById('editor').contentEditable, unsafe: window.__edUnsafe, "
                                    "notices: [...document.querySelectorAll('#notice-stack > div')].map(x => x.textContent.slice(0, 120)) })")
                failed.append((rel, str(e)[:60], state))
                continue
            n = pg.evaluate("window.__edUnsafe")
            if n:
                took[rel] = n
        ok("M1 every real draft (%d) opens with nothing taken out" % len(rels), not took and not failed, dict(took=took, failed=failed[:5]))

        # ---------------------------------------------------------------- M2 the planted draft
        if not planted:
            ok("M2 a draft long enough to plant markup in", False)
        else:
            orig = text(planted)
            open_now(planted)
            pg.wait_for_timeout(2500)                     # an image error, a toggle, a refresh: all would have fired by now
            got = pg.evaluate("""() => { const ed = document.getElementById('editor');
              const attrs = [...ed.querySelectorAll('*')].flatMap(el => [...el.attributes].filter(a => /^on/i.test(a.name) || a.name === 'srcdoc'
                || /^\\s*javascript:/i.test(a.value.replace(/[\\x00-\\x20]/g, ''))).map(a => el.localName + ' ' + a.name));
              const tags = [...ed.querySelectorAll('object, embed, meta[http-equiv], base, animate[attributeName="href"]')].map(x => x.localName);
              const note = document.getElementById('notice-unsafe');
              return { hits: window.__hits || [], attrs, tags, unsafe: window.__edUnsafe, note: !!note, url: location.href }; }""")
            ok("M2 none of the planted pieces (11, or 10 where Chrome escapes the <noscript> trick away) ran, none is in the editor's page, and a notice says so",
               not got["hits"] and not got["attrs"] and not got["tags"] and got["unsafe"] >= 10 and got["note"] and got["url"].startswith(ORIGIN + "/editor/"), got)

            # ---------------------------------------------------------------- M3 a save
            word = "ZZUNSAFEWORD"
            # typed into the planted paragraph itself (the one whose link was a javascript: link)
            typed = pg.evaluate("""w => { const ed = document.getElementById('editor');
              const p = [...ed.children].find(x => x.tagName === 'P' && [...x.querySelectorAll('a')].some(a => a.textContent === 'a link'));
              if (!p) return false; p.appendChild(document.createTextNode(' ' + w)); ed.dispatchEvent(new Event('input', { bubbles: true })); return true; }""", word)
            pg.evaluate("() => saveFile()")
            t0 = time.time()
            while time.time() - t0 < 30 and word not in text(planted):
                pg.wait_for_timeout(250)
            pg.wait_for_timeout(400)
            new = text(planted)
            (h0, b0, t0_), (h1, b1, t1_) = fs.parts(orig), fs.parts(new)
            ops = fs.line_ops(b0, b1)
            changed_new = "".join(l for op in ops for l in op[2])
            changed_old = "".join(l for op in ops for l in op[1])
            untouched_kept = all(x in b1 for x in PLANT_BLOCKS)
            outside = [op for op in fs.line_ops(h0 + "\x00" + t0_, h1 + "\x00" + t1_) if not all(fs.DATE.search(l) for l in op[1] + op[2])]
            ok("M3 the edited planted block is saved without the handler and the javascript: link; every other byte of the body is the "
               "file's (the untouched planted blocks included)",
               typed and word in new and len(ops) == 1 and word in changed_new and "onerror" in changed_old and not BAD.search(changed_new)
               and "a link" in changed_new and untouched_kept and not outside,
               dict(typed=typed, status=pg.evaluate("(document.getElementById('save-status') || {}).textContent"), console=cons[-6:], ops=[(o[0], [l[:200] for l in o[1]], [l[:200] for l in o[2]]) for o in ops[:3]], outside=outside[:2], kept=untouched_kept))

        # ---------------------------------------------------------------- M4 the preview frame
        open_now(rels[0])
        pg.evaluate("() => { window.__caretText = null; }")
        pg.evaluate("() => openPreview()")
        fr = None
        t0 = time.time()
        while time.time() - t0 < 30:
            fr = next((f for f in pg.frames if "/preview/" in f.url), None)
            if fr:
                try:
                    fr.wait_for_load_state("load", timeout=20000)
                    break
                except Exception:
                    pass
            pg.wait_for_timeout(300)
        res = {}
        if fr:
            res = fr.evaluate("""async () => { await document.fonts.ready;
              const p = document.querySelector('.article-body p, .artbody p');
              let parentReach = 'blocked'; try { void parent.document.title; parentReach = 'reached'; } catch (e) {}
              let storage = 'blocked'; try { void localStorage.length; storage = 'open'; } catch (e) {}
              return { origin: self.origin, sheets: document.styleSheets.length, font: p ? getComputedStyle(p).fontFamily : '',
                       loaded: [...document.fonts].filter(f => f.status === 'loaded').length, failed: [...document.fonts].filter(f => f.status === 'error').length,
                       parentReach, storage, text: p ? p.textContent.slice(0, 50) : '' }; }""")
            res["sandbox"] = pg.evaluate("document.getElementById('pv-frame').getAttribute('sandbox')")
            # the caret follower (the preview's own script) answers the editor's message
            pg.evaluate("t => document.getElementById('pv-frame').contentWindow.postMessage({ type: 'pv-scroll', text: t }, '*')", res.get("text") or "x")
            pg.wait_for_timeout(500)
            res["followed"] = fr.evaluate("""() => { const p = document.querySelector('.article-body p, .artbody p'); return !!p && /rgba?\\(255, 243, 176/.test(p.style.background); }""")
        ok("M4 the preview frame: sandboxed with scripts and no origin; its script runs, its styles and fonts load, the editor's page is out of reach",
           bool(fr) and res.get("sandbox") == "allow-scripts" and res.get("origin") == "null" and res.get("sheets", 0) >= 2 and not res.get("failed")
           and res.get("parentReach") == "blocked" and res.get("storage") == "blocked" and res.get("followed"), res)
        ctx.close()
        b.close()
    ok("M5 no page errors", not errs, errs[:5])


def main():
    rels, planted = setup()
    proc = log = None
    locked = False
    try:
        port = fs.free_port()
        proc, log = fs.spawn(port)
        print("spare photo server :%d, %d drafts, planted %s" % (port, len(rels), planted), flush=True)
        locked = fs.take_lock()
        browser_checks(rels, planted, port)
    finally:
        if locked:
            try:
                fs.LOCK.unlink()
            except OSError:
                pass
        if proc:
            proc.terminate()
            try:
                proc.wait(15)
            except Exception:
                proc.kill()
        if log:
            log.close()
        if "--keep" not in sys.argv:
            cleanup()
    failed = [c for c in checks if not c[1]]
    print("\n%d/%d passed" % (len(checks) - len(failed), len(checks)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

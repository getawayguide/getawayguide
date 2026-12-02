"""The first save of a draft rewrites only the block that was edited (W13), and a reload or Back / Forward keeps the article
(W14). Fable's stress test of the cloud editor, 2026-12-01 (get apps/.tmp/cloud_editor_v2/stress_1201/report.md).

W13: one word typed in a Top 10 draft changed 144 of its 290 lines on the first save, because the save printed the whole body
in the editor's own layout. The editor now prints the article once more when it opens and writes only the blocks whose print
changed; every other byte of the body is the file's.
W14: after F5 no article was open, and Back left the editor instead of going to the previous article.

Scratch only: copies of real drafts in .tmp/qa/firstsave/<country>/zz-fs-*.html (the same folder depth as Drafts/<group>/<country>/,
so every relative path reads the same), a state folder .tmp/qa_firstsave_state/ for the spare photo server; all removed at the
end. One SPARE photo server on a free port; the live :5002, :5003, :5004, :5009 are never asked (requests to them are answered by
the test), and every write but /api/fs and /api/merge3 is answered by the test too. Takes the shared browser lock.

  F1  first save, one word appended to a paragraph, on every sampled draft: the body differs from the file in that one block
      only (one changed line, which holds the word), and outside the body only the dates a save stamps (dateModified, the
      hero's date) may change
  F2  ...and the body written reads exactly as before plus the word (its text and every photo and link)
  F3  a second save on the same page, with a paragraph added, another deleted and a heading renamed: only those lines change
  F4  a CRLF file with a BOM: the first save keeps both, and changes only the edited line
  F5  a save after an edit made while the article loaded (no base) still writes the full article, as before
  R1  open A, then B, reload: B is open again
  R2  Back opens A, Forward opens B
  R3  Back with unsaved words in B saves them into B first, then opens A; no dialog
  R4  a new tab opens no article by itself (a second tab is not taken over)

    python tools/test_editor_first_save.py             (the editor as it is)
    python tools/test_editor_first_save.py --old       (FIRSTSAVE_OLD: an older editor.html, served in its place)
    FIRSTSAVE_N=12 ...                                 (how many drafts F1/F2 sample; default 40)
"""
import datetime
import difflib
import html as htmllib
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from html.parser import HTMLParser

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
OLD = "--old" in sys.argv
OLD_HTML = pathlib.Path(os.environ.get("FIRSTSAVE_OLD", ROOT / ".tmp" / "editor_w13" / "old" / "editor.html"))
SCR = ROOT / ".tmp" / "qa" / "firstsave"
STATE = ROOT / ".tmp" / "qa_firstsave_state"
CONFLICTS = ROOT / ".tmp" / "editor_conflicts"
LOCK = ROOT / ".tmp" / "away" / "browser.lock"
N = int(os.environ.get("FIRSTSAVE_N", "40"))
checks = []
DATE = re.compile(r"dateModified|datePublished|modified_time|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2}, \d{4}\b")


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:1500]), flush=True)


# ------------------------------------------------------------------------------------------------ scratch
def sample():
    """every k-th draft (not a country index, not the media kit) with Philippines' Top 10 (the stress test's) and Stockholm
    (the largest) always in"""
    all_ = sorted(p for p in (ROOT / "Drafts").glob("*/*/*.html")
                  if p.parts[-3] in ("Upcoming", "Full Articles", "Field Notes") and p.name != "index.html" and p.parts[-2] not in ("media-kit", "site-map"))
    want = [p for p in all_ if p.as_posix().endswith(("philippines/top-10-philippines.html", "sweden/stockholm.html"))]
    k = max(1, len(all_) // max(1, N - len(want)))
    for p in all_[::k]:
        if p not in want and len(want) < N:
            want.append(p)
    return want


def setup():
    shutil.rmtree(SCR, ignore_errors=True)
    rels = []
    for p in sample():
        dst = SCR / p.parts[-2] / ("zz-fs-" + p.name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dst)
        rels.append(dst.relative_to(ROOT).as_posix())
    # F4: a CRLF copy with a BOM
    src = (ROOT / rels[0]).read_bytes().decode("utf-8").lstrip("﻿").replace("\r\n", "\n")
    crlf = SCR / pathlib.Path(rels[0]).parts[-2] / "zz-fs-crlf.html"
    crlf.write_bytes(b"\xef\xbb\xbf" + src.replace("\n", "\r\n").encode("utf-8"))
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "STATE_ROOT.json").write_text('{"test": "test_editor_first_save"}', encoding="utf-8")
    return rels, crlf.relative_to(ROOT).as_posix()


def cleanup():
    shutil.rmtree(SCR, ignore_errors=True)
    shutil.rmtree(STATE, ignore_errors=True)
    for f in CONFLICTS.glob("zz-fs-*"):
        f.unlink(missing_ok=True)


# ------------------------------------------------------------------------------------------------ reading a page
def body_span(t):
    """editor.html's bodySpanIn: [after the body's opening tag, at its closing tag]"""
    m = re.search(r'<(div|main|section|article)\b[^>]*class="[^"]*\b(?:article-body|artbody)\b[^"]*"[^>]*>', t)
    if not m:
        return None
    tag = m.group(1)
    depth = 1
    for x in re.finditer(r"<\/?" + tag + r"\b[^>]*>|<script\b[\s\S]*?<\/script>|<style\b[\s\S]*?<\/style>|<!--[\s\S]*?-->", t[m.end():], re.I):
        s = x.group(0)
        if s[1] == "!" or re.match(r"<(script|style)", s, re.I):
            continue
        if s[1] == "/":
            depth -= 1
            if depth == 0:
                return m.end(), m.end() + x.start()
        elif not s.endswith("/>"):
            depth += 1
    return None


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.refs = [], []

    def handle_data(self, d):
        self.out.append(d)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "img" and a.get("src") is not None:
            self.refs.append(a["src"])
        if tag == "a" and a.get("href") is not None:
            self.refs.append(a["href"])

    handle_startendtag = handle_starttag


def reads(body):
    """what a body says: its text without spaces, and the src of every photo and the href of every link, in order"""
    p = _Text()
    p.feed(body)
    p.close()
    return re.sub(r"[\s\u00a0]+", "", "".join(p.out)), p.refs


def parts(t):
    sp = body_span(t)
    return t[:sp[0]], t[sp[0]:sp[1]], t[sp[1]:]


def line_ops(a, b):
    """the changed runs between two texts, line by line, line endings included"""
    al, bl = a.splitlines(keepends=True), b.splitlines(keepends=True)
    return [(tag, al[i1:i2], bl[j1:j2]) for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, al, bl, autojunk=False).get_opcodes() if tag != "equal"]


# ------------------------------------------------------------------------------------------------ the spare server
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http_ok(port, path="/api/build"):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=5) as r:
            return r.status == 200
    except Exception:
        return False


def spawn(port):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("EDITOR_", "BLOG_STATE"))}
    env.update(PHOTO_EDITOR_PORT=str(port), PHOTO_EDITOR_NO_WORKER="1", QUEUE_TAB_READONLY="1", PYTHONIOENCODING="utf-8",
               BLOG_STATE="drafts", BLOG_STATE_DIR=str(STATE), BLOG_STATE_DOTENV="none")
    env.pop("SPARE_PORT", None)
    log = open(ROOT / ".tmp" / "qa_firstsave_spare.log", "wb")
    p = subprocess.Popen([sys.executable, "-u", str(ROOT / "tools" / "photo_editor.py")], cwd=str(ROOT), env=env,
                         stdout=log, stderr=subprocess.STDOUT, creationflags=0x08000000 if sys.platform == "win32" else 0)
    t0 = time.time()
    while time.time() - t0 < 120:
        if p.poll() is not None:
            raise SystemExit("the spare server exited: " + (ROOT / ".tmp" / "qa_firstsave_spare.log").read_text(encoding="utf-8", errors="replace")[-1500:])
        if http_ok(port):
            return p, log
        time.sleep(0.5)
    p.kill()
    raise SystemExit("the spare server did not start")


def take_lock():
    while True:
        try:
            fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, ("test_editor_first_save " + datetime.datetime.now().isoformat(timespec="seconds")).encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                if time.time() - LOCK.stat().st_mtime > 1200:
                    LOCK.unlink()
                    continue
            except FileNotFoundError:
                continue
            print("waiting for the browser lock", flush=True)
            time.sleep(20)


# the paragraph a test types into: a top-level <p> of some length, the third one when there are three
PICK = """(k) => { const ed = document.getElementById('editor');
  let ps = [...ed.children].filter(x => x.tagName === 'P' && x.textContent.trim().length > 80);
  if (!ps.length) ps = [...ed.children].filter(x => x.tagName === 'P' && x.textContent.trim().length > 10);
  return ps.length ? ps[Math.min(k, ps.length - 1)] : null; }"""
APPEND = """([word, k]) => { const p = (%s)(k); if (!p) return false;
  p.appendChild(document.createTextNode(' ' + word)); document.getElementById('editor').dispatchEvent(new Event('input', { bubbles: true })); return true; }""" % PICK
SECOND = """([np, hd]) => { const ed = document.getElementById('editor');
  const ps = [...ed.children].filter(x => x.tagName === 'P' && x.textContent.trim().length > 40);
  // a heading no contents label points at: a renamed one renames its label too, which is not this check's business
  const h = [...ed.children].find(x => /^H[23]$/.test(x.tagName) && !(x.id && ed.querySelector('a[href="#' + CSS.escape(x.id) + '"]')));
  if (ps.length < 8 || !h) return null;
  const add = document.createElement('p'); add.textContent = np; ps[4].after(add);
  const gone = [ps[7].textContent, ps[7].querySelectorAll('a[href], img[src]').length]; ps[7].remove();
  h.appendChild(document.createTextNode(' ' + hd));
  ed.dispatchEvent(new Event('input', { bubbles: true })); return gone; }"""


def browser_checks(rels, crlf, port):
    from playwright.sync_api import sync_playwright
    ORIGIN = "http://127.0.0.1:%d" % port
    disk = lambda rel: (ROOT / rel).read_bytes()
    text = lambda rel: disk(rel).decode("utf-8").lstrip("﻿")
    errs, CONSOLE = [], []

    def page(b, ctx=None):
        own = ctx is None
        if own:
            ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
            ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
            ctx.route(lambda u: re.match(r"^http://127\.0\.0\.1:(5002|5003|5004|5009)/", u) is not None,
                      lambda r: r.fulfill(status=200, body="{}", headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}))
            if OLD:
                old_html = OLD_HTML.read_text(encoding="utf-8")
                ctx.route(lambda u: u.split("?")[0].split("#")[0] in (ORIGIN + "/editor/", ORIGIN + "/editor/editor.html"),
                          lambda r: r.fulfill(status=200, body=old_html, headers={"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"}))
            # nothing but the article files is written: the heartbeat, comments, rounds and the pipeline are answered here
            ctx.route(lambda u: u.startswith(ORIGIN), lambda r: r.fulfill(json={"ok": True})
                      if r.request.method != "GET" and "/api/fs/" not in r.request.url and "/api/merge3" not in r.request.url else r.fallback())
        pg = ctx.new_page()
        dialogs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
        pg.on("console", lambda m: CONSOLE.append(m.text[:300]) if m.type in ("error", "warning") else None)
        pg.on("dialog", lambda d: (dialogs.append(d.message[:200]), d.dismiss()))
        boot(pg)
        return ctx, pg, dialogs

    def boot(pg, reload=False):
        # a stuck boot (the dev server's small backlog resets a connection now and then) is loaded again
        for attempt in range(4):
            if reload:                                  # a reload, never a new entry: the history is what R2 reads
                pg.reload(wait_until="commit", timeout=120000)
            else:
                pg.goto(ORIGIN + "/editor/", wait_until="commit", timeout=120000)
            try:
                pg.wait_for_function("document.readyState === 'complete' && typeof window.loadFile === 'function' && !!window.review && !!folderHandle", timeout=30000)
                break
            except Exception:
                print("   boot stuck, loading again", CONSOLE[-2:], flush=True)
                if attempt == 3:
                    raise
        pg.wait_for_timeout(600)

    def settled(pg, rel, timeout=90000):
        pg.wait_for_function("rel => fileHandle && fileHandle.__rel === rel && !window.__articleLoading && document.getElementById('editor').contentEditable === 'true'",
                             arg=rel, timeout=timeout)
        pg.wait_for_timeout(500)

    def open_now(pg, rel):
        pg.evaluate("rel => { window.__apOpen(rel); }", rel)
        settled(pg, rel)

    def save(pg, rel, word):
        pg.evaluate("() => saveFile()")
        t0 = time.time()
        while time.time() - t0 < 30 and word not in text(rel):
            pg.wait_for_timeout(250)
        pg.wait_for_timeout(300)

    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-gl=swiftshader"])
        # ---------------------------------------------------------------- F1, F2, F3
        ctx, pg, dialogs = page(b)
        rows, second = [], []
        for n, rel in enumerate(rels):
            orig = text(rel)
            word = "ZZW%dX" % n
            try:
                t0 = time.time()
                open_now(pg, rel)
                t_open = time.time() - t0
            except Exception as e:
                rows.append(dict(rel=rel, error="open: %s" % str(e)[:200]))
                print("   ", rows[-1], flush=True)
                continue
            if not pg.evaluate(APPEND, [word, 2]):
                rows.append(dict(rel=rel, skipped="no paragraph"))
                print("   ", rows[-1], flush=True)
                continue
            t0 = time.time()
            save(pg, rel, word)
            t_save = time.time() - t0
            new = text(rel)
            if word not in new:
                rows.append(dict(rel=rel, error="not saved", status=pg.evaluate("document.getElementById('save-status').textContent"), console=CONSOLE[-3:]))
                print("   ", rows[-1], flush=True)
                continue
            (h0, b0, t0_), (h1, b1, t1_) = parts(orig), parts(new)
            outside = [op for op in line_ops(h0 + "\x00" + t0_, h1 + "\x00" + t1_) if not all(DATE.search(l) for l in op[1] + op[2])]
            body_ops = line_ops(b0, b1)
            one_block = len(body_ops) == 1 and body_ops[0][0] == "replace" and len(body_ops[0][2]) == 1 and word in body_ops[0][2][0]
            r0, r1 = reads(b0), reads(b1)
            same_reading = r1[1] == r0[1] and r1[0].replace(word, "", 1) == r0[0]
            row = dict(rel=rel.split("/", 3)[-1], full=rel, lines=len(b0.splitlines()), changed=sum(len(op[1]) for op in body_ops), ops=len(body_ops),
                       one_block=one_block, outside=len(outside), same_reading=same_reading, open_s=round(t_open, 1), save_s=round(t_save, 1))
            if not one_block or outside:
                row["sample"] = [(op[0], [l[:160] for l in op[1][:2]], [l[:160] for l in op[2][:2]]) for op in (body_ops[:2] + outside[:2])]
            if not same_reading:
                row["reading"] = (len(r0[0]), len(r1[0]), [x for x in r1[1] if x not in r0[1]][:3], [x for x in r0[1] if x not in r1[1]][:3])
            rows.append(row)
            print("   ", json.dumps(row)[:600], flush=True)
            # F3 on the first ten that have room for it
            if len(second) < 10:
                gone = pg.evaluate(SECOND, ["ZZNEWPARA%d" % n, "ZZHD%d" % n])
                if gone:
                    save(pg, rel, "ZZNEWPARA%d" % n)
                    new2 = text(rel)
                    (_, c1, _), (_, c2, _) = parts(new), parts(new2)
                    ops = line_ops(c1, c2)
                    added = [l for op in ops for l in op[2]]
                    removed = [l for op in ops for l in op[1]]
                    g = re.sub(r"[\s\u00a0]+", "", gone[0])
                    sub = lambda a, b: (lambda it: all(x in it for x in a))(iter(b))      # a is b with some items taken out
                    # the reading: the old text with the deleted paragraph out and the new paragraph and heading word in
                    # (a renamed heading renames its table-of-contents label too, so the heading word may be there twice)
                    want_len = len(reads(c1)[0]) - len(g) + len("ZZNEWPARA%d" % n) + len("ZZHD%d" % n) * reads(c2)[0].count("ZZHD%d" % n)
                    second.append(dict(rel=row["rel"], added=len(added), removed=len(removed), only_marked=all(("ZZNEWPARA%d" % n) in l or ("ZZHD%d" % n) in l for l in added),
                                       reading=len(reads(c2)[0]) == want_len and len(reads(c1)[1]) - len(reads(c2)[1]) == gone[1] and sub(reads(c2)[1], reads(c1)[1]),
                                       sample=[(op[0], [l[:120] for l in op[1][:3]], [l[:120] for l in op[2][:3]]) for op in ops[:4]]))
        done = [r for r in rows if "one_block" in r]
        ok("F1 first save, one word: only that block's line changes in the body, only the dates outside it (%d drafts)" % len(done),
           len(done) >= 0.7 * len(rels) and all(r["one_block"] and not r["outside"] for r in done),
           {"bad": [r for r in done if not (r["one_block"] and not r["outside"])][:4], "errors": [r for r in rows if "one_block" not in r][:4],
            "lines_changed_total": sum(r["changed"] for r in done)})
        ok("F2 ...and the body written reads as before plus the word (text, photos, links)", done and all(r["same_reading"] for r in done),
           [r for r in done if not r["same_reading"]][:4])
        ok("F3 a second save with a paragraph added, one deleted and a heading renamed changes only those lines (%d pages)" % len(second),
           len(second) >= 5 and all(s["only_marked"] and 2 <= s["added"] <= 3 and s["added"] <= s["removed"] <= 7 and s["reading"] for s in second),
           [s for s in second if not (s["only_marked"] and 2 <= s["added"] <= 3 and s["added"] <= s["removed"] <= 7 and s["reading"])][:4])
        print("    second saves:", json.dumps([{k: s[k] for k in ("rel", "added", "removed", "only_marked", "reading")} for s in second]), flush=True)
        # ---------------------------------------------------------------- F4: CRLF + BOM
        orig_b = disk(crlf)
        open_now(pg, crlf)
        pg.evaluate(APPEND, ["ZZCRLF", 2])
        save(pg, crlf, "ZZCRLF")
        nb = disk(crlf)
        o, nn = orig_b.decode("utf-8"), nb.decode("utf-8")
        ops = line_ops(o, nn)
        ok("F4 a CRLF file with a BOM keeps both, and only the edited line changes in the body",
           nb.startswith(b"\xef\xbb\xbf") and nn.count("\n") == nn.count("\r\n") and
           [op for op in ops if not all(DATE.search(l) for l in op[1] + op[2])] and
           len([op for op in ops if not all(DATE.search(l) for l in op[1] + op[2])]) == 1 and
           all("ZZCRLF" in l for op in ops if not all(DATE.search(l) for l in op[1] + op[2]) for l in op[2]),
           {"bom": nb[:3], "lf_only": nn.count("\n") - nn.count("\r\n"), "ops": [(op[0], [l[:100] for l in op[1][:2]], [l[:100] for l in op[2][:2]]) for op in ops[:4]]})
        # ---------------------------------------------------------------- F5: an edit while the article loads (no base)
        F5rel = rels[1]
        orig5 = text(F5rel)
        # the laptop's file:// open reads every photo through the folder before the article counts as loaded; the server's folder
        # stands in for it here (__server off), with each photo's lookup 2.5 s slow, so there is time to type
        pg.evaluate("() => { folderHandle.__server = false; const f = window.fetch; window.__slow = true; window.fetch = function (u, o) { const s = String((u && u.url) || u);"
                    " return window.__slow && s.includes('/api/fs/stat') && s.includes('Images') ? new Promise(r => setTimeout(r, 2500)).then(() => f.call(window, u, o)) : f.call(window, u, o); }; }")
        pg.evaluate("rel => { window.__apOpen(rel); }", F5rel)
        pg.wait_for_function("rel => fileHandle && fileHandle.__rel === rel && !document.getElementById('editor').hasAttribute('inert')", arg=F5rel, timeout=60000)
        pg.wait_for_timeout(300)
        typed_early = pg.evaluate(APPEND, ["ZZEARLY", 1])
        settled(pg, F5rel)
        pg.evaluate("() => { window.__slow = false; folderHandle.__server = true; }")
        base_kept = pg.evaluate("() => !!(window.__bodyBase && window.__bodyBase())") if not OLD else None
        save(pg, F5rel, "ZZEARLY")
        n5 = text(F5rel)
        r0, r1 = reads(parts(orig5)[1]), reads(parts(n5)[1])
        ok("F5 an edit made while the article loads: no base is kept, and the save writes the whole article as before (reads as the file plus the word)",
           typed_early and "ZZEARLY" in n5 and r1[1] == r0[1] and r1[0].replace("ZZEARLY", "", 1) == r0[0] and base_kept in (False, None),
           {"typed": typed_early, "saved": "ZZEARLY" in n5, "base_kept": base_kept, "same": r1[1] == r0[1] and r1[0].replace("ZZEARLY", "", 1) == r0[0]})
        ctx.close()
        # ---------------------------------------------------------------- R1-R4: reload and history
        typable = [r["full"] for r in rows if "one_block" in r]          # pages with a paragraph to type into
        A, B = typable[2], typable[3]
        ctx, pg, dialogs = page(b)
        open_now(pg, A)
        open_now(pg, B)
        boot(pg, reload=True)
        try:
            settled(pg, B, timeout=30000)
            r1 = True
        except Exception:
            r1 = False
        ok("R1 open A, then B, reload: B is open again", r1, {"open": pg.evaluate("fileHandle && fileHandle.__rel"), "state": pg.evaluate("history.state")})
        r2 = {}
        try:
            pg.go_back(timeout=5000)
        except Exception:
            pass
        try:
            settled(pg, A, timeout=30000)
            r2["back"] = True
        except Exception:
            r2["back"] = pg.evaluate("location.href + ' ' + (fileHandle ? fileHandle.__rel : 'none') + ' ' + JSON.stringify(history.state)") if pg.url.startswith(ORIGIN) else pg.url
        if r2["back"] is True:
            try:
                pg.go_forward(timeout=5000)
            except Exception:
                pass
            try:
                settled(pg, B, timeout=30000)
                r2["forward"] = True
            except Exception:
                r2["forward"] = pg.evaluate("(fileHandle ? fileHandle.__rel : 'none') + ' ' + JSON.stringify(history.state)")
        ok("R2 Back opens A, Forward opens B", r2.get("back") is True and r2.get("forward") is True, r2)
        r3 = {}
        if r2.get("forward") is True:
            pg.evaluate(APPEND, ["ZZBACKWORD", 1])
            try:
                pg.go_back(timeout=5000)
            except Exception:
                pass
            try:
                settled(pg, A, timeout=30000)
                r3["back"] = True
            except Exception:
                r3["back"] = False
            r3["in_B"] = "ZZBACKWORD" in text(B)
            r3["in_A"] = "ZZBACKWORD" in text(A)
        ok("R3 Back with unsaved words in B: saved into B first, then A opens; no dialog",
           r3.get("back") is True and r3.get("in_B") and not r3.get("in_A") and not dialogs, dict(r3, dialogs=dialogs))
        pg2 = ctx.new_page()
        pg2.on("dialog", lambda d: (dialogs.append(d.message[:200]), d.dismiss()))
        boot(pg2)
        pg2.wait_for_timeout(2500)
        ok("R4 a new tab opens no article by itself", pg2.evaluate("!fileHandle") and not dialogs, pg2.evaluate("fileHandle && fileHandle.__rel"))
        ctx.close()
        b.close()
    ok("no page errors", not errs, errs[:5])


def main():
    if OLD and not OLD_HTML.is_file():
        raise SystemExit("--old needs FIRSTSAVE_OLD (an editor.html), default .tmp/editor_w13/old/editor.html")
    rels, crlf = setup()
    proc = log = None
    locked = False
    try:
        port = free_port()
        proc, log = spawn(port)
        print("spare photo server :%d (state %s), %d drafts%s" % (port, STATE, len(rels), " -- OLD editor" if OLD else ""), flush=True)
        locked = take_lock()
        browser_checks(rels, crlf, port)
    finally:
        if locked:
            try:
                LOCK.unlink()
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

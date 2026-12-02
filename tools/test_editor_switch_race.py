"""Opening another article while a save runs, while words are typed, or right after another open; saving offline
(Fable's stress test of the cloud editor, 2026-12-01: W1 critical, W6, W7, W8; get apps/.tmp/cloud_editor_v2/stress_1201/).
In the cloud every read is a round trip, so the race windows that are milliseconds on the laptop last seconds there. The
browser half stands in for that network by delaying /api/fs/read, as the stress probes d4_race.py and d6_switch.py did.

Scratch only: copies of six real articles in .tmp/qa/switch/ (zz-sw-*.html), a state folder .tmp/qa_switch_state/ for the
spare photo server (BLOG_STATE_DIR, BLOG_STATE_DOTENV=none), clash copies .tmp/editor_conflicts/zz-sw-*; all removed at
the end. One SPARE photo server on a free port (PHOTO_EDITOR_NO_WORKER=1, QUEUE_TAB_READONLY=1); the live :5003, :5002,
:5004, :5009 are never asked for anything (requests to them are answered by the test). Takes the shared browser lock.

  S1  other_article (tools/editor_remote.py): every ordered pair of 30 real articles reads as "another article"
  S2  ...and an article against itself, with its title, its h1, both, or its canonical changed, does not
  S3  /api/fs/write: article A's text sent to B's path with B's own sha is refused (409 "another article"), B untouched;
      B's own text with one word changed is written
  S4  /api/fs/write without X-Fs-Base over an existing article: 428, nothing written (W4's local twin); a clash copy
      without a base is still written
  W1a a save whose article is swapped away while it runs writes nothing anywhere and keeps its words in a clash copy
  W1b the stress test's six timings: an edit made to A while B loads, then Ctrl+S and an autosave tick: the edit lands
      in A, B's file is untouched, B is what is open, no dialog
  W6  words typed into A while B loads are never shown and then dropped: either the editor took them and they are in
      A's file, or the editor was locked and never showed them
  W7  two opens close together, the first one slower: the last one clicked is what is open (gaps 0.4, 1.0, 2.0 s), and
      twelve opens 150 ms apart with uneven delays end on the twelfth
  W8  Ctrl+S with no connection: no alert, the status says offline, and the save lands by itself when it is back

    python tools/test_editor_switch_race.py            (the editor and server as they are)
    python tools/test_editor_switch_race.py --old      (the editor from SWITCH_OLD_DIR/editor.html, the fs rules from
                                                        SWITCH_OLD_DIR/editor_remote.py: shows which checks the fix made pass)
    SWITCH_NO_BROWSER=1 ...                            (S1-S4 only)
"""
import datetime
import hashlib
import importlib.util
import itertools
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

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
OLD = "--old" in sys.argv
OLD_DIR = pathlib.Path(os.environ.get("SWITCH_OLD_DIR", ""))
SCR = ROOT / ".tmp" / "qa" / "switch"
STATE = ROOT / ".tmp" / "qa_switch_state"
CONFLICTS = ROOT / ".tmp" / "editor_conflicts"
LOCK = ROOT / ".tmp" / "away" / "browser.lock"
SOURCES = ["greece/meteora.html", "armenia/yerevan.html", "el-salvador/el-tunco.html", "greece/thessaloniki.html",
           "armenia/gyumri.html", "armenia/orgov-observatory.html"]
checks = []
want = lambda k: not os.environ.get("SWITCH_ONLY") or k in os.environ["SWITCH_ONLY"].split(",")


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:900]), flush=True)


def load_remote():
    path = (OLD_DIR / "editor_remote.py") if OLD else (ROOT / "tools" / "editor_remote.py")
    spec = importlib.util.spec_from_file_location("editor_remote_under_test", path)
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "tools"))
    spec.loader.exec_module(m)
    m.ROOT = ROOT
    return m


# ------------------------------------------------------------------------------------------------ scratch
def setup():
    shutil.rmtree(SCR, ignore_errors=True)
    rels = []
    for s in SOURCES:
        country, name = s.split("/")
        dst = SCR / country / ("zz-sw-" + name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / s, dst)
        rels.append(dst.relative_to(ROOT).as_posix())
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "STATE_ROOT.json").write_text('{"test": "test_editor_switch_race"}', encoding="utf-8")
    return rels


def cleanup():
    shutil.rmtree(SCR, ignore_errors=True)
    shutil.rmtree(STATE, ignore_errors=True)
    for f in CONFLICTS.glob("zz-sw-*"):
        f.unlink(missing_ok=True)


def articles(n=30):
    out = []
    for p in sorted(ROOT.glob("*/*.html")):
        if p.parts[-2].startswith((".", "_")) or p.parts[-2] in ("Drafts", "tools", "archive", "assets", "fonts") or p.name in ("index.html",):
            continue
        t = p.read_text(encoding="utf-8", errors="replace")
        if ("article-body" in t or "artbody" in t) and "<h1" in t:
            out.append((p.relative_to(ROOT).as_posix(), t))
        if len(out) >= n:
            break
    return out


# ------------------------------------------------------------------------------------------------ S: the server's rules
def server_checks(rels):
    er = load_remote()
    fn = getattr(er, "other_article", None)
    arts = articles()
    if fn is None:
        ok("S1 other_article exists and reads every pair of 30 real articles as another article", False, "no other_article")
        ok("S2 an article against itself (title, h1, both, canonical changed) is the same article", False, "no other_article")
    else:
        miss = [(a[0], b[0]) for a, b in itertools.permutations(arts, 2) if not fn(a[1], b[1])]
        ok("S1 every ordered pair of %d real articles reads as another article (%d pairs)" % (len(arts), len(arts) * (len(arts) - 1)),
           len(arts) >= 20 and not miss, miss[:5])
        bad = []
        for rel, t in arts:
            v = {"same": t,
                 "title": re.sub(r"<title>(.*?)</title>", "<title>A New Title For Testing</title>", t, count=1, flags=re.S),
                 "h1": re.sub(r"(<h1\b[^>]*>)(.*?)(</h1>)", r"\1A New Heading\3", t, count=1, flags=re.S),
                 "canonical": re.sub(r"(<link\b[^>]*rel=\"canonical\"[^>]*href=\")[^\"]*", r"\1https://example.com/x.html", t, count=1)}
            v["both"] = re.sub(r"(<h1\b[^>]*>)(.*?)(</h1>)", r"\1A New Heading\3", v["title"], count=1, flags=re.S)
            for k, new in v.items():
                if fn(t, new):
                    bad.append((rel, k))
        ok("S2 an article against itself with its title, h1, both or canonical changed is the same article (%d variants)" % (len(arts) * 5),
           not bad, bad[:5])

    from flask import Flask
    app = Flask("switch_test")
    er.register(app, lambda rel: False)
    c = app.test_client()
    A, B = ROOT / rels[0], ROOT / rels[1]
    a0, b0 = A.read_bytes(), B.read_bytes()
    sha = lambda b: hashlib.sha256(b).hexdigest()
    hd = lambda base=None: dict({"Content-Type": "application/octet-stream"}, **({"X-Fs-Base": base} if base else {}))
    r = c.post("/api/fs/write?rel=" + rels[1], data=a0, headers=hd(sha(b0)))
    ok("S3 article A's text sent to B's path with B's own sha is refused (409 another article), B untouched",
       r.status_code == 409 and (r.get_json() or {}).get("error") == "another article" and B.read_bytes() == b0,
       (r.status_code, r.get_data()[:200], B.read_bytes() == b0))
    if B.read_bytes() != b0:
        B.write_bytes(b0)
    i = b0.rfind(b"</p>")
    b1 = b0[:i] + b" SWWORD" + b0[i:]
    r = c.post("/api/fs/write?rel=" + rels[1], data=b1, headers=hd(sha(b0)))
    ok("S3 B's own text with one word changed is written", r.status_code == 200 and B.read_bytes() == b1, (r.status_code, r.get_data()[:200]))
    i = a0.rfind(b"</p>")
    a1 = a0[:i] + b" NOBASE" + a0[i:]
    r = c.post("/api/fs/write?rel=" + rels[0], data=a1, headers=hd())
    ok("S4 a write without X-Fs-Base over an existing article is refused (428), nothing written",
       r.status_code == 428 and A.read_bytes() == a0, (r.status_code, r.get_data()[:200]))
    cl = ".tmp/editor_conflicts/zz-sw-s4-yours.html"
    r = c.post("/api/fs/write?rel=" + cl, data=b"<p>kept</p>", headers=hd())
    ok("S4 a clash copy without a base is still written", r.status_code == 200 and (ROOT / cl).read_bytes() == b"<p>kept</p>", (r.status_code, r.get_data()[:200]))
    A.write_bytes(a0)
    B.write_bytes(b0)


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
    log = open(ROOT / ".tmp" / "qa_switch_spare.log", "wb")       # kept after the run (outside the scratch)
    p = subprocess.Popen([sys.executable, "-u", str(ROOT / "tools" / "photo_editor.py")], cwd=str(ROOT), env=env,
                         stdout=log, stderr=subprocess.STDOUT, creationflags=0x08000000 if sys.platform == "win32" else 0)
    t0 = time.time()
    while time.time() - t0 < 120:
        if p.poll() is not None:
            raise SystemExit("the spare server exited: " + (ROOT / ".tmp" / "qa_switch_spare.log").read_text(encoding="utf-8", errors="replace")[-1500:])
        if http_ok(port):
            return p, log
        time.sleep(0.5)
    p.kill()
    raise SystemExit("the spare server did not start")


def take_lock():
    """-> True when taken here; False when .tmp/editor_verify/run.py already holds it for this very test (it waited for
    the lock, then 20 minutes more for itself, the first time it ran there)"""
    try:
        if LOCK.read_text(encoding="utf-8", errors="replace").startswith("editor_verify test_editor_switch_race"):
            return False
    except OSError:
        pass
    while True:
        try:
            fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, ("test_editor_switch_race " + datetime.datetime.now().isoformat(timespec="seconds")).encode())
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


# the network stand-in: every /api/fs/read whose rel contains a key of window.__d waits that many ms first
DELAY = """(() => { const f = window.fetch; window.fetch = function (u, o) { const s = String((u && u.url) || u); const D = window.__d || {};
  let d = 0; if (s.includes('/api/fs/read')) for (const k in D) if (s.includes(encodeURIComponent(k)) || s.includes(k)) d = Math.max(d, D[k]);
  return d ? new Promise(r => setTimeout(r, d)).then(() => f.call(window, u, o)) : f.call(window, u, o); }; })()"""
INSERT = """([word]) => { const ed = document.getElementById('editor');
  const p = [...ed.querySelectorAll('p')].filter(x => x.textContent.trim().length > 80)[2];
  p.appendChild(document.createTextNode(' ' + word)); ed.dispatchEvent(new Event('input', { bubbles: true })); return true; }"""
CARET = """() => { const ed = document.getElementById('editor'); const p = [...ed.querySelectorAll('p')].filter(x => x.textContent.trim().length > 80)[3];
  const r = document.createRange(); r.selectNodeContents(p); r.collapse(false); ed.focus(); getSelection().removeAllRanges(); getSelection().addRange(r); }"""


def browser_checks(rels, port):
    from playwright.sync_api import sync_playwright
    ORIGIN = "http://127.0.0.1:%d" % port
    disk = lambda rel: (ROOT / rel).read_bytes().decode("utf-8")
    orig = {r: (ROOT / r).read_bytes() for r in rels}
    title = lambda t: (re.search(r"<title>(.*?)</title>", t, re.S) or [None, ""])[1]
    errs = []
    CONSOLE = []

    def restore():
        for r, b in orig.items():
            if (ROOT / r).read_bytes() != b:
                (ROOT / r).write_bytes(b)

    def page(b, old_html):
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
        ctx.add_init_script(DELAY)
        pg = ctx.new_page()
        dialogs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
        pg.on("console", lambda m: CONSOLE.append(m.text[:300]) if m.type in ("error", "warning") else None)
        pg.on("dialog", lambda d: (dialogs.append(d.message[:200]), d.dismiss()))
        pg.route(lambda u: re.match(r"^http://127\.0\.0\.1:(5002|5003|5004|5009)/", u) is not None,
                 lambda r: r.fulfill(status=200, body="{}", headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}))
        if old_html is not None:
            pg.route(lambda u: u.split("?")[0] in (ORIGIN + "/editor/", ORIGIN + "/editor/editor.html"),
                     lambda r: r.fulfill(status=200, body=old_html, headers={"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"}))
        # nothing but the article files is written: the heartbeat, comments, rounds and the pipeline are answered here
        pg.route(lambda u: u.startswith(ORIGIN), lambda r: r.fulfill(json={"ok": True})
                 if r.request.method != "GET" and "/api/fs/" not in r.request.url and "/api/merge3" not in r.request.url else r.fallback())
        # the dev server listens with a small backlog: now and then Chromium's burst of parallel loads gets a connection reset and
        # the page never finishes loading (a harness trap, see the workflow's phase 5 gotchas). A stuck boot is loaded again.
        for attempt in range(4):
            pg.goto(ORIGIN + "/editor/", wait_until="commit", timeout=120000)
            try:
                pg.wait_for_function("document.readyState === 'complete' && typeof window.loadFile === 'function' && !!window.review && !!folderHandle", timeout=30000)
                break
            except Exception:
                print("   boot stuck, loading again:", pg.evaluate("() => ({ rs: document.readyState, lf: typeof window.loadFile, rv: !!window.review })"), CONSOLE[-2:], flush=True)
                if attempt == 3:
                    raise
        pg.wait_for_timeout(800)
        return ctx, pg, dialogs

    def open_now(pg, rel, timeout=60000):
        pg.evaluate("rel => { window.__apOpen(rel); }", rel)
        pg.wait_for_function("rel => fileHandle && fileHandle.__rel === rel && document.querySelectorAll('#editor p').length > 5 && !window.__articleLoading",
                             arg=rel, timeout=timeout)
        pg.wait_for_timeout(600)

    shown = lambda pg: pg.evaluate("fileHandle && fileHandle.__rel")
    old_html = (OLD_DIR / "editor.html").read_text(encoding="utf-8") if OLD else None
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-gl=swiftshader"])
        A, B = rels[0], rels[1]
        if want('W1a'):
            # ---------------------------------------------------------------- W1a: the second wall
            ctx, pg, dialogs = page(b, old_html)
            open_now(pg, A)
            pg.evaluate("() => { window.__d = {}; window.__d[%s] = 900; }" % json.dumps(A.split("/")[-1]))
            pg.evaluate(INSERT, ["SWWALL"])
            pg.evaluate("() => { window.__savep = saveFile(); }")
            pg.wait_for_timeout(300)
            pg.evaluate("rel => { window.__keepA = fileHandle; fileHandle = serverFileHandle(rel); window.__articleGen = (window.__articleGen || 0) + 1; }", B)
            pg.evaluate("() => window.__savep.catch(() => {})")
            pg.wait_for_timeout(1500)
            kept = [f for f in CONFLICTS.glob("zz-sw-meteora-*-yours.html") if "SWWALL" in f.read_text(encoding="utf-8", errors="replace")]
            note = pg.evaluate("(document.getElementById('notice-switch') || {}).textContent || ''")
            ok("W1a a save whose article is swapped away mid-save writes nothing anywhere and keeps its words in a clash copy",
               disk(B).encode("utf-8") == orig[B] and disk(A).encode("utf-8") == orig[A] and kept and "not saved" in note and not dialogs,
               {"B_changed": disk(B).encode("utf-8") != orig[B], "B_has_A_title": title(disk(A)) in disk(B), "A_changed": disk(A).encode("utf-8") != orig[A],
                "kept": [f.name for f in kept], "note": note[:200], "dialogs": dialogs, "status": pg.evaluate("document.getElementById('save-status').textContent"),
                "dirty": pg.evaluate("isDirty"), "console": CONSOLE[-5:], "conflicts": [f.name for f in CONFLICTS.glob("zz-sw-*")]})
            ctx.close()
            restore()
        if want('W1b'):
            # ---------------------------------------------------------------- W1b + W6: the stress test's six timings
            rows = []
            for n, (b_delay, a_delay, start) in enumerate(((2.5, 0.0, 2.2), (2.5, 0.8, 1.9), (2.5, 1.2, 1.6), (2.5, 1.2, 2.3), (2.5, 0.4, 2.35), (4.0, 1.5, 3.0))):
                ctx, pg, dialogs = page(b, old_html)
                open_now(pg, A)
                pg.evaluate("([a, ad, b, bd]) => { window.__d = {}; window.__d[a] = ad; window.__d[b] = bd; }",
                            [A.split("/")[-1], int(a_delay * 1000), B.split("/")[-1], int(b_delay * 1000)])
                typed, edit = "SWTYPE%d" % n, "SWEDIT%d" % n
                pg.evaluate("rel => { window.__apOpen(rel); }", B)
                pg.wait_for_timeout(int(start * 1000))
                still_a = shown(pg) == A
                state_at = pg.evaluate("() => ({ inert: document.getElementById('editor').hasAttribute('inert'), seq: (window.loadFile && window.loadFile._seq) || 0, loading: window.__articleLoading || 0, dirty: isDirty })")
                pg.evaluate(CARET)
                pg.keyboard.insert_text(" " + typed)
                typed_shown = typed in pg.evaluate("document.getElementById('editor').textContent")
                if still_a:
                    pg.evaluate(INSERT, [edit])                               # a Claude edit or a photo landing in A meanwhile
                pg.keyboard.press("Control+s")
                pg.evaluate("() => { saveFile({ auto: true }); }")            # and an autosave tick
                pg.wait_for_timeout(int((b_delay + a_delay * 3 + 6) * 1000))
                da, db = disk(A), disk(B)
                r = dict(timing=(b_delay, a_delay, start), still_a=still_a, open=(shown(pg) or "").split("/")[-1], B_changed=db.encode("utf-8") != orig[B],
                         B_has_A_title=title(orig[A].decode("utf-8")) in db, edit_in_A=edit in da, edit_in_B=edit in db, typed_shown=typed_shown,
                         typed_in_A=typed in da, typed_in_B=typed in db, dialogs=dialogs[:2], modal=pg.evaluate("!!document.getElementById('disk-clash-modal')"),
                         at_type=state_at, notices=pg.evaluate("(document.getElementById('notice-stack') || {}).textContent || ''")[:300], console=CONSOLE[-3:])
                rows.append(r)
                print("   ", json.dumps(r), flush=True)
                ctx.close()
                restore()
            ok("W1b six timings: an edit made to A while B loads lands in A, B's file is untouched, B is open, no dialog",
               all(r["still_a"] for r in rows) and all(r["edit_in_A"] and not r["B_changed"] and not r["edit_in_B"] and r["open"] == B.split("/")[-1]
                                                       and not r["dialogs"] and not r["modal"] for r in rows),
               [r for r in rows if not (r["edit_in_A"] and not r["B_changed"] and r["open"] == B.split("/")[-1] and not r["dialogs"] and not r["modal"])][:3])
            ok("W6 words typed into A while B loads are never shown and then dropped (in A's file, or never taken)",
               all(r["typed_in_A"] == r["typed_shown"] and not r["typed_in_B"] for r in rows),
               [(r["timing"], r["typed_shown"], r["typed_in_A"], r["typed_in_B"]) for r in rows])
        if want('W7'):
            # ---------------------------------------------------------------- W7: the last open wins
            S, T = rels[3], rels[4]
            res = []
            for gap in (0.4, 1.0, 2.0):
                ctx, pg, dialogs = page(b, old_html)
                open_now(pg, A)
                pg.evaluate("([s]) => { window.__d = {}; window.__d[s] = 1500; }", [S.split("/")[-1]])
                pg.evaluate("rel => { window.__apOpen(rel); }", S)
                pg.wait_for_timeout(int(gap * 1000))
                pg.evaluate("rel => { window.__apOpen(rel); }", T)
                pg.wait_for_timeout(5000)
                try:                                   # what is open once the opens have settled (a busy machine: up to 30 s)
                    pg.wait_for_function("() => !window.__articleLoading && !document.getElementById('editor').hasAttribute('inert')", timeout=30000)
                except Exception:
                    pass
                word = "SWGAP%d" % int(gap * 10)
                pg.evaluate(CARET)
                pg.keyboard.insert_text(" " + word)
                in_dom = word in pg.evaluate("document.getElementById('editor').textContent")
                pg.keyboard.press("Control+s")
                t0 = time.time()                       # a first save of a 230 KB article is two reads and a write: up to a few s on a busy machine
                while time.time() - t0 < 15 and word not in disk(T):
                    pg.wait_for_timeout(300)
                res.append(dict(gap=gap, open=(shown(pg) or "").split("/")[-1], word_in_T=word in disk(T), word_in_S=word in disk(S),
                                name=pg.evaluate("document.getElementById('file-name').textContent"), dialogs=dialogs[:2], in_dom=in_dom,
                                status=pg.evaluate("document.getElementById('save-status').textContent"), console=CONSOLE[-3:]))
                ctx.close()
                restore()
            ok("W7 two opens close together, the first slower: the last one clicked is open and takes the words (gaps 0.4, 1.0, 2.0 s)",
               all(r["open"] == T.split("/")[-1] and r["name"] == T.split("/")[-1] and r["word_in_T"] and not r["word_in_S"] for r in res), res)
            ctx, pg, dialogs = page(b, old_html)
            open_now(pg, A)
            delays = [1500, 200, 900, 100, 1200, 400]
            pg.evaluate("ds => { window.__d = ds; }", {rels[i].split("/")[-1]: delays[i] for i in range(len(rels))})
            seq = [rels[i % len(rels)] for i in range(12)]   # the 7th (1.5 s) lands after the 12th (0.4 s)
            for rel in seq:
                pg.evaluate("rel => { window.__apOpen(rel); }", rel)
                pg.wait_for_timeout(150)
            pg.wait_for_timeout(6000)
            ok("W7 twelve opens 150 ms apart with uneven delays end on the twelfth, and the editor is not left locked",
               shown(pg) == seq[-1] and pg.evaluate("!document.getElementById('editor').hasAttribute('inert')") and not dialogs,
               {"open": shown(pg), "last": seq[-1], "inert": pg.evaluate("document.getElementById('editor').hasAttribute('inert')"), "dialogs": dialogs})
            ctx.close()
            restore()
        if want('W8'):
            # ---------------------------------------------------------------- W8: offline
            ctx, pg, dialogs = page(b, old_html)
            open_now(pg, A)
            pg.evaluate(CARET)
            pg.keyboard.insert_text(" SWOFFLINE")
            ctx.set_offline(True)
            pg.keyboard.press("Control+s")
            pg.wait_for_timeout(2500)
            st = pg.evaluate("document.getElementById('save-status').textContent")
            ok("W8 Ctrl+S with no connection: no alert, the status says offline, nothing written",
               not dialogs and "offline" in st.lower() and "SWOFFLINE" not in disk(A), {"dialogs": dialogs, "status": st})
            ctx.set_offline(False)
            t0 = time.time()
            while time.time() - t0 < 15 and "SWOFFLINE" not in disk(A):
                pg.wait_for_timeout(500)
            ok("W8 the save lands by itself when the connection is back", "SWOFFLINE" in disk(A) and not dialogs,
               {"dialogs": dialogs, "status": pg.evaluate("document.getElementById('save-status').textContent")})
            ctx.close()
            restore()
        b.close()
    ok("no page errors", not errs, errs[:5])


def main():
    if OLD and not (OLD_DIR / "editor.html").is_file():
        raise SystemExit("--old needs SWITCH_OLD_DIR with editor.html and editor_remote.py")
    rels = setup()
    proc = log = None
    locked = False
    try:
        server_checks(rels)
        if os.environ.get("SWITCH_NO_BROWSER") != "1":
            port = free_port()
            proc, log = spawn(port)
            print("spare photo server :%d (state %s)" % (port, STATE), flush=True)
            locked = take_lock()
            browser_checks(rels, port)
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
        cleanup()
    failed = [c for c in checks if not c[1]]
    print("\n%d/%d passed" % (len(checks) - len(failed), len(checks)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

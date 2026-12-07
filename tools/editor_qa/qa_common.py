"""Shared Playwright harness for editor.html QA.

Which server (2026-12-07, third laptop-off launch test M4: this used to default to http://127.0.0.1:5003, Kevin's LIVE photo
server, so every QA run read and wrote through it). It never defaults to a laptop server now:
  QA_API=<origin>          the API origin a person or agent chose: a spare photo server it started
                           (PHOTO_EDITOR_PORT=5013 python tools/photo_editor.py), or the cloud editor under wrangler dev
                           (http://127.0.0.1:<port>/blogapi/ed). A laptop port (:5002/:5003/:5004/:5009/:5017) is refused
                           unless QA_ALLOW_LIVE=1 says that is on purpose.
  PHOTO_EDITOR_PORT=<port> a spare photo server on that port (not 5003), as tools/editor_stub_server.photo_api reads it
  QA_SPARE=1               a spare photo server of this checkout that the harness starts on a free port and stops at the
                           end (real albums and APIs, no background workers; what a photo workflow or a save through the
                           server needs: the stand-in answers every POST {"ok": true}, so e.g. saveFile() never finishes)
  otherwise                the stand-in (tools/editor_stub_server.py), started here on a free port: this checkout's
                           editor.html and files read only, a made-up album, every POST answered {"ok": true}
Every browser context boot() makes is sealed by editor_stub_server.LaptopGuard: a request to a laptop server that the
chosen server is not is refused as if that server were off (the editor's own calls to :5003 go to the chosen server),
and report_errors() prints the guard's line (a response from one of them is a leak, reported as a failure line).
"""
import asyncio, json, os, pathlib, re, sys, time, urllib.parse
from playwright.async_api import async_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent   # the repo (tools/editor_qa/ -> ..)
sys.path.insert(0, str(ROOT / "tools"))
from editor_stub_server import LAPTOP_PORTS, LAPTOP_RE, LaptopGuard, start_stub  # noqa: E402

QA = ROOT / ".tmp" / "editor-qa"
SHOTS = ROOT / ".tmp" / "qa"
SHOTS.mkdir(parents=True, exist_ok=True)


def _server():
    """-> (API origin, the stand-in or None). Never a laptop server unless QA_API names one and QA_ALLOW_LIVE=1."""
    api = (os.environ.get("QA_API") or "").strip().rstrip("/")
    if api:
        if LAPTOP_RE.match(api) and os.environ.get("QA_ALLOW_LIVE") != "1":
            raise SystemExit("qa_common: QA_API=%s is one of the laptop's servers (:%s); start a spare photo server on another "
                             "port (PHOTO_EDITOR_PORT=5013 python tools/photo_editor.py) or set QA_ALLOW_LIVE=1 on purpose"
                             % (api, "/".join(map(str, LAPTOP_PORTS))))
        return api, None
    port = (os.environ.get("PHOTO_EDITOR_PORT") or "").strip()
    if port and int(port) not in LAPTOP_PORTS:
        return "http://127.0.0.1:" + port, None
    if os.environ.get("QA_SPARE") == "1":
        return _spare(), None
    stub = start_stub()
    return stub.base, stub


def _spare():
    """QA_SPARE=1: a spare photo server of this checkout on a free port, started here and stopped when the run ends (the
    real albums and APIs, as the tests' spare servers: no background workers, the queue and push answers read only)"""
    import atexit, socket, subprocess, urllib.request
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    env = {k: v for k, v in os.environ.items() if not k.startswith("EDITOR_")}
    env.update(PHOTO_EDITOR_PORT=str(port), PHOTO_EDITOR_NO_WORKER="1", QUEUE_TAB_READONLY="1", PYTHONIOENCODING="utf-8")
    QA.mkdir(parents=True, exist_ok=True)
    log = open(QA / "spare_server.log", "wb")
    proc = subprocess.Popen([sys.executable, "-u", str(ROOT / "tools" / "photo_editor.py")], cwd=str(ROOT), env=env, stdout=log,
                            stderr=subprocess.STDOUT, creationflags=0x08000000 if sys.platform == "win32" else 0)
    atexit.register(lambda: (proc.terminate(), log.close()))
    base, t0 = "http://127.0.0.1:%d" % port, time.time()
    while time.time() - t0 < 120:
        if proc.poll() is not None:
            raise SystemExit("qa_common: the spare photo server exited; see " + str(QA / "spare_server.log"))
        try:
            with urllib.request.urlopen(base + "/browser", timeout=5) as r:
                if r.status == 200:
                    return base
        except Exception:
            time.sleep(0.5)
    proc.kill()
    raise SystemExit("qa_common: the spare photo server did not start in 2 minutes")


API, STUB = _server()
GUARD = LaptopGuard(allow=API if LAPTOP_RE.match(API) else None)

class Ctx:
    def __init__(self):
        self.errors = []      # pageerror + console.error
        self.dialogs = []     # (type, message)
        self.dialog_reply = None   # None = dismiss; str = accept with value; True = accept

#   QA_PAGE  the editor page (default <API>/site/editor.html; the cloud: http://127.0.0.1:<port>/getblog/editor/)
#   QA_DEVICE=iphone   WebKit as an iPhone (393x852, touch) instead of desktop Chromium
PAGE = os.environ.get("QA_PAGE") or f"{API}/site/editor.html"
DEVICE = os.environ.get("QA_DEVICE", "")
print(f"qa_common: server {API}" + (" (the stand-in)" if STUB else "") + f", page {PAGE}", flush=True)

LIVE = "http://127.0.0.1:5003"
_LIVE_RE = re.compile(r"^http://(?:127\.0\.0\.1|localhost):5003(?=[/?#]|$)", re.I)

async def seal(bc):
    """the laptop's servers sealed off in browser context `bc`. The editor at /site/editor.html calls the photo server at
    http://127.0.0.1:5003 (editor.html's __SUITE_API); those requests go to the chosen server instead (a route added after
    the guard's runs first), so a page from the stand-in or a spare server never reaches the live one"""
    await GUARD.watch_async(bc)
    if not LAPTOP_RE.match(API) and urllib.parse.urlparse(API).path in ("", "/"):
        def to_api(route):
            u = route.request.url
            m = _LIVE_RE.match(u)
            return route.continue_(url=API + u[m.end():])
        await bc.route(_LIVE_RE, to_api)
    return bc

async def guarded_page(b, viewport=(1500, 1000)):
    """a page in a new context of browser `b`, sealed off from the laptop's servers (use it instead of b.new_page)"""
    bc = await b.new_context(viewport={"width": viewport[0], "height": viewport[1]})
    await seal(bc)
    return await bc.new_page()

async def boot(p, ctx, viewport=(1500, 1000), headless=True):
    if DEVICE == "iphone":
        b = await p.webkit.launch(headless=headless)
        bc = await b.new_context(viewport={"width": 393, "height": 852}, device_scale_factor=3, is_mobile=True, has_touch=True)
    else:
        b = await p.chromium.launch(headless=headless, args=["--use-gl=swiftshader"])
        bc = await b.new_context(viewport={"width": viewport[0], "height": viewport[1]})
    await seal(bc)                            # before the first request: the laptop's servers are sealed off
    pg = await bc.new_page()
    pg.on("pageerror", lambda e: ctx.errors.append(f"pageerror: {e}"))
    pg.on("console", lambda m: ctx.errors.append(f"console.{m.type}: {m.text}")
          if m.type in ("error",) and "Failed to load resource" not in m.text else None)
    async def on_dialog(d):
        ctx.dialogs.append((d.type, d.message))
        r = ctx.dialog_reply
        if r is None: await d.dismiss()
        elif r is True: await d.accept()
        else: await d.accept(str(r))
    pg.on("dialog", lambda d: asyncio.ensure_future(on_dialog(d)))
    await pg.goto(PAGE, wait_until="load")
    await pg.wait_for_timeout(500)
    return b, pg

# Load HTML through the REAL loadFile() with a fake File System Access handle.
# Saving writes the serialized page to window.__saved instead of disk.
LOAD_REAL_JS = """async ({name, html}) => {
  window.__saved = null;
  const fh = { name, kind: 'file',
    getFile: async () => ({ text: async () => html }),
    createWritable: async () => ({ write: async h => { window.__saved = h; }, close: async () => {} }) };
  await loadFile(fh);
  return document.getElementById('editor').innerHTML.length;
}"""

# Inject raw article-body HTML with the same fake handle (no loadFile image munging).
INJECT_JS = """({name, body, page}) => {
  window.__saved = null;
  const ed = document.getElementById('editor');
  ed.innerHTML = body; ed.style.display = 'block'; ed.contentEditable = 'true';
  document.getElementById('empty-state').style.display = 'none';
  originalHTML = page || ('<!DOCTYPE html><html><head><title>t</title></head><body><div class="article-body">' + body + '</div></body></html>');
  fileHandle = { name, kind: 'file',
    createWritable: async () => ({ write: async h => { window.__saved = h; }, close: async () => {} }) };
  document.getElementById('btn-save').disabled = false;
  try { document.execCommand('defaultParagraphSeparator', false, 'p'); document.execCommand('styleWithCSS', false, false); } catch (e) {}
  setDirty(false); if (window.__History) __History.reset();
  return ed.innerHTML.length;
}"""

STOP_SPELLWALK_JS = "() => { _spellWalkToken++; }"

async def load_real(pg, name, html):
    n = await pg.evaluate(LOAD_REAL_JS, {"name": name, "html": html})
    await pg.evaluate(STOP_SPELLWALK_JS)
    await pg.wait_for_timeout(100)
    await pg.evaluate("() => { if (window.__History) __History.reset(); }")
    return n

async def inject(pg, name, body, page=None):
    return await pg.evaluate(INJECT_JS, {"name": name, "body": body, "page": page})

# Put a collapsed caret inside the element matched by selector, at text offset `off`
# (or at the end if off is None), or select the whole contents when `select_all`.
CARET_JS = """({sel, off, selectAll, atEnd}) => {
  const el = document.querySelector(sel); if (!el) return 'NO_EL';
  const r = document.createRange();
  if (selectAll) { r.selectNodeContents(el); }
  else {
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT); const t = w.nextNode();
    if (!t) { r.setStart(el, atEnd ? el.childNodes.length : 0); r.collapse(true); }
    else if (atEnd) { let last = t, n; while ((n = w.nextNode())) last = n; r.setStart(last, last.textContent.length); r.collapse(true); }
    else { r.setStart(t, Math.min(off || 0, t.textContent.length)); r.collapse(true); }
  }
  const s = window.getSelection(); s.removeAllRanges(); s.addRange(r);
  document.getElementById('editor').focus();
  s.removeAllRanges(); s.addRange(r);
  return 'ok';
}"""

async def caret(pg, sel, off=0, select_all=False, at_end=False):
    r = await pg.evaluate(CARET_JS, {"sel": sel, "off": off, "selectAll": select_all, "atEnd": at_end})
    assert r == "ok", f"caret: {r} for {sel}"

async def ed_html(pg):
    return await pg.evaluate("document.getElementById('editor').innerHTML")

async def active_blocks(pg):
    return await pg.evaluate("Array.from(document.querySelectorAll('.toolbar .tool-btn.tool-active')).map(b=>b.textContent.trim())")

def report_errors(ctx, label=""):
    print(f"\n[{label}] console/page errors: {len(ctx.errors)}; dialogs: {len(ctx.dialogs)}")
    for e in ctx.errors[:15]: print("   ERR", e[:300])
    for d in ctx.dialogs[:15]: print("   DLG", d)
    name, ok, info = GUARD.check()
    print(("   guard: " if ok else "   GUARD FAILED: ") + name + ("" if ok else "  :: " + str(info)))

# intercept a route in the page: fetch(url) matching `pat` is answered locally
PATCH = """({pat, mode, body, delay, status}) => {
  if (!window.__origFetch) window.__origFetch = window.fetch;
  window.__hits = window.__hits || [];
  const re = new RegExp(pat);
  window.fetch = async function (url, opts) {
    if (re.test(String(url))) {
      window.__hits.push({ url: String(url), body: opts && opts.body });
      if (mode === 'record') return window.__origFetch(url, opts);
      if (mode === 'swallow') return new Response('{"ok":true}', { status: 200, headers: { 'Content-Type': 'application/json' } });
      if (delay) await new Promise(r => setTimeout(r, delay));
      if (mode === 'fail') throw new TypeError('Failed to fetch');
      if (mode === 'status') return new Response('<html>Internal Server Error</html>', { status: status || 500 });
      if (mode === 'body') return new Response(body, { status: 200, headers: { 'Content-Type': 'application/json' } });
      if (mode === 'delay') return window.__origFetch(url, opts);
    }
    return window.__origFetch(url, opts);
  };
}"""
UNPATCH = "() => { if (window.__origFetch) window.fetch = window.__origFetch; const h = window.__hits || []; window.__hits = []; return h; }"

# Serve /api/backup_status from a snapshot so tests do not hammer the 40 s route.
async def stub_status(pg):
    snap = (QA / "status_snapshot.json").read_text(encoding="utf-8-sig")
    await pg.evaluate(PATCH, {"pat": "/api/backup_status", "mode": "body", "body": snap})

async def lib_open(pg, ctx, album, stub=True):
    if stub: await stub_status(pg)
    await pg.evaluate("showView('library')")
    await pg.wait_for_selector("#albums .alb", timeout=60000); await pg.wait_for_timeout(500)
    await pg.click(f"#albums .alb[data-album='{album}']")
    await pg.wait_for_function("document.querySelectorAll('#grid .ph').length > 0", timeout=60000)
    await pg.wait_for_timeout(800)

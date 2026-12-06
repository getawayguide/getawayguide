"""Who may talk to the photo server (tools/photo_editor.py), Fable's stress test 2026-11-23, O7. On a spare server it
handed out /site/.env, /site/.git/config and /site/.tmp/kevin_todo.json, answered a foreign Host header (a web page
whose own domain points at 127.0.0.1), and took a write from Origin "null" (what a sandboxed frame on any web site
sends). The editor itself runs from file://, which also sends Origin "null", so a write from "null" now needs the
key the server keeps in .tmp/photo_editor/editor_key.js: a file:// page can load it with a <script>, a web page
cannot, and /site/ never serves it.

Everything runs against a SPARE server started here on a throwaway port (PHOTO_EDITOR_NO_WORKER=1); the live :5003,
:5002, :5004 and :5009 are never touched. The only POSTs are /api/merge3 (pure compute) and /api/editor/open (an
in-memory heartbeat for a path no article has). Nothing on disk is written except the scratch folder .tmp/qa/guard
(made and removed here) and the key file, which the server makes once.

  G1  /site/ refuses dotfiles and stores: .env (any case, a trailing dot or space, an alternate data stream, %2E),
      .git and .claude anywhere (Drafts/.git too), .tmp/kevin_todo.json (and its 8.3 short name), .tmp/ig, .tmp/away
      and the key file
  G2  /site/ still serves what the editor and the tabs fetch: editor.html, the site's CSS, flags, articles, Drafts
      (an archived draft in Drafts/.Archive too), .tmp/folder-check.txt, the Queue's .tmp previews and notes
  G3  a Host that is not this machine is refused; 127.0.0.1, localhost and [::1], with or without the port, pass
  G4  Origin "null": a read passes; a write without the key, or with a wrong one, is refused with "editor key
      required"; with the key (header or ?ek=) it goes through; no Origin (scripts), the suite's own origins pass; a
      foreign origin is refused as before; the preflight allows the key's header
  G5  end to end: editor.html opened from file:// (every request to :5003 sent to the spare): the key loads, a save
      that needs the merge goes through the server and merges, the heartbeat and the closing beacon are accepted,
      no page errors

    python tools/test_photo_server_guard.py
    PE_SCRIPT=tools/<copy>.py python tools/test_photo_server_guard.py     (another copy of the server: to show the
                                                                          checks fail on the code before the fix)
    GUARD_NO_BROWSER=1 python tools/test_photo_server_guard.py            (G1-G4 only)
"""
import ctypes
import http.client
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
SCRIPT = ROOT / os.environ.get("PE_SCRIPT", "tools/photo_editor.py")
KEYFILE = ROOT / ".tmp" / "photo_editor" / "editor_key.js"
SCR = ROOT / ".tmp" / "qa" / "guard"
checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


def free_port():
    for p in range(5061, 5099):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise SystemExit("no free port")


PORT = free_port()


def req(method, path, headers=None, body=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    h = {"Host": host if host is not None else "127.0.0.1:%d" % PORT}
    h.update(headers or {})
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    for k, v in h.items():
        c.putheader(k, v)
    data = body.encode("utf-8") if isinstance(body, str) else body
    if data is not None:
        c.putheader("Content-Length", str(len(data)))
    c.endheaders(data)
    r = c.getresponse()
    out = r.status, dict(r.getheaders()), r.read()
    c.close()
    return out


def short_name(p):
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 1024)
        s = buf.value if n else ""
        return pathlib.Path(s).name if s and pathlib.Path(s).name.lower() != p.name.lower() else None
    except Exception:
        return None


SCR.mkdir(parents=True, exist_ok=True)
(SCR / "probe.txt").write_text("probe", encoding="utf-8")
env = dict(os.environ, PHOTO_EDITOR_PORT=str(PORT), PHOTO_EDITOR_NO_WORKER="1", PYTHONIOENCODING="utf-8")
log = open(SCR / "server.log", "wb")
srv = subprocess.Popen([sys.executable, "-u", str(SCRIPT)], cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
                       creationflags=0x08000000 if sys.platform == "win32" else 0)
try:
    t0 = time.time()
    while time.time() - t0 < 90:
        try:
            if req("GET", "/api/build")[0] == 200:
                break
        except OSError:
            time.sleep(0.5)
    else:
        raise SystemExit("the spare server did not start")
    KEY = (re.search(r'"([0-9a-f]{32,})"', KEYFILE.read_text(encoding="utf-8")) or [None, ""])[1] if KEYFILE.is_file() else ""
    print("spare server on :%d (%s), key file %s" % (PORT, SCRIPT.name, "present" if KEY else "MISSING"), flush=True)

    # ---------------------------------------------------------------- G1 refused under /site/
    deny = ["/site/.env", "/site/.ENV", "/site/.env.", "/site/.env%20", "/site/%2Eenv", "/site/.env::$DATA",
            "/site/.git/config", "/site/.git/HEAD", "/site/.GIT/config", "/site/.claude/settings.local.json",
            "/site/Drafts/.git/HEAD", "/site/.tmp/kevin_todo.json", "/site/.tmp/away/browser_lock.md",
            "/site/.tmp/photo_editor/editor_key.js", "/site/.tmp/ig/albania-top-10/manifest.json"]
    sn = short_name(ROOT / ".tmp" / "kevin_todo.json")
    if sn:
        deny.append("/site/.tmp/" + sn)
    got = {p: req("GET", p)[0] for p in deny}
    ok("G1 dotfiles, .git, .claude, the stores and the key file are not served under /site/ (%d paths%s)"
       % (len(deny), ", incl. the 8.3 name " + sn if sn else ""), all(s in (403, 404) for s in got.values()),
       {p: s for p, s in got.items() if s not in (403, 404)})

    # ---------------------------------------------------------------- G2 what the UI fetches still works
    flag = next(iter(sorted((ROOT / "Images/web/flags").glob("*.png"))), None)
    arch = next(iter(sorted((ROOT / "Drafts/.Archive").rglob("*.html"))), None)
    draft = next(iter(sorted((ROOT / "Drafts/Upcoming").rglob("*.html"))), None)
    prev = next(iter(sorted((ROOT / ".tmp/previews").glob("*.png"))), None)
    # a .tmp note is served only when a Queue item links to it (2026-11-30: the rest of .tmp/ is closed, see
    # tools/test_editor_remote.py R1/R2)
    note = None
    try:
        for it in json.loads((ROOT / ".tmp" / "kevin_todo.json").read_text(encoding="utf-8-sig")).get("items", []):
            v = next((v for v in (it.get("links") or {}).values() if isinstance(v, str) and re.match(r"^\.tmp/[^/]+\.md$", v)
                      and (ROOT / v).is_file()), None)
            if v:
                note = ROOT / v
                break
    except (OSError, ValueError):
        pass
    allow = ["/site/editor.html", "/site/styles.css", "/site/artifact.css", "/site/fonts.css", "/site/armenia/yerevan.html",
             "/site/.tmp/qa/guard/probe.txt"]
    allow += ["/site/" + p.relative_to(ROOT).as_posix() for p in (flag, arch, draft, prev, note) if p]
    if (ROOT / ".tmp/folder-check.txt").is_file():
        allow.append("/site/.tmp/folder-check.txt")
    from urllib.parse import quote
    got = {p: req("GET", quote(p))[0] for p in allow}
    ok("G2 /site/ still serves the editor, the site's CSS, flags, articles, drafts (and Drafts/.Archive), .tmp previews "
       "and a note a Queue item links to (%d paths)" % len(allow), all(s == 200 for s in got.values()), {p: s for p, s in got.items() if s != 200})

    # ---------------------------------------------------------------- G3 Host
    bad = ["evil.example:%d" % PORT, "evil.example", "127.0.0.1.evil.example:%d" % PORT, "localhost.evil.example",
           "192.168.1.20:%d" % PORT, "127.0.0.1@evil.example"]
    good = ["127.0.0.1:%d" % PORT, "localhost:%d" % PORT, "127.0.0.1", "localhost", "[::1]:%d" % PORT, "LOCALHOST:%d" % PORT]
    gb = {h: req("GET", "/api/build", host=h)[0] for h in bad}
    gg = {h: req("GET", "/api/build", host=h)[0] for h in good}
    ok("G3 a Host that is not this machine is refused (DNS rebinding)", all(s == 403 for s in gb.values()), gb)
    ok("G3 127.0.0.1, localhost and [::1] pass, with or without the port", all(s == 200 for s in gg.values()), gg)
    ok("G3 a foreign Host is refused under /site/ too", req("GET", "/site/editor.html", host="evil.example:%d" % PORT)[0] == 403)

    # ---------------------------------------------------------------- G4 Origin "null" and the key
    MB = json.dumps({"base": "a\nb\nc\n", "mine": "a\nB\nc\n", "theirs": "a\nb\nC\n"})
    J = {"Content-Type": "application/json"}
    s, h, b = req("POST", "/api/merge3", dict(J, Origin="null"), MB)
    j = json.loads(b or b"{}") if b[:1] == b"{" else {}
    ok("G4 a write from Origin null without the key is refused, and says why", s == 403 and j.get("error") == "editor key required", [s, b[:200]])
    s, h, b = req("POST", "/api/merge3", dict(J, Origin="null", **{"X-Editor-Key": "0" * 48}), MB)
    ok("G4 a wrong key is refused", s == 403, [s, b[:120]])
    s, h, b = req("POST", "/api/merge3", dict(J, Origin="null", **{"X-Editor-Key": KEY}), MB)
    ok("G4 with the key (header) the write goes through", s == 200 and json.loads(b).get("merged") == "a\nB\nC\n", [s, b[:200]])
    s, h, b = req("POST", "/api/merge3?ek=" + KEY, dict(J, Origin="null"), MB)
    ok("G4 with the key (?ek=, the beacon's way) the write goes through", s == 200 and json.loads(b).get("merged") == "a\nB\nC\n", [s, b[:200]])
    s, h, b = req("GET", "/api/build", {"Origin": "null"})
    ok("G4 a read from Origin null passes without a key", s == 200, s)
    s, h, b = req("GET", "/site/editor.html", {"Origin": "null"})
    ok("G4 /site/ from Origin null passes", s == 200, s)
    s, h, b = req("POST", "/api/merge3", J, MB)
    ok("G4 no Origin (a script) still writes", s == 200, [s, b[:120]])
    for o in ("http://127.0.0.1:5004", "http://127.0.0.1:5002", "http://localhost:%d" % PORT):
        s, h, b = req("POST", "/api/merge3", dict(J, Origin=o), MB)
        ok("G4 the suite's own origin %s still writes" % o, s == 200, [s, b[:120]])
    for o in ("https://evil.example", "http://127.0.0.1.evil.example"):
        s, h, b = req("POST", "/api/merge3", dict(J, Origin=o), MB)
        ok("G4 a foreign origin %s is still refused" % o, s == 403, s)
    s, h, b = req("OPTIONS", "/api/merge3", {"Origin": "null", "Access-Control-Request-Method": "POST",
                                             "Access-Control-Request-Headers": "content-type,x-editor-key"})
    allowh = {k.lower(): v for k, v in h.items()}.get("access-control-allow-headers", "")
    ok("G4 the preflight from Origin null allows the key's header", s < 300 and "x-editor-key" in allowh.lower(), [s, allowh])
    s, h, b = req("POST", "/api/editor/open", dict(J, Origin="null"), json.dumps({"page": ".tmp/qa/guard/page.html", "tab": "g"}))
    ok("G4 the heartbeat from Origin null without the key is refused too (every write is)", s == 403, s)

    # ---------------------------------------------------------------- G5 the editor from file://, end to end
    if os.environ.get("GUARD_NO_BROWSER") != "1":
        from playwright.sync_api import sync_playwright
        GUIDE = (ROOT / "armenia" / "yerevan.html").read_text(encoding="utf-8", newline="")
        OPEN = """async ([text, name]) => { folderHandle = null; window.__disk = text; window.__writes = 0;
          const h = { kind: 'file', name, __realDisk: true, getFile: async () => new File([new TextEncoder().encode(window.__disk)], name, { type: 'text/html' }),
            createWritable: async () => ({ write: async d => { window.__disk = d; window.__writes++; }, close: async () => {} }) };
          return await window.loadFile(h); }"""
        seen = []
        writes = []                 # (status, method, path, sent the key) of every write the spare answered
        with sync_playwright() as p:
            b = p.chromium.launch(args=["--use-gl=swiftshader"])
            ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
            ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
            pg.on("dialog", lambda d: d.dismiss())
            SP = "http://127.0.0.1:%d" % PORT

            def handler(route):
                rq = route.request
                u = rq.url
                if "/comments/" in u and rq.method == "GET":
                    return route.fulfill(status=200, body='{"threads": []}', headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"})
                if "/review/for" in u and rq.method == "GET":
                    return route.fulfill(status=200, body=json.dumps({"changes": [], "comments": {"threads": []}, "comments_key": "guard__page",
                                                                      "decided": [], "decisions": {}, "slug": None}),
                                         headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"})
                path = u.split(":5003", 1)[1]
                if rq.method in ("POST", "DELETE") and not path.startswith(("/api/merge3", "/api/editor/open")):
                    seen.append(("stubbed", rq.method, path[:60]))         # nothing else may reach a server that writes real stores
                    return route.fulfill(status=200, body='{"ok":true}', headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"})
                if rq.method in ("GET", "HEAD"):
                    return route.continue_(url=SP + path)
                # a write (and its preflight) goes to the spare through here, with the page's own Origin and key headers, so
                # the server's answer (a 403 for a missing key, its CORS headers) is what the page gets
                keep = ("origin", "content-type", "content-encoding", "x-editor-key", "access-control-request-method", "access-control-request-headers")
                hd = {k: v for k, v in rq.all_headers().items() if k.lower() in keep}
                s, h, body = req(rq.method, path, hd, rq.post_data_buffer)
                writes.append((s, rq.method, path[:60], "x-editor-key" in {k.lower() for k in hd}))
                return route.fulfill(status=s, body=body, headers={k: v for k, v in h.items() if k.lower() not in ("content-length", "transfer-encoding", "connection")})
            pg.route(re.compile(r"^http://127\.0\.0\.1:5003/.*"), handler)
            # (the response keeps the URL the page asked for, :5003, though the spare answered it)
            pg.on("response", lambda r: seen.append((r.status, r.request.method, re.sub(r"^http://127\.0\.0\.1:\d+", "", r.url)[:60]))
                  if re.match(r"^http://127\.0\.0\.1:(5003|%d)/" % PORT, r.url) and r.request.method in ("POST", "DELETE") else None)
            pg.goto((ROOT / "editor.html").as_uri() + "#editor", wait_until="commit", timeout=60000)
            pg.wait_for_function("document.readyState === 'complete' && typeof window.loadFile === 'function' && !!window.review", timeout=60000)
            pg.wait_for_timeout(1500)
            ok("G5 the editor opened from file:// has the server's key", pg.evaluate("window.__EDITOR_KEY || ''") == KEY and KEY,
               pg.evaluate("String(window.__EDITOR_KEY)")[:12])
            pg.evaluate("r => { window.review.state.relOverride = r; }", ".tmp/qa/guard/page.html")
            pg.evaluate(OPEN, [GUIDE, "yerevan.html"])
            pg.wait_for_timeout(4000)
            # an outside change to one paragraph and an edit to another: the save has to merge, through the server
            pg.evaluate("""() => { const d = new DOMParser().parseFromString(window.__disk, 'text/html');
              const ps = [...d.querySelectorAll('.article-body p, .artbody p')].filter(p => p.textContent.trim().length > 80);
              const t = ps[1].innerHTML; const i = window.__disk.indexOf(t);
              window.__disk = window.__disk.slice(0, i) + t + ' OUTSIDEWORD' + window.__disk.slice(i + t.length); }""")
            pg.evaluate("""() => { const ps = [...document.querySelectorAll('#editor p')].filter(p => p.textContent.trim().length > 80);
              ps[6].appendChild(document.createTextNode(' EDITORWORD')); setDirty(true); }""")
            pg.evaluate("window.saveFile()")
            try:
                pg.wait_for_function("window.__writes > 0 || !!document.getElementById('disk-clash-modal')", timeout=30000)
            except Exception:
                pass
            pg.wait_for_timeout(500)
            disk = pg.evaluate("window.__disk")
            print("    save: writes %s, status %r, notice %r" % (pg.evaluate("window.__writes"), pg.evaluate("document.getElementById('save-status').textContent"),
                  pg.evaluate("(document.getElementById('notice-disk') || {}).textContent || ''")[:160]), flush=True)
            ok("G5 a save that needs the merge goes through the server from file:// and keeps both edits",
               "OUTSIDEWORD" in disk and "EDITORWORD" in disk and not pg.evaluate("!!document.getElementById('disk-clash-modal')"),
               [x for x in writes if "merge3" in x[2]])
            merges = [x for x in writes if x[1] == "POST" and "merge3" in x[2]]
            ok("G5 the merge's answer was a 200 (after at most one refusal that taught the page to send its key)",
               merges and merges[-1][0] == 200 and len([x for x in merges if x[0] == 403]) <= 1, merges)
            pg.evaluate("document.dispatchEvent(new CustomEvent('article-loaded'))")
            pg.wait_for_timeout(2500)
            beats = [x for x in writes if x[1] == "POST" and "/api/editor/open" in x[2]]
            ok("G5 the heartbeat is accepted", beats and beats[-1][0] == 200, beats)
            n0 = len(writes)
            r = pg.evaluate("() => navigator.sendBeacon('http://127.0.0.1:5003/api/editor/open', new Blob([JSON.stringify({ page: '.tmp/qa/guard/page.html', closing: true, tab: 'g' })], { type: 'text/plain' }))")
            pg.wait_for_timeout(2500)
            bc = [x for x in writes[n0:] if x[1] == "POST" and "/api/editor/open" in x[2]]
            ok("G5 the closing beacon is accepted", r and bc and bc[-1][0] == 200, [r, bc])
            print("    writes the spare answered (status, method, path, sent the key):", [(a, m_, q.replace(KEY, "<key>") if KEY else q, k) for a, m_, q, k in writes], flush=True)
            ok("G5 the page learned to send its key: a refusal first, then every write with the key",
               [x for x in writes if x[1] == "POST"][:1] and [x for x in writes if x[1] == "POST"][0][0] == 403
               and all(x[3] or "ek=" in x[2] for x in [x for x in writes if x[1] == "POST"][1:]), writes)
            ok("G5 no page errors", not errs, errs[:3])
            ok("G5 no other write left the page", not [x for x in seen if x[0] == "stubbed" and x[1] == "DELETE"], [x for x in seen if x[0] == "stubbed"][:5])
            b.close()
finally:
    srv.kill()
    try:
        srv.wait(10)
    except Exception:
        pass
    log.close()
    shutil.rmtree(SCR, ignore_errors=True)

bad = [c for c in checks if not c[1]]
print("\n%d/%d passed" % (len(checks) - len(bad), len(checks)))
sys.exit(1 if bad else 0)

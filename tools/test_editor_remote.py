"""The editor over http and from other devices (tools/editor_remote.py + tools/photo_editor.py, 2026-11-30; Kevin: "it
should also mean that the editor and all photos are online ... from any device"). Fable's O7 (2026-11-23) found /site/
handing out .env, .git and .tmp stores, a foreign Host served and Origin "null" trusted for writes.

Two SPARE servers on throwaway ports (PHOTO_EDITOR_NO_WORKER=1, QUEUE_TAB_READONLY=1); the live :5003, :5002, :5004 and
:5009 are never touched (the Covers and Maps frames are answered by the test). Scratch only: .tmp/qa/remote/ (a copy of
armenia/yerevan.html), .tmp/qa/remote_state/ (the login store), the comment store test__remote__page.json and one clash
copy in .tmp/editor_conflicts/; all removed at the end.
  S1  remote settings present (EDITOR_REMOTE=1, EDITOR_LISTEN=127.0.0.2, EDITOR_REMOTE_HOSTS) but for :5003 only, so this
      test copy stays OFF: exactly what every spare does when Kevin turns remote mode on for the live server
  S2  remote ON (EDITOR_REMOTE_PORT = its port): listens on 127.0.0.2 too, answers Host 127.0.0.2 and editor.test,
      Cloudflare Access with a test team whose keys this test serves, login store in .tmp/qa/remote_state

  R1  /site/ refuses secrets anywhere and every .tmp file not on the allow-list (stores, notes, keys, logs, the login
      store); traversal and /editor/ and /Images/ escapes are refused too
  R2  /site/ still serves what the UI loads: the editor, CSS, flags, articles, drafts, .tmp/folder-check.txt, previews,
      screenshots, the Queue's shots, a review round's files, a .tmp report a Queue item links to, the suites' scratch
  R3  /editor/: editor.html and exactly its sibling files (fonts, the four tab scripts, avatars, tab icons); nothing else
  R4  /api/fs: stat/read follow the deny list (read gives the exact bytes + sha); a write lands byte for byte only on an
      existing article page, a clash copy, the folder check or the scratch, and is refused (409, nothing written) when
      the file changed since the sha it names; Origin "null" still needs the editor key
  R5  remote OFF: loopback Hosts on any port pass; a foreign Host, a Tailscale address, and any proxy header (Cf-*,
      X-Forwarded-For, Tailscale-User-Login) are refused; nothing listens on 127.0.0.2; Origin rules as before
  R6  remote ON: 127.0.0.1 is unchanged (no sign-in); a remote request (by address, by Host, through a proxy header) is
      401 until signed in; the login link works once, sets an HttpOnly SameSite=Lax cookie and leads to /editor/;
      expired / reused / wrong codes are refused; the CLI mints a working link; revoke and logout end it; with the
      cookie the deny list still holds and only the page's own origin may write ("null", 127.0.0.1 and foreign refused)
  R7  Cloudflare Access: a valid RS256 token (header or CF_Authorization cookie) passes; wrong aud / iss / email,
      expired, not yet valid, alg none / HS256, a forged signature are refused; a rotated key is fetched once and passes
  R8  browser, /editor/ on 127.0.0.1 (S1): it boots with every call on its own origin (not one request to :5003), the
      server folder replaces File System Access, opens an article from the Articles panel, types and saves (the file
      changes only there, line endings kept), merges an outside change, inserts a photo (import answered here; the
      saved path is right for the page's depth), posts a comment to the store, shows Queue, Social, Covers and Maps
      (frames pointed at 5004 / 5002), opens the palette, rewrites a copied same-origin link back to relative; no errors
  R9  browser, remote mode (S2 at http://127.0.0.2): the sign-in page, then the login link, then the editor opens and
      saves an article with every request on 127.0.0.2
  R10 served mode under a prefix: /getblog/editor/ with the cloud's suite-api meta (API, Maps, Covers under /blogapi)
      and without it (its own origin, Maps/Covers on 5002/5004); a path not ending in /editor/ is not served

    python tools/test_editor_remote.py
    REMOTE_NO_BROWSER=1 python tools/test_editor_remote.py          (R1-R7 only)
"""
import base64
import hashlib
import http.client
import http.server
import json
import os
import pathlib
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
from urllib.parse import quote, urlparse

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
SCR = ROOT / ".tmp" / "qa" / "remote"
STATE = ROOT / ".tmp" / "qa_remote_state"                # (outside .tmp/qa/, which /site/ serves to the suites)
REL = ".tmp/qa/remote/test/zz-remote-page.html"        # comments key test__zz-remote-page (test__ keys never reach the answerer)
ART = ROOT / REL
import state_paths as _state  # noqa: E402  (the spare servers keep their comments where BLOG_STATE says)
COMMENT_STORE = _state.comments_dir(default=ROOT / ".tmp" / "redline" / "_comments") / "test__zz-remote-page.json"
CLASH = ROOT / ".tmp" / "editor_conflicts" / "zz-remote-test-on-disk.html"
checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


def free_port(lo=5071, hi=5096, skip=()):
    for p in range(lo, hi):
        if p in skip:
            continue
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
            except OSError:
                continue
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.2", p))
                return p
            except OSError:
                continue
    raise SystemExit("no free port")


def req(port, method, path, headers=None, body=None, host=None, addr="127.0.0.1", src=None):
    c = http.client.HTTPConnection(addr, port, timeout=30, source_address=(src, 0) if src else None)
    h = {"Host": host if host is not None else "%s:%d" % (addr, port)}
    h.update(headers or {})
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    for k, v in h.items():
        c.putheader(k, v)
    data = body.encode("utf-8") if isinstance(body, str) else body
    if data is not None:
        c.putheader("Content-Length", str(len(data)))
    c.endheaders(data)
    r = c.getresponse()
    out = r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    c.close()
    return out


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


# ------------------------------------------------------------------------------------------------ Access keys + tokens
from cryptography.hazmat.primitives import hashes, hmac as chmac
from cryptography.hazmat.primitives.asymmetric import padding, rsa

K1 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
K2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
TEAM = "zz-test.cloudflareaccess.com"
AUD = "aud-zz-remote-1"
EMAIL = "kevin@zz.test"


def jwk(k, kid):
    n = k.public_key().public_numbers()
    return {"kid": kid, "kty": "RSA", "alg": "RS256", "use": "sig", "e": b64u(n.e.to_bytes(3, "big")),
            "n": b64u(n.n.to_bytes((n.n.bit_length() + 7) // 8, "big"))}


def token(key, kid="k1", alg="RS256", **over):
    now = int(time.time())
    p = {"aud": [AUD], "iss": "https://" + TEAM, "email": EMAIL, "iat": now, "nbf": now - 5, "exp": now + 600, "sub": "zz"}
    p.update(over)
    h = b64u(json.dumps({"alg": alg, "kid": kid, "typ": "JWT"}).encode())
    b = b64u(json.dumps(p).encode())
    msg = (h + "." + b).encode()
    if alg == "RS256":
        sig = key.sign(msg, padding.PKCS1v15(), hashes.SHA256())
    elif alg == "HS256":
        m = chmac.HMAC(b"secret", hashes.SHA256()); m.update(msg); sig = m.finalize()
    else:
        sig = b""
    return h + "." + b + "." + b64u(sig)


CERTS = {"doc": {"keys": [jwk(K1, "k1")]}, "hits": 0}


class CertsH(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        CERTS["hits"] += 1
        body = json.dumps(CERTS["doc"]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


# ------------------------------------------------------------------------------------------------ scratch + servers
for p in (SCR, STATE):
    shutil.rmtree(p, ignore_errors=True)
ART.parent.mkdir(parents=True, exist_ok=True)
STATE.mkdir(parents=True, exist_ok=True)
SRC_BYTES = (ROOT / "armenia" / "yerevan.html").read_bytes()
ART.write_bytes(SRC_BYTES)
(SCR / "probe.txt").write_text("probe", encoding="utf-8")
(SCR / "credentials.json").write_text("{}", encoding="utf-8")
(SCR / "server.key").write_text("x", encoding="utf-8")

P1 = free_port()
P2 = free_port(skip=(P1,))
PC = free_port(skip=(P1, P2))
certs_srv = socketserver.ThreadingTCPServer(("127.0.0.1", PC), CertsH)
threading.Thread(target=certs_srv.serve_forever, daemon=True).start()

BASE_ENV = {k: v for k, v in os.environ.items() if not k.startswith("EDITOR_")}
BASE_ENV.update(PHOTO_EDITOR_NO_WORKER="1", QUEUE_TAB_READONLY="1", PYTHONIOENCODING="utf-8", EDITOR_REMOTE_STATE=str(STATE))
BASE_ENV.pop("SPARE_PORT", None)
BASE_ENV.pop("PYTHONPATH", None)
ENV1 = dict(BASE_ENV, PHOTO_EDITOR_PORT=str(P1), EDITOR_REMOTE="1", EDITOR_LISTEN="127.0.0.2", EDITOR_REMOTE_HOSTS="127.0.0.2,editor.test")
ENV2 = dict(BASE_ENV, PHOTO_EDITOR_PORT=str(P2), EDITOR_REMOTE="1", EDITOR_REMOTE_PORT=str(P2), EDITOR_LISTEN="127.0.0.2",
            EDITOR_REMOTE_HOSTS="127.0.0.2,editor.test", EDITOR_CF_TEAM="zz-test", EDITOR_CF_AUD=AUD + ",aud-other",
            EDITOR_CF_EMAILS=EMAIL, EDITOR_CF_CERTS_URL="http://127.0.0.1:%d/certs" % PC, EDITOR_SESSION_DAYS="2")
logs = []


def spawn(env, port, name):
    log = open(SCR / (name + ".log"), "wb")
    logs.append(log)
    p = subprocess.Popen([sys.executable, "-u", str(ROOT / "tools" / "photo_editor.py")], cwd=str(ROOT), env=env,
                         stdout=log, stderr=subprocess.STDOUT, creationflags=0x08000000 if sys.platform == "win32" else 0)
    t0 = time.time()
    while time.time() - t0 < 120:
        try:
            if req(port, "GET", "/api/build")[0] == 200:
                return p
        except OSError:
            time.sleep(0.5)
    raise SystemExit(name + " did not start")


s1 = spawn(ENV1, P1, "s1")
s2 = spawn(ENV2, P2, "s2")
print("spares: S1 :%d (remote settings for :5003 only), S2 :%d (remote on, +127.0.0.2), certs :%d" % (P1, P2, PC), flush=True)
KEYFILE = ROOT / ".tmp" / "photo_editor" / "editor_key.js"
KEY = (re.search(r'"([0-9a-f]{32,})"', KEYFILE.read_text(encoding="utf-8")) or [None, ""])[1] if KEYFILE.is_file() else ""


def g(path, port=None, **k):
    return req(port or P1, "GET", path, **k)


try:
    # ================================================================ R1 deny
    deny = ["/site/.env", "/site/.ENV", "/site/.env.", "/site/%2Eenv", "/site/.env::$DATA", "/site/.git/config",
            "/site/Drafts/.git/HEAD", "/site/.claude/settings.local.json", "/site/.tmp/kevin_todo.json",
            "/site/.tmp/away_queue.md", "/site/.tmp/away/browser_lock.md", "/site/.tmp/photo_editor/editor_key.js",
            "/site/.tmp/redline/_comments/armenia__yerevan.json", "/site/.tmp/qa/remote/credentials.json",
            "/site/.tmp/qa/remote/server.key", "/site/.tmp/qa_remote_state/store.json", "/site/.tmp/editor_remote/store.json",
            "/site/.tmp/alt_text_cache.json", "/site/.TMP/Kevin_Todo.json", "/site/.tmp/./kevin_todo.json",
            "/site/tools/../.env", "/site/%2e%2e/%2e%2e/Windows/win.ini", "/site/..%2f.env",
            "/editor/.env", "/editor/../.env", "/editor/tools/photo_editor.py", "/editor/tools/editor_remote.py",
            "/editor/Images/web/flags/am.png", "/editor/%2e%2e/.env", "/Images/../.env", "/Images/..%2f.env"]
    for f in ("token.json", "credentials.json"):
        if (ROOT / f).is_file():
            deny.append("/site/" + f)
    linked_all = set()
    try:
        for it in json.loads((ROOT / ".tmp" / "kevin_todo.json").read_text(encoding="utf-8-sig")).get("items", []):
            for d in (it.get("links"), it.get("shots")):
                for v in (d.values() if isinstance(d, dict) else ()):
                    if isinstance(v, str):
                        linked_all.add(v.lower())
    except (OSError, ValueError):
        pass
    for f in [f for f in sorted((ROOT / ".tmp").glob("*.md")) if (".tmp/" + f.name).lower() not in linked_all][:3]:
        deny.append("/site/.tmp/" + quote(f.name))
    got = {p: g(p)[0] for p in deny}
    ok("R1 secrets, stores, notes, keys and the login store are refused under /site/, /editor/ and /Images/ (%d paths)" % len(deny),
       all(s in (400, 403, 404) for s in got.values()), {p: s for p, s in got.items() if s not in (400, 403, 404)})

    # ================================================================ R2 allow
    first = lambda pat: next(iter(sorted(ROOT.glob(pat))), None)
    linked = None
    try:
        for it in json.loads((ROOT / ".tmp" / "kevin_todo.json").read_text(encoding="utf-8-sig")).get("items", []):
            for v in (it.get("links") or {}).values():
                if isinstance(v, str) and v.startswith(".tmp/") and not v.startswith((".tmp/previews/", ".tmp/review_hub/")) \
                        and (ROOT / v).is_file():
                    linked = v
                    break
            if linked:
                break
    except (OSError, ValueError):
        pass
    rnd = next((f for f in sorted((ROOT / ".tmp" / "redline").glob("*/**/*.html")) if not f.relative_to(ROOT / ".tmp" / "redline").parts[0].startswith("_")), None)
    allow = ["/site/editor.html", "/site/styles.css", "/site/artifact.css", "/site/fonts.css", "/site/armenia/yerevan.html",
             "/site/Images/web/flags/am.png", "/site/.tmp/qa/remote/probe.txt", "/site/" + REL]
    for p in (first("Drafts/Upcoming/**/*.html"), first("Drafts/.Archive/**/*.html"), first(".tmp/previews/*.png"),
              first(".tmp/screenshots/*.png"), first(".tmp/review_hub/shots/*.png"), rnd,
              ROOT / ".tmp/folder-check.txt" if (ROOT / ".tmp/folder-check.txt").is_file() else None,
              ROOT / linked if linked else None):
        if p:
            allow.append("/site/" + p.relative_to(ROOT).as_posix())
    got = {p: g(quote(p))[0] for p in allow}
    ok("R2 /site/ still serves the editor, CSS, flags, articles, drafts, folder check, previews, screenshots, Queue shots, "
       "a round's files%s and the scratch (%d paths)" % (", a Queue-linked report" if linked else "", len(allow)),
       all(s == 200 for s in got.values()), {p: s for p, s in got.items() if s != 200})

    # ================================================================ R3 /editor/
    s, h, b = g("/editor")
    ok("R3 /editor redirects to /editor/", s in (301, 302, 308) and h.get("location", "").endswith("/editor/"), [s, h.get("location")])
    s, h, b = g("/editor/")
    ok("R3 /editor/ is editor.html, not cached stale, and marks itself served", s == 200 and b"__SERVED_EDITOR" in b
       and b == (ROOT / "editor.html").read_bytes() and "no-cache" in h.get("cache-control", ""), [s, h.get("cache-control")])
    font = first("fonts/*.woff2")
    sib = ["/editor/fonts.css", "/editor/launch.js", "/editor/social.js", "/editor/queue.js", "/editor/review.js",
           "/editor/Images/web/icons/getawayguide-editor.ico", "/editor/Images/web/icons/editor-192.png"]
    if font:
        sib.append("/editor/fonts/" + font.name)
    if (ROOT / "assets/avatars/avatars.js").is_file():
        sib.append("/editor/assets/avatars/avatars.js")
    got = {p: g(p)[0] for p in sib}
    ok("R3 its sibling files load from /editor/ (%d)" % len(sib), all(s == 200 for s in got.values()), got)
    ok("R3 a script under /editor/ is the file on disk", g("/editor/review.js")[2] == (ROOT / "review.js").read_bytes())

    # ================================================================ R4 /api/fs
    J = {"Content-Type": "application/json"}
    s, h, b = g("/api/fs/stat?rel=tools")
    ok("R4 stat: a folder", s == 200 and json.loads(b).get("kind") == "directory", b[:120])
    s, h, b = g("/api/fs/stat?rel=" + quote(REL))
    ok("R4 stat: a file", s == 200 and json.loads(b).get("kind") == "file", b[:120])
    kinds = {p: json.loads(g("/api/fs/stat?rel=" + quote(p))[2]).get("kind") for p in (".env", ".git", ".tmp/kevin_todo.json", "../Windows")}
    ok("R4 stat: denied and outside paths read as missing", all(v is None for v in kinds.values()), kinds)
    s, h, b = g("/api/fs/read?rel=" + quote(REL))
    ok("R4 read: the exact bytes and their sha", s == 200 and b == SRC_BYTES and h.get("x-fs-sha") == hashlib.sha256(SRC_BYTES).hexdigest(), [s, len(b)])
    got = {p: g("/api/fs/read?rel=" + quote(p))[0] for p in (".env", ".git/config", ".tmp/kevin_todo.json", "../x", "tools")}
    ok("R4 read: secrets, stores, outside and folders are 404", all(v == 404 for v in got.values()), got)
    sha = hashlib.sha256(SRC_BYTES).hexdigest()
    new = SRC_BYTES.replace(b"</title>", b" ZZW</title>", 1)
    s, h, b = req(P1, "POST", "/api/fs/write?rel=" + quote(REL), {"X-Fs-Base": sha, "Content-Type": "application/octet-stream"}, new)
    ok("R4 write: lands byte for byte with the right base", s == 200 and ART.read_bytes() == new and json.loads(b).get("sha") == hashlib.sha256(new).hexdigest(), [s, b[:160]])
    s, h, b = req(P1, "POST", "/api/fs/write?rel=" + quote(REL), {"X-Fs-Base": sha, "Content-Type": "application/octet-stream"}, SRC_BYTES)
    ok("R4 write: a stale base is refused (409) and nothing is written", s == 409 and ART.read_bytes() == new, [s, b[:160]])
    ART.write_bytes(SRC_BYTES)
    refused = {}
    for p in ("tools/zz.html", "editor.html", "armenia/zz-new-page.html", ".env", ".tmp/kevin_todo.json", ".tmp/zz.html",
              "../zz.html", "Images/zz.html", "styles.css", ".git/zz.html", "tools/photo_editor.py"):
        refused[p] = req(P1, "POST", "/api/fs/write?rel=" + quote(p), {"Content-Type": "application/octet-stream"}, b"x")[0]
    ok("R4 write: only articles, clash copies, the folder check and the scratch (11 others refused)",
       all(v in (403, 404) for v in refused.values()) and not (ROOT / "armenia/zz-new-page.html").exists() and not (ROOT / "tools/zz.html").exists(), refused)
    s, h, b = req(P1, "POST", "/api/fs/write?rel=" + quote(CLASH.relative_to(ROOT).as_posix()), {"Content-Type": "application/octet-stream"}, b"<p>clash</p>")
    ok("R4 write: a clash copy is made in .tmp/editor_conflicts", s == 200 and CLASH.read_bytes() == b"<p>clash</p>", [s, b[:120]])
    CLASH.unlink(missing_ok=True)
    s, h, b = req(P1, "POST", "/api/fs/write?rel=" + quote(REL), {"Origin": "null", "Content-Type": "application/octet-stream"}, b"x")
    ok("R4 write from Origin null without the key is refused", s == 403 and ART.read_bytes() == SRC_BYTES, s)

    # ================================================================ R5 remote OFF (S1)
    good = ["127.0.0.1:%d" % P1, "localhost:%d" % P1, "127.0.0.1:5003", "localhost", "[::1]:%d" % P1]
    gg = {x: g("/api/build", host=x)[0] for x in good}
    ok("R5 off: 127.0.0.1 / localhost / [::1] on any port pass (a page that names :5003 reaches a test copy)", all(v == 200 for v in gg.values()), gg)
    bad = {x: g("/api/build", host=x)[0] for x in ("evil.example", "editor.test", "127.0.0.2:%d" % P1, "100.101.102.103:%d" % P1,
                                                   "127.0.0.1.evil.example", "kevins-pc.tail1234.ts.net")}
    ok("R5 off: a foreign Host, editor.test and a Tailscale address are refused (403)", all(v == 403 for v in bad.values()), bad)
    prox = {k: g("/api/build", headers={k: v})[0] for k, v in (("X-Forwarded-For", "203.0.113.9"), ("Cf-Connecting-Ip", "203.0.113.9"),
                                                               ("Cf-Access-Jwt-Assertion", token(K1)), ("Tailscale-User-Login", "kevin@zz.test"),
                                                               ("Forwarded", "for=203.0.113.9"), ("X-Real-Ip", "203.0.113.9"))}
    ok("R5 off: a request through a proxy (Cf-*, X-Forwarded-For, Forwarded, Tailscale-User-Login) is refused, even with a valid Access token",
       all(v == 403 for v in prox.values()), prox)
    s, h, b = g("/api/build", headers={"Cf-Connecting-Ip": "203.0.113.9"})
    ok("R5 off: ...and it says remote access is off", json.loads(b).get("error") == "remote access is off", b[:120])
    try:
        socket.create_connection(("127.0.0.2", P1), timeout=3).close()
        listening = True
    except OSError:
        listening = False
    ok("R5 off: EDITOR_LISTEN is ignored, nothing listens on 127.0.0.2", not listening)
    MB = json.dumps({"base": "a\nb\nc\n", "mine": "a\nB\nc\n", "theirs": "a\nb\nC\n"})
    o = {}
    for name, hd in (("null", {"Origin": "null"}), ("null+key", {"Origin": "null", "X-Editor-Key": KEY}), ("none", {}),
                     ("5004", {"Origin": "http://127.0.0.1:5004"}), ("self", {"Origin": "http://127.0.0.1:%d" % P1}),
                     ("evil", {"Origin": "https://evil.example"}), ("editor.test", {"Origin": "https://editor.test"})):
        o[name] = req(P1, "POST", "/api/merge3", dict(J, **hd), MB)[0]
    ok("R5 off: writes: null 403, null+key 200, no Origin 200, the suite's origins 200, foreign 403",
       o == {"null": 403, "null+key": 200, "none": 200, "5004": 200, "self": 200, "evil": 403, "editor.test": 403}, o)
    s1_log = (SCR / "s1.log").read_text(encoding="utf-8", errors="replace")
    ok("R5 off: the server printed no login link", "/_remote/login" not in s1_log and "editor remote" not in s1_log, s1_log[-300:])

    # ================================================================ R6 remote ON (S2)
    s2_log = (SCR / "s2.log").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"/_remote/login\?code=([A-Za-z0-9_-]+)", (STATE / "login.txt").read_text(encoding="utf-8") if (STATE / "login.txt").is_file() else "")
    ok("R6 on: the start printed a login link and kept it in the state folder", m and "/_remote/login?code=" in s2_log and "also listening on 127.0.0.2" in s2_log, s2_log[-400:])
    CODE0 = m.group(1) if m else ""
    R2H = "127.0.0.2:%d" % P2
    ok("R6 on: this machine (127.0.0.1) needs no sign-in", req(P2, "GET", "/api/build")[0] == 200 and req(P2, "GET", "/editor/")[0] == 200)
    s, h, b = req(P2, "GET", "/editor/", {"Accept": "text/html"}, addr="127.0.0.2")
    ok("R6 on: /editor/ from 127.0.0.2 is the sign-in page (401, not stored)", s == 401 and b"python tools/editor_remote.py link" in b and "no-store" in h.get("cache-control", ""), [s, b[:120]])
    unauth = {p: req(P2, m_, p, J if m_ == "POST" else {}, MB if m_ == "POST" else None, addr="127.0.0.2")[0]
              for m_, p in (("GET", "/api/build"), ("GET", "/site/editor.html"), ("GET", "/api/fs/read?rel=" + quote(REL)),
                            ("GET", "/api/todo"), ("POST", "/api/merge3"), ("GET", "/thumb?p=x"), ("GET", "/editor/review.js"))}
    ok("R6 on: every other route from 127.0.0.2 is 401 before sign-in", all(v == 401 for v in unauth.values()), unauth)
    ok("R6 on: remote by address too (a 127.0.0.2 source with a loopback Host)", req(P2, "GET", "/api/build", src="127.0.0.2")[0] == 401)
    ok("R6 on: remote by Host (a tunnel that keeps the public name) is 401", req(P2, "GET", "/api/build", host="editor.test")[0] == 401)
    ok("R6 on: remote by proxy header (a tunnel that rewrites Host to 127.0.0.1) is 401",
       req(P2, "GET", "/api/build", {"Cf-Connecting-Ip": "203.0.113.9"})[0] == 401 and req(P2, "GET", "/api/build", {"Tailscale-User-Login": "x@y"})[0] == 401)
    ok("R6 on: a Host not on the list is 403", req(P2, "GET", "/api/build", host="evil.example", addr="127.0.0.2")[0] == 403)
    s, h, b = req(P2, "GET", "/_remote/login?code=" + "x" * 43, addr="127.0.0.2")
    ok("R6 on: a wrong code is refused", s == 403 and "set-cookie" not in h, s)
    s, h, b = req(P2, "GET", "/_remote/login?code=" + CODE0, addr="127.0.0.2")
    ck = h.get("set-cookie", "")
    COOKIE = (re.search(r"ge_remote=([^;]+)", ck) or [None, ""])[1]
    ok("R6 on: the login link signs in: 303 to /editor/, HttpOnly SameSite=Lax cookie on /",
       s == 303 and h.get("location", "").endswith("/editor/") and COOKIE and "httponly" in ck.lower() and "samesite=lax" in ck.lower()
       and "path=/" in ck.lower() and "max-age=172800" in ck.lower(), [s, ck])
    s, h, b = req(P2, "GET", "/_remote/login?code=" + CODE0, addr="127.0.0.2")
    ok("R6 on: the same link a second time is refused", s == 403 and "set-cookie" not in h, s)
    C = {"Cookie": "ge_remote=" + COOKIE}
    ok("R6 on: with the cookie /editor/ and the API answer", req(P2, "GET", "/editor/", C, addr="127.0.0.2")[0] == 200
       and req(P2, "GET", "/api/build", C, addr="127.0.0.2")[0] == 200 and req(P2, "GET", "/api/fs/read?rel=" + quote(REL), C, addr="127.0.0.2")[2] == SRC_BYTES)
    s_root, h_root, _ = req(P2, "GET", "/", C, addr="127.0.0.2")
    s_br, h_br, _ = req(P2, "GET", "/browser?review=armenia%2Fyerevan.html", C, addr="127.0.0.2")
    s_lo, h_lo, _ = req(P2, "GET", "/")
    ok("R6 on: another device's / and /browser land on /editor/ (query kept); this machine's / still goes to /browser",
       s_root in (301, 302) and h_root.get("location", "").endswith("/editor/") and s_br in (301, 302)
       and h_br.get("location", "").endswith("/editor/?review=armenia%2Fyerevan.html") and h_lo.get("location", "").endswith("/browser"),
       [s_root, h_root.get("location"), s_br, h_br.get("location"), h_lo.get("location")])
    got = {p: req(P2, "GET", p, C, addr="127.0.0.2")[0] for p in ("/site/.env", "/site/.tmp/kevin_todo.json", "/site/.tmp/qa_remote_state/store.json", "/site/.git/config")}
    ok("R6 on: signed in, the deny list still holds", all(v == 404 for v in got.values()), got)
    o = {}
    for name, hd in (("self", {"Origin": "http://" + R2H}), ("none", {}), ("null", {"Origin": "null"}), ("null+key", {"Origin": "null", "X-Editor-Key": KEY}),
                     ("127.0.0.1", {"Origin": "http://127.0.0.1:%d" % P2}), ("5004", {"Origin": "http://127.0.0.1:5004"}), ("evil", {"Origin": "https://evil.example"})):
        o[name] = req(P2, "POST", "/api/merge3", dict(J, **dict(C, **hd)), MB, addr="127.0.0.2")[0]
    ok("R6 on: signed in, a write passes from its own origin (or none) and is refused from null (even with the key), 127.0.0.1 and foreign",
       o == {"self": 200, "none": 200, "null": 403, "null+key": 403, "127.0.0.1": 403, "5004": 403, "evil": 403}, o)
    env_cli = dict(ENV2)
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "editor_remote.py"), "link"], env=env_cli, capture_output=True, text=True, encoding="utf-8", timeout=60)
    m = re.search(r"http://127\.0\.0\.2:%d/_remote/login\?code=([A-Za-z0-9_-]+)" % P2, r.stdout)
    ok("R6 on: `editor_remote.py link` prints a link for each address", m and "https://editor.test/_remote/login?code=" in r.stdout, r.stdout + r.stderr)
    s, h, b = req(P2, "GET", "/_remote/login?code=" + (m.group(1) if m else "x"), addr="127.0.0.2")
    C2 = {"Cookie": "ge_remote=" + ((re.search(r"ge_remote=([^;]+)", h.get("set-cookie", "")) or [None, ""])[1])}
    ok("R6 on: ...and that link signs a second device in", s == 303 and req(P2, "GET", "/api/build", C2, addr="127.0.0.2")[0] == 200, s)
    sys.path.insert(0, str(ROOT / "tools"))
    os.environ["EDITOR_REMOTE_STATE"] = str(STATE)
    import editor_remote as er
    old = er.mint_code(minutes=-1)
    ok("R6 on: an expired code is refused", req(P2, "GET", "/_remote/login?code=" + old, addr="127.0.0.2")[0] == 403)
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "editor_remote.py"), "sessions"], env=env_cli, capture_output=True, text=True, encoding="utf-8", timeout=60)
    ok("R6 on: `sessions` lists the two devices", len([l for l in r.stdout.splitlines() if "signed in" in l]) == 2, r.stdout)
    s, h, b = req(P2, "GET", "/_remote/logout", C2, addr="127.0.0.2")
    ok("R6 on: logout ends that device's session", s == 200 and req(P2, "GET", "/api/build", C2, addr="127.0.0.2")[0] == 401
       and req(P2, "GET", "/api/build", C, addr="127.0.0.2")[0] == 200, s)
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "editor_remote.py"), "revoke", "all"], env=env_cli, capture_output=True, text=True, encoding="utf-8", timeout=60)
    ok("R6 on: `revoke all` signs every device out", "signed out 1" in r.stdout and req(P2, "GET", "/api/build", C, addr="127.0.0.2")[0] == 401, r.stdout)
    store = (STATE / "store.json").read_text(encoding="utf-8")
    ok("R6 on: the store keeps only hashes (no code or cookie in it)", CODE0 not in store and COOKIE not in store)

    # ================================================================ R7 Cloudflare Access (S2)
    def cf(tok, how="header", extra=None):
        hd = {"Cf-Access-Jwt-Assertion": tok} if how == "header" else {"Cookie": "CF_Authorization=" + tok}
        hd["Cf-Connecting-Ip"] = "203.0.113.9"            # cloudflared connects from 127.0.0.1 with the public Host
        hd.update(extra or {})
        return req(P2, "GET", "/api/build", hd, host="editor.test")[0]
    now = int(time.time())
    res = {"valid header": cf(token(K1)), "valid cookie": cf(token(K1), "cookie"), "2nd aud of the list": cf(token(K1, aud="aud-other")),
           "aud as a string": cf(token(K1, aud=AUD))}
    ok("R7 a valid Access token passes (header or CF_Authorization cookie; either AUD)", all(v == 200 for v in res.values()), res)
    res = {"wrong aud": cf(token(K1, aud=["nope"])), "wrong iss": cf(token(K1, iss="https://other.cloudflareaccess.com")),
           "other email": cf(token(K1, email="someone@else.test")), "expired": cf(token(K1, exp=now - 600)),
           "not yet valid": cf(token(K1, nbf=now + 600)), "alg none": cf(token(None, alg="none")), "HS256": cf(token(None, alg="HS256")),
           "forged (K2 signs as k1)": cf(token(K2, kid="k1")), "unknown kid": cf(token(K2, kid="k9")), "garbage": cf("a.b.c"),
           "no token": req(P2, "GET", "/api/build", {"Cf-Connecting-Ip": "203.0.113.9"}, host="editor.test")[0]}
    ok("R7 refused: wrong aud / iss / email, expired, not yet valid, alg none, HS256, a forged signature, an unknown key, garbage, none",
       all(v == 401 for v in res.values()), res)
    hits = CERTS["hits"]
    CERTS["doc"] = {"keys": [jwk(K1, "k1"), jwk(K2, "k2")]}
    time.sleep(31)                                  # an unknown kid refetches at most twice a minute
    res = cf(token(K2, kid="k2"))
    ok("R7 a rotated key is fetched once and its token passes", res == 200 and CERTS["hits"] == hits + 1, [res, CERTS["hits"] - hits])
    ok("R7 the next token signed with the new key needs no fetch", cf(token(K2, kid="k2")) == 200 and CERTS["hits"] == hits + 1)
    ok("R7 Access never lets a write in from a foreign origin", req(P2, "POST", "/api/merge3", dict(J, **{"Cf-Access-Jwt-Assertion": token(K1), "Cf-Connecting-Ip": "1.2.3.4", "Origin": "https://evil.example"}), MB, host="editor.test")[0] == 403
       and req(P2, "POST", "/api/merge3", dict(J, **{"Cf-Access-Jwt-Assertion": token(K1), "Cf-Connecting-Ip": "1.2.3.4", "Origin": "https://editor.test"}), MB, host="editor.test")[0] == 200)

    # ================================================================ R8 + R9 browser
    if os.environ.get("REMOTE_NO_BROWSER") != "1":
        from playwright.sync_api import sync_playwright
        # a photo the Insert can be stubbed with, and the library root to open it from
        st = json.loads(g("/api/state")[2])
        root_i = next((i for i, s_ in enumerate(st.get("sources", [])) if s_.get("label", "").startswith("Images/")), None)
        photo_rel = None
        for f in sorted((ROOT / "Images" / "Armenia").rglob("*.jpg")):
            photo_rel = f.relative_to(ROOT).as_posix()
            break
        FRAME = '<!doctype html><title>stub</title><body style="background:#123">stub suite server</body>'

        def boot(pg, url, origin):
            pg.goto(url, wait_until="domcontentloaded", timeout=120000)
            pg.wait_for_function("document.readyState === 'complete' && typeof window.loadFile === 'function' && !!window.review && !!folderHandle", timeout=60000)
            pg.wait_for_timeout(1200)

        def open_article(pg):
            pg.evaluate("rel => window.__apOpen(rel)", REL)
            pg.wait_for_function("() => document.getElementById('file-name').textContent === 'zz-remote-page.html' && document.querySelectorAll('#editor p').length > 10", timeout=60000)
            pg.wait_for_timeout(2500)

        def type_at_end(pg, idx, words):
            pg.evaluate("""i => { const ps = [...document.querySelectorAll('#editor p')].filter(p => p.textContent.trim().length > 80);
              const p = ps[i]; p.scrollIntoView({ block: 'center' }); const r = document.createRange(); r.selectNodeContents(p); r.collapse(false);
              document.getElementById('editor').focus(); getSelection().removeAllRanges(); getSelection().addRange(r); }""", idx)
            pg.keyboard.type(words)
            pg.wait_for_timeout(300)

        def save_wait(pg):
            """save, and return the status text the moment it said Saved: the editor clears "Saved" 2.5 s later, and a
            busy machine read it after that ('' in the 2026-12-01 drafts run of R8, the save itself fine)"""
            pg.keyboard.press("Control+s")
            pg.wait_for_function("() => /Saved/.test(document.getElementById('save-status').textContent) || !!document.getElementById('disk-clash-modal')", timeout=60000)
            seen = pg.evaluate("document.getElementById('save-status').textContent")
            pg.wait_for_timeout(800)
            return seen

        with sync_playwright() as p:
            b = p.chromium.launch(args=["--use-gl=swiftshader"])
            # ------------------------------------------------ R8 local http
            ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
            ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
            pg = ctx.new_page()
            errs, reqs, posts = [], [], []
            pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
            pg.on("dialog", lambda d: d.dismiss())
            pg.on("request", lambda r: reqs.append(r.url))
            pg.on("response", lambda r: posts.append((r.status, r.request.method, urlparse(r.url).path)) if r.request.method == "POST" else None)
            ORIGIN = "http://127.0.0.1:%d" % P1
            pg.route(re.compile(r"^http://127\.0\.0\.1:(5002|5004|5009)/.*"), lambda r: r.fulfill(status=200, body=FRAME, headers={"Content-Type": "text/html", "Access-Control-Allow-Origin": "*"}))
            pg.route("**/api/import", lambda r: r.fulfill(json={"ok": True, "src": photo_rel or "Images/x.jpg", "w": 1200, "h": 800}))
            pg.route("**/api/caption", lambda r: r.fulfill(json={"ok": True, "caption": "", "model": "test"}))
            pg.route("**/api/alt_text", lambda r: r.fulfill(json={"ok": True, "alt": "A test alt text"}))
            pg.route("**/api/pipeline/queue", lambda r: r.fulfill(json={"ok": True, "queued": False}))
            pg.route("**/api/editor/open", lambda r: r.fulfill(json={"ok": True}))
            boot(pg, ORIGIN + "/editor/", ORIGIN)
            st_ = pg.evaluate("""() => ({ served: window.__SERVED_EDITOR, api: window.__SUITE_API, q: window.QUEUE_API, s: window.SOCIAL_API, l: window.LAUNCH_API,
              server: !!(folderHandle && folderHandle.__server), unsupported: getComputedStyle(document.getElementById('unsupported')).display,
              secure: window.isSecureContext, fonts: document.fonts.check('16px "Hanken Grotesk"') })""")
            ok("R8 /editor/ boots on its own origin: API, Queue/Social/Launch API, the server folder, no 'unsupported' banner",
               st_["served"] and st_["api"] == ORIGIN and st_["q"] == ORIGIN and st_["s"] == ORIGIN and st_["l"] == ORIGIN and st_["server"]
               and st_["unsupported"] == "none" and st_["secure"], st_)
            open_article(pg)
            info = pg.evaluate("""() => ({ rel: fileHandle && fileHandle.__rel, imgs: [...document.querySelectorAll('#editor img')].map(i => i.src).slice(0, 40),
              loaded: [...document.querySelectorAll('#editor img')].filter(i => i.complete && i.naturalWidth > 0).length })""")
            ok("R8 the Articles panel opens the page through the server folder; photos come from this origin's /site/",
               info["rel"] == REL and info["imgs"] and all(u.startswith(ORIGIN + "/site/Images/") or u.startswith("data:") for u in info["imgs"]) and info["loaded"] > 0,
               {"rel": info["rel"], "n": len(info["imgs"]), "loaded": info["loaded"], "bad": [u for u in info["imgs"] if not u.startswith(ORIGIN)][:3]})
            # a hand-written page changes on its first save from the editor (Yerevan: one span's letter-spacing; memory
            # project_suite_stress_1106), from file:// the same: one save first, so the typed save is measured alone
            pg.evaluate("() => setDirty(true)")
            save_wait(pg)
            before = ART.read_bytes()
            type_at_end(pg, 3, " REMOTEWORD")
            saved_txt = save_wait(pg)
            after = ART.read_bytes()
            import difflib
            dl = [l for l in difflib.unified_diff(before.decode("utf-8").splitlines(), after.decode("utf-8").splitlines(), lineterm="", n=0)
                  if l[:1] in "+-" and not l.startswith(("+++", "---"))]
            DATE = re.compile(r"\d{4}-\d{2}-\d{2}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2}, \d{4}")
            minus = sorted(DATE.sub("<D>", l[1:]) for l in dl if l[0] == "-" and "REMOTEWORD" not in l)
            plus = sorted(DATE.sub("<D>", l[1:]) for l in dl if l[0] == "+" and "REMOTEWORD" not in l)
            word = [l for l in dl if "REMOTEWORD" in l]
            edited = [l for l in dl if l[0] == "-" and DATE.sub("<D>", l[1:]) not in plus]          # the typed paragraph's old line
            ok("R8 typed and saved through the server: only the typed line and the 'last updated' dates changed, line endings kept",
               b"REMOTEWORD" in after and len(word) == 1 and len(edited) == 1 and len(plus) == len(minus) - 1 and (b"\r\n" in before) == (b"\r\n" in after) and "Saved" in saved_txt,
               {"changed": len(dl), "other": [l[:140] for l in dl if "REMOTEWORD" not in l and DATE.sub("<D>", l[1:]) not in (plus if l[0] == "-" else minus)], "status": saved_txt})
            # an outside change to another paragraph, then an edit: the save merges through /api/merge3
            t = ART.read_bytes().decode("utf-8")
            i = t.rfind("</p>")                        # the last paragraph of the page, far from the two edited ones
            t = t[:i] + " OUTSIDEWORD" + t[i:]
            ART.write_bytes(t.encode("utf-8"))
            type_at_end(pg, 6, " EDITORWORD")
            save_wait(pg)
            disk = ART.read_bytes()
            ok("R8 an outside change and an edit are merged into the file (Saved and merged)",
               b"OUTSIDEWORD" in disk and b"EDITORWORD" in disk and b"REMOTEWORD" in disk and not pg.evaluate("!!document.getElementById('disk-clash-modal')")
               and "merged" in pg.evaluate("(document.getElementById('notice-disk') || {}).textContent || ''"),
               pg.evaluate("(document.getElementById('notice-disk') || {}).textContent || ''"))
            # a photo: the crop dialog from the library, Insert (the import is answered here), save
            if root_i is not None and photo_rel:
                lib_path = photo_rel[len("Images/"):]
                pg.evaluate("([ph]) => window.openCropForPhoto(ph, { where: 'end', el: null })", [{"root": root_i, "path": lib_path, "name": lib_path.split("/")[-1]}])
                pg.wait_for_selector("#crop-backdrop.open", timeout=60000)
                pg.wait_for_timeout(1500)
                pg.evaluate("() => { const c = document.getElementById('crop-country'); if (!c.value) c.value = 'Armenia'; }")
                pg.click("#crop-go")
                pg.wait_for_function("p => [...document.querySelectorAll('#editor img')].some(i => (i.getAttribute('data-path') || '').endsWith(p))", arg=photo_rel.replace(" ", "%20"), timeout=60000)
                pg.wait_for_timeout(1500)
                save_wait(pg)
                want = "../../../../" + photo_rel.replace(" ", "%20")
                ok("R8 a photo inserted from the library is saved with the path for the page's depth",
                   want.encode() in ART.read_bytes(), [want, re.findall(r'src="[^"]*%s[^"]*"' % re.escape(photo_rel.split("/")[-1].replace(" ", "%20")), ART.read_text(encoding="utf-8"))[:2]])
            else:
                ok("R8 a photo inserted from the library (no Images/ source or photo found)", False, [root_i, photo_rel])
            # a comment on a selection, posted to the store
            pg.evaluate("""() => { const p = [...document.querySelectorAll('#editor p')].filter(p => p.textContent.trim().length > 80)[2]; p.scrollIntoView({ block: 'center' });
              const t = document.createTreeWalker(p, NodeFilter.SHOW_TEXT).nextNode(); const r = document.createRange(); r.setStart(t, 0); r.setEnd(t, Math.min(14, t.data.length));
              document.getElementById('editor').focus(); getSelection().removeAllRanges(); getSelection().addRange(r); }""")
            pg.wait_for_timeout(300)
            pg.keyboard.press("Control+Alt+m")
            pg.wait_for_selector(".rv-cm.draft textarea", timeout=15000)
            pg.fill(".rv-cm.draft textarea", "zz remote test comment")
            pg.keyboard.press("Enter")
            t0 = time.time()
            while time.time() - t0 < 20 and not (COMMENT_STORE.is_file() and "zz remote test comment" in COMMENT_STORE.read_text(encoding="utf-8")):
                pg.wait_for_timeout(500)
            ok("R8 a comment posts to the comment store from /editor/", COMMENT_STORE.is_file() and "zz remote test comment" in COMMENT_STORE.read_text(encoding="utf-8"),
               [x for x in posts if "comments" in x[2]])
            # the other tabs
            views = {}
            for v in ("queue", "social", "library", "heroes", "maps", "editor"):      # (not Launch: showing it runs checks)
                pg.evaluate("v => window.showView(v)", v)
                pg.wait_for_timeout(2500)
                views[v] = pg.evaluate("v => { const id = {editor: 'app-editor'}[v] || 'app-' + v; const e = document.getElementById(id); return !!e && !e.hidden && e.offsetHeight > 50 && (e.innerText || '').trim().length + e.querySelectorAll('iframe,img,canvas').length > 0; }", v)
            frames = [f.url for f in pg.frames]                  # (Covers navigates its frame by location.replace)
            ok("R8 Queue, Social, Library, Covers and Maps all draw", all(views.values()), views)
            ok("R8 Covers and Maps frame the suite's own servers (5004 / 5002) as from file://",
               any(f.startswith("http://127.0.0.1:5004/") for f in frames) and any(f.startswith("http://127.0.0.1:5002/") for f in frames), frames)
            pg.keyboard.press("Control+Shift+P")
            pg.wait_for_timeout(400)
            ok("R8 the palette opens (Ctrl+Shift+P)", pg.evaluate("() => { const b = document.getElementById('cp-backdrop'); return !!b && !b.hidden; }"))
            pg.keyboard.press("Escape")
            un = pg.evaluate("""o => { window.__articleRel = 'armenia/yerevan.html';
              return [unresolveHref(o + '/greece/athens.html#x'), unresolveHref(o + '/editor/gyumri.html'), unresolveHref(o + '/editor/#republic-square')]; }""", ORIGIN)
            ok("R8 a copied link on this page's origin goes back to relative", un == ["../greece/athens.html#x", "gyumri.html", "#republic-square"], un)
            live = [u for u in reqs if re.match(r"^https?://(127\.0\.0\.1|localhost):5003/", u)]
            ok("R8 not one request went to the live :5003 (everything on the page's own origin)", not live, live[:5])
            ok("R8 no page errors", not errs, errs[:3])
            pg.screenshot(path=str(SCR / "editor-http-1x.png"))
            ctx.close()

            # ------------------------------------------------ R9 remote mode
            ctx = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
            ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); } catch (e) {}")
            pg = ctx.new_page()
            errs, reqs = [], []
            pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
            pg.on("dialog", lambda d: d.dismiss())
            pg.on("request", lambda r: reqs.append(r.url))
            pg.route("**/api/editor/open", lambda r: r.fulfill(json={"ok": True}))
            pg.route("**/api/pipeline/queue", lambda r: r.fulfill(json={"ok": True, "queued": False}))
            RO = "http://" + R2H
            r0 = pg.goto(RO + "/editor/", timeout=120000)
            ok("R9 remote: the editor's address shows the sign-in page first", r0.status == 401 and "Sign in" in pg.text_content("body"), r0.status)
            code = er.mint_code()
            pg.goto(RO + "/_remote/login?code=" + code, wait_until="domcontentloaded", timeout=120000)
            ok("R9 remote: the login link lands on /editor/", pg.url.split("#")[0] == RO + "/editor/", pg.url)
            cks = [c for c in ctx.cookies() if c["name"] == "ge_remote"]
            ok("R9 remote: the cookie is HttpOnly, SameSite=Lax, for 127.0.0.2 only", cks and cks[0]["httpOnly"] and cks[0]["sameSite"] == "Lax" and cks[0]["domain"] == "127.0.0.2", cks)
            pg.wait_for_function("document.readyState === 'complete' && typeof window.loadFile === 'function' && !!window.review && !!folderHandle", timeout=60000)
            pg.wait_for_timeout(1200)
            ART.write_bytes(SRC_BYTES)
            open_article(pg)
            type_at_end(pg, 2, " FROMOTHERDEVICE")
            save_wait(pg)
            ok("R9 remote: an article opens and saves from the other device", b"FROMOTHERDEVICE" in ART.read_bytes(),
               pg.evaluate("document.getElementById('save-status').textContent"))
            offsite = [u for u in reqs if urlparse(u).hostname not in ("127.0.0.2",) and not u.startswith(("data:", "blob:"))]
            ok("R9 remote: every request stayed on 127.0.0.2 (none to 127.0.0.1)", not offsite, offsite[:5])
            ok("R9 remote: no page errors", not errs, errs[:3])
            pg.screenshot(path=str(SCR / "editor-remote-1x.png"))
            ctx.close()

            # ------------------------------------------------ R10 served mode under a prefix (cloud editor v2, spike 1)
            # editor.html counts ANY path ending /editor/ (or /editor/index.html) over http as served; the API prefix
            # comes only from a <meta name="suite-api"> that the cloud staging writes. Served at /getblog/editor/ from
            # a stand-in origin (every other request answered empty), the boot globals are read before anything loads.
            HTML = (ROOT / "editor.html").read_bytes()
            META = b'<meta name="suite-api" content="/blogapi">'
            m_at = HTML.find(b"<meta charset")
            m_end = HTML.find(b">", m_at) + 1
            with_meta = HTML[:m_end] + META + HTML[m_end:]
            CO = "http://getblog.test"

            def boot_globals(path, body):
                c_ = b.new_context()
                p_ = c_.new_page()
                p_.route("**/*", lambda r: r.fulfill(status=200, body=body, headers={"Content-Type": "text/html; charset=utf-8"})
                         if urlparse(r.request.url).path == path else r.fulfill(status=204, body=""))
                p_.goto(CO + path, wait_until="domcontentloaded", timeout=60000)
                g_ = p_.evaluate("""() => ({ served: window.__SERVED_EDITOR, api: window.__SUITE_API, maps: window.__MAPS_ORIGIN,
                  covers: window.__COVERS_ORIGIN, q: window.QUEUE_API, s: window.SOCIAL_API, l: window.LAUNCH_API })""")
                c_.close()
                return g_
            g1 = boot_globals("/getblog/editor/", with_meta)
            ok("R10 /getblog/editor/ with the suite-api meta: served, the API, Queue/Social/Launch under the prefix, Maps and Covers through it",
               m_at >= 0 and g1 == {"served": True, "api": CO + "/blogapi", "maps": CO + "/blogapi/maps", "covers": CO + "/blogapi/covers",
                                    "q": CO + "/blogapi", "s": CO + "/blogapi", "l": CO + "/blogapi"}, g1)
            g2 = boot_globals("/getblog/editor/", HTML)
            ok("R10 /getblog/editor/ without the meta: served on its own origin, Maps and Covers stay on this machine's 5002 / 5004",
               g2 == {"served": True, "api": CO, "maps": "http://127.0.0.1:5002", "covers": "http://127.0.0.1:5004", "q": CO, "s": CO, "l": CO}, g2)
            g3 = boot_globals("/getblog/editor.html", HTML)
            ok("R10 a path that does not end in /editor/ is not served mode (the API stays the local :5003)",
               g3["served"] is False and g3["api"] == "http://127.0.0.1:5003" and g3["maps"] == "http://127.0.0.1:5002", g3)
            b.close()
finally:
    for p_ in (s1, s2):
        try:
            p_.kill()
            p_.wait(10)
        except Exception:
            pass
    certs_srv.shutdown()
    for l in logs:
        l.close()
    shots = [f for f in SCR.glob("*.png")]
    keep = ROOT / ".tmp" / "previews"
    for f in shots:
        try:
            shutil.copyfile(f, keep / ("editor-remote-" + f.name))
        except OSError:
            pass
    COMMENT_STORE.unlink(missing_ok=True)
    CLASH.unlink(missing_ok=True)
    shutil.rmtree(SCR, ignore_errors=True)
    shutil.rmtree(STATE, ignore_errors=True)

bad = [c for c in checks if not c[1]]
print("\n%d/%d passed" % (len(checks) - len(bad), len(checks)))
sys.exit(1 if bad else 0)

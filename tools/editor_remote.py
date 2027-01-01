#!/usr/bin/env python3
"""The editor over http, and (opt-in) from Kevin's other devices (Kevin, 2026-11-30: "it should also mean that the editor
and all photos are online ... from any device"). Imported by tools/photo_editor.py; also a small CLI.

What it adds to the photo server (:5003):
  /editor/            editor.html and its sibling files (fonts.css, fonts/, launch.js, social.js, queue.js, review.js,
                      assets/, the tab icons) as a normal web page from the server's own origin. The page then calls this
                      origin for everything and opens and saves articles through the server (/api/fs/*), so it needs no
                      File System Access (Safari has none; on another computer it would pick that computer's files).
  /api/fs/stat|read|write
                      the server-side folder behind that page: reads follow /site/'s deny list; writes only to an
                      existing article page (.html, not the editor's own pages), the clash copies in
                      .tmp/editor_conflicts/, .tmp/folder-check.txt and the suites' scratch .tmp/qa/; a write names the
                      sha of the text it read (header X-Fs-Base) and is refused with 409 when the file changed since.
  remote mode         OFF by default. On, a request that did not come straight from this machine (a non-loopback
                      address, a Host that is not 127.0.0.1/localhost, or any proxy header: Cloudflare's Cf-*,
                      X-Forwarded-*, Forwarded, Tailscale-*) must carry a valid Cloudflare Access JWT or the login
                      cookie from a one-time link. Off, such a request is refused outright.

Settings (the environment, else the repo's .env; read at start):
  EDITOR_REMOTE=1            turn remote mode on (for the server on port 5003, or EDITOR_REMOTE_PORT)
  EDITOR_REMOTE_HOSTS=a,b    Host names (optionally name:port) the server answers to besides 127.0.0.1/localhost:
                             the Tailscale name or 100.x address, the Cloudflare hostname
  EDITOR_LISTEN=100.x.y.z    also listen on these addresses (same port), e.g. the PC's Tailscale address
  EDITOR_PUBLIC_URL=https://…   the address the login links are printed with (else built from the hosts)
  EDITOR_CF_TEAM=myteam      Cloudflare Access team domain ("myteam" or "myteam.cloudflareaccess.com")
  EDITOR_CF_AUD=<tag>[,tag]  the Access application's Audience (AUD) tag
  EDITOR_CF_EMAILS=a@b,…     optional: only these Access identities
  EDITOR_SESSION_DAYS=30     how long a login cookie lasts
  EDITOR_CF_CERTS_URL=…      (tests) where the Access public keys come from
  EDITOR_REMOTE_STATE=<dir>  (tests) where the login codes and sessions are kept (default .tmp/editor_remote/)

CLI:
  python tools/editor_remote.py link        a one-time login link (15 minutes), printed and kept in .tmp/editor_remote/login.txt
  python tools/editor_remote.py status      the settings as the server will read them
  python tools/editor_remote.py sessions    the signed-in devices
  python tools/editor_remote.py revoke all  sign every device out (or: revoke <first chars of an id>)
  python tools/editor_remote.py check-cf    fetch the Access keys once (is the team domain right?)
Workflow: workflows/editor_remote_access.md.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlparse

ROOT = Path(__file__).resolve().parent.parent
STATE = Path(os.environ.get("EDITOR_REMOTE_STATE") or (ROOT / ".tmp" / "editor_remote"))   # (tests: a scratch folder)
STORE = STATE / "store.json"
LOGIN_TXT = STATE / "login.txt"
CERTS_CACHE = STATE / "cf_certs.json"
LIVE_PORT = 5003
COOKIE = "ge_remote"
LOGIN_PATH = "/_remote/login"
LOGOUT_PATH = "/_remote/logout"
CODE_MINUTES = 15
LOOP_NAMES = ("127.0.0.1", "localhost", "::1")
LOOP_ADDRS = ("127.0.0.1", "::1", "::ffff:127.0.0.1")
# a request that came through a proxy (cloudflared, tailscale serve, any reverse proxy) is remote even when the proxy
# itself connects from 127.0.0.1 with a loopback Host
PROXY_HEADERS = ("HTTP_CF_CONNECTING_IP", "HTTP_CF_RAY", "HTTP_CF_VISITOR", "HTTP_CF_ACCESS_JWT_ASSERTION",
                 "HTTP_CF_IPCOUNTRY", "HTTP_X_FORWARDED_FOR", "HTTP_X_FORWARDED_HOST", "HTTP_X_FORWARDED_PROTO",
                 "HTTP_X_REAL_IP", "HTTP_FORWARDED", "HTTP_TAILSCALE_USER_LOGIN", "HTTP_TAILSCALE_USER_NAME",
                 "HTTP_TAILSCALE_HEADERS_INFO", "HTTP_TAILSCALE_FUNNEL_REQUEST")


# ------------------------------------------------------------------------------------------------ settings
def _dotenv():
    out = {}
    try:
        for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
            m = re.match(r"\s*(?:export\s+)?(EDITOR_[A-Z_]+)\s*=\s*(.*?)\s*$", line)
            if m:
                v = m.group(2)
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                out[m.group(1)] = v
    except OSError:
        pass
    return out


def _split(v):
    return [x.strip() for x in (v or "").split(",") if x.strip()]


class Config:
    def __init__(self, port=None, env=None):
        e = dict(_dotenv())
        e.update({k: v for k, v in (env if env is not None else os.environ).items() if k.startswith("EDITOR_")})
        self.port = int(port or os.environ.get("PHOTO_EDITOR_PORT") or LIVE_PORT)
        try:
            remote_port = int(e.get("EDITOR_REMOTE_PORT") or LIVE_PORT)
        except ValueError:
            remote_port = LIVE_PORT
        # a test copy of the server (another port) never goes remote because the live one is configured to
        self.enabled = e.get("EDITOR_REMOTE", "").strip().lower() in ("1", "true", "yes", "on") and self.port == remote_port
        self.hosts = [h.lower() for h in _split(e.get("EDITOR_REMOTE_HOSTS"))]
        self.listen = _split(e.get("EDITOR_LISTEN"))
        self.public_url = (e.get("EDITOR_PUBLIC_URL") or "").rstrip("/")
        team = (e.get("EDITOR_CF_TEAM") or "").strip().lower()
        team = re.sub(r"^https?://", "", team).strip("/")
        if team and "." not in team:
            team += ".cloudflareaccess.com"
        self.cf_team = team
        self.cf_aud = _split(e.get("EDITOR_CF_AUD"))
        self.cf_emails = [x.lower() for x in _split(e.get("EDITOR_CF_EMAILS"))]
        self.cf_certs_url = e.get("EDITOR_CF_CERTS_URL") or ("https://%s/cdn-cgi/access/certs" % team if team else "")
        try:
            self.session_days = max(1, min(365, int(e.get("EDITOR_SESSION_DAYS") or 30)))
        except ValueError:
            self.session_days = 30

    @property
    def cf_on(self):
        return bool(self.cf_team and self.cf_aud)

    def summary(self):
        return {"remote": self.enabled, "port": self.port, "hosts": self.hosts, "listen": self.listen,
                "public_url": self.public_url, "cloudflare_access": self.cf_on, "cf_team": self.cf_team,
                "cf_aud": ["%s…" % a[:8] for a in self.cf_aud], "cf_emails": self.cf_emails,
                "session_days": self.session_days}


_CFG = [None]


def config():
    if _CFG[0] is None:
        _CFG[0] = Config()
    return _CFG[0]


# ------------------------------------------------------------------------------------------------ who is asking
def _split_host(h):
    h = (h or "").strip().lower()
    if h.startswith("["):
        host, _, rest = h[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else ""
    else:
        host, _, port = h.partition(":") if h.count(":") <= 1 else (h, "", "")
    return host, port


def loop_host(h):
    """the Host names this machine (any port: a test server is reached through a page that names :5003)"""
    if h is None:
        return True
    host, port = _split_host(h)
    return host in LOOP_NAMES and (port == "" or port.isdigit())


def is_remote(environ):
    """True unless the request came straight from this machine: a loopback address, a loopback Host, no proxy headers"""
    addr = (environ.get("REMOTE_ADDR") or "").lower()
    if addr not in LOOP_ADDRS:
        return True
    if not loop_host(environ.get("HTTP_HOST")):
        return True
    return any(k in environ for k in PROXY_HEADERS)


def host_allowed(h, cfg=None):
    cfg = cfg or config()
    if loop_host(h):
        return True
    if not cfg.enabled or not h:
        return False
    host, port = _split_host(h)
    for a in cfg.hosts:
        ah, ap = _split_host(a)
        if ah == host and (not ap or ap == port):
            return True
    return False


def origin_ok(o, h, cfg=None):
    """a remote write's Origin: none (a navigation, a script), or this page's own origin on an allowed host. Never "null"
    (a sandboxed frame) and never a loopback origin (there is no 127.0.0.1 page on another device)."""
    if not o:
        return True
    try:
        u = urlparse(o)
    except ValueError:
        return False
    if u.scheme not in ("http", "https") or not u.netloc:
        return False
    host = u.netloc.lower()
    if loop_host(host):
        return False
    return host_allowed(host, cfg) and (host == (h or "").lower() or _split_host(host)[0] == _split_host(h)[0])


# ------------------------------------------------------------------------------------------------ the store (codes, sessions)
_lock = threading.Lock()


def _sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


class _FileLock:
    """one writer at a time across processes (the server and this CLI): <store>.lock made exclusively, 10 s wait,
    taken over after 30 s"""
    def __init__(self, p):
        self.p = Path(str(p) + ".lock")

    def __enter__(self):
        self.p.parent.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        while True:
            try:
                fd = os.open(str(self.p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.p.stat().st_mtime > 30:
                        self.p.unlink()
                        continue
                except OSError:
                    continue
                if time.time() - t0 > 10:
                    raise TimeoutError("the remote-access store is locked")
                time.sleep(0.05)

    def __exit__(self, *a):
        try:
            self.p.unlink()
        except OSError:
            pass


def _load():
    try:
        d = json.loads(STORE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("codes", {})
            d.setdefault("sessions", {})
            return d
    except (OSError, ValueError):
        pass
    return {"codes": {}, "sessions": {}}


def _save(d):
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_name("%s.%d.%d.tmp" % (STORE.name, os.getpid(), threading.get_ident()))
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    for i in range(20):
        try:
            os.replace(tmp, STORE)
            return
        except PermissionError:
            time.sleep(0.05 * (i + 1))
    os.replace(tmp, STORE)


def _prune(d, now):
    d["codes"] = {k: v for k, v in d["codes"].items() if v.get("exp", 0) > now}
    d["sessions"] = {k: v for k, v in d["sessions"].items() if v.get("exp", 0) > now}


def mint_code(minutes=CODE_MINUTES):
    code = secrets.token_urlsafe(32)
    now = time.time()
    with _lock, _FileLock(STORE):
        d = _load()
        _prune(d, now)
        d["codes"][_sha(code)] = {"made": now, "exp": now + minutes * 60}
        _save(d)
    return code


def redeem(code, ua=""):
    """a one-time code -> a new session token (or None). The code is gone either way."""
    if not code or len(code) > 200:
        return None
    k, now = _sha(code), time.time()
    with _lock, _FileLock(STORE):
        d = _load()
        _prune(d, now)
        c = d["codes"].pop(k, None)
        token = None
        if c and c.get("exp", 0) > now:
            token = secrets.token_urlsafe(32)
            d["sessions"][_sha(token)] = {"made": now, "exp": now + config().session_days * 86400, "ua": (ua or "")[:160],
                                          "id": secrets.token_hex(4)}
        _save(d)
    return token


_SESS_CACHE = {"mtime": None, "data": None}


def session_ok(token):
    if not token or len(token) > 200:
        return None
    try:
        mt = STORE.stat().st_mtime_ns
    except OSError:
        return None
    if _SESS_CACHE["mtime"] != mt:
        _SESS_CACHE["data"], _SESS_CACHE["mtime"] = _load(), mt
    s = _SESS_CACHE["data"]["sessions"].get(_sha(token))
    if s and s.get("exp", 0) > time.time():
        return {"via": "login link", "id": s.get("id")}
    return None


def end_session(token):
    if not token:
        return
    with _lock, _FileLock(STORE):
        d = _load()
        d["sessions"].pop(_sha(token), None)
        _save(d)


def sessions():
    d = _load()
    _prune(d, time.time())
    return sorted(d["sessions"].values(), key=lambda s: s.get("made", 0))


def revoke(which="all"):
    with _lock, _FileLock(STORE):
        d = _load()
        before = len(d["sessions"])
        if which == "all":
            d["sessions"] = {}
        else:
            d["sessions"] = {k: v for k, v in d["sessions"].items() if not str(v.get("id", "")).startswith(which)}
        _save(d)
        return before - len(d["sessions"])


# ------------------------------------------------------------------------------------------------ Cloudflare Access
_CERTS = {"keys": {}, "at": 0.0, "tried": 0.0}
_JWT_OK = {}                                       # token -> (exp, who): a verified token is not verified again


def _b64(s):
    s = s.encode("ascii") if isinstance(s, str) else s
    return base64.urlsafe_b64decode(s + b"=" * (-len(s) % 4))


def _fetch(url):
    """the keys: urllib first; on this PC https from Python fails certificate checks (a local TLS interceptor, see
    tools/_ps_fetch.ps1), so Windows' own stack is the fallback"""
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "editor-remote"}), timeout=15) as r:
            return r.read()
    except Exception as e:
        if sys.platform != "win32" or not url.startswith("https://"):
            raise
        first = e
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        spec, out = Path(td) / "spec.json", Path(td) / "body.bin"
        spec.write_text(json.dumps({"url": url, "method": "GET", "headers": {"User-Agent": "editor-remote"}}), encoding="utf-8")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(ROOT / "tools" / "_ps_fetch.ps1"), "-Spec", str(spec), "-Out", str(out)],
                           capture_output=True, timeout=60, creationflags=0x08000000)
        if r.returncode != 0 or not out.is_file():
            raise RuntimeError("could not fetch %s (%s; %s)" % (url, first, (r.stderr or b"")[:200]))
        return out.read_bytes()


def _keys_from(doc):
    from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers
    keys = {}
    for k in (doc or {}).get("keys", []):
        if k.get("kty") != "RSA" or not k.get("n") or not k.get("e"):
            continue
        n, e = int.from_bytes(_b64(k["n"]), "big"), int.from_bytes(_b64(k["e"]), "big")
        keys[k.get("kid") or ""] = RSAPublicNumbers(e, n).public_key()
    return keys


def _cf_keys(cfg, refresh=False):
    now = time.time()
    if not refresh and _CERTS["keys"] and now - _CERTS["at"] < 3600:
        return _CERTS["keys"]
    if not _CERTS["keys"] and not refresh:                     # after a restart: the keys from the last fetch
        try:
            c = json.loads(CERTS_CACHE.read_text(encoding="utf-8"))
            if c.get("url") == cfg.cf_certs_url and now - c.get("at", 0) < 3600:
                _CERTS.update(keys=_keys_from(c["doc"]), at=c["at"])
                return _CERTS["keys"]
        except (OSError, ValueError, KeyError):
            pass
    if now - _CERTS["tried"] < 30 and _CERTS["keys"]:          # an unknown kid does not refetch more than twice a minute
        return _CERTS["keys"]
    _CERTS["tried"] = now
    doc = json.loads(_fetch(cfg.cf_certs_url).decode("utf-8"))
    _CERTS.update(keys=_keys_from(doc), at=now)
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        CERTS_CACHE.write_text(json.dumps({"url": cfg.cf_certs_url, "at": now, "doc": doc}), encoding="utf-8")
    except OSError:
        pass
    return _CERTS["keys"]


def verify_cf_jwt(token, cfg=None):
    """a Cloudflare Access token -> {"via": "cloudflare", "email": …} or None. RS256 only, signed by one of the team's
    keys, aud one of EDITOR_CF_AUD, iss the team domain, inside exp/nbf (60 s leeway), email in EDITOR_CF_EMAILS if set."""
    cfg = cfg or config()
    if not cfg.cf_on or not token or len(token) > 8192 or token.count(".") != 2:
        return None
    hit = _JWT_OK.get(token)
    now = time.time()
    if hit and hit[0] > now:
        return hit[1]
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        h64, p64, s64 = token.split(".")
        head, body, sig = json.loads(_b64(h64)), json.loads(_b64(p64)), _b64(s64)
        if head.get("alg") != "RS256":
            return None
        kid = head.get("kid") or ""
        keys = _cf_keys(cfg)
        if kid not in keys:
            keys = _cf_keys(cfg, refresh=True)
        key = keys.get(kid)
        if key is None:
            return None
        try:
            key.verify(sig, (h64 + "." + p64).encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature:
            return None
        exp = float(body.get("exp", 0))
        if exp < now - 60 or float(body.get("nbf", 0)) > now + 60:
            return None
        aud = body.get("aud")
        auds = aud if isinstance(aud, list) else [aud]
        if not any(hmac.compare_digest(str(a), str(b)) for a in auds for b in cfg.cf_aud):
            return None
        if str(body.get("iss", "")).rstrip("/") != "https://" + cfg.cf_team:
            return None
        email = str(body.get("email") or "").lower()
        if cfg.cf_emails and email not in cfg.cf_emails:
            return None
        who = {"via": "cloudflare", "email": email}
        if len(_JWT_OK) > 200:
            _JWT_OK.clear()
        _JWT_OK[token] = (min(exp, now + 600), who)
        return who
    except Exception:
        return None


# ------------------------------------------------------------------------------------------------ the gate
def _cookie(environ, name):
    for part in (environ.get("HTTP_COOKIE") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == name:
            return v
    return None


def authenticate(environ, cfg=None):
    cfg = cfg or config()
    if cfg.cf_on:
        tok = environ.get("HTTP_CF_ACCESS_JWT_ASSERTION") or _cookie(environ, "CF_Authorization")
        who = verify_cf_jwt(tok, cfg) if tok else None
        if who:
            return who
    return session_ok(_cookie(environ, COOKIE))


SIGN_IN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Editor sign-in</title><style>body{font-family:system-ui,sans-serif;background:#F7F7F3;color:#1C2821;
margin:0;padding:3rem 1rem}main{max-width:34rem;margin:auto}code{background:#EDEDE7;padding:.1rem .35rem;border-radius:3px}</style></head>
<body><main><h1 style="font-size:1.3rem">%s</h1><p>%s</p></main></body></html>"""


def _page(status, title, text):
    from flask import Response
    r = Response(SIGN_IN_PAGE % (title, text), status=status, mimetype="text/html")
    r.headers["Cache-Control"] = "no-store"
    return r


def _json(status, **k):
    from flask import jsonify
    r = jsonify(dict({"ok": False}, **k))
    r.status_code = status
    r.headers["Cache-Control"] = "no-store"
    return r


def _wants_page(req):
    return req.method == "GET" and "text/html" in (req.headers.get("Accept") or "") and not req.path.startswith("/api/")


def gate(req):
    """called by the photo server's before_request for a remote request: None lets it through, else the refusal"""
    cfg = config()
    env = req.environ
    h = env.get("HTTP_HOST")
    if not cfg.enabled:
        return _json(403, error="host not allowed" if not loop_host(h) else "remote access is off",
                     detail="this server answers this machine only (EDITOR_REMOTE is off)")
    if not host_allowed(h, cfg):
        return _json(403, error="host not allowed", detail="add it to EDITOR_REMOTE_HOSTS")
    if req.path in (LOGIN_PATH, LOGOUT_PATH):
        return None
    who = authenticate(env, cfg)
    if who:
        env["editor.remote_user"] = who
        return None
    if _wants_page(req):
        return _page(401, "Sign in to the editor",
                     "This device isn't signed in. On the PC, run <code>python tools/editor_remote.py link</code> and open "
                     "the link it prints on this device (it works once, for %d minutes)." % CODE_MINUTES
                     + (" Or open the editor through its Cloudflare Access address." if cfg.cf_on else ""))
    return _json(401, error="sign in required", detail="open a login link from tools/editor_remote.py link")


def _secure(req):
    if req.is_secure:
        return True
    env = req.environ
    if (env.get("HTTP_X_FORWARDED_PROTO") or "").lower() == "https":
        return True
    return '"https"' in (env.get("HTTP_CF_VISITOR") or "")


def login_view():
    from flask import redirect, request
    if not is_remote(request.environ):
        return _page(400, "Already here", "This machine needs no sign-in: open <a href=\"/editor/\">the editor</a>.")
    token = redeem(request.args.get("code", ""), request.headers.get("User-Agent", ""))
    if not token:
        return _page(403, "That link has expired",
                     "A login link works once, for %d minutes. Make a new one on the PC: "
                     "<code>python tools/editor_remote.py link</code>" % CODE_MINUTES)
    r = redirect("/editor/", code=303)
    r.set_cookie(COOKIE, token, max_age=config().session_days * 86400, path="/", httponly=True, samesite="Lax",
                 secure=_secure(request))
    r.headers["Cache-Control"] = "no-store"
    r.headers["Referrer-Policy"] = "no-referrer"
    return r


def logout_view():
    from flask import request
    end_session(_cookie(request.environ, COOKIE))
    r = _page(200, "Signed out", "This device is signed out of the editor.")
    r.delete_cookie(COOKIE, path="/")
    return r


# ------------------------------------------------------------------------------------------------ /editor/
# editor.html's own relative references (and nothing else): its fonts, the four tab scripts, the avatars, the tab icons
_EDITOR_FILES = re.compile(r"^(?:fonts\.css|launch\.js|social\.js|queue\.js|journal\.js|trips\.js|review\.js|fonts/[^/]+\.(?:woff2?|ttf|otf)|"
                           r"assets/.+\.(?:js|svg|png|jpe?g|webp|gif|css)|Images/web/icons/[^/]+\.(?:ico|png|svg))$")


def editor_view(rel=""):
    from flask import abort, redirect, request, send_file, send_from_directory
    if rel in ("", "editor.html", "index.html"):
        r = send_file(ROOT / "editor.html", mimetype="text/html", max_age=0)
        r.headers["Cache-Control"] = "no-cache"
        return r
    rel = rel.replace("\\", "/")
    if ".." in rel.split("/") or not _EDITOR_FILES.match(rel):
        abort(404)
    r = send_from_directory(ROOT, rel, max_age=0)
    r.headers["Cache-Control"] = "no-cache"
    return r


# ------------------------------------------------------------------------------------------------ /api/fs/*
_NOT_EDITABLE = re.compile(r"^(?:tools/|assets/|fonts/|Images/|editor\.html$|photo-library\.html$|\.tmp/(?!qa/))", re.I)


def _norm(rel):
    rel = re.sub(r"^(?:\./|/)+", "", (rel or "").replace("\\", "/"))
    segs = [s for s in rel.split("/") if s not in ("", ".")]
    if not segs or any(s == ".." or ":" in s for s in segs):
        return None
    return "/".join(segs)


def _inside(rel):
    try:
        p = (ROOT / rel).resolve()
        p.relative_to(ROOT.resolve())
        return p
    except (ValueError, OSError):
        return None


_TAG = re.compile(r"<[^>]+>")


def _plain(s):
    import html as _html
    return re.sub(r"\s+", " ", _html.unescape(_TAG.sub(" ", s or "")).replace("\xa0", " ")).strip().casefold()


def _markers(text):
    """what names an article: its <title>, its h1, its canonical address and og:url"""
    out = {}
    m = re.search(r"<title\b[^>]*>(.*?)</title>", text, re.S | re.I)
    out["title"] = _plain(m.group(1)) if m else ""
    m = re.search(r"<h1\b[^>]*>(.*?)</h1>", text, re.S | re.I)
    out["h1"] = _plain(m.group(1)) if m else ""
    for key, pat in (("canonical", r"<link\b[^>]*\brel=[\"']canonical[\"'][^>]*>"), ("og_url", r"<meta\b[^>]*\bproperty=[\"']og:url[\"'][^>]*>")):
        m = re.search(pat, text, re.I)
        h = m and re.search(r"\b(?:href|content)=[\"']([^\"']*)[\"']", m.group(0), re.I)
        out[key] = h.group(1).strip() if h else ""
    return out


def _paras(text):
    return {p for p in (_plain(x) for x in re.findall(r"<p\b[^>]*>(.*?)</p>", text, re.S | re.I)) if len(p) >= 30}


def other_article(cur, new):
    """True when NEW is plainly another article than CUR: every name both carry (title, h1, canonical, og:url) differs,
    and either three or more of them do, or (with three or more paragraphs on each side) under half of NEW's paragraphs
    are in CUR (field notes share a few stock paragraphs). A save that changes the title, or the h1, or both but keeps
    its text, passes. The editor wrote article A's whole text into article B's
    file when a save ran across an article switch (Fable's stress test 2026-12-01, W1); the same rule is in the Worker
    (worker/blog_editor.mjs otherArticle)."""
    a, b = _markers(cur), _markers(new)
    keys = [k for k in a if a[k] and b.get(k)]
    if not keys or any(a[k] == b[k] for k in keys):
        return False
    if len(keys) >= 3:
        return True
    pc, pn = _paras(cur), _paras(new)
    if len(pn) >= 3 and len(pc) >= 3:
        return len(pn & pc) / len(pn) < 0.5
    return len(keys) >= 2


def write_allowed(rel, exists):
    """an existing article page (.html), a clash copy, the folder check, the suites' scratch: nothing else"""
    if re.match(r"^\.tmp/editor_conflicts/[^/]+\.html?$", rel, re.I) or rel.lower() == ".tmp/folder-check.txt":
        return True
    if re.match(r"^\.tmp/qa/.+\.(?:html?|txt|json)$", rel, re.I):
        return True
    return bool(exists and re.search(r"\.html?$", rel, re.I) and not _NOT_EDITABLE.match(rel))


def register(app, site_denied):
    """the routes; site_denied is the photo server's /site/ deny check (the same files stay out of reach here)"""
    from flask import abort, jsonify, request, Response
    app.add_url_rule(LOGIN_PATH, "remote_login", login_view)
    app.add_url_rule(LOGOUT_PATH, "remote_logout", logout_view)

    def editor_root():
        from flask import redirect
        return redirect("/editor/", code=301)
    app.add_url_rule("/editor", "editor_root", editor_root)
    app.add_url_rule("/editor/", "editor_page", editor_view)
    app.add_url_rule("/editor/<path:rel>", "editor_file", editor_view)

    def _target(writing=False):
        rel = _norm(request.args.get("rel", ""))
        if rel is None:
            return None, None
        # the clash copies and the folder check live in .tmp/, which /site/ keeps closed; the editor only WRITES them
        own = writing and re.match(r"^\.tmp/(?:editor_conflicts/[^/]+\.html?|folder-check\.txt)$", rel, re.I)
        if site_denied(rel) and not own:
            return None, None
        return rel, _inside(rel)

    def fs_stat():
        rel, p = _target()
        if p is None or not p.exists():
            return jsonify({"ok": True, "kind": None})
        st = p.stat()
        return jsonify({"ok": True, "kind": "directory" if p.is_dir() else "file", "size": st.st_size,
                        "mtime": int(st.st_mtime * 1000)})

    def fs_read():
        rel, p = _target()
        if p is None or not p.is_file():
            abort(404)
        data = p.read_bytes()
        r = Response(data, mimetype="application/octet-stream")
        r.headers["X-Fs-Sha"] = hashlib.sha256(data).hexdigest()
        r.headers["X-Fs-Mtime"] = str(int(p.stat().st_mtime * 1000))
        r.headers["Access-Control-Expose-Headers"] = "X-Fs-Sha, X-Fs-Mtime"
        r.headers["Cache-Control"] = "no-store"
        return r

    write_lock = threading.Lock()

    def fs_write():
        rel, p = _target(writing=True)
        if p is None:
            return jsonify({"ok": False, "error": "not allowed"}), 403
        if not write_allowed(rel, p.is_file()):
            return jsonify({"ok": False, "error": "not writable from the editor",
                            "detail": "only an existing article page, a clash copy or the folder check"}), 403
        data = request.get_data(cache=False)
        base = request.headers.get("X-Fs-Base") or ""
        with write_lock:
            # an existing article is only written over by someone who read it: without a base a stale copy replaced a newer
            # one without a word (stress test 2026-12-01, W4, the Worker's fs/write; same rule here)
            if not base and p.is_file() and re.search(r"\.html?$", rel, re.I) and not rel.lower().startswith(".tmp/editor_conflicts/"):
                return jsonify({"ok": False, "error": "no base",
                                "detail": "a write over an existing article must name the sha of the text it read (X-Fs-Base)"}), 428
            if base:
                cur = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "new"
                if not hmac.compare_digest(cur, base):
                    return jsonify({"ok": False, "error": "changed on disk",
                                    "detail": "the file changed since the editor read it; nothing was written"}), 409
            if p.is_file() and re.search(r"\.html?$", rel, re.I) and not rel.lower().startswith(".tmp/editor_conflicts/"):
                try:
                    if other_article(p.read_bytes().decode("utf-8", "replace"), data.decode("utf-8", "replace")):
                        return jsonify({"ok": False, "error": "another article",
                                        "detail": "this is the text of another article (its title, heading and paragraphs differ "
                                                  "from " + rel.split("/")[-1] + "); nothing was written"}), 409
                except Exception:
                    pass
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name("%s.%d.%d.part" % (p.name, os.getpid(), threading.get_ident()))
            tmp.write_bytes(data)
            for i in range(20):
                try:
                    os.replace(tmp, p)
                    break
                except PermissionError:
                    if i == 19:
                        tmp.unlink(missing_ok=True)
                        raise
                    time.sleep(0.05 * (i + 1))
            _sweep_parts(p)
        return jsonify({"ok": True, "rel": rel, "size": len(data), "sha": hashlib.sha256(data).hexdigest()})

    app.add_url_rule("/api/fs/stat", "fs_stat", fs_stat)
    app.add_url_rule("/api/fs/read", "fs_read", fs_read)
    app.add_url_rule("/api/fs/write", "fs_write", fs_write, methods=["POST"])


# ------------------------------------------------------------------------------------------------ start-up
def login_links(code, cfg=None):
    cfg = cfg or config()
    path = LOGIN_PATH + "?code=" + quote(code)
    bases = []
    if cfg.public_url:
        bases.append(cfg.public_url)
    for h in cfg.hosts:
        host, port = _split_host(h)
        ip = re.match(r"^[\d.]+$", host) or ":" in host
        if port:
            bases.append("http://%s" % h)
        elif ip:
            bases.append("http://%s:%d" % (("[%s]" % host) if ":" in host else host, cfg.port))
        else:
            bases.append("https://%s" % host)
    for a in cfg.listen:
        b = "http://%s:%d" % (("[%s]" % a) if ":" in a else a, cfg.port)
        if b not in bases:
            bases.append(b)
    seen, out = set(), []
    for b in bases:
        if b not in seen:
            seen.add(b)
            out.append(b + path)
    return out or [path]


def write_login(code, cfg=None):
    links = login_links(code, cfg)
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        LOGIN_TXT.write_text("One-time editor login (works once, for %d minutes from %s):\n%s\n"
                             % (CODE_MINUTES, time.strftime("%H:%M"), "\n".join(links)), encoding="utf-8")
    except OSError:
        pass
    return links


def _say(*a):
    try:
        print(*a, flush=True)
    except Exception:                                  # pythonw: no stdout
        pass


def start(app, port):
    """photo_editor.py calls this before app.run: nothing at all unless remote mode is on"""
    _CFG[0] = Config(port)
    cfg = _CFG[0]
    if not cfg.enabled:
        return []
    from werkzeug.serving import make_server
    started = []

    def listen(addr, first):
        # an address that is not up yet (Tailscale starts after the editor at sign-in) is tried again every 30 s
        while True:
            try:
                srv = make_server(addr, port, app, threaded=True)
            except OSError as e:
                if first:
                    _say("editor remote: can't listen on %s:%d yet (%s); trying every 30 s" % (addr, port, e))
                    return False
                time.sleep(30)
                continue
            threading.Thread(target=srv.serve_forever, daemon=True, name="listen-%s" % addr).start()
            _say("editor remote: also listening on %s:%d" % (addr, port))
            return True

    for addr in cfg.listen:
        if listen(addr, True):
            started.append(addr)
        else:
            threading.Thread(target=listen, args=(addr, False), daemon=True, name="listen-wait-%s" % addr).start()
    links = write_login(mint_code(), cfg)
    _say("editor remote: ON (hosts %s; Cloudflare Access %s). One-time login link, %d minutes:\n  %s"
         % (", ".join(cfg.hosts) or "none", "on" if cfg.cf_on else "off", CODE_MINUTES, "\n  ".join(links)))
    return started


# ------------------------------------------------------------------------------------------------ CLI
_PART_RE = re.compile(r"\.\d+\.\d+\.part$")


def _sweep_parts(p, older=120):
    """laptop stress test 2026-12-18 (E3f): a save killed between its write and its rename left <page>.<pid>.<tid>.part beside
    the page (about 1 run in 3). The page is always whole; the leftover was litter a `git add -A` would commit. Each save of a
    page now removes its own leftovers that are over two minutes old (a save in flight is never that old)."""
    cut = time.time() - older
    try:
        for f in p.parent.glob(glob_escape(p.name) + ".*.part"):
            try:
                if _PART_RE.search(f.name[len(p.name):]) and f.stat().st_mtime < cut:
                    f.unlink()
            except OSError:
                pass
    except Exception:
        pass


def glob_escape(name):
    return re.sub(r"([*?\[])", r"[\1]", name)


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = argv[1] if len(argv) > 1 else "status"
    cfg = Config(LIVE_PORT if not os.environ.get("PHOTO_EDITOR_PORT") else None)
    _CFG[0] = cfg
    if cmd == "link":
        links = write_login(mint_code(), cfg)
        print("One-time login link (works once, for %d minutes):" % CODE_MINUTES)
        for l in links:
            print("  " + l)
        if not cfg.enabled:
            print("Note: remote mode is OFF (EDITOR_REMOTE), so the server will refuse other devices until it is on.")
        return 0
    if cmd == "status":
        print(json.dumps(cfg.summary(), indent=1))
        return 0
    if cmd == "sessions":
        for s in sessions():
            print("%s  signed in %s  until %s  %s" % (s.get("id"), time.strftime("%Y-%m-%d %H:%M", time.localtime(s["made"])),
                                                     time.strftime("%Y-%m-%d", time.localtime(s["exp"])), s.get("ua", "")[:70]))
        return 0
    if cmd == "revoke":
        n = revoke(argv[2] if len(argv) > 2 else "all")
        print("signed out %d device(s)" % n)
        return 0
    if cmd == "check-cf":
        if not cfg.cf_on:
            print("EDITOR_CF_TEAM and EDITOR_CF_AUD are not both set")
            return 1
        keys = _cf_keys(cfg, refresh=True)
        print("%d key(s) from %s" % (len(keys), cfg.cf_certs_url))
        return 0 if keys else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

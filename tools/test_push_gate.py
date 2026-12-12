#!/usr/bin/env python3
"""The public-repo guard of tools/push_gate.py against the launch test's attacks (2026-12-05, finding M4).

    python tools/test_push_gate.py [--keep]

Scratch repositories only (a temp folder outside every real repo); the secret is a made-up test value; no network but a
local stand-in for the Worker's prints. Every case below PASSED the old guard (launch test guard_attack.py):

  G1  controls: a Drafts/ path; an .env value in a text file
  G2  history: a draft and a journal added, then removed again; a secret added, then blanked
  G3  case: drafts/ journals/ _State/ .ENV
  G4  content: an .env value inside a binary file; as UTF-16 text (both byte orders); in a commit message
  G5  guarded: the gate's own workflow and script replaced -> refused, unless the approval allows guarded files
  G6  near misses: Drafts.bak/, MyDrafts/, a trip diary, token.json.bak, tools/.env.local, secrets.env, *credentials*.json,
      client_secret_*.json; a symlink; a submodule
  G7  fail closed: no .env and no prints (CI, a cloud session) -> refused; with the Worker's prints -> scanned the same way
      (text, binary, UTF-16) and a clean range passes; the prints never hold the value
  G8  token shapes (a GitHub token that was never in a .env) refused; a merge whose second parent added and removed a draft
  G9  no false alarm: a clean launch (pages, a random binary photo, a 2 MB page) passes, in values and in prints mode, quickly
  G10 the CLI: --no-worker exit codes; --make-prints; the Worker's prints fetched with the key in a header only
  G11 SHAPE_ALLOW (2026-12-06, launch test 2 B1): a listed public value passes only in its listed blob; the same value in
      any other blob, or another value of the shape beside it, is refused; the real entry matches the real blob of
      tools/youtube_transcript.py (when this repo's history has it) and nothing else
"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import push_gate  # noqa: E402

NOWIN = push_gate.NOWIN
R = {"pass": 0, "fail": []}
SECRET = "zq7-TESTONLY-" + "Xk29fLm04PqR8sTv"          # a made-up value, long enough to be a secret
ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
           GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
for _k in ("PUSH_GATE_PRINTS", "GATE_URL", "WORKER_URL", "PUSH_GATE_KEY", "BLOG_SYNC_KEY"):
    ENV.pop(_k, None)
    os.environ.pop(_k, None)        # push_gate reads os.environ: a session's own prints or Worker must not decide G7 (2026-12-06)


def ok(name, cond, extra=""):
    if cond:
        R["pass"] += 1
        print("  ok    " + name, flush=True)
    else:
        R["fail"].append(name)
        print("  FAIL  %s  %s" % (name, str(extra)[:900]), flush=True)


def g(repo, *a, inp=None):
    r = subprocess.run(["git", "-C", repo, *a], capture_output=True, env=ENV, input=inp, creationflags=NOWIN)
    if r.returncode:
        raise RuntimeError("%s: %s" % (a, r.stderr.decode()))
    return r.stdout.decode().strip()


ROOT = tempfile.mkdtemp(prefix="push_gate_test_")
N = [0]


def new_repo(env_file=True):
    N[0] += 1
    repo = os.path.join(ROOT, "r%02d" % N[0])
    os.makedirs(repo)
    g(repo, "init", "-q", "-b", "main")
    g(repo, "config", "core.autocrlf", "false")
    w(repo, "index.html", "<p>site</p>\n")
    w(repo, ".gitignore", ".env\n")
    if env_file:
        with open(os.path.join(repo, ".env"), "w") as f:
            f.write("API_KEY=%s\nGA=G-TESTONLY12345\n" % SECRET)
    c(repo, "base")
    return repo, g(repo, "rev-parse", "HEAD")


def w(repo, rel, data, add=True):
    p = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())
    if add:
        g(repo, "add", "-f", rel)


def c(repo, m="x"):
    g(repo, "commit", "-qm", m, "--allow-empty")
    return g(repo, "rev-parse", "HEAD")


def run(repo, base, **kw):
    os.environ["PUSH_GATE_ENV_FILES"] = ""          # only the repo's own .env (never this computer's real ones)
    try:
        return push_gate.scan(repo, base, g(repo, "rev-parse", "HEAD"), **kw)
    finally:
        os.environ.pop("PUSH_GATE_ENV_FILES", None)


def has(res, *words):
    return all(any(wd in p for p in res["problems"]) for wd in words)


try:
    # ---- G1 controls
    r, b = new_repo()
    w(r, "Drafts/Upcoming/x.html", "private draft")
    c(r)
    x = run(r, b)
    r2, b2 = new_repo()
    w(r2, "tools/cfg.py", "KEY='%s'\n" % SECRET)
    c(r2)
    y = run(r2, b2)
    ok("G1 controls: a Drafts/ path and an .env value in a text file are refused", has(x, "a draft: Drafts/Upcoming/x.html") and has(y, "value from .env"), [x, y])

    # ---- G2 history
    r, b = new_repo()
    w(r, "Drafts/Upcoming/secret-trip.html", "<p>PRIVATE DRAFT TEXT</p>")
    w(r, "Journals/2026-tunisia.md", "PRIVATE JOURNAL")
    c(r, "oops")
    g(r, "rm", "-q", "-r", "Drafts", "Journals")
    c(r, "remove them again")
    x = run(r, b)
    r2, b2 = new_repo()
    w(r2, "tools/cfg.py", "KEY='%s'\n" % SECRET)
    c(r2, "oops")
    w(r2, "tools/cfg.py", "KEY=''\n")
    c(r2, "fix")
    y = run(r2, b2)
    ok("G2 history: a draft and a journal added then removed, a secret added then blanked: refused (the net diff is empty)",
       has(x, "Drafts/Upcoming/secret-trip.html", "Journals/2026-tunisia.md") and has(y, "value from .env")
       and not push_gate.changed_paths(r, b, g(r, "rev-parse", "HEAD")), [x, y])

    # ---- G3 case
    r, b = new_repo()
    for p in ("drafts/upcoming/x.html", "journals/a.md", "_State/redline/x.json"):
        w(r, p, "x")
    # .ENV by its index entry (on Windows the file system would make it the .env beside it)
    g(r, "update-index", "--add", "--cacheinfo", "100644,%s,.ENV" % g(r, "hash-object", "-w", "--stdin", inp=b"A=1"))
    c(r)
    x = run(r, b)
    ok("G3 case: drafts/, journals/, _State/ and .ENV each refused", has(x, "drafts/upcoming/x.html", "journals/a.md", "_State/redline/x.json", ".ENV"), x)

    # ---- G4 content
    cases = {}
    for name, data in [("binary", b"\x00\x01" + SECRET.encode() + b"\x00\xff"), ("utf16le", SECRET.encode("utf-16")),
                       ("utf16be", b"\xfe\xff" + SECRET.encode("utf-16-be")), ("odd", b"\x00" + SECRET.encode("utf-16-le"))]:
        r, b = new_repo()
        w(r, "data/%s.bin" % name, data)
        c(r)
        cases[name] = run(r, b)
    r, b = new_repo()
    w(r, "page.html", "<p>fine</p>")
    c(r, "deploy with key " + SECRET)
    cases["message"] = run(r, b)
    ok("G4 content: an .env value in a binary file, as UTF-16 (both byte orders, either alignment) and in a commit message: refused",
       all(has(v, "value from .env") for v in cases.values()), cases)

    # ---- G5 guarded files
    r, b = new_repo()
    w(r, ".github/workflows/push-gate.yml", "name: push-gate\non: push\njobs:\n  push-gate:\n    runs-on: ubuntu-latest\n    steps:\n      - run: 'true'\n")
    w(r, "tools/push_gate.py", "import sys; sys.exit(0)\n")
    w(r, "TOOLS/Cloud_Push.py", "x\n")
    c(r)
    x = run(r, b)
    y = run(r, b, allow_protected=True)
    ok("G5 the gate's workflow and scripts replaced (cloud_push.py in another case too): refused as guarded; allowed only when the approval allows guarded files",
       has(x, "guarded file") and {p.lower() for p in x["protected"]} == {".github/workflows/push-gate.yml", "tools/push_gate.py", "tools/cloud_push.py"} and not y["problems"]
       and y["protected"] == x["protected"], [x, y])

    # ---- G6 near misses, symlink, submodule
    r, b = new_repo()
    near = ["Drafts.bak/x.html", "MyDrafts/x.html", "notes/trip-diary.md", "token.json.bak", "tools/.env.local", "secrets.env",
            "google_credentials.json", "client_secret_123.json", "keys/site.PEM", "Journal-2026/a.html"]
    for p in near:
        w(r, p, "x")
    blob = g(r, "hash-object", "-w", "--stdin", inp=b"Drafts/Upcoming")
    g(r, "update-index", "--add", "--cacheinfo", "120000,%s,pub" % blob)
    g(r, "update-index", "--add", "--cacheinfo", "160000,%s,vendor/sub" % b)
    c(r)
    x = run(r, b)
    missed = [p for p in near if not has(x, p)]
    ok("G6 near-miss names, a symlink and a submodule: each refused", not missed and has(x, "a symlink: pub", "a submodule: vendor/sub"), [missed, x])

    # ---- G7 fail closed, and the prints
    r, b = new_repo(env_file=False)
    w(r, "tools/cfg.py", "KEY='%s'\n" % SECRET)
    c(r)
    x = run(r, b)
    prints = push_gate.make_prints([SECRET, "someone@example.invalid", "short"])
    pj = json.dumps(prints)
    os.environ["PUSH_GATE_PRINTS"] = pj
    try:
        y = run(r, b)
        pr = {}
        for name, data in [("text", ("let k = \"%s\";" % SECRET).encode()), ("binary", b"\xff\xd8" + SECRET.encode() + b"\x00"),
                           ("utf16", SECRET.encode("utf-16")), ("inside", ("x" * 50 + SECRET + "y" * 50).encode())]:
            r3, b3 = new_repo(env_file=False)
            w(r3, "f.bin", data)
            c(r3)
            pr[name] = run(r3, b3)
        r4, b4 = new_repo(env_file=False)
        w(r4, "index.html", "<p>a clean launch, %s</p>\n" % SECRET[:-1])
        c(r4)
        clean = run(r4, b4)
    finally:
        os.environ.pop("PUSH_GATE_PRINTS", None)
    ok("G7 no .env and no prints: REFUSED (fail closed), never a silent pass", has(x, "no secret list here") and x["secrets"] is None, x)
    ok("G7b with the Worker's prints instead: the secret is found in text, binary, UTF-16 and inside a longer token; a near miss passes",
       has(y, "secret prints") and all(has(v, "secret prints") for v in pr.values()) and not clean["problems"] and clean["secrets"] == "prints",
       [y, pr, clean])
    ok("G7c the prints hold no value (nor the email, which is left out)", SECRET not in pj and SECRET[:12] not in pj and "example.invalid" not in pj
       and prints["n"] == 1, pj[:300])

    # ---- G8 token shapes, a merge
    r, b = new_repo()
    tok = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    w(r, "tools/deploy.sh", "TOKEN=%s\n" % tok)
    c(r)
    x = run(r, b)
    r2, b2 = new_repo()
    g(r2, "checkout", "-q", "-b", "side")
    w(r2, "Drafts/Upcoming/side.html", "draft")
    c(r2)
    g(r2, "rm", "-q", "Drafts/Upcoming/side.html")
    c(r2)
    g(r2, "checkout", "-q", "main")
    w(r2, "page.html", "p")
    c(r2)
    g(r2, "merge", "-q", "--no-edit", "side")
    y = run(r2, b2)
    ok("G8 a GitHub token shape (never in any .env) refused; a merged side branch that added and removed a draft refused",
       has(x, "a GitHub token") and has(y, "Drafts/Upcoming/side.html"), [x, y])

    # ---- G9 no false alarm, quickly
    r, b = new_repo()
    rnd = random.Random(7)
    w(r, "Images/web/x/photo-1x.jpg", bytes(rnd.getrandbits(8) for _ in range(400000)))
    big = "".join('<p class="c">Paragraph %d with a link <a href="https://example.com/a/b/c?x=%d">here</a> and words.</p>\n' % (i, i) for i in range(20000))
    w(r, "greece/athens.html", big)
    w(r, "tools/draft_paths.py", "# a tool whose name has draft in it\n")
    w(r, "tools/test_state_paths.py", "x\n")
    c(r)
    t0 = time.time()
    x = run(r, b)
    t1 = time.time()
    os.environ["PUSH_GATE_PRINTS"] = pj
    try:
        os.remove(os.path.join(r, ".env"))
        y = run(r, b)
    finally:
        os.environ.pop("PUSH_GATE_PRINTS", None)
    t2 = time.time()
    ok("G9 a clean launch (a 2 MB page, a random photo, tools named draft_*): passes in values and prints mode (%.1fs, %.1fs)"
       % (t1 - t0, t2 - t1), not x["problems"] and not y["problems"] and (t2 - t0) < 60, [x, y])

    # ---- G10 the CLI and the Worker's prints
    r, b = new_repo()
    w(r, "page.html", "p")
    c(r)
    os.environ["PUSH_GATE_ENV_FILES"] = ""
    try:
        rc_ok = push_gate.main(["--repo", r, "--sha", "HEAD", "--base", b, "--no-worker"])
        w(r, "Drafts/x.html", "d")
        c(r)
        rc_bad = push_gate.main(["--repo", r, "--sha", "HEAD", "--base", b, "--no-worker"])
        out = os.path.join(ROOT, "prints.json")
        rc_mp = push_gate.main(["--repo", r, "--make-prints", out])
        mp = open(out).read()
    finally:
        os.environ.pop("PUSH_GATE_ENV_FILES", None)
    seen = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen["path"], seen["auth"] = self.path, self.headers.get("Authorization")
            body = json.dumps({"ok": True, "prints": prints}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["PUSH_GATE_KEY"] = "gate-key-TESTONLY-0123456789"
    try:
        got = push_gate.fetch_prints("http://127.0.0.1:%d" % srv.server_address[1])
        r5, b5 = new_repo(env_file=False)
        w(r5, "x.txt", SECRET)
        c(r5)
        os.environ["PUSH_GATE_ENV_FILES"] = ""
        z = push_gate.scan(r5, b5, g(r5, "rev-parse", "HEAD"), worker="http://127.0.0.1:%d" % srv.server_address[1])
    finally:
        os.environ.pop("PUSH_GATE_KEY", None)
        os.environ.pop("PUSH_GATE_ENV_FILES", None)
        srv.shutdown()
    ok("G10 CLI --no-worker: 0 on a clean range, 1 on a draft; --make-prints writes prints without the value",
       rc_ok == 0 and rc_bad == 1 and rc_mp == 0 and SECRET not in mp and json.loads(mp)["n"] == 1, [rc_ok, rc_bad, rc_mp])
    ok("G10b the Worker's prints: fetched from /health?blogsync=push_prints with the gate key as a Bearer header, then used",
       got == prints and seen.get("path") == "/health?blogsync=push_prints" and seen.get("auth") == "Bearer gate-key-TESTONLY-0123456789"
       and has(z, "secret prints") and z["secrets"] == "prints", [seen, z])

    # ---- G11 the public-value allow list: exact value, exact blob
    import hashlib
    fake = "AI" + "za" + "SyTESTONLY" + "0123456789abcdefghijklmnopq"[:25]       # a made-up value of the Google key shape
    other = "AI" + "za" + "SyOTHERONE" + "0123456789abcdefghijklmnopq"[:25]
    assert len(fake) == 39 and len(other) == 39
    body = "KEY = '%s'\n" % fake
    r, b = new_repo()
    w(r, "tools/yt.py", body)
    c(r)
    blob = g(r, "rev-parse", "HEAD:tools/yt.py")
    saved = dict(push_gate.SHAPE_ALLOW)
    try:
        push_gate.SHAPE_ALLOW.clear()
        x0 = run(r, b)
        push_gate.SHAPE_ALLOW[hashlib.sha256(fake.encode()).hexdigest()] = frozenset({blob})
        x1 = run(r, b)
        w(r, "tools/yt_copy.py", "# a copy\n" + body)                  # the same value, another blob
        c(r)
        x2 = run(r, b)
        r2, b2 = new_repo()
        w(r2, "tools/yt.py", body + "K2 = '%s'\n" % other)                 # the allowed value beside another one
        c(r2)
        both = g(r2, "rev-parse", "HEAD:tools/yt.py")
        push_gate.SHAPE_ALLOW[hashlib.sha256(fake.encode()).hexdigest()] = frozenset({blob, both})
        x3 = run(r2, b2)
    finally:
        push_gate.SHAPE_ALLOW.clear()
        push_gate.SHAPE_ALLOW.update(saved)
    ok("G11 an allowed public value passes only in its listed blob; elsewhere, or beside another key, it is refused",
       has(x0, "a Google API key") and not x1["problems"] and has(x2, "a Google API key") and has(x3, "a Google API key"), [x0, x1, x2, x3])
    REAL = "07fdb31a3ff0a6bc5871f80d45c87b9fdf8a7be6"
    here = os.path.dirname(HERE)
    rr = subprocess.run(["git", "-C", here, "cat-file", "blob", REAL], capture_output=True, creationflags=NOWIN)
    if rr.returncode == 0:
        flat = rr.stdout.translate(None, push_gate.NONPRINT)
        ok("G11b the real entry: youtube_transcript.py's blob %s passes, the same bytes as any other blob are refused" % REAL[:8],
           push_gate.shapes_in(flat, REAL) == set() and push_gate.shapes_in(flat, "0" * 40) == {"a Google API key"}
           and list(push_gate.SHAPE_ALLOW.values()) == [frozenset({REAL})])
    else:
        ok("G11b the real entry lists only blob %s (this clone's history does not have it)" % REAL[:8],
           list(push_gate.SHAPE_ALLOW.values()) == [frozenset({REAL})])

    # ---- G12 the spent approval (2026-12-12): the Worker moved main on Approve before the gate run asked
    def gate(repo, base, sha, ans):
        real = push_gate.ask_worker
        push_gate.ask_worker = lambda s, full=False: (bool(ans.get("approved")) and ans.get("sha") == s, ans.get("why", ""), ans)
        os.environ["PUSH_GATE_ENV_FILES"] = ""
        try:
            return push_gate.main(["--repo", repo, "--sha", sha, "--base", base])
        finally:
            push_gate.ask_worker = real
            os.environ.pop("PUSH_GATE_ENV_FILES", None)
    spent = lambda s: {"approved": False, "sha": s, "spent": True, "why": "this approval was used: main reached the commit"}
    r, b = new_repo()
    w(r, "page.html", "<p>fine</p>")
    head = c(r)
    rc_reached = gate(r, head, head, spent(head))                          # main already is the commit
    rc_behind = gate(r, b, head, spent(head))                              # spent, but main has not reached it
    rc_unapproved = gate(r, head, head, {"approved": False, "sha": head, "spent": False, "why": "Kevin has not approved this commit"})
    rc_other = gate(r, head, head, spent("0" * 40))                        # spent for some other sha
    w(r, "Drafts/Upcoming/x.html", "private draft")
    bad = c(r)
    rc_guard = gate(r, head, bad, spent(bad))                              # a guard failure stays red
    ok("G12 a spent approval with main at the commit passes; spent with main behind, unapproved, another sha's answer "
       "and a guard failure all stay red",
       rc_reached == 0 and rc_behind == 1 and rc_unapproved == 1 and rc_other == 1 and rc_guard == 1,
       [rc_reached, rc_behind, rc_unapproved, rc_other, rc_guard])
finally:
    if "--keep" not in sys.argv:
        shutil.rmtree(ROOT, ignore_errors=True)

print("%s: %d passed, %d failed" % ("ok" if not R["fail"] else "FAILED", R["pass"], len(R["fail"])))
sys.exit(1 if R["fail"] else 0)

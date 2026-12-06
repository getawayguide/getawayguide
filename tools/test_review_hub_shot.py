#!/usr/bin/env python3
"""tools/review_hub_shot.py with every computer off (2026-12-06, launch test 2 M6).

It used to render only from the laptop's photo server (http://127.0.0.1:5003/site/), so no cloud session could make a
Review Hub screenshot. Now it renders from tools/editor_stub_server.py's stand-in over this checkout and, with --upload,
sends each shot through the Worker (sync op shots_put, kind review) with the run's job and take.

  H1 a page of this checkout renders at 1440 and 393 px from the stand-in: two JPEGs, 1440 and 393 px wide, in a scratch
     folder (REVIEW_HUB_SHOTS_DIR), never the real .tmp/review_hub/shots
  H2 --upload: each shot goes to a stand-in Worker as POST /health?blogsync=shots_put&kind=review&name=&w=&h=&job=&take=,
     the JPEG's bytes as the body, no key header from the tool
  H3 a bad job or take is refused before anything renders or uploads
  H4 the tool never connected to the laptop's servers (:5002-:5004, :5009, :5017: a sitecustomize refuses and logs any
     try) and never named :5003; the real .tmp/review_hub/shots is untouched

    python tools/test_review_hub_shot.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TMP = Path(tempfile.mkdtemp(prefix="review_hub_shot_test_"))
PAGE = "armenia/index.html"
JOB, TAKE = "j1testabc", "1.0123456789abcdef01"
checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:900]), flush=True)


def main():
    posts = []

    class W(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n)
            posts.append({"path": self.path, "len": len(body), "jpeg": body[:3] == b"\xff\xd8\xff",
                          "auth": self.headers.get("Authorization"), "key": self.headers.get("X-Blog-Key")})
            out = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), W)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    shots = TMP / "shots"
    block_log = TMP / "laptop_block.log"
    block = TMP / "block"
    block.mkdir()
    # the Python side: any connection to the laptop's servers is refused and logged (as the launch test's sitecustomize)
    (block / "sitecustomize.py").write_text(
        "import socket, os\n_B = {5002, 5003, 5004, 5009, 5017}\n_o = socket.socket.connect\n"
        "def connect(self, a):\n"
        "    if isinstance(a, tuple) and a[1] in _B and str(a[0]) in ('127.0.0.1', 'localhost', '::1'):\n"
        "        open(os.environ['RHS_BLOCK_LOG'], 'a').write('%s:%s\\n' % (a[0], a[1]))\n"
        "        raise ConnectionRefusedError(10061, 'laptop server blocked')\n"
        "    return _o(self, a)\n"
        "socket.socket.connect = connect\n", encoding="utf-8")
    env = dict(os.environ, REVIEW_HUB_SHOTS_DIR=str(shots), WORKER_URL="http://127.0.0.1:%d" % srv.server_address[1],
               PYTHONPATH=str(block), RHS_BLOCK_LOG=str(block_log), PYTHONIOENCODING="utf-8")
    for k in ("BLOG_SYNC_KEY", "PUSH_GATE_KEY"):
        env.pop(k, None)
    real = ROOT / ".tmp" / "review_hub" / "shots"
    before = sorted(p.name for p in real.iterdir()) if real.is_dir() else []
    try:
        r = subprocess.run([sys.executable, str(HERE / "review_hub_shot.py"), "zz-rhs-test", PAGE, "--mode", "top",
                            "--upload", "--job", JOB, "--take", TAKE], cwd=str(ROOT), env=env, capture_output=True, timeout=300)
        out = (r.stdout + r.stderr).decode("utf-8", "replace")
        sizes = {}
        try:
            from PIL import Image
            for vp in ("desktop", "phone"):
                with Image.open(shots / f"zz-rhs-test-{vp}.jpg") as im:
                    sizes[vp] = im.size
        except Exception as e:                              # noqa: BLE001
            sizes["error"] = repr(e)[:200]
        ok("H1 the page renders from the stand-in over this checkout: a 1440 px and a 393 px JPEG in the scratch folder",
           r.returncode == 0 and sizes.get("desktop", (0,))[0] == 1440 and sizes.get("phone", (0,))[0] == 393, (r.returncode, sizes, out[-800:]))
        names = sorted(p["path"].split("name=")[1].split("&")[0] for p in posts)
        ok("H2 --upload: both shots went to shots_put as kind review with the job and take, the JPEG as the body, no key from the tool",
           names == ["zz-rhs-test-desktop.jpg", "zz-rhs-test-phone.jpg"]
           and all("blogsync=shots_put" in p["path"] and "kind=review" in p["path"] and f"job={JOB}" in p["path"] and "take=" + TAKE in p["path"]
                   and "w=" in p["path"] and p["jpeg"] and p["len"] > 1000 and not p["auth"] and not p["key"] for p in posts), (posts, out[-600:]))
        n0 = len(posts)
        r2 = subprocess.run([sys.executable, str(HERE / "review_hub_shot.py"), "zz-rhs-bad", PAGE, "--upload", "--job", "nope", "--take", TAKE],
                            cwd=str(ROOT), env=env, capture_output=True, timeout=120)
        ok("H3 a bad job or take is refused before anything renders or uploads",
           r2.returncode != 0 and len(posts) == n0 and not (shots / "zz-rhs-bad-desktop.jpg").exists(), (r2.returncode, r2.stderr[-300:]))
        laptop = block_log.read_text() if block_log.is_file() else ""
        ok("H4 nothing connected to the laptop's servers, and the real .tmp/review_hub/shots is as it was",
           not laptop and "127.0.0.1:5003" not in out and (sorted(p.name for p in real.iterdir()) if real.is_dir() else []) == before, (laptop[:300], out[-300:]))
    finally:
        srv.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)
    n = sum(1 for _, c in checks if c)
    print(f"\n{n}/{len(checks)} checks passed")
    return 0 if n == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())

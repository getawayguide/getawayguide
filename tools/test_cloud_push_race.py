#!/usr/bin/env python3
"""Two `cloud_push.py push` runs of the same approved sha at once (2026-12-05, push finished in the cloud).

    python tools/test_cloud_push_race.py [--keep]

Kevin's Approve now starts a Claude routine that runs `cloud_push.py push` in the cloud, while this computer's push watcher
(get apps/tools/push_watch.py) may run the same command for the same sha. Both must end cleanly: main at the sha, no stray
gate branch, never a forced update. Scratch repositories only (a temp folder outside every real repo):

  - the public repo = a scratch bare repo whose pre-receive hook stands in for the ruleset on main (no deletion, no
    non-fast-forward) and holds every push for 2 s, so two pushes of main overlap for real (both see the old main advertised;
    the second one's update then finds main already moved: git's "cannot lock ref")
  - GitHub's checks API and the Worker's gate question = one local stand-in (push-gate succeeds for a sha once it was on a
    gate/ branch; the Worker says approved for the sha under test only)
  - the cloud and the laptop = two separate clones of the twin, each running the real tools/cloud_push.py

  R1  both start together: both exit 0, main is the sha, no gate/ branch left; R1b they really overlapped (before the fix of
      2026-12-05 the second run failed here: exit 5 at the gate branch, or 7 at main)
  R2  staggered (the second starts while the first waits for push-gate): the same
  R3  the second starts after the first finished: "main is already at", exit 0, nothing pushed
  R4  never forced: every update the hook saw on main was a fast-forward; no deletion
  R5  an unapproved sha is still refused by both runs (exit 4), main unmoved, no gate branch
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "cloud_push.py")
NOWIN = 0x08000000 if sys.platform == "win32" else 0
R = {"pass": 0, "fail": []}
ID = ["-c", "user.name=getawayguide", "-c", "user.email=noreply@getawayguide.io"]
GATE_KEY = "gate-key-TESTONLY-race-0123456789"
GH_TOKEN = "ghs_TESTONLY_race_token"


def ok(name, cond, extra=""):
    if cond:
        R["pass"] += 1
        print("  ok    " + name, flush=True)
    else:
        R["fail"].append(name)
        print("  FAIL  %s  %s" % (name, str(extra)[:1500]), flush=True)


def git(cwd, *a, check=True):
    r = subprocess.run(["git", "-C", cwd, *a], capture_output=True, creationflags=NOWIN, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    if check and r.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(a), r.stderr.decode("utf-8", "replace")))
    return r.stdout.decode("utf-8", "replace").strip()


def ref(bare, name):
    r = subprocess.run(["git", "--git-dir", bare, "rev-parse", "--verify", "-q", name], capture_output=True, creationflags=NOWIN)
    return r.stdout.decode().strip() if r.returncode == 0 else None


def gate_refs(bare):
    out = subprocess.run(["git", "--git-dir", bare, "for-each-ref", "--format=%(refname)", "refs/heads/gate/"], capture_output=True,
                         creationflags=NOWIN).stdout.decode().split()
    return out


class Stand:
    """GitHub's check-runs API and the Worker's push_gate question"""

    def __init__(self, bare, log):
        self.approved = set()
        me = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def send(self, obj, st=200):
                b = json.dumps(obj).encode()
                self.send_response(st)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                p = self.path
                if p.startswith("/health?blogsync=push_gate&sha="):
                    if self.headers.get("Authorization") != "Bearer " + GATE_KEY:
                        return self.send({"approved": False, "error": "bad key"}, 401)
                    sha = p.rsplit("=", 1)[1]
                    yes = sha in me.approved
                    return self.send({"approved": yes, "sha": sha, "why": "Kevin approved this commit" if yes else "not approved"})
                if "/check-runs" in p:
                    sha = p.split("/commits/")[1].split("/")[0]
                    # the Action ran on a gate/ push of this sha (the hook's log) and passes only an approved sha
                    seen = any(l.split()[1] == sha and l.split()[2].startswith("refs/heads/gate/") for l in open(log).read().splitlines() if len(l.split()) == 3) \
                        if os.path.exists(log) else False
                    runs = [{"name": "push-gate", "status": "completed", "conclusion": "success" if sha in me.approved else "failure"}] if seen else []
                    return self.send({"total_count": len(runs), "check_runs": runs})
                return self.send({"message": "Not Found"}, 404)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


def run_push(clone, sha, remote, api, out, key):
    # 2026-12-05: the guard refuses without a secret list (fail closed), so the runs get a made-up .env of their own
    env_file = os.path.join(os.path.dirname(clone), "test.env")
    if not os.path.exists(env_file):
        with open(env_file, "w") as f:
            f.write("API_KEY=zq7-TESTONLY-race-Xk29fLm04PqR\n")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", GATE_URL=api, PUSH_GATE_KEY=GATE_KEY, GH_TOKEN=GH_TOKEN, GIT_TERMINAL_PROMPT="0",
               PUSH_GATE_ENV_FILES=env_file)
    for k in ("GITHUB_TOKEN", "BLOG_SYNC_KEY", "WORKER_URL", "PUSH_GATE_PRINTS"):
        env.pop(k, None)
    r = subprocess.run([sys.executable, TOOL, "push", "--sha", sha, "--remote", remote, "--repo", clone, "--gate", "github",
                        "--github-api", api, "--slug", "test/site", "--wait-min", "1"], capture_output=True, env=env, creationflags=NOWIN)
    out[key] = (r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace").strip())


def both(clones, sha, remote, api, stagger=0.0):
    out = {}
    ts = []
    for i, c in enumerate(clones):
        t = threading.Thread(target=run_push, args=(c, sha, remote, api, out, i))
        t.start()
        ts.append(t)
        if stagger and i == 0:
            time.sleep(stagger)
    for t in ts:
        t.join(timeout=180)
    return out


def main():
    keep = "--keep" in sys.argv
    tmp = tempfile.mkdtemp(prefix="cloud_push_race_")
    try:
        site = os.path.join(tmp, "site.git")
        log = os.path.join(tmp, "hook.log").replace("\\", "/")
        git(tmp, "init", "-q", "--bare", "-b", "main", site)
        hook = os.path.join(site, "hooks", "pre-receive")
        with open(hook, "w", newline="\n") as f:
            f.write("""#!/bin/sh
# the ruleset on main, as far as this test needs it: no deletion, no non-fast-forward. Every push is held 2 s so two overlap.
z=0000000000000000000000000000000000000000
rc=0
while read old new name; do
  echo "$old $new $name" >> "%s"
  if [ "$name" = "refs/heads/main" ]; then
    if [ "$new" = "$z" ]; then echo "ruleset: main cannot be deleted" >&2; rc=1; fi
    if [ "$old" != "$z" ] && ! git merge-base --is-ancestor "$old" "$new"; then echo "ruleset: force-push to main refused" >&2; rc=1; fi
  fi
done
sleep 2
exit $rc
""" % log)
        os.chmod(hook, 0o755)
        seed = os.path.join(tmp, "seed")
        git(tmp, "init", "-q", "-b", "main", seed)
        open(os.path.join(seed, "index.html"), "w").write("<p>the site</p>\n")
        git(seed, "add", "-A")
        git(seed, *ID, "commit", "-q", "-m", "the site")
        git(seed, "push", "-q", site, "main:main")
        twin = os.path.join(tmp, "twin.git")
        git(tmp, "clone", "-q", "--bare", site, twin)
        git(seed, "push", "-q", twin, "main:work")
        stand = Stand(site, log)
        cloud, laptop = os.path.join(tmp, "cloud"), os.path.join(tmp, "laptop")
        for c in (cloud, laptop):
            git(tmp, "clone", "-q", "-b", "work", twin, c)

        def new_commit(n):
            open(os.path.join(seed, "page%d.html" % n), "w").write("<p>page %d</p>\n" % n)
            git(seed, "add", "-A")
            git(seed, *ID, "commit", "-q", "-m", "page %d" % n)
            git(seed, "push", "-q", twin, "main:work")
            for c in (cloud, laptop):
                git(c, "pull", "-q", "--ff-only")
            return git(seed, "rev-parse", "HEAD")

        # R1 together
        s1 = new_commit(1)
        stand.approved.add(s1)
        m0 = ref(site, "main")
        o = both([cloud, laptop], s1, site, stand.url)
        ok("R1 both start together: both exit 0, main is the sha, no gate/ branch left",
           o[0][0] == 0 and o[1][0] == 0 and ref(site, "main") == s1 and not gate_refs(site), [m0[:12], o, gate_refs(site)])
        said = " | ".join(l for k in o for l in o[k][1].splitlines() if "another push" in l)
        ok("R1b they really overlapped: the second run found the gate branch and main already moved by the first (git's own "
           "'reference already exists' and 'cannot lock ref', each taken as done, not failed)", "gate/" in said and "main is already at" in said, o)

        # R2 staggered: the laptop starts while the cloud is waiting for push-gate
        s2 = new_commit(2)
        stand.approved.add(s2)
        o = both([cloud, laptop], s2, site, stand.url, stagger=2.5)
        ok("R2 staggered (the second starts while the first waits for push-gate): both exit 0, main is the sha, no gate/ branch",
           o[0][0] == 0 and o[1][0] == 0 and ref(site, "main") == s2 and not gate_refs(site), [o, gate_refs(site)])

        # R3 one after the other
        s3 = new_commit(3)
        stand.approved.add(s3)
        o = {}
        run_push(cloud, s3, site, stand.url, o, 0)
        lines0 = len(open(log).read().splitlines())
        run_push(laptop, s3, site, stand.url, o, 1)
        lines1 = len(open(log).read().splitlines())
        ok("R3 the second run after the first finished: 'main is already at', exit 0, nothing pushed",
           o[0][0] == 0 and o[1][0] == 0 and "main is already at" in o[1][1] and lines1 == lines0 and ref(site, "main") == s3, [o, lines0, lines1])

        # R4 never forced
        z = "0" * 40
        ups = [l.split() for l in open(log).read().splitlines() if l.endswith(" refs/heads/main")]
        ff = all(u[1] != z and (u[0] == z or subprocess.run(["git", "--git-dir", site, "merge-base", "--is-ancestor", u[0], u[1]],
                                                             creationflags=NOWIN).returncode == 0) for u in ups)
        refused = [l for l in open(log).read().splitlines() if "ruleset:" in l]
        ok("R4 never forced: every update of main the hook saw was a fast-forward, none a deletion", ups and ff and not refused, ups)

        # R5 unapproved
        s5 = new_commit(5)
        o = both([cloud, laptop], s5, site, stand.url)
        ok("R5 an unapproved sha: both runs refused (exit 4), main unmoved, no gate branch", o[0][0] == 4 and o[1][0] == 4
           and ref(site, "main") == s3 and not gate_refs(site), o)
        stand.srv.shutdown()
    finally:
        if keep:
            print("kept: " + tmp)
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    print("%s: %d passed, %d failed" % ("ok" if not R["fail"] else "FAILED", R["pass"], len(R["fail"])))
    return 1 if R["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())

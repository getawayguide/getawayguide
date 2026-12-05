#!/usr/bin/env python3
"""Push the site from anywhere, through the gate (cloud editor v2, phase 7, 2026-12-01). The only tool that moves the
public site's `main`. Plan: get apps/.tmp/cloud_editor_v2/plan.md section 5; Kevin's steps: .../phase7/morning.md.

The site's working copy is a branch, `work` (in the private twin repo getawayguide/getawayguide-work, decision 5). The box
and Claude sessions commit there; the push package is origin/main..work; a push is a FAST-FORWARD of the public main to one
commit of work that Kevin approved in the cloud editor.

    python tools/cloud_push.py guard     --base <ref> --head <ref>            the public-repo guard only
    python tools/cloud_push.py prepare   --base <ref> --head <ref> [--skip a,b] [--full] [--json out.json]
        every check in one script, on the working tree (which must be at --head):
          guard     the public-repo guard (never skipped)
          package   push_package.py rebuild --base <base>, then check: every call answered, nothing held, nothing undescribed
          spelling  americanize.py --dry-run --live
          prose     prose_check.py on the changed live pages
          lint      lint_site.py
          launch    prelaunch.py (only with --full: it needs the photo tools, i.e. the editor box or a computer)
    python tools/cloud_push.py propose   --sha <sha> --base <sha> [--report out.json]   show it in the editor for approval
    python tools/cloud_push.py push      --sha <sha> --remote <url|path> [--gate github|ruleset] [--github-api URL --slug o/n]
        1. fetch the remote's main; refuse unless main is an ancestor of sha (fast-forward only; main moved -> sync-main)
        2. the guard over main..sha, and (when PUSH_GATE_KEY is here) the Worker's "approved?" as a courtesy
        3. --gate github: push sha to gate/<sha12> so the push-gate Action runs on it; wait for its check run to succeed
        4. git push <remote> <sha>:refs/heads/main   (a plain push: never forced; the ruleset refuses anything else)
        5. remove gate/<sha12>
        Two runs of the same sha at once (the cloud's finish after Approve and the laptop's push watcher) both end 0 with
        main at the sha: a gate branch or a main the other run moved first is not a failure (tools/test_cloud_push_race.py).
    python tools/cloud_push.py sync-main --remote <url|path>                    merge the remote's main (the monthly
        currency-rates commit) into the checked-out work, never a rebase; prints the new head, which needs a new approval

Exit 0 = done / passed. Never prints a secret. There is no --force anywhere, by design.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import push_gate  # noqa: E402

NOWIN = push_gate.NOWIN
SHA = re.compile(r"^[0-9a-f]{40}$")
CHECKS = ["guard", "package", "spelling", "prose", "lint", "launch"]


def say(msg):
    print(msg, flush=True)


def git(repo, *args, check=True, env=None):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, creationflags=NOWIN, env=dict(os.environ, GIT_TERMINAL_PROMPT="0", **(env or {})))
    if check and r.returncode:
        raise SystemExit("cloud_push: git %s failed: %s" % (" ".join(args[:2]), r.stderr.decode("utf-8", "replace").strip()[-300:]))
    return r


def rev(repo, ref):
    return git(repo, "rev-parse", "--verify", ref + "^{commit}").stdout.decode().strip()


def run_check(repo, name, argv, timeout=1800):
    t = time.time()
    try:
        r = subprocess.run([sys.executable] + argv, cwd=repo, capture_output=True, timeout=timeout, creationflags=NOWIN,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        out = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
        ok = r.returncode == 0
    except subprocess.TimeoutExpired:
        out, ok = "timed out", False
    return {"name": name, "ok": ok, "secs": round(time.time() - t, 1), "tail": out[-1500:]}


def prepare(a):
    repo = a.repo
    base, head = rev(repo, a.base), rev(repo, a.head)
    if rev(repo, "HEAD") != head:
        raise SystemExit("cloud_push: check out %s first (the checks read the working tree)" % a.head)
    skip = set(x for x in (a.skip or "").split(",") if x)
    if "guard" in skip:
        raise SystemExit("cloud_push: the guard is never skipped")
    res = []
    probs = push_gate.guard(repo, base, head)
    res.append({"name": "guard", "ok": not probs, "secs": 0, "tail": "\n".join(probs) or "no draft, journal, state or secret in the range"})
    changed = push_gate.changed_paths(repo, base, head)
    pages = [p for p in changed if p.endswith(".html") and os.path.isfile(os.path.join(repo, p)) and not p.startswith(("Drafts/", "archive/"))]
    if "package" not in skip:
        r1 = run_check(repo, "package", [os.path.join("tools", "push_package.py"), "rebuild", "--base", base])
        r2 = run_check(repo, "package", [os.path.join("tools", "push_package.py"), "check"]) if r1["ok"] else r1
        res.append(dict(r2, tail=(r1["tail"][-600:] + "\n" + r2["tail"]) if r1 is not r2 else r2["tail"]))
    if "spelling" not in skip:
        res.append(run_check(repo, "spelling", [os.path.join("tools", "americanize.py"), "--dry-run", "--live"]))
    if "prose" not in skip and pages:
        res.append(run_check(repo, "prose", [os.path.join("tools", "prose_check.py")] + pages))
    if "lint" not in skip:
        res.append(run_check(repo, "lint", [os.path.join("tools", "lint_site.py")]))
    if a.full and "launch" not in skip:
        res.append(run_check(repo, "launch", [os.path.join("tools", "prelaunch.py")]))
    report = {"sha": head, "base": base, "files": len(changed), "pages": pages[:200], "checks": res,
              "skipped": sorted(skip) + ([] if a.full else ["launch (needs the photo tools: --full)"]), "ok": all(r["ok"] for r in res)}
    for r in res:
        say("  %-8s %s  %s" % (r["name"], "ok" if r["ok"] else "FAILED", (r["tail"].split("\n")[-1] if r["tail"] else "")[:160]))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
    say("cloud_push prepare: %s %s..%s, %d files" % ("PASSED" if report["ok"] else "FAILED", base[:12], head[:12], len(changed)))
    return 0 if report["ok"] else 1


def worker_url():
    return (os.environ.get("WORKER_URL") or "https://getswoll.kevindphan.workers.dev").rstrip("/")


def propose(a):
    if not SHA.match(a.sha) or (a.base and not SHA.match(a.base)):
        raise SystemExit("cloud_push: --sha and --base are full 40-hex commit ids")
    summary = {}
    if a.report:
        r = json.load(open(a.report, encoding="utf-8"))
        if r.get("sha") != a.sha or not r.get("ok"):
            raise SystemExit("cloud_push: that report is not a passing prepare of this commit")
        summary = {"files": r.get("files"), "pages": r.get("pages", [])[:50], "checks": [{"name": c["name"], "ok": c["ok"]} for c in r.get("checks", [])],
                   "skipped": r.get("skipped")}
    h = {"Content-Type": "application/json", "User-Agent": "getawayguide-cloud-push/1"}
    if os.environ.get("BLOG_SYNC_KEY"):                  # a computer; in a Claude session the network secret adds the header
        h["X-Blog-Key"] = os.environ["BLOG_SYNC_KEY"]
    body = json.dumps({"sha": a.sha, "base": a.base, "summary": summary}).encode()
    req = urllib.request.Request(worker_url() + "/health?blogsync=push_propose", data=body, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            j = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise SystemExit("cloud_push: the Worker refused the proposal (HTTP %d)" % e.code)
    say("cloud_push propose: %s is waiting for Kevin's Approve in the cloud editor" % a.sha[:12] if j.get("ok") else "cloud_push: %s" % j)
    return 0 if j.get("ok") else 1


def remote_main(repo, remote):
    git(repo, "fetch", "--quiet", remote, "+refs/heads/main:refs/cloud_push/main")
    return rev(repo, "refs/cloud_push/main")


def remote_ref(repo, remote, name):
    """the remote's value of one ref, or None (no fetch, nothing written)"""
    r = git(repo, "ls-remote", remote, name, check=False)
    line = r.stdout.decode("utf-8", "replace").strip().splitlines()[:1] if r.returncode == 0 else []
    return line[0].split()[0] if line and line[0].split() else None


def wait_check(api, slug, sha, token, minutes=15):
    """the push-gate check run on this commit (GitHub's checks API): True when it succeeded, False when it failed"""
    url = api.rstrip("/") + "/repos/%s/commits/%s/check-runs?check_name=push-gate" % (slug, sha)
    h = {"Accept": "application/vnd.github+json", "User-Agent": "getawayguide-cloud-push/1"}
    if token:
        h["Authorization"] = "Bearer " + token
    t_end = time.time() + minutes * 60
    while time.time() < t_end:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=20) as r:
                runs = [c for c in json.loads(r.read().decode("utf-8")).get("check_runs", []) if c.get("name") == "push-gate"]
        except (OSError, ValueError):
            runs = []
        done = [c for c in runs if c.get("status") == "completed"]
        if any(c.get("conclusion") == "success" for c in done):
            return True
        if done and not any(c.get("conclusion") == "success" for c in done):
            return False
        time.sleep(5 if token else 20)          # without a token GitHub allows 60 requests an hour (a public repo's checks)
    return False


def push(a):
    repo = a.repo
    if not SHA.match(a.sha):
        raise SystemExit("cloud_push: --sha is a full 40-hex commit id")
    sha = rev(repo, a.sha)
    main = remote_main(repo, a.remote)
    if git(repo, "merge-base", "--is-ancestor", main, sha, check=False).returncode != 0:
        say("cloud_push: REFUSED, the remote's main (%s) moved and is not part of %s: run sync-main, prepare and ask for a new approval" % (main[:12], sha[:12]))
        return 2
    if main == sha:
        say("cloud_push: main is already at %s" % sha[:12])
        return 0
    probs = push_gate.guard(repo, main, sha)
    if probs:
        for p in probs:
            say("cloud_push: REFUSED, " + p)
        return 3
    if os.environ.get("PUSH_GATE_KEY") and os.environ.get("GATE_URL"):
        yes, why = push_gate.ask_worker(sha)
        if not yes:
            say("cloud_push: REFUSED, Kevin has not approved %s (%s)" % (sha[:12], why))
            return 4
    gate_ref = "refs/heads/gate/" + sha[:12]
    if a.gate == "github":
        r = git(repo, "push", "--quiet", a.remote, sha + ":" + gate_ref, check=False)
        # 2026-12-05: the cloud (Kevin's Approve starts a routine) and this computer's push watcher may push the same sha at
        # the same moment; the other one creating gate/<sha12> first ("reference already exists") is not a failure
        if r.returncode and remote_ref(repo, a.remote, gate_ref) != sha:
            say("cloud_push: could not push the gate branch: " + r.stderr.decode("utf-8", "replace").strip()[-300:])
            return 5
        if r.returncode:
            say("cloud_push: gate/%s was already there (another push of this commit)" % sha[:12])
        say("cloud_push: waiting for push-gate on %s" % sha[:12])
        if not wait_check(a.github_api, a.slug, sha, os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"), a.wait_min):
            git(repo, "push", "--quiet", a.remote, ":" + gate_ref, check=False)
            say("cloud_push: REFUSED, push-gate did not pass on %s" % sha[:12])
            return 6
    # CLOUD_PUSH_SHA (2026-12-04, Kevin: "unblock"): a cloud session's pre-push hook (Drafts/cloud/setup.sh) lets a push to
    # main through only when it comes from here, after the approval check and push-gate above, and only for this exact sha
    r = git(repo, "push", "--porcelain", a.remote, sha + ":refs/heads/main", check=False, env={"CLOUD_PUSH_SHA": sha})      # plain: never forced
    out = (r.stdout + r.stderr).decode("utf-8", "replace")
    if a.gate == "github":
        git(repo, "push", "--quiet", a.remote, ":" + gate_ref, check=False)
    if r.returncode:
        if remote_main(repo, a.remote) == sha:          # another push of this same commit moved main first (git: "cannot lock ref")
            say("cloud_push: main is already at %s (another push of this commit got there first)" % sha[:12])
            return 0
        say("cloud_push: REFUSED by the remote: " + out.strip()[-600:])
        return 7
    after = remote_main(repo, a.remote)
    say("cloud_push: main %s -> %s (fast-forward)" % (main[:12], after[:12]))
    return 0 if after == sha else 8


def sync_main(a):
    """merge the remote's main into the checked-out work: work stays a fast-forward of what the twin holds (no rewrite, so
    no forced push anywhere), and the result is a descendant of main again, so it can fast-forward main once approved"""
    main = remote_main(a.repo, a.remote)
    # the merge writes a commit: a checkout with no identity of its own (a fresh box) commits as the site's bot, never a person
    ident = [] if git(a.repo, "config", "user.email", check=False).stdout.strip() else ["-c", "user.name=getawayguide", "-c", "user.email=noreply@getawayguide.io"]
    r = git(a.repo, *ident, "merge", "--no-edit", "--quiet", "-m", "Merge the public main into work (cloud_push sync-main)", main, check=False)
    if r.returncode:
        git(a.repo, "merge", "--abort", check=False)
        raise SystemExit("cloud_push: main %s does not merge cleanly into work; resolve by hand (%s)"
                         % (main[:12], (r.stdout + r.stderr).decode("utf-8", "replace").strip()[-200:]))
    say("cloud_push sync-main: work is now %s, with main %s in it; push work, prepare it and ask for a new approval" % (rev(a.repo, "HEAD"), main[:12]))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("guard", "prepare"):
        s = sub.add_parser(name)
        s.add_argument("--base", required=True)
        s.add_argument("--head", required=True)
        s.add_argument("--repo", default=".")
        if name == "prepare":
            s.add_argument("--skip")
            s.add_argument("--full", action="store_true")
            s.add_argument("--json")
    s = sub.add_parser("propose")
    s.add_argument("--sha", required=True)
    s.add_argument("--base", default="")
    s.add_argument("--report")
    s = sub.add_parser("push")
    s.add_argument("--sha", required=True)
    s.add_argument("--remote", required=True)
    s.add_argument("--repo", default=".")
    s.add_argument("--gate", choices=["github", "ruleset"], default="github",
                   help="github: wait for the push-gate check on a gate/ branch; ruleset: the remote enforces it at push time")
    s.add_argument("--github-api", default="https://api.github.com")
    s.add_argument("--slug", default="getawayguide/getawayguide")
    s.add_argument("--wait-min", type=int, default=15)
    s = sub.add_parser("sync-main")
    s.add_argument("--remote", required=True)
    s.add_argument("--repo", default=".")
    a = ap.parse_args(argv)
    if a.cmd == "guard":
        probs = push_gate.guard(a.repo, rev(a.repo, a.base), rev(a.repo, a.head))
        for p in probs:
            say("refused: " + p)
        say("guard: %s" % ("FAILED" if probs else "passed"))
        return 1 if probs else 0
    return {"prepare": prepare, "propose": propose, "push": push, "sync-main": sync_main}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())

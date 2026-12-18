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
          package   push_package.py rebuild --base <base>, then check --cloud: every call answered, nothing held, nothing
                    undescribed. The rebuild first LANDS a package whose commits are live in <base> already (its answers and
                    the package archived, a held-back change kept), so a push the cloud made never reopens its old items
                    (launch test 3, B2); check --cloud lists a missing shot of an item with no shoot spec as a note
          spelling  americanize.py --dry-run --live
          prose     prose_check.py on the changed live pages
          lint      lint_site.py
          launch    prelaunch.py (only with --full: it needs the photo tools, i.e. the editor box or a computer)
        Runs in a plain clone of the twin (the "Prepare a push" routine, 2026-12-05): --head work falls back to
        origin/work, a checkout with no push package lists the package check as skipped, and --json stays under 16 KB.
    python tools/cloud_push.py propose   --sha <sha> --base <sha> [--report out.json]   show it in the editor for approval
    python tools/cloud_push.py push      --sha <sha> --remote <url|path> [--gate auto|app|github|ruleset] [--github-api URL --slug o/n]
        1. fetch the remote's main; refuse unless main is an ancestor of sha (fast-forward only; main moved -> sync-main)
        2. the Worker's answer for this sha (approved, unused, within the hour; allow_protected; who moves main), and the
           guard over EVERY commit in main..sha (push_gate.scan: paths, content, guarded files only with Kevin's yes)
        3. push sha to gate/<sha12> (the commit's objects reach the public repo; main does not move)
        4. --gate app (2026-12-05, the Worker says mover "app"; auto picks it): the Worker moves main itself, with its own
           GitHub App, after checking the range again (sync op push_finish). Nothing here can move main.
           --gate github (the legacy path until Kevin set up the App): wait for the push-gate check run on gate/<sha12>,
           then `git push <remote> <sha>:refs/heads/main` (plain, never forced), then tell the Worker (push_finish), which
           checks main on GitHub and spends the approval
        5. remove gate/<sha12>
        Two runs of the same sha at once (the cloud's finish after Approve and the laptop's push watcher) both end 0 with
        main at the sha: a gate branch or a main the other run moved first is not a failure (tools/test_cloud_push_race.py).
    python tools/cloud_push.py sync-main --remote <url|path>                    merge the remote's main (the monthly
        currency-rates commit) into the checked-out work, never a rebase; prints the new head, which needs a new approval

Exit 0 = done / passed. Never prints a secret. There is no --force anywhere, by design.
Exit codes of push: 2 main moved, 3 the guard refused, 4 not approved, 5 the gate branch, 6 push-gate failed, 7 the remote
refused, 8 main is not the sha after the push, 9 the Worker refused to move main (app).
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


def rev_branch(repo, ref):
    """rev(), or origin/<ref> when a plain clone of the twin has no local branch of that name (prepare --head work in a
    clone that checked out main, or work detached)"""
    r = git(repo, "rev-parse", "--verify", "-q", ref + "^{commit}", check=False)
    if r.returncode and not ref.startswith(("origin/", "refs/")):
        r2 = git(repo, "rev-parse", "--verify", "-q", "origin/" + ref + "^{commit}", check=False)
        if r2.returncode == 0:
            return r2.stdout.decode().strip()
    return rev(repo, ref)


REPORT_MAX = 15000          # the routine hands the report back as result.checks, which the Worker takes up to 16 KB


def fit_report(report, limit=REPORT_MAX):
    """keep the report's JSON under `limit` bytes: the page list and the checks' log tails are cut, longest first"""
    size = lambda: len(json.dumps(report, indent=1).encode("utf-8"))
    report["pages_total"] = len(report.get("pages") or [])
    tail, npages = 1500, len(report.get("pages") or [])
    while size() > limit and (tail > 100 or npages > 10):
        tail, npages = max(100, tail // 2), max(10, npages // 2)
        report["pages"] = report["pages"][:npages]
        report["protected"] = report.get("protected", [])[:max(10, npages // 4)]
        for c in report["checks"]:
            c["tail"] = c["tail"][-tail:]
    return report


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
    base, head = rev_branch(repo, a.base), rev_branch(repo, a.head)
    if rev(repo, "HEAD") != head:
        raise SystemExit("cloud_push: check out %s first (the checks read the working tree)" % a.head)
    skip = set(x for x in (a.skip or "").split(",") if x)
    if "guard" in skip:
        raise SystemExit("cloud_push: the guard is never skipped")
    res = []
    t0 = time.time()
    g = push_gate.scan(repo, base, head, allow_protected=True, worker=worker_url())
    probs = g["problems"]
    note = ("\nguarded files (your approval must allow them): " + ", ".join(g["protected"][:10])) if g["protected"] else ""
    res.append({"name": "guard", "ok": not probs, "secs": round(time.time() - t0, 1),
                "tail": ("\n".join(probs) or "no draft, journal, state or secret in %d commits (secrets by %s)" % (g["commits"], g["secrets"])) + note})
    changed = push_gate.changed_paths(repo, base, head)
    pages = [p for p in changed if p.endswith(".html") and os.path.isfile(os.path.join(repo, p)) and not p.startswith(("Drafts/", "archive/"))]
    if "package" not in skip:
        r1 = run_check(repo, "package", [os.path.join("tools", "push_package.py"), "rebuild", "--base", base])
        if not r1["ok"] and "no package.json yet" in r1["tail"]:
            # a plain clone of the twin has no push package: it lives on the laptop (.tmp/push_package) or in the drafts
            # repo's _state, neither of which a clone carries. That is not this commit failing a check.
            skip.add("package (no push package in this checkout)")
        else:
            r2 = run_check(repo, "package", [os.path.join("tools", "push_package.py"), "check", "--cloud"]) if r1["ok"] else r1
            # the landing line first (a long list of undescribed pages after it must not cut it off)
            landed = [ln for ln in r1["tail"].splitlines() if ln.startswith("landed push-")]
            tail = (r1["tail"][-600:] + "\n" + r2["tail"]) if r1 is not r2 else r2["tail"]
            res.append(dict(r2, tail=("\n".join(landed) + "\n" + tail) if landed and landed[0] not in tail else tail))
            for ln in landed:
                say("  " + ln[:300])
    if "spelling" not in skip:
        r = run_check(repo, "spelling", [os.path.join("tools", "americanize.py"), "--dry-run", "--live"])
        # 2026-12-18 (stress test): americanize exits 0 whatever it finds, so this check said ok with British spellings on
        # the pages. Its last line says how many it would change; more than none is a failed check.
        m = re.search(r"would change (\d+) spelling", r["tail"])
        if r["ok"] and (not m or int(m.group(1)) > 0):
            r["ok"] = False
        res.append(r)
    if "prose" not in skip and pages:
        # prose_check.py reads ONE page (its first argument) and exits 0 whatever it finds: every changed page is run, and
        # the line says how many pages and findings (a finding is a note for Kevin, not a refusal: the check stays reported)
        t, tails, nfind = time.time(), [], 0
        ok = True
        for pg in pages[:80]:
            r = run_check(repo, "prose", [os.path.join("tools", "prose_check.py"), pg], timeout=300)
            ok = ok and r["ok"]
            m = re.search(r"(\d+) finding\(s\)", r["tail"])
            n = int(m.group(1)) if m else 0
            nfind += n
            if n or not r["ok"]:
                tails.append("%s: %s" % (pg, r["tail"][-300:]))
        tails.append("%d finding(s) on %d of %d pages" % (nfind, len(tails), len(pages[:80])))
        res.append({"name": "prose", "ok": ok, "secs": round(time.time() - t, 1), "tail": "\n".join(tails)[-1500:]})
    if "lint" not in skip:
        res.append(run_check(repo, "lint", [os.path.join("tools", "lint_site.py")]))
    if a.full and "launch" not in skip:
        res.append(run_check(repo, "launch", [os.path.join("tools", "prelaunch.py")]))
    report = {"sha": head, "base": base, "files": len(changed), "pages": pages[:200], "checks": res, "protected": g["protected"][:50],
              "skipped": sorted(skip) + ([] if a.full else ["launch (needs the photo tools: --full)"]), "ok": all(r["ok"] for r in res)}
    for r in res:
        say("  %-8s %s  %s" % (r["name"], "ok" if r["ok"] else "FAILED", (r["tail"].split("\n")[-1] if r["tail"] else "")[:160]))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(fit_report(report), f, indent=1)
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
                   "skipped": r.get("skipped"), "protected": r.get("protected", [])[:50]}
    # 2026-12-05 (M3): the Worker checks the sha itself (the twin's work head, a fast-forward of the public main) and builds
    # the file list and the guard from GitHub; these checks show in the panel as reported by the proposer
    code, j = worker_call("push_propose", {"sha": a.sha, "base": a.base, "summary": summary}, timeout=120)
    if code != 200:
        raise SystemExit("cloud_push: the Worker refused the proposal (HTTP %d): %s" % (code, str(j.get("error") or "")[:300]))
    say("cloud_push propose: %s is waiting for Kevin's Approve in the cloud editor" % a.sha[:12] if j.get("ok") else "cloud_push: %s" % j)
    return 0 if j.get("ok") else 1


def worker_auth():
    """a computer sends the sync key; the gate key works for the gate's ops; in a Claude session the environment's network
    secret adds the report key for the Worker's host, so nothing is sent from here"""
    h = {"User-Agent": "getawayguide-cloud-push/1"}
    if os.environ.get("BLOG_SYNC_KEY"):
        h["X-Blog-Key"] = os.environ["BLOG_SYNC_KEY"]
    elif os.environ.get("PUSH_GATE_KEY"):
        h["Authorization"] = "Bearer " + os.environ["PUSH_GATE_KEY"]
    return h


def worker_call(op, body=None, query="", timeout=60, base=None):
    """-> (status, json) of a Worker sync op; (0, {}) when it does not answer. Never prints the key."""
    h = worker_auth()
    data = None
    if body is not None:
        h["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    url = (base or worker_url()) + "/health?blogsync=" + op + query
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h, method="POST" if data is not None else "GET"), timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            return e.code, {}
    except (OSError, ValueError):
        return 0, {}


def gate_url():
    return (os.environ.get("GATE_URL") or worker_url()).rstrip("/")


GATE_SAID = {"why": "the Worker did not answer"}      # why gate_info() had no answer, for the refusal's one line


def gate_info(sha):
    """the Worker's answer for this sha: {approved, allow_protected, mover, ...}, or None when it does not answer"""
    code, j = worker_call("push_gate", query="&sha=" + sha, timeout=30, base=gate_url())
    if code == 0 or not isinstance(j, dict) or "approved" not in j:
        # 401/403: this computer sent no key or a wrong one (BLOG_SYNC_KEY is not in a launchd job's environment unless the
        # job sets it). It used to read "did not answer", like a Mac that is offline (stress test 2026-12-18, P06)
        GATE_SAID["why"] = ("the Worker did not answer (offline, or WORKER_URL / GATE_URL is wrong)" if code == 0 else
                            "the Worker answered HTTP %d%s" % (code, ": this computer's key (BLOG_SYNC_KEY or PUSH_GATE_KEY) is missing or wrong" if code in (401, 403) else ""))
        return None
    return j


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
    # the Worker's answer first (2026-12-05): approved AND unused within the hour, whether Kevin allowed guarded files
    # (.github/, push_gate.py, cloud_push.py) on this approval, and who moves main ("app": the Worker itself)
    info = gate_info(sha)
    mode = a.gate
    if mode == "auto":
        mode = "app" if info and info.get("mover") == "app" else "github"
    g = push_gate.scan(repo, main, sha, allow_protected=bool(info and info.get("allow_protected") is True), worker=gate_url())
    if g["problems"]:
        for p in g["problems"]:
            say("cloud_push: REFUSED, " + p)
        return 3
    if info is not None and not info.get("approved"):
        say("cloud_push: REFUSED, Kevin has not approved %s (%s)" % (sha[:12], info.get("why") or info.get("error") or ""))
        return 4
    if mode == "app" and info is None:
        say("cloud_push: REFUSED, %s, and only the Worker moves main (app)" % GATE_SAID["why"])
        return 9
    if mode == "ruleset" and info is None:
        # nothing between here and main asks for Kevin's approval in this mode: the remote's rule cannot know it. With no
        # answer the push used to go on, and against a remote without the rule an unapproved commit moved main (stress
        # test 2026-12-18, P05r)
        say("cloud_push: REFUSED, %s, so Kevin's approval of %s could not be checked" % (GATE_SAID["why"], sha[:12]))
        return 4
    if mode == "github" and info is None:
        say("cloud_push: note, %s; going on, because the push-gate check on GitHub asks it again and decides" % GATE_SAID["why"])
    gate_ref = "refs/heads/gate/" + sha[:12]
    if mode in ("github", "app"):
        r = git(repo, "push", "--quiet", a.remote, sha + ":" + gate_ref, check=False)
        # 2026-12-05: the cloud (Kevin's Approve starts a routine) and this computer's push watcher may push the same sha at
        # the same moment; the other one creating gate/<sha12> first ("reference already exists") is not a failure
        if r.returncode and remote_ref(repo, a.remote, gate_ref) != sha:
            say("cloud_push: could not push the gate branch: " + r.stderr.decode("utf-8", "replace").strip()[-300:])
            return 5
        if r.returncode:
            say("cloud_push: gate/%s was already there (another push of this commit)" % sha[:12])
    if mode == "app":
        # the Worker checks the approval, the fast-forward and the whole range on the public repo, then moves main with its
        # own GitHub App (the ruleset lets nothing else update main); this computer or session holds no path to main
        say("cloud_push: asking the Worker to move main to %s" % sha[:12])
        code, j = worker_call("push_finish", {"sha": sha}, timeout=240, base=gate_url())
        git(repo, "push", "--quiet", a.remote, ":" + gate_ref, check=False)
        after = remote_main(repo, a.remote)
        if code != 200 or not j.get("ok"):
            if after == sha:
                say("cloud_push: main is already at %s (another push of this commit got there first)" % sha[:12])
                return 0
            say("cloud_push: REFUSED by the Worker (HTTP %d): %s" % (code, str(j.get("error") or "no answer")[:400]))
            return 9
        say("cloud_push: main %s -> %s (fast-forward, by the Worker)" % (main[:12], after[:12]))
        return 0 if after == sha else 8
    if mode == "github":
        say("cloud_push: waiting for push-gate on %s" % sha[:12])
        if not wait_check(a.github_api, a.slug, sha, os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"), a.wait_min):
            git(repo, "push", "--quiet", a.remote, ":" + gate_ref, check=False)
            say("cloud_push: REFUSED, push-gate did not pass on %s within %d min%s" % (
                sha[:12], a.wait_min, "" if info is not None else " (%s, so the approval was never confirmed)" % GATE_SAID["why"]))
            return 6
    # CLOUD_PUSH_SHA (2026-12-04, Kevin: "unblock"): a cloud session's pre-push hook (Drafts/cloud/setup.sh) lets a push to
    # main through only when it comes from here, after the approval check and push-gate above, and only for this exact sha
    r = git(repo, "push", "--porcelain", a.remote, sha + ":refs/heads/main", check=False, env={"CLOUD_PUSH_SHA": sha})      # plain: never forced
    out = (r.stdout + r.stderr).decode("utf-8", "replace")
    if mode == "github":
        git(repo, "push", "--quiet", a.remote, ":" + gate_ref, check=False)
    if r.returncode:
        if remote_main(repo, a.remote) == sha:          # another push of this same commit moved main first (git: "cannot lock ref")
            say("cloud_push: main is already at %s (another push of this commit got there first)" % sha[:12])
            spend(sha, info)
            return 0
        say("cloud_push: REFUSED by the remote: " + out.strip()[-600:])
        return 7
    after = remote_main(repo, a.remote)
    say("cloud_push: main %s -> %s (fast-forward)" % (main[:12], after[:12]))
    if after == sha:
        spend(sha, info)
    return 0 if after == sha else 8


def spend(sha, info):
    """the legacy path: tell the Worker main is at the sha, so the approval is used up (the Worker reads main on GitHub
    itself before it believes it). Best effort: the approval runs out within the hour anyway."""
    if info is not None:
        worker_call("push_finish", {"sha": sha, "moved": True}, timeout=60, base=gate_url())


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
    s.add_argument("--gate", choices=["auto", "app", "github", "ruleset"], default="auto",
                   help="auto: what the Worker says (app when its GitHub App moves main, else github); app: push gate/<sha12> and "
                        "the Worker moves main; github: wait for the push-gate check on a gate/ branch; ruleset: the remote "
                        "enforces it at push time")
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

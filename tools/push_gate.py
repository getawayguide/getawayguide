#!/usr/bin/env python3
"""push-gate: may this exact commit become the public site's `main`? (cloud editor v2, phase 7, 2026-12-01)
First live push through the gate: 2026-12-04 (the phase 7 trial, approved by Kevin in the cloud editor).

    python tools/push_gate.py --sha <commit> --base <ref or sha> [--repo .]

Two questions, both must say yes (exit 0; anything else exits 1 with the reason, never a secret):
  1. the public-repo guard over every path the commit range touches (base..sha): no Drafts/, no Journals/, no journal-like
     .md, no editor state (_state/, .tmp/), no .env or key files; and no added line holds a value of a local .env (when one
     exists: on a computer, not in CI)
  2. the cloud editor's Worker: "did Kevin approve exactly this commit within the last hour?" (GATE_URL = the Worker's
     address, PUSH_GATE_KEY = its gate key; the GitHub Action keeps both as Actions secrets)

It is what the `push-gate` GitHub Action runs (.github/workflows/push-gate.yml) and what tools/cloud_push.py checks before
it pushes. The ruleset on `main` (required check push-gate, no bypass) is what makes it binding: see
get apps/.tmp/cloud_editor_v2/phase7/morning.md.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

NOWIN = 0x08000000 if sys.platform == "win32" else 0
# the pre-commit guard's own rule (.git/hooks/pre-commit, 2026-11-30) plus the editor's state, secrets and key files
BLOCK = [
    (re.compile(r"(^|/)Drafts/"), "a draft"),
    (re.compile(r"(^|/)Journals/"), "a trip journal"),
    (re.compile(r"journal[^/]*\.md$", re.I), "a journal-like .md"),
    (re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-(complete|answers|chat)\.md$"), "a journal-like .md"),
    (re.compile(r"(^|/)_state/"), "the editor's state"),
    (re.compile(r"(^|/)\.tmp/"), "a .tmp file"),
    (re.compile(r"(^|/)\.env(\.|$)"), "an .env file"),
    (re.compile(r"\.(pem|key|p12|pfx)$", re.I), "a key file"),
    (re.compile(r"(^|/)id_(rsa|ed25519|ecdsa)(\.pub)?$"), "an ssh key"),
    (re.compile(r"(^|/)(credentials|token|service[-_]account)\.json$", re.I), "a credentials file"),
]
SHA = re.compile(r"^[0-9a-f]{40}$")


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, creationflags=NOWIN)
    if r.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(args[:2]), r.stderr.decode("utf-8", "replace").strip()[-300:]))
    return r.stdout


def changed_paths(repo, base, sha):
    out = git(repo, "diff", "--name-only", "-z", "--no-renames", base, sha)
    return [p for p in out.decode("utf-8").split("\0") if p]


def env_values(repo):
    vals = []
    for p in (os.path.join(repo, ".env"),):
        try:
            for line in open(p, encoding="utf-8"):
                if "=" in line and not line.lstrip().startswith("#"):
                    v = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if len(v) >= 12 and not v.startswith(("G-", "UA-")):          # the analytics ids are public on every page
                        vals.append(v)
        except OSError:
            pass
    return vals


def guard(repo, base, sha):
    """-> list of problems (empty = the range may be public)"""
    probs = []
    for p in changed_paths(repo, base, sha):
        for rx, what in BLOCK:
            if rx.search(p):
                probs.append("%s: %s" % (what, p))
                break
    vals = env_values(repo)
    if vals:
        diff = git(repo, "diff", "--no-color", "-U0", base, sha).decode("utf-8", "replace")
        added = "\n".join(l for l in diff.split("\n") if l.startswith("+") and not l.startswith("+++"))
        if any(v in added for v in vals):
            probs.append("an added line holds a value from .env (a secret)")
    return probs


def ask_worker(sha, url=None, key=None, timeout=20):
    """-> (approved, why). The key goes in a header only."""
    url = (url or os.environ.get("GATE_URL") or "").rstrip("/")
    key = key or os.environ.get("PUSH_GATE_KEY") or ""
    if not url or not key:
        return False, "GATE_URL and PUSH_GATE_KEY are not set"
    req = urllib.request.Request(url + "/health?blogsync=push_gate&sha=" + sha,
                                 headers={"Authorization": "Bearer " + key, "User-Agent": "getawayguide-push-gate/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read().decode("utf-8"))
        except ValueError:
            j = {}
        return False, "the Worker answered %d: %s" % (e.code, j.get("error") or j.get("why") or "")
    except (OSError, ValueError) as e:
        return False, "the Worker did not answer: %s" % type(e).__name__
    return bool(j.get("approved")) and j.get("sha") == sha, j.get("why") or ""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sha", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--no-worker", action="store_true", help="the guard only (cloud_push.py prepare)")
    a = ap.parse_args(argv)
    try:
        sha = git(a.repo, "rev-parse", "--verify", a.sha + "^{commit}").decode().strip()
        base = git(a.repo, "rev-parse", "--verify", a.base + "^{commit}").decode().strip()
    except RuntimeError as e:
        print("push-gate: %s" % e)
        return 1
    probs = guard(a.repo, base, sha)
    for p in probs:
        print("push-gate: refused, " + p)
    if probs:
        return 1
    print("push-gate: the guard passed (%s..%s)" % (base[:12], sha[:12]))
    if a.no_worker:
        return 0
    yes, why = ask_worker(sha)
    print("push-gate: %s (%s)" % ("APPROVED by Kevin" if yes else "NOT approved", why))
    return 0 if yes else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""drafts_remote_sync.py: a clash on a GITHUB_WINS file (the to-do list) keeps GitHub's side with nothing set aside,
while a clash on a draft is still set aside for a person to merge (Kevin, 2026-12-21). Scratch repos only.

    python tools/test_drafts_remote_github_wins.py
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import drafts_remote_sync as m  # noqa: E402

FAILS = []


def ok(name, cond, info=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(info)[:300]))
    if not cond:
        FAILS.append(name)


def sh(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def write(root, rel, text):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def commit(root, msg):
    sh(root, "add", "-A")
    sh(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", msg)


def todo(status, summary):
    return json.dumps({"items": [{"id": "round-x", "status": status, "summary": summary}]}, indent=1) + "\n"


def world(tmp, todo_clash=True, draft_clash=False, gh_deletes_todo=False):
    origin, cloud, mac = (Path(tmp) / n for n in ("origin.git", "cloud", "mac"))
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    sh(tmp, "clone", "-q", str(origin), str(cloud))
    write(cloud, "_state/queue/kevin_todo.json", todo("new", "10 changes waiting"))
    write(cloud, "Upcoming/x/page.html", "<p>one</p>\n<p>two</p>\n")
    commit(cloud, "base")
    sh(cloud, "push", "-q", "origin", "HEAD:main")
    sh(tmp, "clone", "-q", str(origin), str(mac))
    # GitHub (the cloud editor) moves on
    if gh_deletes_todo:
        (cloud / "_state/queue/kevin_todo.json").unlink()
    elif todo_clash:
        write(cloud, "_state/queue/kevin_todo.json", todo("done", "8 of 10 changes. Applied."))
    if draft_clash:
        write(cloud, "Upcoming/x/page.html", "<p>one, cloud</p>\n<p>two</p>\n")
    commit(cloud, "cloud edits")
    sh(cloud, "push", "-q", "origin", "HEAD:main")
    # the Mac commits its own view of the same lines
    write(mac, "_state/queue/kevin_todo.json", todo("new", "5 of 10 changes waiting"))
    if draft_clash:
        write(mac, "Upcoming/x/page.html", "<p>one, mac</p>\n<p>two</p>\n")
    write(mac, "Upcoming/x/other.html", "<p>a Mac draft</p>\n")
    commit(mac, "Editor state")
    sh(mac, "fetch", "-q", "origin")
    m.DRAFTS, m.STATE = mac, Path(tmp) / "state"
    m.LOG, m.ALERT, m.WT = m.STATE / "sync.log", m.STATE / "ALERT.txt", m.STATE / "rebase-worktree"
    return mac


def run():
    with tempfile.TemporaryDirectory() as tmp:
        mac = world(tmp)
        new, aside = m.rebase_onto_remote(sh(mac, "rev-parse", "HEAD"))
        got = sh(mac, "show", new + ":_state/queue/kevin_todo.json")
        ok("G1 a to-do clash keeps GitHub's text", "8 of 10 changes. Applied." in got, got)
        ok("G2 nothing is set aside for it", aside == [], aside)
        ok("G3 no copies written", not (m.conflicts_dir()).exists() or not any(m.conflicts_dir().iterdir()),
           list(m.conflicts_dir().iterdir()) if m.conflicts_dir().exists() else [])
        ok("G4 the Mac's other work in that commit still moves", sh(mac, "show", new + ":Upcoming/x/other.html") == "<p>a Mac draft</p>")
        ok("G5 the log says what happened", "GitHub's side kept" in m.LOG.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory() as tmp:
        mac = world(tmp, draft_clash=True)
        new, aside = m.rebase_onto_remote(sh(mac, "rev-parse", "HEAD"))
        ok("D1 a draft clash is still set aside", [a["path"] for a in aside] == ["Upcoming/x/page.html"], aside)
        ok("D2 its Mac text is kept in conflicts/", any("one, mac" in (m.conflicts_dir() / a["laptop"]).read_text(encoding="utf-8")
                                                        for a in aside if a.get("laptop")))
        ok("D3 and the to-do in the same commit still takes GitHub's side",
           "8 of 10" in sh(mac, "show", new + ":_state/queue/kevin_todo.json"))

    with tempfile.TemporaryDirectory() as tmp:
        mac = world(tmp, gh_deletes_todo=True)
        new, aside = m.rebase_onto_remote(sh(mac, "rev-parse", "HEAD"))
        files = sh(mac, "ls-tree", "-r", "--name-only", new).split("\n")
        ok("X1 GitHub deleted the to-do: it stays deleted, nothing set aside",
           "_state/queue/kevin_todo.json" not in files and aside == [], (files, aside))

    with tempfile.TemporaryDirectory() as tmp:
        mac = world(tmp, todo_clash=False)
        new, aside = m.rebase_onto_remote(sh(mac, "rev-parse", "HEAD"))
        ok("N1 no clash: the Mac's to-do change goes through as before",
           "5 of 10" in sh(mac, "show", new + ":_state/queue/kevin_todo.json") and aside == [], aside)

    ok("L1 only derived files are on the list", m.GITHUB_WINS == {"_state/queue/kevin_todo.json"}, m.GITHUB_WINS)
    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(run())

"""Keep the cloud copy of Shadow's reviewer files current (cloud editor phase 6, 2026-12-04).

Shadow's brief, model and rules live in .tmp/kevin_reviewer/ on the XPS, where the after-article step refreshes them.
The cloud routine ("Shadow pass", claude.ai/code) reads a copy in the private drafts repo, Drafts/_state/shadow/reviewer/.
This copies any file that changed and commits it to the drafts repo (drafts-remote-sync pushes it). Idempotent; prints
one line. Run from the hourly away-queue tick, or by hand after a Shadow refresh.

    python tools/sync_shadow_reviewer.py [--dry-run]
"""
import filecmp
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / ".tmp" / "kevin_reviewer"
DRAFTS = ROOT / "Drafts"
DST = DRAFTS / "_state" / "shadow" / "reviewer"
FILES = ["brief.md", "model.md", "writer_rules.md", "rubric_v2.md", "shadow_lessons.md", "after_article.md"]


def wanted():
    out = [SRC / f for f in FILES if (SRC / f).is_file()]
    out += sorted(SRC.glob("*.py"))
    rules = SRC / "rules"
    if rules.is_dir():
        out += sorted(p for p in rules.rglob("*") if p.is_file())
    return out


def main(argv):
    dry = "--dry-run" in argv
    changed = []
    for src in wanted():
        rel = src.relative_to(SRC)
        dst = DST / rel
        if dst.is_file() and filecmp.cmp(src, dst, shallow=False):
            continue
        changed.append(str(rel).replace("\\", "/"))
        if not dry:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    if not changed:
        print("shadow reviewer: cloud copy current")
        return 0
    if dry:
        print("shadow reviewer: would update " + ", ".join(changed))
        return 0
    git = ["git", "-C", str(DRAFTS), "-c", "user.name=getawayguide", "-c", "user.email=noreply@getawayguide.io"]
    subprocess.run(git + ["add", "--", "_state/shadow/reviewer"], check=True)
    msg = "Shadow reviewer files refreshed for the cloud routine: " + ", ".join(changed[:8])
    r = subprocess.run(git + ["commit", "-q", "-m", msg, "--", "_state/shadow/reviewer"])
    print("shadow reviewer: updated " + ", ".join(changed) + ("" if r.returncode == 0 else " (commit failed)"))
    return r.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

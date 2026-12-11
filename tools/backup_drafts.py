#!/usr/bin/env python3
"""Weekly backup of the local-only Drafts repo as a git bundle in OneDrive (Kevin, 2026-11-21).

The Drafts repo is never pushed (its parent repo is public), so it was the only copy of every unpublished
draft. A bundle is one file holding the whole history; restore with `git clone <bundle> Drafts`.
Keeps the newest KEEP bundles.   python tools/backup_drafts.py [--keep N]
"""
import os, subprocess, sys, datetime, glob

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRAFTS = os.path.join(ROOT, "Drafts")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths                     # noqa: E402  OneDrive is ~/OneDrive on the XPS, ~/Library/CloudStorage/OneDrive-* on a Mac
# on a Mac that has moved to iCloud Drive (paths.CLOUD_DOCS), the bundles go there; the XPS keeps OneDrive
DEST = os.path.join(str(paths.ICLOUD if paths.CLOUD_DOCS == paths.ICLOUD else paths.ONEDRIVE), "Backups", "Drafts repo")
KEEP = int(sys.argv[sys.argv.index("--keep") + 1]) if "--keep" in sys.argv[:-1] else 4


def main():
    os.makedirs(DEST, exist_ok=True)
    out = os.path.join(DEST, "drafts-%s.bundle" % datetime.date.today().isoformat())
    tmp = out + ".part"
    subprocess.run(["git", "-C", DRAFTS, "bundle", "create", tmp, "--all"], check=True, capture_output=True)
    v = subprocess.run(["git", "-C", DRAFTS, "bundle", "verify", tmp], capture_output=True, text=True)
    if v.returncode != 0:
        os.remove(tmp)
        sys.exit("bundle failed to verify: " + (v.stderr or v.stdout).strip()[-300:])
    os.replace(tmp, out)
    old = sorted(glob.glob(os.path.join(DEST, "drafts-*.bundle")))[:-KEEP]
    for f in old:
        os.remove(f)
    print("backed up Drafts -> %s (%.0f MB, verified); removed %d older" % (out, os.path.getsize(out) / 1e6, len(old)))


if __name__ == "__main__":
    main()

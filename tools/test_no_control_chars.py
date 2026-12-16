#!/usr/bin/env python3
"""No raw control bytes in the site's code. A regex escape like \\b saved as the byte 0x08 still
parses, but matches nothing: the editor's placeholder-hero search and prose_check's block
opener were both dead this way until 2026-12-16 (Kevin's Bizerte and Djerba covers never
reached their pages). Tabs, newlines and carriage returns are fine.

    python tools/test_no_control_chars.py
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BAD = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    print("  %s  %s%s" % ("ok  " if ok else "FAIL", name, ("\n        " + detail) if (detail and not ok) else ""))
    passed, failed = passed + bool(ok), failed + (not ok)


def main():
    # the test sees itself fire: a planted byte is caught
    check("a planted 0x08 is caught", bool(BAD.search(b'r"<p\x08"')))
    check("tab, newline and CR pass", not BAD.search(b"a\tb\nc\r\n"))
    out = subprocess.run(["git", "ls-files", "*.py", "*.js", "*.html", "*.css"], cwd=str(ROOT),
                         capture_output=True, text=True).stdout.split()
    files = [f for f in out if (ROOT / f).is_file()]
    check("the repo lists code files", len(files) > 20, "%d files" % len(files))
    for f in files:
        b = (ROOT / f).read_bytes()
        hits = [m.start() for m in BAD.finditer(b)]
        if hits:
            line = b.count(b"\n", 0, hits[0]) + 1
            check("no control bytes in %s" % f, False, "%d byte(s), first at line %d: %r" % (len(hits), line, b[max(0, hits[0] - 30):hits[0] + 10]))
    check("no control bytes in %d code files" % len(files), failed == 0)
    print("=" * 70)
    print("  %d checks, %d failed" % (passed + failed, failed))
    print("=" * 70)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

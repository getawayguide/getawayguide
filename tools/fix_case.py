"""
Fix case-sensitivity bugs in image src paths across all article HTML pages.

On Windows, Path.exists() is case-insensitive, so the revert script may have
written paths like hectors-tour-2.JPG when the real file is hectors-tour-2.jpg.
GitHub Pages (Linux) is case-sensitive and will 404 on the wrong case.

This script:
1. Scans all src="../Images/..." refs in every country's article pages (*/*.html)
2. For each, does a case-sensitive lookup of the real filename on disk
3. Rewrites the path with the exact on-disk filename and extension
"""

import re
import os
import sys
from pathlib import Path
from urllib.parse import unquote

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'tools'))
import xplat   # noqa: E402  fold_name: s.lower() on Windows; NFC first on macOS, whose Finder names are NFD

# Cache: dir -> {lower_name: real_name}
_dir_cache = {}

def real_filename(directory: Path, name: str) -> str | None:
    """Return the real on-disk filename (preserving case) for a given name."""
    key = str(directory)
    if key not in _dir_cache:
        try:
            _dir_cache[key] = {xplat.fold_name(e): e for e in os.listdir(directory)}
        except FileNotFoundError:
            _dir_cache[key] = {}
    return _dir_cache[key].get(xplat.fold_name(name))


def fix_src(src: str) -> str:
    """Given a src like ../Images/El Salvador/X/Y.JPG, return corrected case."""
    if not src.startswith('../Images/'):
        return src
    rel = src[3:]  # strip ../   → Images/El Salvador/X/Y.JPG
    # decoded for the disk: the editor writes El%20Salvador, and an encoded path was never found, so a
    # space-named country's photos were reported MISSING and never case-checked (2026-10-16)
    path = BASE / unquote(rel)
    directory = path.parent
    name = path.name
    real = real_filename(directory, name)
    if real is None:
        print(f'  MISSING: {src}')
        return src
    if not xplat.IS_WIN:
        real = xplat.nfc(real)            # write the composed form GitHub Pages serves, never a Mac's NFD
    if real != name:
        enc_name = src.rsplit('/', 1)[1]
        corrected = src[:-len(enc_name)] + real.replace(' ', '%20')
        print(f'  FIXED: {name!r} -> {real!r}')
        return corrected
    return src


# --page <repo path>: that one page only (the compress queue's run for one article must not rewrite another
# article that is open in the editor, 2026-10-16)
PAGE = sys.argv[sys.argv.index('--page') + 1] if '--page' in sys.argv[:-1] else None
pages = [BASE / PAGE] if PAGE else list(BASE.glob('*/*.html'))   # all country/article pages
SRC_PAT = re.compile(r'src="(\.\./Images/[^"]+)"')

total_fixed = 0
for page in sorted(pages):
    html = page.read_text(encoding='utf-8', newline='')     # the page's own line endings (CRLF pages, 2026-11-06)
    original = html

    def replace_src(m):
        fixed = fix_src(m.group(1))
        return f'src="{fixed}"'

    html = SRC_PAT.sub(replace_src, html)
    if html != original:
        page.write_text(html, encoding='utf-8', newline='')
        n = sum(1 for a, b in zip(
            SRC_PAT.findall(original), SRC_PAT.findall(html)) if a != b)
        print(f'  Saved: {page.name}')
        total_fixed += 1

print(f'\nDone. {total_fixed} pages updated.')

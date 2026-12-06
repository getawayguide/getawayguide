#!/usr/bin/env python3
"""Put the email sign-up's empty slot on the home page and at the end of every live guide (2026-11-21).

The sign-up itself lives in ONE file, signup.js at the site root. Its first line,

    var KIT_FORM_ACTION = '';

is the switch: empty, nothing is drawn anywhere; Kevin pastes his Kit form's action URL there and every slot fills
with the block on the next publish. This tool only writes the slots and the script tag, so it is safe to run with the
switch off (an empty <div> has no size: the pages look exactly as before).

    <div class="gg-su" data-su="guide"></div>     guides: after the "Last updated" footnote, right before Explore More
                                                   (else the article body's last line)
    <div class="gg-su" data-su="home"></div>      index.html: right after the bio, before the footer
    <script src="../signup.js" defer></script>    before </body>

"Guides" are the live articles that are not field notes (the In-Depth Guide pages: city and region guides, top 10s,
itineraries). Field notes and Drafts are left alone. Redirect stubs are skipped.

The editor draws a slot as one read-only block (editor.html, signupBlock; tools/test_editor_signup_block.py).
tools/updated_line.py keeps the footnote before the slot, and tools/explore_more.py re-appends its section after it.

    python tools/newsletter_signup.py              # dry run: what would change
    python tools/newsletter_signup.py --apply      # write it
    python tools/newsletter_signup.py --check      # exit 1 if a page is missing its slot or script (the lint)
    python tools/newsletter_signup.py --status     # is the switch in signup.js on?
    python tools/newsletter_signup.py --pages greece/meteora.html --apply
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import updated_line as ul  # noqa: E402  (live_pages, read, write, is_article, _close_of)

ROOT = ul.ROOT
HOME = "index.html"
SLOT = '<div class="gg-su" data-su="%s"></div>'
SLOT_RE = re.compile(r'[ \t]*<div class="gg-su"[^>]*>\s*</div>[ \t]*(?:\r?\n)?')
SCRIPT = '<script src="%ssignup.js" defer></script>'
SCRIPT_RE = re.compile(r'[ \t]*<script src="(?:\.\./)*signup\.js"[^>]*></script>[ \t]*(?:\r?\n)?')
FN_RE = re.compile(r'<h1 class="fn-hero-title"')
BIO_RE = re.compile(r'<div class="sec pad gg-bio"')
ACTION_RE = re.compile(r"^var KIT_FORM_ACTION\s*=\s*'([^']*)'", re.M)


def is_guide(rel, text):
    return ul.is_article(text) and not FN_RE.search(text) and "/" in rel


def targets(only=None):
    out = []
    for rel in ul.live_pages():
        if only and rel not in only:
            continue
        text = ul.read(ROOT / rel)
        if rel == HOME:
            out.append((rel, "home"))
        elif is_guide(rel, text):
            out.append((rel, "guide"))
    return out


def status():
    """(on, value) from signup.js"""
    p = ROOT / "signup.js"
    if not p.exists():
        return False, None
    m = ACTION_RE.search(p.read_text(encoding="utf-8"))
    v = (m.group(1).strip() if m else "")
    return bool(re.fullmatch(r"\d+|https://\S+", v)), v


def _indent_before(s, at):
    ls = s.rfind("\n", 0, at) + 1
    return ls, s[ls:at]


def place(rel, kind, text):
    """(new_text, None) or (text, reason)"""
    nl = "\r\n" if "\r\n" in text else "\n"
    s = SLOT_RE.sub("", text)
    s = SCRIPT_RE.sub("", s)
    slot = SLOT % kind
    if kind == "home":
        m = BIO_RE.search(s)
        end = ul._close_of(s, m.start()) if m else None
        if end is None:
            return text, "no bio section on the home page"
        at = end + len("</div>")
        ls, before = _indent_before(s, m.start())
        ind = re.match(r"[ \t]*", before).group(0)
        s = s[:at] + nl + ind + slot + s[at:]
    else:
        m = ul.XM_RE.search(s)
        if m:
            at = m.start()
        else:
            a = ul.ARTICLE_RE.search(s)
            at = ul._close_of(s, a.start()) if a else None
            if at is None:
                return text, "no article body"
        ls, before = _indent_before(s, at)
        if before.strip():                        # mid-line: a line of its own, indented like the body's children
            s = s[:at] + nl + "  " + slot + nl + s[at:]
        else:
            ind = before
            if not ind:                           # Explore More sits at column 0: take the footnote's indent above
                prev = s.rfind("\n", 0, max(ls - 1, 0)) + 1
                ind = re.match(r"[ \t]*", s[prev:ls]).group(0) or "  "
            s = s[:ls] + ind + slot + nl + s[ls:]
    prefix = "../" * rel.count("/")
    b = s.rfind("</body>")
    if b < 0:
        return text, "no </body>"
    s = s[:b] + SCRIPT % prefix + nl + s[b:]
    return s, None


def check_page(rel, kind, text):
    """the problems with one page's slot and script, [] when right"""
    probs = []
    slots = re.findall(r'<div class="gg-su" data-su="(\w+)"></div>', text)
    if slots != [kind]:
        probs.append("slot %s (want one %s slot)" % (slots or "missing", kind))
    if len(re.findall(r'<script src="(?:\.\./)*signup\.js" defer></script>', text)) != 1:
        probs.append("signup.js script tag missing or doubled")
    if kind == "guide" and slots:
        i = text.find('<div class="gg-su"')
        m = ul.XM_RE.search(text)
        if m and not (i < m.start() and not text[i:m.start()].replace(SLOT % "guide", "", 1).strip()):
            probs.append("slot is not right before Explore More")
    return probs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--pages", nargs="*")
    ap.add_argument("--root", help="treat this folder as the site root (tests)")
    a = ap.parse_args()
    global ROOT
    if a.root:
        ROOT = ul.ROOT = Path(a.root).resolve()
    out = sys.stdout.buffer
    say = lambda t: out.write((t + "\n").encode("utf-8"))
    on, val = status()
    if a.status:
        say("sign-up %s (signup.js KIT_FORM_ACTION = %r)" % ("ON" if on else "OFF", val))
        return 0
    pages = targets(set(a.pages) if a.pages else None)
    if a.check:
        bad = 0
        for rel, kind in pages:
            pr = check_page(rel, kind, ul.read(ROOT / rel))
            if pr:
                bad += 1
                say("MISSING %s: %s" % (rel, "; ".join(pr)))
        say("%d pages checked, %d with problems; sign-up %s" % (len(pages), bad, "ON" if on else "OFF"))
        return 1 if bad else 0
    changed = 0
    for rel, kind in pages:
        text = ul.read(ROOT / rel)
        new, why = place(rel, kind, text)
        if why:
            say("SKIP %s: %s" % (rel, why))
            continue
        if new != text:
            changed += 1
            say(("wrote " if a.apply else "would write ") + rel)
            if a.apply:
                ul.write(ROOT / rel, new)
    say("%d of %d pages %s; sign-up %s" % (changed, len(pages), "changed" if a.apply else "would change", "ON" if on else "OFF (signup.js has no Kit URL)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

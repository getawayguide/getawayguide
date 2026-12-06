# -*- coding: utf-8 -*-
"""Find, per page, the last commit that changed the VISIBLE PROSE (not markup/assets).

`git log -1 <file>` is useless as a dateModified here: sitewide passes (image pipeline,
local flags, link previews) touched all 48 pages on the same day, so every page would claim
to have been updated 2026-08-04. That is both untrue and exactly the bulk-refresh pattern
you do not want to hand a search engine.

So walk each file's history newest->oldest, strip tags/attributes to leave only the words a
reader sees, and report the newest commit where those words actually differ.

    py tools/seo/seo_content_dates.py   (moved from .tmp/ 2026-12-05 so the cloud box's pack carries it)
"""
import datetime, json, re, subprocess, sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import os
# tools/seo/<this file> -> the site root. Run from anywhere: the paths below are relative to the root.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))

TAG = re.compile(r"<(script|style)\b.*?</\1>", re.S | re.I)
STRIP = re.compile(r"<[^>]+>")
WS = re.compile(r"\s+")


SECTION = re.compile(r'<div class="fn-section\b.*?(?=<footer|</body)', re.S)
H1 = re.compile(r"<h1\b.*?(?=<footer|</body)", re.S)


def visible(html):
    """The words a reader sees IN THE ARTICLE BODY, normalised.

    Scoped deliberately: the nav and footer are shared boilerplate, so sitewide passes
    (removing the affiliate disclosure, adding the interactive-map nav entry) changed the
    visible text of all 48 pages on one day. Diffing the whole document therefore reports
    every page as freshly edited, which is the opposite of what dateModified should mean.
    """
    m = SECTION.search(html) or H1.search(html)
    s = m.group(0) if m else html
    s = TAG.sub(" ", s)
    # Launch-generated blocks are not the page's prose: the Explore More cards are picked again over every live page at
    # each launch, and the "Last updated" footnote and the field-notes guide cards are written by tools. Counting them
    # dated ~50 pages to the North Macedonia push (Serbia launch, 2026-11-13).
    s = re.sub(r'<section class="xm[ "].*?<!-- /explore-more -->', " ", s, flags=re.S)
    s = re.sub(r'<section class="xm[ "].*?</section>', " ", s, flags=re.S)
    s = re.sub(r'<div class="[^"]*gg-updated[^"]*"[^>]*>.*?</div>', " ", s, flags=re.S)
    s = re.sub(r'<a class="gb-card".*?<!-- /gb-card -->', " ", s, flags=re.S)
    # A city map's text counts: adding a map is a real update for a reader (Hungary, Serbia, Montenegro,
    # Switzerland and Tanzania are dated by theirs), so maps are deliberately NOT excluded here.
    s = STRIP.sub(" ", s)
    s = WS.sub(" ", s).strip()
    # a word wrapped in a link leaves a space where its closing tag was ("Armenia !"), which read
    # as an edit (Colombia, 2026-10-02): no space before closing punctuation
    s = re.sub(r" (?=[!?.,;:)\]])", "", s)
    return same_spelling(s)


import americanize as AM


def same_spelling(text):
    """British spellings folded to American before two versions are compared. The 2026-09-24
    spelling sweep (tools/americanize.py) changed words on every page it touched, so this
    script dated ten field-notes pages to that one day: the bulk refresh dateModified must not
    claim (Kevin, 2026-10-02: "those are fine"). Folded the same way on both sides, a
    spelling-only commit compares equal and any real wording change still differs."""
    text = AM.WORD.sub(lambda m: AM.match_case(m.group(0), AM.AMER[m.group(0).lower()])
                       if m.group(0).lower() in AM.AMER else m.group(0), text)
    return AM.OUR_RX.sub(lambda m: AM.match_case(m.group(0), m.group(1) + "or" + m.group(2)), text)


def run(args):
    return subprocess.run(args, capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


def main():
    os.chdir(ROOT)
    import git_history          # no history (the cloud box ships without .git) dates nothing: stop, don't write {}
    git_history.require(ROOT, "seo_content_dates.py")
    files = sorted(f for f in run(["git", "ls-files", "*.html"]).split()
                   if not f.startswith(("Drafts/", ".tmp/", "archive/")))
    out = {}
    for f in files:
        log = [l for l in run(["git", "log", "--format=%H %ad", "--date=short",
                               "--", f]).splitlines() if l.strip()]
        if not log:
            # A page published today has no commits yet, so git can tell us nothing. It is
            # being published now, so today is the honest answer for both dates. Without
            # this every freshly published country silently gets no Article dates at all.
            today = datetime.date.today().isoformat()
            out[f] = {"published": today, "content_modified": today,
                      "file_modified": today, "commits": 0}
            print("  %-40s pub %s | prose %s | (no commits yet, newly published)"
                  % (f, today, today))
            continue
        shas = [l.split()[0] for l in log]
        dates = [l.split()[1] for l in log]
        added = dates[-1]
        # log is newest -> oldest. The last real edit is the NEWEST commit i whose visible
        # text differs from its predecessor i+1. Compare lazily so pages whose top commit
        # already changed the prose cost two `git show`s, not one per commit.
        content_date = added
        cache = {}

        def vis(i):
            if i not in cache:
                cache[i] = visible(run(["git", "show", "%s:%s" % (shas[i], f)]))
            return cache[i]

        for i in range(len(shas) - 1):
            if vis(i) != vis(i + 1):
                content_date = dates[i]
                break
        out[f] = {"published": added, "content_modified": content_date,
                  "file_modified": log[0].split()[1], "commits": len(log)}
        print("  %-40s pub %s | prose %s | file %s | %d commits"
              % (f, added, content_date, log[0].split()[1], len(log)))
    os.makedirs(".tmp", exist_ok=True)
    json.dump(out, open(".tmp/seo_dates.json", "w", encoding="utf-8"), indent=1)
    print("\nwrote .tmp/seo_dates.json")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Convert British spellings to American in field-notes PROSE.

Kevin is American, so the writing has to read in his voice. Drafts assembled from mixed
sources pick up British forms (harbour, centre, travelling, customisation).

Two protections, because a blind find/replace would corrupt real names:
  1. Only PROSE is touched. Everything inside a tag (href, alt, title) and inside
     <style>/<script> is masked out first, so URLs and embedded map code can't match.
  2. A capitalised British word preceded by another capitalised word is treated as part of a
     PROPER NAME and left alone ("Viaduct Harbour", "Lady Janes Ice Cream Parlour"), as are
     any phrases in KEEP.

  python tools/americanize.py --dry-run        # report only
  python tools/americanize.py                  # apply to all drafts
  python tools/americanize.py japan            # one draft
"""
import argparse, glob, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prose_rules
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# British -> American. -ise verbs are expanded to their inflections automatically below.
BASE = [
    ("colour", "color"), ("harbour", "harbor"), ("favourite", "favorite"), ("favour", "favor"),
    ("neighbour", "neighbor"), ("flavour", "flavor"), ("behaviour", "behavior"),
    ("labour", "labor"), ("rumour", "rumor"), ("honour", "honor"), ("humour", "humor"),
    ("odour", "odor"), ("vapour", "vapor"), ("savour", "savor"), ("splendour", "splendor"),
    ("glamour", "glamor"), ("parlour", "parlor"), ("armour", "armor"), ("harbours", "harbors"),
    ("centre", "center"), ("theatre", "theater"), ("metre", "meter"), ("litre", "liter"),
    ("fibre", "fiber"), ("sombre", "somber"), ("calibre", "caliber"), ("spectre", "specter"),
    ("centres", "centers"), ("theatres", "theaters"), ("metres", "meters"), ("litres", "liters"),
    ("analyse", "analyze"), ("paralyse", "paralyze"),
    ("travelled", "traveled"), ("travelling", "traveling"), ("traveller", "traveler"),
    ("travellers", "travelers"), ("cancelled", "canceled"), ("cancelling", "canceling"),
    ("labelled", "labeled"), ("marvellous", "marvelous"), ("jewellery", "jewelry"),
    ("modelled", "modeled"), ("fuelled", "fueled"), ("signalled", "signaled"),
    ("worshipper", "worshiper"), ("worshippers", "worshipers"), ("worshipped", "worshiped"),
    ("worshipping", "worshiping"),
    ("defence", "defense"), ("offence", "offense"), ("licence", "license"),
    ("grey", "gray"), ("aluminium", "aluminum"), ("programme", "program"),
    ("storey", "story"), ("storeys", "stories"), ("kerb", "curb"), ("tyre", "tire"),
    ("draught", "draft"), ("cosy", "cozy"), ("whilst", "while"), ("amongst", "among"),
    ("speciality", "specialty"), ("specialities", "specialties"),
    ("pyjamas", "pajamas"), ("moustache", "mustache"), ("plough", "plow"),
    ("sceptical", "skeptical"), ("manoeuvre", "maneuver"), ("catalogue", "catalog"),
    ("mould", "mold"), ("smoulder", "smolder"), ("enrol", "enroll"), ("fulfil", "fulfill"),
    ("instalment", "installment"), ("skilful", "skillful"), ("wilful", "willful"),
    ("aeroplane", "airplane"), ("doughnut", "donut"), ("practise", "practice"),
]
# verbs where British -ise is genuinely wrong in US English (NOT advertise/surprise/etc.)
ISE = ["real", "organ", "recogn", "special", "apolog", "memor", "priorit", "custom",
       "maxim", "minim", "emphas", "summar", "social", "util", "civil", "modern",
       "acclimat", "energ", "normal", "final", "critic", "author", "capital"]
for stem in ISE:
    for suf_b, suf_a in [("ise", "ize"), ("ised", "ized"), ("ising", "izing"),
                         ("isation", "ization"), ("isations", "izations"), ("iser", "izer")]:
        BASE.append((stem + suf_b, stem + suf_a))

KEEP = ["Viaduct Harbour", "Lady Janes Ice Cream Parlour", "Lady Jane's Ice Cream Parlour",
        # proper names the capitalized-neighbor rule misses because a lowercase word sits next to them (2026-11-21)
        "Works of Defence",   # UNESCO "Venetian Works of Defence" (Kotor)
        "the Endeavour",      # Captain Cook's ship (Cairns, Cape Tribulation)
        "HMS Endeavour", "Endeavour River"]

# The -our family in ONE pass, with whatever suffix it is wearing. The list above grew
# harbours, centres, theatres, metres, litres, storeys and specialities one at a time, each
# added the day someone tripped over it, and it still missed neighbourhood -- which was
# sitting on el-salvador-itinerary.html, live. The American form is always the same suffix on
# the -or stem, so this needs no word list: colourful, neighbourhood, flavours, labourer,
# savoury and honoured all follow from their stem.
#
# The stems are spelled out rather than matching any "...our" precisely so that hour, tour,
# four, flour, your, sour, pour, devour, contour and velour cannot match.
OUR_RX = re.compile(
    r"\b(col|harb|fav|neighb|flav|behavi|lab|rum|hon|hum|od|vap|sav|splend|glam|parl|arm|endeav)"
    r"our(\w*)\b", re.I)

# Travel writing is full of distances, and the -re plurals above stop at metre/metres.
for _pre in ("kilo", "centi", "milli"):
    BASE.append((_pre + "metre", _pre + "meter"))
    BASE.append((_pre + "metres", _pre + "meters"))

BLOCK = re.compile(r"<(style|script)\b.*?</\1>", re.S | re.I)
TAG = re.compile(r"<[^>]+>")


def mask(html):
    """Positions that are prose (True) vs markup/code (False)."""
    ok = [True] * len(html)
    for rx in (BLOCK, TAG):
        for m in rx.finditer(html):
            for i in range(m.start(), m.end()):
                ok[i] = False
    for phrase in KEEP:
        for m in re.finditer(re.escape(phrase), html):
            for i in range(m.start(), m.end()):
                ok[i] = False
    return ok


def match_case(src, repl):
    if src.isupper(): return repl.upper()
    if src[0].isupper(): return repl[0].upper() + repl[1:]
    return repl


# Tokenise once and look each word up, instead of scanning the page once PER WORD. The
# loop this replaced ran re.finditer for every BASE entry on every page: 224 patterns x
# 50 live pages = 11,200 scans of ~200KB of single-line HTML with re.I, which came to 109
# SECONDS -- and it ran on the way into the editor, where two invisible minutes under
# pythonw read as "the shortcut is broken". (A single 224-way alternation was the first
# fix and still cost a second per page; the tokeniser is ~50x cheaper again.)
#
# Equivalence: every BASE entry is letters only, so `\bentry\b` with re.I matches exactly
# the maximal \w+ runs whose lower-case form is the entry. Checked against the old loop
# over all 107 live pages and drafts: identical output.
AMER = {b.lower(): a for b, a in BASE}
WORD = re.compile(r"\w+")


def find(html):
    """Every British spelling in the prose, with its position: [(start, end, new, old)].
    convert() applies these; tools/prose_check.py shows them in the editor's margin
    without applying anything, which is why the positions are exposed on their own."""
    ok = mask(html)
    edits = []          # (start, end, new, old)
    for m in WORD.finditer(html):
        if m.group(0).lower() not in AMER:
            continue
        s, e = m.span()
        if not all(ok[s:e]):
            continue
        word = m.group(0)
        # Capitalised and preceded by another capitalised word -> part of a proper name
        # a capitalized British word next to another capitalized word is part of a
        # name and must never be "corrected" (CLAUDE.md). prose_rules owns that test
        # so the routine emails and this tool agree; it also looks FORWARD, which the
        # version here did not, so Centre Pompidou and Grey Glacier are safe now.
        if prose_rules.is_proper_name(html, s, e):
            continue
        edits.append((s, e, match_case(word, AMER[word.lower()]), word))
    # the -our family, any suffix, in one pass
    seen = {(s, e) for s, e, _, _ in edits}
    for m in OUR_RX.finditer(html):
        s, e = m.span()
        if (s, e) in seen or not all(ok[s:e]):
            continue
        if prose_rules.is_proper_name(html, s, e):
            continue
        word = m.group(0)
        amer = m.group(1) + "or" + m.group(2)
        edits.append((s, e, match_case(word, amer), word))
    edits.sort(key=lambda x: x[0])
    return edits


def convert(html):
    edits = find(html)
    if not edits:
        return html, []
    edits.sort(key=lambda t: -t[0])          # apply back-to-front
    seen, out, applied = set(), html, []
    for s, e, new, old in edits:
        if s in seen: continue
        seen.add(s)
        out = out[:s] + new + out[e:]
        applied.append((old, new))
    return out, applied


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug", nargs="?")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--live", action="store_true",
                    help="the PUBLISHED pages only, never Drafts/ (what tools/autofix.py runs)")
    a = ap.parse_args()
    # Field notes AND the full articles. This swept only field-notes.html for
    # months, so CLAUDE.md's American-spellings rule had never once run on the
    # ~44 articles in Drafts/.Full Articles/ -- glob skips dot-directories
    # unless the pattern names them.
    if a.live:
        # Drafts are unfinished writing and go through the review margin; a
        # routine that rewrites them silently is exactly what that margin exists
        # to prevent. Same page set as lint_prose.pages(): the root and the
        # country folders, never archive/ or the editor.
        pats = ["*.html", "%s/*.html" % (a.slug or "*")]
    elif a.slug:
        pats = ["Drafts/%s/field-notes.html" % a.slug,
                ] + __import__("draft_paths").globs(a.slug)
    else:
        pats = __import__("draft_paths").globs()
    total = 0
    for f in sorted({q for pat in pats for q in glob.glob(os.path.join(ROOT, pat))}):
        rel0 = os.path.relpath(f, ROOT).replace("\\", "/")
        if a.live and (rel0 == "editor.html" or rel0.startswith(("archive/", "Drafts/", ".tmp/", "tools/"))):
            continue
        html = open(f, encoding="utf-8").read()
        new, applied = convert(html)
        if not applied:
            continue
        rel = os.path.relpath(f, ROOT).replace("\\", "/")
        if not a.dry_run:
            open(f, "w", encoding="utf-8", newline="").write(new)
        counts = {}
        for old, nw in applied:
            counts["%s->%s" % (old, nw)] = counts.get("%s->%s" % (old, nw), 0) + 1
        print("  %-38s %2d  %s" % (rel, len(applied),
                                   ", ".join("%s(%d)" % (k, v) if v > 1 else k
                                             for k, v in sorted(counts.items()))))
        total += len(applied)
    print("\n%s %d spelling(s)" % ("would change" if a.dry_run else "changed", total))


if __name__ == "__main__":
    main()

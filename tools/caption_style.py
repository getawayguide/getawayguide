"""Kevin's caption style, learned from his own captions (Kevin, 2026-12-29: "make the caption writer better and do a
better job at predicting my captions like the writer ... study all my existing captions").

Two parts, used by /api/caption in tools/photo_editor.py:

  CAPTION_RULES   the instructions, written from the study in Drafts/_state/claude/captions/caption_style.md
  similar()       the captions of his closest to the photo being captioned (same layout, page type, words of the
                  heading, paragraph and alt text), so the model copies his real habits, not a description of them

The corpus is text only and lives in the drafts repo (Drafts/_state/claude/captions/corpus.jsonl): draft captions
never go into this repo. When that file is missing (a fresh clone, the cloud checks) the live pages' captions are read
instead, which are public already. Build or refresh the corpus with

    python tools/caption_style.py --build      # live pages + the captions he wrote or rewrote in Drafts (git history)
"""
import html as _html
import json
import math
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "Drafts" / "_state" / "claude" / "captions" / "corpus.jsonl"
NOT_COUNTRY = {"Drafts", "_content", "archive", "assets", "fonts", "tools", "workflows", "Images", "cloud", "node_modules"}

CAPTION_RULES = """You write the one-line caption under a photo, or under a side-by-side pair of photos, on Kevin's personal travel blog. You are predicting the caption Kevin himself would write. His real captions for similar photos are given as KEVIN'S CAPTIONS: copy their habits, length and tone.
How Kevin writes captions (measured on 451 of his captions and 137 of his rewrites):
- Length: usually 9 to 14 words (about 11), 60 to 75 characters, never over 110. Not a bare label: name the thing and add the one detail that makes it this place (where it is, what it is famous for, what it was like). When he rewrites a caption he cuts description, not names.
- Lead with the thing itself, named: "The Ribat of Monastir ...", "The smoky Mechouia dip ...", "Hamida burning incense ...". Most of his captions start with "The" and name a place, dish, restaurant, building or person. Never start with a material, color or texture ("Stone walls and ...", "Ornate ...", "Colorful ..."), and rarely with people doing something ("People walking through ...").
- Say what it is or what it is like, not an inventory of what is visible. He turns "Grilled chicken served with salad, fries, yellow rice, and assorted dips at a restaurant" into "The massive portion sizes at Al Mataam Al Shaabi", and "Stone columns and ancient brick walls under a blue sky at the ruins of Dougga" into "The well-preserved capitol building in Dougga". No weather or sky, no list of objects.
- Use the most specific name the context gives (the restaurant, the dish, the monument, the market, the guide's or host's first name), never a generic stand-in for it ("the Marché Central", not "the central market"); leave out the generic words around it. Do not add the country or the page's own city at the end ("in Tunisia", "in Sousse" on the Sousse guide).
- A little warmth is his voice: one honest adjective (impressive, gorgeous, massive, famous, beautiful, incredible, best, favorite, chaotic), "The view of/from ...", a short tip in the imperative ("Rent a moped to explore the island"), now and then "my" or "our", or a short aside about this exact thing ("(the most Armenian photo ever!)", "quite the breakfast spread!"). Keep it to one touch, and most captions have none. Never invent a joke or a pun the context does not give; when in doubt, write it plain.
- At most one adjective in front of a noun: "the intricately decorated halls", never "the vaulted tile-covered halls".
- For a PAIR he usually names both things, left first: "<left> and <right>" or "<left>, and <right>", each half short and concrete. Use one subject for both photos ("Exploring the abandoned old quarter of Takrouna") only when the two photos really show the same thing.
- For a ROW OF THREE name the three things in one sentence, left to right.
- Name a place ONLY if it appears in the context you are given (HEADING, PARAGRAPH, ALT TEXT, KEVIN'S CAPTIONS, PAGE CAPTIONS). Never guess a landmark's name from how it looks.
- Sentence case, no period at the end. American English spelling (color, harbor, center, gray). No em dashes, no emoji, no hashtags, no quotation marks around the caption. An exclamation mark only for a real joke or surprise, at most one.
- Never "hidden gem", "breathtaking", "nestled", "vibrant", "must-see", "a testament to". Do not start with "A view of", "Image of" or "Photo of".
- Say what is in the picture; do not restate the paragraph.
- Never reuse one of KEVIN'S CAPTIONS or PAGE CAPTIONS word for word: every caption on the site is different, even for the same photo on another page.
Reply with ONLY the caption."""

_STOP = set("""a an the and or of in on at to for from with by as is are was were be been it its this that these those
there their our my we i you your he she they them his her into over under near past through up down out off than then
also very just some more most all any each one two three about after before while where when which who what how not no
photo photos image picture view left right side pair""".split())


def tokens(s):
    return [w for w in re.findall(r"[a-zà-ÿ0-9']+", (s or "").lower()) if len(w) > 2 and w not in _STOP]


def page_kind(rel):
    """The editor's kinds (editor.html articleContext): itinerary, top10, field-notes, city."""
    stem = Path(str(rel or "")).stem
    if not stem:
        return ""
    if stem.endswith("-itinerary"):
        return "itinerary"
    if stem.startswith("top-10"):
        return "top10"
    if stem == "field-notes":
        return "field-notes"
    return "city"


_CAP = re.compile(r'<div class="img-caption"[^>]*>(.*?)</div>', re.S)


def _text(x):
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", x or ""))).strip()


def page_captions(path, rel, country, tier):
    """Every caption on one page, with what the editor would have sent for it: heading, paragraph, alts, photo count."""
    s = Path(path).read_text(encoding="utf-8", errors="replace")
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", lambda m: " " * len(m.group(0)), s, flags=re.S)
    out = []
    for m in _CAP.finditer(s):
        cap = _text(m.group(1))
        if not cap:
            continue
        before = s[:m.start()]
        cut = max(before.rfind("</p>"), before.rfind("</h2>"), before.rfind("</h3>"), before.rfind("img-caption"), before.rfind("</li>"))
        blk = before[cut:] if cut >= 0 else before[-20000:]
        alts = [_html.unescape(a) for a in re.findall(r'<img[^>]*\balt="([^"]*)"', blk)]
        n = len(re.findall(r"<picture", blk)) or len(alts)
        hs = re.findall(r"<h[23][^>]*>(.*?)</h[23]>", before, flags=re.S)
        ps = re.findall(r"<p[^>]*>(.*?)</p>", before, flags=re.S)
        out.append({"caption": cap, "tier": tier, "country": country, "page": rel, "kind": page_kind(rel),
                    "photos": n, "layout": "pair" if n == 2 else ("three" if n >= 3 else "single"),
                    "heading": _text(hs[-1])[:160] if hs else "", "paragraph": _text(ps[-1])[-600:] if ps else "",
                    "alts": alts[:3]})
    return out


def live_captions(root=ROOT):
    out = []
    for f in sorted(Path(root).glob("*/*.html")):
        top = f.parent.name
        if top in NOT_COUNTRY or top.startswith("."):
            continue
        out += page_captions(f, "%s/%s" % (top, f.name), top, "live")
    return out


_cache = {"key": None, "rows": []}


def load_corpus(path=None, root=ROOT):
    """His captions (tier live or editor) and his rewrites (tier edit). Read once, again when the file changes."""
    p = Path(path) if path else CORPUS
    try:
        key = (str(p), p.stat().st_mtime)
    except OSError:
        key = ("live", str(root))
    if _cache["key"] == key:
        return _cache["rows"]
    rows = []
    if key[0] != "live":
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("tier") in ("live", "editor", "edit"):
                rows.append(r)
    else:
        rows = live_captions(root)
    for r in rows:
        r.setdefault("kind", page_kind(r.get("page")))
        r["_tok"] = set(tokens(" ".join([r.get("caption") or r.get("after") or "", r.get("heading") or "", " ".join(r.get("alts") or [])])))
    _cache.update(key=key, rows=rows)
    return rows


_AUTO_START = re.compile(r"^(Stone|Ornate|Colorful|White|Whitewashed|Tall|Small|Large|Green|Blue|Patterned|Intricate|Intricately|Tiled|"
                         r"Brick|Wooden|Ancient|Narrow|Red|Yellow|Golden|Sandy|Rocky|Dusty|Bright|Pastel|Carved|Weathered|Crumbling|"
                         r"Vaulted|Rows?|A row|A view|Sunlight|Sunset|Palm trees)\b")
_AUTO_TAIL = re.compile(r"\b(?:in|of) (?:Tunisia|Greece|Armenia|T\u00fcrkiye|Turkey|North Macedonia|Serbia|Kosovo|El Salvador)$")


def looks_auto(caption):
    """True for a caption that reads like the old auto-caption writer's (a material or color first, or the country
    tacked on the end), the kind he sometimes saved unchanged in the drafts. His own voice ("my", "our", "favorite")
    is never counted."""
    c = (caption or "").strip()
    if re.search(r"\b(?:my|our|favorite|I)\b", c):
        return False
    return bool(_AUTO_START.search(c) or _AUTO_TAIL.search(c))


def trusted(rows):
    """His captions to learn from: live ones, and draft (editor-tier) ones that don't look like a saved auto-caption
    and that he didn't rewrite later."""
    before = {r.get("before") for r in rows if r.get("tier") in ("edit", "removed")}
    return [r for r in rows if r.get("tier") != "editor" or (not looks_auto(r.get("caption")) and r.get("caption") not in before)]


def similar(rows, heading="", paragraph="", alts=(), layout="single", kind="", country="", k=10, skip=(), per_page=3):
    """The k captions of his most like this photo's context, best first, at most per_page from one page.
    Live captions count a little more than draft ones (EDITOR_WEIGHT)."""
    want = Counter(tokens(heading) * 2 + tokens(paragraph) + tokens(" ".join(alts or [])) * 2)
    caps = [r for r in trusted(rows) if r.get("caption") and r["caption"] not in skip]
    if not caps:
        return []
    df = Counter(t for r in caps for t in r["_tok"])
    n = len(caps)
    idf = lambda t: math.log((n + 1) / (df.get(t, 0) + 1)) + 1
    country = (country or "").strip().lower().replace(" ", "-")
    scored = []
    for r in caps:
        s = sum(w * idf(t) for t, w in want.items() if t in r["_tok"]) / (1 + math.sqrt(len(r["_tok"])))
        s += 1.5 * (r.get("layout") == layout) + 1.0 * (bool(kind) and r.get("kind") == kind) + 0.7 * (bool(country) and r.get("country") == country)
        s -= EDITOR_WEIGHT * (r.get("tier") == "editor")
        scored.append((s, r))
    scored.sort(key=lambda x: -x[0])
    out, seen, used = [], set(), Counter()
    for s, r in scored:
        c = r["caption"]
        if c in seen or used[r.get("page")] >= per_page:
            continue
        seen.add(c)
        used[r.get("page")] += 1
        out.append(r)
        if len(out) >= k:
            break
    return out


EDITOR_WEIGHT = 0.8
REWRITES = 5


def rewrites(rows, heading="", paragraph="", alts=(), k=REWRITES, skip=()):
    """His closest rewrites of a long, literal caption (the old writer's kind), as before -> after."""
    want = set(tokens(heading) + tokens(paragraph) + tokens(" ".join(alts or [])))
    eds = [r for r in rows if r.get("tier") == "edit" and r.get("after") and len(r.get("before", "")) > 30
           and r["after"] not in skip and r["before"] not in skip]
    eds.sort(key=lambda r: -len(want & set(tokens(r["before"] + " " + r["after"]))))
    return eds[:k]


def prompt_text(b, rows=None, k=10):
    """Everything /api/caption sends besides the photos: the rules, then the ask with the context.
    b is the request body (heading, paragraph, alts, examples, country, city, kind, pair, count, current)."""
    rows = load_corpus() if rows is None else rows
    clip = lambda v, n: re.sub(r"\s+", " ", str(v or "")).strip()[:n]
    alts = [clip(a, 160) for a in (b.get("alts") or []) if clip(a, 160)]
    count = int(b.get("count") or (len(b.get("images") or []) or 1))
    layout = "three" if count >= 3 else ("pair" if (b.get("pair") or count == 2) else "single")
    skip = set(b.get("_skip") or ())              # the backtest's held-out caption; never sent by the editor
    near = similar(rows, b.get("heading"), b.get("paragraph"), alts, layout, b.get("kind") or "", b.get("country") or "", k=k, skip=skip)
    ctx = []
    for key, name, n in (("COUNTRY", "country", 60), ("CITY", "city", 60), ("HEADING", "heading", 160), ("PARAGRAPH", "paragraph", 900)):
        v = clip(b.get(name), n)
        if v:
            ctx.append("%s: %s" % (key, v))
    for i, a in enumerate(alts[:3]):
        ctx.append("ALT TEXT of photo %d: %s" % (i + 1, a))
    if near:
        ctx.append("KEVIN'S CAPTIONS for similar photos (his real ones; write like these):\n" + "\n".join(
            "- [%s, %s] %s" % (r.get("layout", "single"), r.get("kind") or "page", r["caption"]) for r in near))
    rw = rewrites(rows, b.get("heading"), b.get("paragraph"), alts, skip=skip)
    if rw:
        ctx.append("HOW KEVIN REWRITES a literal caption (before -> his version):\n" + "\n".join(
            "- %s -> %s" % (r["before"], r["after"]) for r in rw))
    mine = {r["caption"] for r in rows if r.get("caption")}
    ex = [clip(x, 160) for x in (b.get("examples") or []) if clip(x, 160) and clip(x, 160) not in skip][:8]
    if ex:
        ctx.append("PAGE CAPTIONS (the other captions on this page; the ones marked * are Kevin's own, the rest are drafts):\n"
                   + "\n".join("- " + ("* " if x in mine else "") + x for x in ex))
    cur = clip(b.get("current"), 200)
    if cur:
        ctx.append("CURRENT CAPTION (write a different one): " + cur)
    what = {"single": "this photo.", "pair": "this pair of photos.", "three": "this row of three photos."}[layout]
    ask = "Write the caption for " + what
    return ask + ("\n" + "\n".join(ctx) if ctx else "\nNo place is known: describe without naming any place.")


def clean_caption(cap):
    """One line, no quotes, no label, no em dash, no period at the end; one closing "!" may stay (his voice)."""
    cap = (cap or "").strip().splitlines()
    cap = cap[0].strip() if cap else ""
    cap = cap.strip('"\u201c\u201d\'').strip()
    cap = re.sub(r"^(?:caption:\s*)", "", cap, flags=re.I)
    cap = re.sub(r"^-\s+", "", cap)
    cap = re.sub(r"\s*\u2014\s*", ", ", cap).replace("\u2013", "-")
    cap = re.sub(r"^(an? )?(image|photo|picture) of\s+", "", cap, flags=re.I)
    end = re.search(r"!\)?\s*$", cap)           # "(and gas comes in a water bottle!)" keeps its "!"; any other becomes "."
    cap = (cap[:end.start()].replace("!", ".") + cap[end.start():]) if end else cap.replace("!", ".")
    cap = re.sub(r"\s+", " ", cap).strip().rstrip(".").strip()
    return (cap[:1].upper() + cap[1:])[:160]


# ---- building the corpus (on the PC, or in a cloud session with Drafts linked in) ----

def _kevin_commit(subject):
    return subject.startswith("cloud edits") or subject.startswith("computer edits")


def _history(drafts):
    """Every caption added or changed in the drafts' history, oldest first: (sha, kevin?, file, removed, added)."""
    out = subprocess.run(["git", "-C", str(drafts), "log", "-p", "-U0", "--no-color", "--format=@@@COMMIT %H %s",
                          "-G", "img-caption", "--", "*.html"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    commits, cur, f, hunk = [], None, None, None
    for ln in out.splitlines():
        if ln.startswith("@@@COMMIT "):
            sha, _, subj = ln[10:].partition(" ")
            cur = {"sha": sha, "kevin": _kevin_commit(subj), "hunks": []}
            commits.append(cur)
            f = None
            continue
        if cur is None:
            continue
        if ln.startswith("diff --git"):
            m = re.search(r" b/(.*)$", ln)
            f = m.group(1) if m else None
            continue
        if ln.startswith("@@"):
            hunk = {"file": f, "rm": [], "add": []}
            cur["hunks"].append(hunk)
            continue
        if hunk is None or not f or f.startswith("_state/") or not f.endswith(".html"):
            continue
        if ln.startswith("-") and not ln.startswith("---"):
            hunk["rm"] += [_text(m.group(1)) for m in _CAP.finditer(ln[1:])]
        elif ln.startswith("+") and not ln.startswith("+++"):
            hunk["add"] += [_text(m.group(1)) for m in _CAP.finditer(ln[1:])]
    commits.reverse()
    return commits


def build(root=ROOT, drafts=None, out=None):
    drafts = Path(drafts) if drafts else Path(root) / "Drafts"
    out = Path(out) if out else drafts / "_state" / "claude" / "captions" / "corpus.jsonl"
    first, pairs = {}, []
    for c in _history(drafts):
        for h in c["hunks"]:
            for a in h["add"]:
                first.setdefault(a, "kevin" if c["kevin"] else "claude")
            if not c["kevin"] or not h["rm"]:
                continue
            if len(h["rm"]) == len(h["add"]):
                pairs += [(h["file"], b, a, first.get(b, "unknown")) for b, a in zip(h["rm"], h["add"]) if a and b and a != b]
            elif not h["add"]:
                pairs += [(h["file"], b, "", first.get(b, "unknown")) for b in h["rm"] if b]
    rows = live_captions(root)
    for f in sorted(drafts.glob("*/*/*.html")):
        rel = f.relative_to(drafts).as_posix()
        if rel.startswith(".") or rel.split("/")[0] not in ("Upcoming", "Full Articles", "Field Notes"):
            continue
        rows += [r for r in page_captions(f, rel, f.parent.name, "editor") if first.get(r["caption"]) == "kevin"]
    seen, keep = set(), []
    for r in rows:
        if (r["caption"], r["page"]) not in seen:
            seen.add((r["caption"], r["page"]))
            keep.append(r)
    # collapse a chain of his edits on one file into first -> last
    nxt = {}
    for p in pairs:
        if p[2]:
            nxt.setdefault((p[0], p[1]), p)
    afters = {(p[0], p[2]) for p in pairs if p[2]}
    edits = []
    for f, b, a, by in pairs:
        if not a:
            edits.append({"tier": "removed", "page": f, "before": b, "before_by": by})
            continue
        if (f, b) in afters:
            continue
        cur, seenb = a, {b}
        while (f, cur) in nxt and cur not in seenb:
            seenb.add(cur)
            cur = nxt[(f, cur)][2]
        if cur != b:
            edits.append({"tier": "edit", "page": f, "before": b, "after": cur, "before_by": by})
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        for r in keep + edits:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return {"captions": len(keep), "edits": sum(e["tier"] == "edit" for e in edits), "removed": sum(e["tier"] == "removed" for e in edits), "file": str(out)}


if __name__ == "__main__":
    if "--build" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(build(), ensure_ascii=False))
    else:
        print(__doc__)

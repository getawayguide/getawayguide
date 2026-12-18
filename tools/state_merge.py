"""A git merge driver for the drafts repo: the editor's own merges, so two computers, a Claude cloud session and the
cloud Worker that change the same store merge the way the editor's save does (cloud editor v2, phase 2, 2026-12-01).

Plain git marks a conflict in a comment store whenever two threads were added at once, and in a 1 MB draft whenever two
paragraphs on neighboring lines changed. This driver reuses the code the editor already trusts:

    path (inside the drafts repo)            merge
    _state/redline/_comments/<key>.json      redline.comments_save: thread by thread, replies by id, "answered" never
                                             goes back to "sent", deletions kept (the editor's POST /comments rule)
    _state/redline/<slug>/decisions.json     key by key from the common copy (blog_cloud_sync.merge_decisions' rule)
    _state/picks/picks.json, ratings.json    key by key
    _state/covers/*.json, photos/*.json,     key by key, and a key both sides changed merged inside it: objects field by
      launch/*.json  (2026-12-04)            field, a list of names (hero_stars' shortlist) as a set, the timestamps
                                             (MAX_KEYS) the later one; the same field set differently is a clash
    any other .json (to-do list, push         field by field: objects key by key, lists of {id: ...} records id by id,
      answers, push package, social docs,     the timestamps (updated, at, built, rev, seen_at) take the later one
      round files)
    .md, .txt (Claude's away queue)          git merge-file, then the photo server's line pass (_merge_lines)
    .html (a draft; optional, see morning)   /api/merge3: git merge-file, _merge_lines, _merge_blocks, the file's line
                                             ends, the truncation guard

A true clash (the same field, thread text or paragraph changed differently on both sides) changes nothing silently:
the driver exits 1, so git reports a conflict and keeps our copy; drafts_remote_sync.py then aborts its rebase and
raises its alert, as for any conflict. Both copies and the common one are kept in Drafts/_state/conflicts/ (git
ignores that folder) for the hand resolution.

Installed per clone (git does not version a driver's command), by `python tools/state_migrate.py --install-driver <repo>`:
    git config merge.blogstate.name "editor state merge (tools/state_merge.py)"
    git config merge.blogstate.driver "<python> <this file> %O %A %B %P"
and in _state/.gitattributes:  *.json merge=blogstate  *.md merge=blogstate  *.txt merge=blogstate

    python tools/state_merge.py BASE OURS THEIRS PATH      (git's call; the result is written over OURS)
    python tools/state_merge.py --kind comments|keys|json|text|html|store BASE OURS THEIRS [PATH]
"""
import ast
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NOWIN = 0x08000000 if sys.platform == "win32" else 0
MAX_KEYS = {"updated", "at", "built", "rev", "seen_at", "modified", "last", "checked"}
_MISSING = object()


class Clash(Exception):
    pass


# ------------------------------------------------------------------------------------------------ which merge
def kind_for(path):
    p = (path or "").replace("\\", "/")
    name = p.rsplit("/", 1)[-1]
    if re.search(r"(?:^|/)redline/_comments/[^/]+\.json$", p):
        return "comments"
    if re.search(r"(?:^|/)redline/[^/_][^/]*/decisions\.json$", p) or re.search(r"(?:^|/)picks/(?:picks|ratings)\.json$", p):
        return "keys"
    if re.search(r"(?:^|/)(?:covers|photos|launch)/[^/]+\.json$", p):
        return "store"
    if name.endswith(".json"):
        return "json"
    if name.endswith((".md", ".txt")):
        return "text"
    if name.endswith((".html", ".htm")):
        return "html"
    return None


# ------------------------------------------------------------------------------------------------ JSON output format
def dump_like(obj, sample_text):
    """obj written the way the file's own writer writes it (indent and ASCII escaping differ between the stores:
    decisions indent=1 ASCII, picks indent=0, comments indent=1 UTF-8), found by re-dumping our copy"""
    bom = "﻿" if (sample_text or "").startswith("﻿") else ""
    if bom:
        return bom + dump_like(obj, sample_text[1:])
    if "\r\n" in (sample_text or "") and "\n" not in sample_text.replace("\r\n", ""):
        # a store written on the XPS (1,402 of the real _state/*.json, 2026-12-18): matched and written back with its
        # own line ends, instead of falling through to the default format and turning the whole file LF
        return dump_like(obj, sample_text.replace("\r\n", "\n")).replace("\n", "\r\n")
    try:
        cur = json.loads(sample_text)
    except ValueError:
        cur = _MISSING
    if cur is not _MISSING:
        for indent in (1, 0, 2, None, 4):
            for ascii_ in (False, True):
                if json.dumps(cur, indent=indent, ensure_ascii=ascii_) == sample_text:
                    return json.dumps(obj, indent=indent, ensure_ascii=ascii_)
        for indent in (1, 0, 2, None, 4):
            for ascii_ in (False, True):
                if json.dumps(cur, indent=indent, ensure_ascii=ascii_) + "\n" == sample_text:
                    return json.dumps(obj, indent=indent, ensure_ascii=ascii_) + "\n"
    return json.dumps(obj, indent=1, ensure_ascii=False)


def _load(text, default):
    t = (text or "").lstrip("﻿")
    return json.loads(t) if t.strip() else default


# ------------------------------------------------------------------------------------------------ the merges
THREAD_FIELDS = ("text", "resolved", "resolved_by", "status", "anchor", "kind", "edit", "edits", "unanchored", "sentAt")


def three_way_threads(base, a, b):
    """the Worker's threeWayThreads (blog_git.mjs): for each thread all three copies hold, a field or a reply that only one
    side changed since the common copy is set to that side's value on both a and b. What both changed is left to the
    thread-level rule. Mutates a and b; returns how many values moved."""
    canon = lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False)
    eq = lambda x, y: canon(x) == canon(y)

    def threads(obj):
        lst = obj.get("threads") if isinstance(obj, dict) else None
        return {t["id"]: t for t in (lst if isinstance(lst, list) else []) if isinstance(t, dict) and t.get("id")}

    def put(t, k, v):
        if v is None and k not in t:
            return
        if v is None:
            t.pop(k, None)
        else:
            t[k] = json.loads(json.dumps(v))

    bt, at, yt = threads(base), threads(a), threads(b)
    moved = 0
    for tid, t0 in bt.items():
        x, y = at.get(tid), yt.get(tid)
        if x is None or y is None:
            continue
        for k in THREAD_FIELDS:
            xv, yv, bv = x.get(k), y.get(k), t0.get(k)
            if eq(xv, yv):
                continue
            if eq(xv, bv):
                put(x, k, yv); moved += 1
            elif eq(yv, bv):
                put(y, k, xv); moved += 1
        reps = lambda t: {r["id"]: r for r in (t.get("replies") or []) if isinstance(r, dict) and r.get("id")}
        r0, rx, ry = reps(t0), reps(x), reps(y)
        for rid, br in r0.items():
            p, q = rx.get(rid), ry.get(rid)
            if p is None or q is None or eq(p, q):
                continue
            if eq(p, br):
                p.clear(); p.update(json.loads(json.dumps(q))); moved += 1
            elif eq(q, br):
                q.clear(); q.update(json.loads(json.dumps(p))); moved += 1
    return moved


def merge_comments(base, ours, theirs):
    """redline.comments_save(key, theirs) over ours, in a scratch store: the editor's thread-level rule.
    (The store records its deletions, so a thread missing on one side is not a deletion.)
    2026-12-18 (laptop stress test F6/C04, the twin of the Worker's concurrency F3 fix, blog_git.threeWayThreads): first each
    field and each reply is settled against the common copy, so a value only ONE side changed is that side's whatever the
    `at` stamps say. The laptop's edit of a comment's text and the cloud's Resolve of it both survive."""
    os.environ["BLOG_STATE"] = "tmp"               # this process only: redline's import must not look for _state
    sys.path.insert(0, str(HERE))
    try:
        import redline
    finally:
        sys.path.pop(0)
    d = _load(theirs, {"threads": []})
    if not isinstance(d, dict) or not isinstance(d.get("threads"), list):
        raise Clash("their copy is not a comment store")
    try:
        b = _load(base, None)
        o = _load(ours, None)
    except ValueError:
        b = o = None
    if isinstance(b, dict) and isinstance(o, dict) and isinstance(o.get("threads"), list) and three_way_threads(b, o, d):
        ours = json.dumps(o, ensure_ascii=False, indent=1)
    with tempfile.TemporaryDirectory(prefix="statemerge-") as td:
        saved = redline.COMMENTS
        redline.COMMENTS = Path(td)
        try:
            (Path(td) / "k.json").write_text(ours if (ours or "").strip() else '{"threads": []}', encoding="utf-8")
            redline.comments_save("k", d)
            return (Path(td) / "k.json").read_text(encoding="utf-8")
        finally:
            redline.COMMENTS = saved


def merge_keys(base, ours, theirs):
    """key by key from the common copy; a key both sides set differently is a clash (the cloud sync's rule for
    decisions, which keeps the PC's value and lists the clash; here git is told)"""
    b, o, t = (_load(x, {}) for x in (base, ours, theirs))
    if not all(isinstance(x, dict) for x in (b, o, t)):
        return merge_json(base, ours, theirs)
    out, clashes = dict(o), []
    for k in list(b) + [k for k in o if k not in b] + [k for k in t if k not in b and k not in o]:
        ov, tv, bv = o.get(k, _MISSING), t.get(k, _MISSING), b.get(k, _MISSING)
        if ov == tv:
            v = ov
        elif ov == bv:
            v = tv
        elif tv == bv:
            v = ov
        else:
            clashes.append(k)
            continue
        if v is _MISSING:
            out.pop(k, None)
        else:
            out[k] = v
    if clashes:
        raise Clash("both sides changed %s" % ", ".join(map(str, clashes[:5])))
    # keep our key order, theirs' new keys after it
    ordered = {k: out[k] for k in o if k in out}
    ordered.update({k: out[k] for k in out if k not in ordered})
    return dump_like(ordered, ours)


def _ids(lst):
    if not isinstance(lst, list) or not lst or not all(isinstance(x, dict) and isinstance(x.get("id"), (str, int)) for x in lst):
        return None
    ids = [x["id"] for x in lst]
    return ids if len(set(ids)) == len(ids) else None


def _names(x):
    return isinstance(x, list) and all(isinstance(e, (str, int, float)) and not isinstance(e, bool) for e in x)


def _merge_value(b, o, t, path, sets=False):
    if o == t:
        return o
    if o == b:
        return t
    if t == b:
        return o
    if isinstance(o, dict) and isinstance(t, dict) and (isinstance(b, dict) or b is _MISSING):
        bb = b if isinstance(b, dict) else {}
        out = {}
        for k in list(o) + [k for k in t if k not in o] + [k for k in bb if k not in o and k not in t]:
            v = _merge_value(bb.get(k, _MISSING), o.get(k, _MISSING), t.get(k, _MISSING), path + [k], sets)
            if v is not _MISSING:
                out[k] = v
        return out
    if sets and _names(o) and _names(t) and (b is _MISSING or _names(b)):
        # a list of names (Covers' shortlist per country): what either side added stays, what either side removed goes
        bl = b if isinstance(b, list) else []
        gone = (set(bl) - set(o)) | (set(bl) - set(t))
        out = [e for e in o if e not in gone]
        return out + [e for e in t if e not in gone and e not in out]
    if isinstance(o, list) and isinstance(t, list):
        bl = b if isinstance(b, list) else []
        oi, ti, bi = _ids(o), _ids(t), (_ids(bl) if bl else [])
        if bi:
            # a side that emptied a list of {id} records (the last to-do ticked off) is still a list of records: its
            # deletions merge with the other side's additions instead of clashing on the whole file (2026-12-18)
            oi, ti = ([] if not o else oi), ([] if not t else ti)
        if oi is not None and ti is not None and bi is not None:
            om, tm, bm = ({x["id"]: x for x in L} for L in (o, t, bl))
            out = []
            for i in oi + [i for i in ti if i not in om] + [i for i in bi if i not in om and i not in tm]:
                v = _merge_value(bm.get(i, _MISSING), om.get(i, _MISSING), tm.get(i, _MISSING), path + [i], sets)
                if v is not _MISSING:
                    out.append(v)
            return out
    if isinstance(o, list) and isinstance(t, list) and isinstance(b, list) and b and o[:len(b)] == b and t[:len(b)] == b:
        # both sides only ADDED to the end of a list (a round's applied.json: `ids`, and `log`, whose entries have no id):
        # the common part, our additions, then theirs that we do not already have (2026-12-18)
        return o + [x for x in t[len(b):] if x not in o[len(b):]]
    key = path[-1] if path else None
    if key in MAX_KEYS and isinstance(o, str) and isinstance(t, str) and o.isdigit() and t.isdigit():
        return o if int(o) >= int(t) else t          # a counter kept as text: "10" is later than "9"
    if key in MAX_KEYS and all(isinstance(x, (str, int, float)) and not isinstance(x, bool) for x in (o, t)) \
            and type(o) is type(t):
        return max(o, t)
    raise Clash("both sides changed %s" % "/".join(map(str, path)) if path else "both sides changed the file")


def merge_json(base, ours, theirs):
    b = _load(base, _MISSING) if (base or "").strip() else _MISSING
    o, t = _load(ours, None), _load(theirs, None)
    return dump_like(_merge_value(b, o, t, []), ours)


def merge_store(base, ours, theirs):
    """Covers' records, the straighten records, the Launch tab's plan and ticks (2026-12-04): objects key by key and field
    by field from the common copy, lists of names as sets; a field both sides set differently is a clash. A side that is
    missing or empty (a store the other computer never had) is the empty object, so two first copies merge key by key."""
    b = _load(base, {}) if (base or "").strip() else {}
    o, t = _load(ours, {}), _load(theirs, {})
    if not all(isinstance(x, dict) for x in (b, o, t)):
        raise Clash("not a JSON object on both sides")
    return dump_like(_merge_value(b, o, t, [], sets=True), ours if (ours or "").strip() else theirs)


def kind_for_logical(rel):
    """the merge for a file the cloud names by its old place (state_paths.CARRIED: ".tmp/hero_picks.json" ...)"""
    sys.path.insert(0, str(HERE))
    try:
        import state_paths as sp
    finally:
        sys.path.pop(0)
    return kind_for(sp.carried_layout(rel)) if sp.carried(rel) else kind_for(rel)


_MERGE_NS = {}


def photo_editor_merge():
    """_merge_lines and _merge_blocks lifted out of tools/photo_editor.py by name (ast), as get apps'
    blog_cloud_sync.blog_merge does: the same code /api/merge3 runs, without starting the photo server"""
    if _MERGE_NS:
        return _MERGE_NS
    src_path = HERE / "photo_editor.py"
    src = src_path.read_text(encoding="utf-8")
    keep_fn, keep_cls = {"_merge_lines", "_merge_units", "_merge_blocks"}, {"_MBUnit"}
    keep_var = {"_MB_INLINE", "_MB_TAG", "_MB_INLINE_RE", "_MB_EDGE"}
    nodes = []
    for n in ast.parse(src).body:
        if isinstance(n, ast.FunctionDef) and n.name in keep_fn or isinstance(n, ast.ClassDef) and n.name in keep_cls:
            nodes.append(n)
        elif isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in keep_var for t in n.targets):
            nodes.append(n)
    got = {x.targets[0].id if isinstance(x, ast.Assign) else x.name for x in nodes}
    if (keep_fn | keep_cls | keep_var) - got:
        raise RuntimeError("photo_editor.py no longer defines %s" % ", ".join(sorted((keep_fn | keep_cls | keep_var) - got)))
    ns = {"re": re, "__name__": "state_merge_lifted"}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(src_path), "exec"), ns)
    _MERGE_NS.update(ns)
    return _MERGE_NS


def _git_merge_file(m, b, t):
    with tempfile.TemporaryDirectory(prefix="statemerge-") as td:
        paths = []
        for name, x in (("mine", m), ("base", b), ("theirs", t)):
            p = os.path.join(td, name)
            with open(p, "wb") as f:
                f.write(x.encode("utf-8", "surrogateescape"))
            paths.append(p)
        r = subprocess.run(["git", "merge-file", "-p", *paths], capture_output=True, timeout=60, creationflags=NOWIN)
    return r.stdout.decode("utf-8", "surrogateescape") if r.returncode == 0 else None


def _eol(*texts):
    for t in texts:
        crlf = t.count("\r\n")
        lf = t.count("\n") - crlf
        if crlf or lf:
            return "\r\n" if crlf > lf else "\n"
    return "\n"


def merge_text(base, ours, theirs):
    eol = _eol(theirs, ours)
    m, b, t = (x.replace("\r\n", "\n") for x in (ours, base, theirs))
    merged = _git_merge_file(m, b, t)
    if merged is None:
        merged = photo_editor_merge()["_merge_lines"](m, b, t)
    if merged is None:
        raise Clash("the same lines were changed differently on both sides")
    return merged.replace("\n", eol) if eol != "\n" else merged


def merge_html(base, ours, theirs):
    """/api/merge3's steps; ours is the copy whose formatting is kept"""
    eol = _eol(theirs, ours)
    m, b, t = (x.replace("\r\n", "\n") for x in (ours, base, theirs))
    whole = lambda x: "</html>" in x[-4000:].lower()
    if (whole(b) or whole(m)) and (not whole(t) or len(t) < 0.6 * min(len(b), len(m))):
        raise Clash("their copy is cut short")
    merged = _git_merge_file(m, b, t)
    ns = photo_editor_merge()
    if merged is None:
        merged = ns["_merge_lines"](m, b, t)
    if merged is None:
        try:
            merged = ns["_merge_blocks"](m, b, t)
        except Exception:
            merged = None
    if merged is None:
        raise Clash("the same paragraph was changed differently on both sides")
    if (whole(b) or whole(m)) and not whole(merged) or len(merged) < 0.6 * min(len(b), len(m)):
        raise Clash("the merge came out cut short")
    return merged.replace("\n", eol) if eol != "\n" else merged


MERGES = {"comments": merge_comments, "keys": merge_keys, "json": merge_json, "text": merge_text, "html": merge_html,
          "store": merge_store}


def merge(kind, base, ours, theirs):
    """the merged text, or raises Clash"""
    if ours == theirs:
        return ours
    if ours == base:
        return theirs
    if theirs == base:
        return ours
    return MERGES[kind](base, ours, theirs)


# ------------------------------------------------------------------------------------------------ git's call
def _read(p):
    with open(p, "rb") as f:
        data = f.read()
    return data.decode("utf-8", "surrogateescape")


def keep_clash(path, base, ours, theirs, why):
    """both copies (and the common one) in <the repo's main working tree>/_state/conflicts/, which git ignores. A rebase in
    drafts_remote_sync.py's throwaway worktree would lose anything written there, so the main tree is found through
    git's common dir."""
    try:
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True,
                                text=True, timeout=30, creationflags=NOWIN).stdout.strip()
        top = Path(common).parent if common else Path.cwd()
    except Exception:
        top = Path.cwd()
    d = top / "_state" / "conflicts"
    d.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    flat = re.sub(r"[^A-Za-z0-9._-]+", "__", (path or "file").replace("\\", "/"))
    # the same clash again (a sync that cannot land redoes its rebase every 5 minutes): the copies are already here.
    # Without this the folder grew by three files per stuck store per tick, for as long as the sync was stuck (2026-12-18)
    want = {side: (text or "").encode("utf-8", "surrogateescape") for side, text in (("ours", ours), ("theirs", theirs))}
    for prev in sorted(d.glob(flat + ".*.ours"), reverse=True)[:20]:
        try:
            if prev.read_bytes() == want["ours"] and prev.with_suffix(".theirs").read_bytes() == want["theirs"]:
                return d
        except OSError:
            pass
    for side, text in (("ours", ours), ("theirs", theirs), ("base", base)):
        with open(d / ("%s.%s.%s" % (flat, stamp, side)), "wb") as f:
            f.write((text or "").encode("utf-8", "surrogateescape"))
    with open(d / "README.txt", "a", encoding="utf-8") as f:
        f.write("%s  %s  %s\n" % (stamp, path, why))
    return d


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    kind = None
    if a and a[0] == "--kind":
        kind, a = a[1], a[2:]
    if len(a) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    base_p, ours_p, theirs_p = a[0], a[1], a[2]
    path = a[3] if len(a) > 3 else ""
    kind = kind or kind_for(path)
    base, ours, theirs = _read(base_p), _read(ours_p), _read(theirs_p)
    if kind is None:
        if ours == theirs or theirs == base:
            return 0
        if ours == base:
            Path(ours_p).write_bytes(theirs.encode("utf-8", "surrogateescape"))
            return 0
        keep_clash(path, base, ours, theirs, "no merge for this kind of file")
        return 1
    try:
        out = merge(kind, base, ours, theirs)
    except Clash as e:
        d = keep_clash(path, base, ours, theirs, str(e))
        print("state_merge: %s: %s (both copies in %s)" % (path or ours_p, e, d), file=sys.stderr)
        return 1
    except Exception as e:                       # a broken file is a conflict, never a guess
        d = keep_clash(path, base, ours, theirs, "%s: %s" % (type(e).__name__, e))
        print("state_merge: %s: %s: %s (both copies in %s)" % (path or ours_p, type(e).__name__, e, d), file=sys.stderr)
        return 1
    with open(ours_p, "wb") as f:
        f.write(out.encode("utf-8", "surrogateescape"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

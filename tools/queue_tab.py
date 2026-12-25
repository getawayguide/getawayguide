"""The editor's Queue tab (Kevin, 2026-11-06: "add the queue to the editor apps so I can see what I have
queued for claude and add to-do list there (queue for me), add as new tab next to launch").

Two stores, both under .tmp/ (override the folder with QUEUE_TAB_DIR; QUEUE_TAB_READONLY=1 refuses writes):

  away_queue.md     Claude's queue. Claude edits this file by hand in every session, so this module never
                    rewrites it: it parses the file into lines, changes only the lines an operation names,
                    and writes every other byte back as it was (BOM, CRLF, indents, the sections it does
                    not understand). Every write is a compare-and-swap on the file's version: the client
                    sends the version it read, and a file that changed underneath is refused with 409 and
                    the fresh parse, never merged.
  kevin_todo.json   Kevin's own to-do list (add, check off, edit, reorder, delete, due date, link).

Markers in the Queue section:  [ ] pending   [x] done   [~] or [>] running   [-] on hold
(the marks only, since 2026-11-15: a pending line that merely says "running" is pending, as in queue_status.running();
a running item cannot go on hold, because Resume could only write "[ ]" back and the item would silently stop reading
as running).

A file that is not clean UTF-8 (a line written through a cp1252 console) still opens: the odd bytes are shown as their
cp1252 characters and written back byte for byte.

Every top-level checkbox line in the Queue section is an item, numbered ("9. [ ] ...") or not ("- [ ] ..."); the
file mixes both since 2026-11-10. An item is its first line plus the indented lines under it, nothing else. A line
that is wholly bold ("**Needs you.**", "**Top:**") is a GROUP HEADING: the items under it, up to the next heading,
are that group. Every other line (blank lines, "**Now:** ..." notes, comments) is fixed: no operation ever moves it.
Items are addressed by `id` = their position among the section's items in the version the client read (every write
is a compare-and-swap on that version, so an id can't point at a different item). `num` is the item's own number,
or null for a "- [ ]" item; numbers are never rewritten.

Routes (CORS open like the rest of the photo server; the cloud editor mirrors them):

  GET  /api/queue                       -> {ok, version, title, intro, sections, queue, groups, counts, path}
       queue item = {id, num, mark, state, title, summary, text, details, group, added_by, done_on}
       group = {id, name, line, open, total}; an item's `group` is its heading's id, or null above the first heading
  POST /api/queue   {version, op: "add",  title, details?, group?: id, position?: "end"|"top"}
                        lands in `group` (default: the first group with an open item) after its last open item
                        ("top": before its first open item), so never below a done-items archive; a "- [ ]"
                        line unless every item in the section is numbered
                    {version, op: "move", id, before: id | after: id}   only that item's lines move; it joins
                                                                        the target's group; nothing is renumbered
                    {version, op: "move", id, group: id, position?: "top"|"end"}
                    {version, op: "hold", id, hold: true|false}         only the marker character changes
                                        -> the GET payload; 409 {stale:true, error, ...GET payload} if the
                                           version differs; 400 on a bad op; 403 when read-only
                    ("num" is still accepted in place of "id" for move/hold when exactly one item has that number.)
  GET  /api/todo                        -> {ok, version, categories: [{id, name}], items: [...], counts: {cat: {open, new, done, needs}}}
                                           (folds the live rounds under .tmp/redline and the Shadow reviewer's unanswered
                                           threads into the file first, at most every 30 s; ?sync=0 skips that)
       item = {id, cat, kind: todo|review|question, title, summary, status: new|seen|done|needs-changes, note, reply,
               due, links: {editor: <repo path>, preview: <repo path>, url: <https…>}, shots: {desktop, phone} (repo
               paths under .tmp/review_hub/shots, served at /site/<path>), round: {slug, changes, left}, created, …}
  POST /api/todo    {version?, op: "add",     cat, title, summary?, kind?, links?, shots?, due?, note?, id?, position?: "top",
                                              cat_name? (creates the category when cat is new; else it lands in "mine")}
                                              a merged-away category id lands where its items live now (MERGED_CATS:
                                              "upgrades" and "shadow" -> "rounds"); an id or a name in another case is
                                              matched; an unknown one still lands in "mine", and the answer says so in `hint`
                    {version?, op: "update",  id, title?, summary?, status?, note?, reply?, due?, links?, shots?, cat?}
                                              cat moves the item (same mapping; unknown: left where it is, with a `hint`)
                    {version?, op: "toggle",  id, done?}                     done <-> seen
                    {version?, op: "delete",  id}
                    {version?, op: "reorder", cat, order: [id, ...]}          Kevin's order inside one category
                    {version?, op: "reorder_cats", order: [cat id, ...]}      his order of the categories
                    {version?, op: "rename_cat", id, name}
                    {version?, op: "set_upcoming", key, upcoming: bool}   his drag of a review country between Upcoming
                                                                        and Backlog (kept in upcoming_override; folders never move)
                    {version?, op: "batch",   ops: [ ...any of the above ]}
                                        -> the GET payload; 409 when a version is sent and differs; 400 on a bad op
                    any of the above with "delta": true (the Queue tab, 2026-11-30)
                                        -> {ok, delta: true, base: <the version written on>, version, changed: [items],
                                            removed: [ids], order?: [every id, only when the order moved], and the GET
                                            payload's other keys}: laid over the list as of `base` it is exactly the GET
                                            payload. A 409 still sends the whole list.
  An agent adds a review item with: op add, id "<type>-<slug>", cat rounds|maps|social|feedback, kind "review", title,
  summary, links {editor: <repo path>}, shots {desktop, phone} from tools/review_hub_shot.py, status "new".
  A rewritten article ("upgrade-<slug>") is a review of that article: cat "rounds" (the old id "upgrades" is still taken
  and mapped there). Read `hint` in the answer: it is set when the category was not known and the item went to "mine".
  Bad input is a 400 with a plain sentence (a date that is no date, an order that is not a list of ids, done: "false").
  Kevin's status, note, reply and order are his: read them, never overwrite them.
  Every item comes back with `group`: {key, name, flag} = its country (from `country`, the article path, or the round
  slug; see item_group), or null. The tab draws the categories in `grouped` ("rounds") as collapsible per-country groups.
  There is no "shadow" category since 2026-11-07: Shadow reviewer items ("<Article>: answer the Shadow reviewer") sit in
  "rounds" right after the article's rounds, and an old store is migrated on load (migrate()).

  GET/POST /api/push, GET /api/push/file/shots/<f>   the Push package section: tools/push_package.py (registered here)
  GET/POST /api/queue/status, POST /api/queue/held   the strip above it (running now, system status, waiting on you) and
                                                     the held-back drawer: tools/queue_status.py (registered here)
  A queue item's "(started YYYY-MM-DD HH:MM)" stamp comes back as `started` (and is left out of its summary).

Standalone (tests, the cloud editor):  python tools/queue_tab.py --serve 5033
One-time repair (2026-11-15):  python tools/queue_tab.py --repair-cats [--dry-run]   review items an agent filed with a
  category the store did not know ("upgrades") landed in "mine"; this moves the "upgrade-*" items and the other agent
  review items that name a country to "rounds", beside their article. --dry-run only lists them and writes nothing.
"""
import hashlib
import json
import os
import re
import sys
import threading
import time
import uuid
from datetime import date, datetime
from pathlib import Path

from flask import Blueprint, jsonify, request

ROOT = Path(__file__).resolve().parent.parent
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parent))
import state_paths as _state  # noqa: E402  (where the editor's state lives: .tmp/ or Drafts/_state/, BLOG_STATE)
bp = Blueprint("queue_tab", __name__)
_lock = threading.RLock()

ITEM_RE = re.compile(r"^(?:(\d+)\.|[-*])\s+\[([ xX~>-])\]\s?(.*)$")   # a queue item: "3. [ ] text" or "- [ ] text", not indented
HEAD_RE = re.compile(r"^\*\*((?:(?!\*\*).)+?)\*\*\s*$")              # a group heading: a line that is wholly bold
CHECK_RE = re.compile(r"^\s*[-*]\s+\[([ xX~>-])\]\s?(.*)$")          # "- [ ] text"
BULLET_RE = re.compile(r"^\s*[-*]\s+(.*)$")                           # "- text"
QUEUE_NAMES = ("queue",)


def store_dir():
    """the .tmp folder: queue_status's flags and the held-back folder (a test's QUEUE_TAB_DIR)"""
    return Path(os.environ.get("QUEUE_TAB_DIR") or (ROOT / ".tmp"))


def queue_dir():
    """where the two stores live: QUEUE_TAB_STATE (the get apps sync, a scratch root), a test's QUEUE_TAB_DIR, else
    tools/state_paths.py (.tmp/, or Drafts/_state/queue/ with BLOG_STATE=drafts)"""
    return Path(os.environ.get("QUEUE_TAB_STATE") or os.environ.get("QUEUE_TAB_DIR") or _state.queue_dir(default=ROOT / ".tmp"))


def queue_path():
    return queue_dir() / "away_queue.md"


def todo_path():
    return queue_dir() / "kevin_todo.json"


def readonly():
    return os.environ.get("QUEUE_TAB_READONLY") == "1"


def version_of(data: bytes):
    return hashlib.sha1(data).hexdigest()[:16]


# ------------------------------------------------------------------------------------- file lock
class FileLock:
    """A lock file beside the store, for writers in other processes that honor it; the in-process RLock
    covers the threaded server. A lock older than 30 s is a crashed writer's and is taken over."""

    def __init__(self, target: Path):
        self.path = target.with_name(target.name + ".lock")

    def __enter__(self):
        _lock.acquire()
        deadline = time.time() + 3
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 30:
                        self.path.unlink()
                        continue
                except FileNotFoundError:
                    continue
                if time.time() > deadline:
                    _lock.release()
                    raise RuntimeError("the queue is locked by another writer; try again in a moment")
                time.sleep(0.05)

    def __exit__(self, *a):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        _lock.release()


def write_bytes_atomic(p: Path, data: bytes):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    for _ in range(40):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, p)


# ------------------------------------------------------------------------------------- markdown
class Doc:
    """The md as lines, with the newline style and BOM it came with."""

    def __init__(self, data: bytes):
        self.bom = data.startswith(b"\xef\xbb\xbf")
        # surrogateescape: a byte that is not UTF-8 (an em dash written through a cp1252 console) survives the round trip
        # exactly, instead of taking the whole tab down with a decode error (stress test 2026-11-15)
        text = (data[3:] if self.bom else data).decode("utf-8", "surrogateescape")
        self.nl = "\r\n" if "\r\n" in text else "\n"
        self.lines = text.split(self.nl)
        self.version = version_of(data)

    def to_bytes(self):
        out = self.nl.join(self.lines).encode("utf-8", "surrogateescape")
        return (b"\xef\xbb\xbf" + out) if self.bom else out

    def sections(self):
        """[(name, heading_line_index, first_content_index, end_index)] for every '## ' heading"""
        heads = [i for i, l in enumerate(self.lines) if l.startswith("## ")]
        out = []
        for k, i in enumerate(heads):
            end = heads[k + 1] if k + 1 < len(heads) else len(self.lines)
            out.append((self.lines[i][3:].strip(), i, i + 1, end))
        return out

    def queue_span(self):
        for name, _h, s, e in self.sections():
            if name.strip().lower().split(" (")[0].split(":")[0] in QUEUE_NAMES:
                return s, e
        return None


_ESCAPED = re.compile("[\udc80-\udcff]")


def show_text(s):
    """a string read with surrogateescape, as it should be shown: each stray byte as its cp1252 character"""
    return _ESCAPED.sub(lambda m: bytes([ord(m.group()) - 0xDC00]).decode("cp1252", "replace"), s) if isinstance(s, str) else s


def _shown(v):
    if isinstance(v, str):
        return show_text(v)
    if isinstance(v, list):
        return [_shown(x) for x in v]
    if isinstance(v, dict):
        return {k: _shown(x) for k, x in v.items()}
    return v


def _is_cont(line):
    return bool(line.strip()) and line[:1] in (" ", "\t")


def heading_name(raw):
    """'**No input from you: Claude works ... (reordered 2026-11-10, least input first).**' -> the words the tab shows"""
    t = KEVIN_PAREN.sub("", raw)
    t = re.sub(r"\s*\([^()]*\)", "", t)
    return t.strip().rstrip(" .:;") or raw.strip()


def queue_units(lines):
    """The Queue section's lines as a list of units, in order. An "item" unit is a checkbox line ("3. [ ] ..." or
    "- [ ] ...") plus the indented lines under it; a "head" unit is a wholly bold line (a group heading); every
    other line is a "line" unit. Joining every unit's lines gives back exactly the input (see unit_lines)."""
    units, i, group, nid = [], 0, None, 0
    while i < len(lines):
        l = lines[i]
        m = ITEM_RE.match(l)
        if m:
            u = {"kind": "item", "id": nid, "num": int(m.group(1)) if m.group(1) else None, "mark": m.group(2),
                 "mark_at": m.start(2), "text": m.group(3), "first": l, "cont": [], "group": group}
            nid += 1
            i += 1
            while i < len(lines) and _is_cont(lines[i]):
                u["cont"].append(lines[i])
                i += 1
            units.append(u)
            continue
        h = HEAD_RE.match(l)
        if h:
            group = 0 if group is None else group + 1
            units.append({"kind": "head", "group": group, "line": l, "name": heading_name(h.group(1))})
        else:
            units.append({"kind": "line", "line": l})
        i += 1
    return units


def unit_lines(units):
    out = []
    for u in units:
        if u["kind"] == "item":
            out.append(u["first"])
            out.extend(u["cont"])
        else:
            out.append(u["line"])
    return out


def _strip_md(s):
    return re.sub(r"\*\*(.+?)\*\*", r"\1", s).strip()


KEVIN_PAREN = re.compile(r"\s*\((?:Kevin|added by Kevin)\b[^()]*(?:\([^()]*\)[^()]*)*\)")


def title_of(text):
    """the bold run, else the first clause of the line (a 'DONE <date> (...): ' prefix dropped)"""
    m = re.match(r"\s*\*\*(.+?)\*\*", text)
    if m:
        t = m.group(1)
        rest = text[m.end():]
    else:
        t = re.sub(r"^\s*(DONE|RUNNING|ON HOLD|HOLD)\b[^:]*:\s*", "", text)
        parts = re.split(r"(?<=[a-z0-9\)\]])\.\s+|:\s+", t, maxsplit=1)
        t = parts[0]
        rest = parts[1] if len(parts) > 1 else ""
    t = KEVIN_PAREN.sub("", t)
    t = _strip_md(t).rstrip(" .:;")
    return t, rest


def item_of(block):
    text = block["text"]
    title, rest = title_of(text)
    mark = block["mark"].lower()
    state = {"x": "done", "-": "hold", "~": "running", ">": "running"}.get(mark, "pending")
    # the marks only (stress test 2026-11-15): a pending line that says "waits until no upgrade is running" was counted
    # as running in the column header while the Running now strip (queue_status.running) left it out
    added = re.search(r"\(added by Kevin (\d{4}-\d{2}-\d{2})\)", text)
    done = re.search(r"\bDONE (\d{4}-\d{2}-\d{2})", text)
    done_on = done.group(1) if done else _done_short(text) if state == "done" else None
    # "(started 2026-11-11 09:47)": the stamp Claude adds when it marks an item [~] (runbook step 3, 2026-11-11); the
    # tab's "Running now" strip shows it, so it is lifted out of the summary
    st = STARTED_RE.search(text)
    started = (st.group(1) + (" " + st.group(2).zfill(5) if st.group(2) else "")) if st else None
    summary = re.sub(r"^[\s.:;,]+", "", STARTED_RE.sub("", rest)).strip()
    details = [re.sub(r"^\s*[-*]\s*", "", l) for l in block["cont"]]
    return {"id": block.get("id"), "num": block["num"], "mark": block["mark"], "state": state, "title": title, "summary": summary,
            "text": text, "details": details, "group": block.get("group"), "added_by": added.group(1) if added else None,
            "done_on": done_on, "started": started}


STARTED_RE = re.compile(r"\s*\(started (\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}))?\)")


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def _done_short(text):
    """'Done Nov 10: ...' -> '2026-11-10' (this year, or last year when that date is still ahead), else None"""
    m = re.search(r"\bDone (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{1,2})\b", text)
    if not m:
        return None
    t = date.today()
    try:
        d = date(t.year, _MONTHS[m.group(1).lower()], int(m.group(2)))
        if (d - t).days > 31:
            d = date(t.year - 1, d.month, d.day)
    except ValueError:
        return None
    return d.isoformat()


def parse(doc: Doc):
    out = {"ok": True, "version": doc.version, "title": "", "intro": [], "sections": [], "queue": [], "groups": [], "queue_pre": {"label": "", "items": []},
           "counts": {"pending": 0, "done": 0, "hold": 0, "running": 0, "open": 0}}
    secs = doc.sections()
    first = secs[0][1] if secs else len(doc.lines)
    for l in doc.lines[:first]:
        if l.startswith("# ") and not out["title"]:
            out["title"] = l[2:].strip()
        elif l.strip():
            out["intro"].append(l.strip())
    for name, _h, s, e in secs:
        body = doc.lines[s:e]
        if (s, e) == (doc.queue_span() or (None, None)):
            units = queue_units(body)
            out["queue"] = [item_of(u) for u in units if u["kind"] == "item"]
            out["queue_pre"] = {"label": "", "items": []}      # every checkbox line is an item now; kept for old clients
            out["groups"] = [{"id": u["group"], "name": u["name"], "line": u["line"],
                              "open": sum(1 for it in out["queue"] if it["group"] == u["group"] and it["state"] != "done"),
                              "total": sum(1 for it in out["queue"] if it["group"] == u["group"])}
                             for u in units if u["kind"] == "head"]
            for it in out["queue"]:
                out["counts"][it["state"]] += 1
            out["counts"]["open"] = sum(1 for it in out["queue"] if it["state"] != "done")
            out["sections"].append({"name": name, "kind": "queue"})
            continue
        items, kind = [], "text"
        if any(CHECK_RE.match(l) for l in body):
            kind = "checklist"
            for l in body:
                m = CHECK_RE.match(l)
                if m:
                    items.append({"text": m.group(2).strip(), "done": m.group(1).lower() == "x"})
                elif l.strip() and items and _is_cont(l):
                    items[-1]["text"] += " " + l.strip()
        elif any(BULLET_RE.match(l) for l in body):
            kind = "bullets"
            for l in body:
                m = BULLET_RE.match(l)
                if m and not _is_cont(l):
                    items.append({"text": m.group(1).strip()})
                elif l.strip() and items:
                    items[-1]["text"] += " " + l.strip()
        else:
            items = [{"text": l.strip()} for l in body if l.strip()]
        out["sections"].append({"name": name, "kind": kind, "items": items})
    return _shown(out)


def valid_date(v):
    """a real calendar date written YYYY-MM-DD (2026-13-45 matched the old pattern and was stored)"""
    if not isinstance(v, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", v):
        return False
    try:
        date.fromisoformat(v)
        return True
    except ValueError:
        return False


def load_doc():
    p = queue_path()
    if not p.is_file():
        return None
    return Doc(p.read_bytes())


def _indent_of(items, numbered):
    for b in items:
        for l in b["cont"]:
            return re.match(r"^\s*", l).group(0)
    return "   " if numbered else "  "


def _ix(units, u):
    """the unit's index by identity (two items can have equal text)"""
    return next(i for i, x in enumerate(units) if x is u)


def _is_open(u):
    return u["mark"].lower() != "x"


def _find_item(items, ident, num=None):
    """an item by its id (position in the version the client read), else by a number exactly one item carries"""
    if ident is not None:
        if isinstance(ident, bool) or not isinstance(ident, int) or not 0 <= ident < len(items):
            return None, f"no item {ident!r}"
        return items[ident], None
    if num is not None:
        hits = [u for u in items if u["num"] == num]
        if len(hits) != 1:
            return None, f"no single item numbered {num!r}"
        return hits[0], None
    return None, "name the item (id)"


def _group_slot(units, group, position, skip=None):
    """where an item goes in a group: "end" = right after the group's last OPEN item, "top" = right before its first
    open item; a group with no open item takes it before its first item (after its heading when it has none), so a
    new or moved item never lands below the done items a group keeps as its archive. group None = the items above
    the first heading (a file without headings). Returns an index into units."""
    members = [u for u in units if u["kind"] == "item" and u["group"] == group and u is not skip]
    opened = [u for u in members if _is_open(u)]
    if opened:
        return _ix(units, opened[0]) if position == "top" else _ix(units, opened[-1]) + 1
    if members:
        return _ix(units, members[0])
    head = next((u for u in units if u["kind"] == "head" and u["group"] == group), None)
    if head is not None:
        return _ix(units, head) + 1
    k = len(units)                                   # nothing to go by: the end of the section, before its trailing blanks
    while k > 0 and units[k - 1]["kind"] == "line" and not units[k - 1]["line"].strip():
        k -= 1
    return k


def apply_queue_op(doc: Doc, body: dict):
    """edit the Queue section's lines in place; returns an error string or None. Only the lines of the item an
    operation names change or move: headings, notes and blank lines stay where they are, and no number is rewritten."""
    span = doc.queue_span()
    if not span:
        return "the file has no '## Queue' section"
    s, e = span
    units = queue_units(doc.lines[s:e])
    items = [u for u in units if u["kind"] == "item"]
    groups = [u["group"] for u in units if u["kind"] == "head"]
    op = body.get("op")
    if op == "add":
        if not isinstance(body.get("title") or "", str):
            return "the title must be text"
        title = (body.get("title") or "").strip()
        if not title:
            return "the item needs a title"
        # the line wraps the title in ** itself: his own ** used to come out as "****bold** title**"
        title = re.sub(r"\s+", " ", title.replace("**", "")).strip()[:300]
        if not title:
            return "the item needs a title"
        det = body.get("details")
        if isinstance(det, list) and all(isinstance(d, str) for d in det):
            det = "\n".join(det)
        if det is not None and not isinstance(det, str):
            return "details must be text, one detail per line"
        details = [d.strip() for d in (det or "").replace("\r", "").split("\n") if d.strip()]
        if body.get("position") not in (None, "", "end", "top"):
            return 'position must be "end" or "top"'
        if body.get("date") is not None and not valid_date(body.get("date")):
            return "date must be a real date, YYYY-MM-DD"
        g = body.get("group")
        if g is not None and (isinstance(g, bool) or g not in groups):
            return f"no group {g!r}"
        if g is None:                                # the first group that still has open work
            first_open = next((u for u in items if _is_open(u)), None)
            g = first_open["group"] if first_open else (items[-1]["group"] if items else (groups[0] if groups else None))
        numbered = bool(items) and all(u["num"] is not None for u in items)
        ind = _indent_of(items, numbered)
        stamp = body.get("date") or date.today().isoformat()
        text = f"**{title}** (added by Kevin {stamp})"
        num = max(u["num"] for u in items) + 1 if numbered else None
        new = {"kind": "item", "id": None, "num": num, "mark": " ", "text": text, "group": g,
               "first": f"{num}. [ ] {text}" if numbered else f"- [ ] {text}", "cont": [f"{ind}- {d}" for d in details]}
        units.insert(_group_slot(units, g, body.get("position") or "end"), new)
    elif op == "move":
        src, err = _find_item(items, body.get("id"), body.get("num"))
        if err:
            return err
        if body.get("before") is not None or body.get("after") is not None:
            after = body.get("before") is None
            tgt, err = _find_item(items, body.get("after") if after else body.get("before"))
            if err:
                return "target: " + err
            if tgt is src:
                return None                          # dropped on itself: not a byte changes
            units.pop(_ix(units, src))
            units.insert(_ix(units, tgt) + (1 if after else 0), src)
        elif body.get("group") is not None:
            g = body.get("group")
            if isinstance(g, bool) or g not in groups:
                return f"no group {g!r}"
            if body.get("position") not in (None, "", "end", "top"):
                return 'position must be "end" or "top"'
            k = _group_slot(units, g, body.get("position") or "top", skip=src)
            k -= 1 if _ix(units, src) < k else 0     # the slot was counted with the item still in place
            units.pop(_ix(units, src))
            units.insert(k, src)
        else:
            return "say where: before, after or group"
    elif op == "hold":
        b, err = _find_item(items, body.get("id"), body.get("num"))
        if err:
            return err
        if b["mark"].lower() == "x":
            return f"“{title_of(b['text'])[0]}” is done; it cannot go on hold"
        if not isinstance(body.get("hold"), bool):
            return "say hold: true or false"
        if b["mark"] in ("~", ">"):
            # Hold then Resume used to turn a running item's [~] into [ ]: it dropped out of Running now while Claude was
            # still on it, and the next tick could start it a second time (stress test 2026-11-15). The mark is Claude's.
            return f"“{show_text(title_of(b['text'])[0])}” is running: Claude is already on it. Hold is for items that have not started."
        want = "-" if body.get("hold") else " "
        b["first"] = b["first"][:b["mark_at"]] + want + b["first"][b["mark_at"] + 1:]
        b["mark"] = want
    elif op == "reorder":
        return "this tab is out of date (the queue now moves one item at a time); reload the editor"
    else:
        return f"unknown op {op!r}"
    doc.lines[s:e] = unit_lines(units)
    return None


# ------------------------------------------------------------------------------------- the inbox (My to-do)
# Kevin, 2026-11-06: "add review hub to editor instead of being a separate artifact. add it as part of my to-dos ...
# better keep them organized so I don't get overwhelmed or I can choose which categories to pay attention to";
# "let me order the to do hub by dragging". So one file holds every category: the order of `categories` and the
# order of `items` inside a category are HIS order (new items land at the end of their category), and the
# review-hub items (maps, rounds, upgrades), the open questions for him and his own to-dos are all the same shape.
# Kevin, 2026-11-07: "in queue organize review rounds by country and add flag and collapsability since I work on
# things by country. Shadow reviewer just becomes part of regular article review from now on so merge that as part of
# the review: rounds". So there is no "shadow" category any more: its items live in "rounds" (migrate() moves the old
# ones, sync_live() seeds new ones there), every item comes back with its country (`group`, derived below) and the tab
# draws the rounds category as one collapsible group per country, flag first.
CATEGORIES = [("rounds", "Review"), ("maps", "Review: maps"),
              ("feedback", "Feedback for Claude"), ("social", "Social"),
              ("setup", "Setup before Friday"), ("mine", "My own to-dos")]
# old category id -> where its items live now. "upgrades" (Review: articles) merged 2026-11-08, Kevin: "what is the
# difference between Review rounds, Review articles. If same then merge": a rewritten article and its rounds are one
# review of one article, so they sit together under its country.
MERGED_CATS = {"shadow": "rounds", "upgrades": "rounds"}
RENAMED_CATS = {"rounds": ("Review: rounds", "Review")}   # id -> (old default name, new name): a name he set himself stays
# a category whose items moved out of the inbox; dropped on load once it holds nothing. "push": the Nov 10 push package's
# items became the Queue tab's own Push package section (tools/push_package.py, 2026-11-10)
RETIRED_CATS = ("push",)
STATUSES = ("new", "seen", "done", "needs-changes")
SHOTS_DIR = ".tmp/review_hub/shots"           # served by the photo server at /site/<path>
FLAGS_DIR = "Images/web/flags"                # the nav's local flags (tools/localize_flags.py), <iso>.png

# country folder (Drafts/<tier>/<folder>/, or <folder>/ live) -> (name as the nav shows it, ISO-3166 alpha-2 of its flag)
COUNTRIES = {
    "albania": ("Albania", "al"), "argentina": ("Argentina", "ar"), "armenia": ("Armenia", "am"), "australia": ("Australia", "au"),
    "belgium": ("Belgium", "be"), "bosnia": ("Bosnia", "ba"), "brazil": ("Brazil", "br"), "chile": ("Chile", "cl"),
    "colombia": ("Colombia", "co"), "croatia": ("Croatia", "hr"), "cuba": ("Cuba", "cu"), "denmark": ("Denmark", "dk"),
    "egypt": ("Egypt", "eg"), "el-salvador": ("El Salvador", "sv"), "estonia": ("Estonia", "ee"), "finland": ("Finland", "fi"),
    "france": ("France", "fr"), "georgia": ("Georgia", "ge"), "germany": ("Germany", "de"), "greece": ("Greece", "gr"),
    "guatemala": ("Guatemala", "gt"), "hungary": ("Hungary", "hu"), "india": ("India", "in"), "indonesia": ("Indonesia", "id"),
    "italy": ("Italy", "it"), "japan": ("Japan", "jp"), "kosovo": ("Kosovo", "xk"), "latvia": ("Latvia", "lv"),
    "mexico": ("Mexico", "mx"), "montenegro": ("Montenegro", "me"), "morocco": ("Morocco", "ma"), "netherlands": ("Netherlands", "nl"),
    "new-zealand": ("New Zealand", "nz"), "nicaragua": ("Nicaragua", "ni"), "north-macedonia": ("North Macedonia", "mk"),
    "peru": ("Peru", "pe"), "philippines": ("Philippines", "ph"), "portugal": ("Portugal", "pt"), "serbia": ("Serbia", "rs"),
    "slovenia": ("Slovenia", "si"), "spain": ("Spain", "es"), "sweden": ("Sweden", "se"), "switzerland": ("Switzerland", "ch"),
    "tanzania": ("Tanzania", "tz"), "thailand": ("Thailand", "th"), "tunisia": ("Tunisia", "tn"), "turkiye": ("Türkiye", "tr"),
    "uk": ("UK", "gb"), "vietnam": ("Vietnam", "vn"),
}
_BY_NAME = {n.lower(): k for k, (n, _i) in COUNTRIES.items()}
_BY_NAME.update({"turkey": "turkiye", "bosnia and herzegovina": "bosnia", "macedonia": "north-macedonia",
                 "united kingdom": "uk", "england": "uk", "scotland": "uk"})


def country_key(text):
    """'Türkiye' / 'Turkiye' / 'north macedonia' / 'north-macedonia' -> the country folder, else None"""
    import unicodedata
    if not text:
        return None
    raw = str(text).strip().lower()
    t = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode()
    t = re.sub(r"[\s_]+", "-", t)
    if t in COUNTRIES:
        return t
    return _BY_NAME.get(raw) or _BY_NAME.get(t.replace("-", " "))


def _key_from_path(rel):
    """Drafts/<Upcoming|Full Articles|Field Notes>/<country>/x.html or <country>/x.html -> the country folder"""
    if not rel:
        return None
    parts = [p for p in str(rel).replace("\\", "/").split("/") if p]
    if len(parts) >= 2 and parts[0] == "Drafts":
        parts = parts[2:]
    if len(parts) >= 2 and parts[0].lower() in COUNTRIES:
        return parts[0].lower()
    return None


def _key_from_slug(slug):
    """'top10-turkiye-r3' / 'north-macedonia-itinerary' -> the country folder named in the slug, else None"""
    if not slug:
        return None
    s = "-" + re.sub(r"-r\d+$", "", str(slug).lower()) + "-"
    for k in sorted(COUNTRIES, key=len, reverse=True):         # north-macedonia before any shorter name
        if f"-{k}-" in s:
            return k
    return None


def item_country(it):
    """the item's country folder: its own fields first, then the article it points at, then the round's slug"""
    art = it.get("article")
    iid = str(it.get("id", ""))
    for k in (country_key(it.get("country")),
              _key_from_path(art.get("path") if isinstance(art, dict) else art),
              _key_from_path((it.get("links") or {}).get("editor")),
              _key_from_path((it.get("links") or {}).get("preview")),
              _key_from_slug((it.get("round") or {}).get("slug")),
              _key_from_slug(iid[6:] if iid.startswith("round-") else None),
              _key_from_slug(iid[7:] if iid.startswith("shadow-") else None)):
        if k:
            return k
    return None


def _upcoming_folders():
    d = ROOT / "Drafts" / "Upcoming"
    return {x.name for x in d.iterdir() if x.is_dir()} if d.is_dir() else set()


def upcoming_keys(obj):
    """the review countries shown under Upcoming: a Drafts/Upcoming folder, with his drags (upcoming_override) on top"""
    keys = _upcoming_folders()
    for k, v in (obj.get("upcoming_override") or {}).items():
        (keys.add if v else keys.discard)(k)
    return sorted(keys)


def item_group(it):
    """{key, name, flag} for the country an item belongs to (the tab's group), or None (the tab's 'Other')"""
    k = item_country(it)
    if not k:
        return None
    name, iso = COUNTRIES[k]
    return {"key": k, "name": name, "flag": f"{FLAGS_DIR}/{iso}.png" if (ROOT / FLAGS_DIR / f"{iso}.png").is_file() else None}


def _article_key(it):
    """what 'the same article' means for keeping a round and its Shadow pass together: the article path, else the slug
    without its round number"""
    art = it.get("article")
    p = (art.get("path") if isinstance(art, dict) else art) or (it.get("links") or {}).get("editor")
    if p:
        return str(p).replace("\\", "/").lower()
    iid = str(it.get("id", ""))
    slug = (it.get("round") or {}).get("slug") or (iid[6:] if iid.startswith("round-") else iid[7:] if iid.startswith("shadow-") else "")
    return re.sub(r"-r\d+$", "", slug.lower()) or None


def insert_with_article(items, it, cat):
    """a new round or Shadow item lands right after the last item of ITS article in the category (Kevin reviews a round
    and the Shadow pass in one sitting, so they sit together), else at the end of the category; nothing else moves"""
    key = _article_key(it)
    last = None
    if key:
        for i, x in enumerate(items):
            if x.get("cat") == cat and _article_key(x) == key:
                last = i
    if last is None:
        items.append(it)
    else:
        items.insert(last + 1, it)


def redline_dir():
    return Path(os.environ.get("QUEUE_TAB_REDLINE") or _state.redline_dir(default=ROOT / ".tmp" / "redline"))


def empty_store():
    return {"categories": [{"id": i, "name": n} for i, n in CATEGORIES], "items": [], "updated": None}


def load_todo():
    p = todo_path()
    if not p.is_file() or p.stat().st_size == 0:
        return empty_store(), version_of(b"")
    data = p.read_bytes()
    try:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            # written through a cp1252 console (an agent's PowerShell): read the stray bytes as cp1252 instead of locking
            # the whole list; the next save writes clean UTF-8
            text = show_text(data.decode("utf-8", "surrogateescape")).lstrip("\ufeff")
        obj = json.loads(text)
    except Exception as e:
        raise RuntimeError(f"{p.name} is unreadable, refusing to overwrite it: {e}")
    if not isinstance(obj, dict) or not isinstance(obj.get("items"), list):
        raise RuntimeError(f"{p.name} is not a to-do store")
    if migrate(obj):
        obj["_migrated"] = True                 # the next save (a GET's sync, or any write) persists the new shape
    return obj, version_of(data)


def migrate(obj):
    """the first store (text/done/link) and hub docs (type/status/notes) become inbox items in place; a category that was
    merged away (shadow -> rounds, 2026-11-07) disappears and its items move, each placed after the last item of its
    article in the new category, status/note/reply untouched. Returns True when the store changed shape."""
    changed = False
    if not isinstance(obj.get("categories"), list) or not obj["categories"]:
        obj["categories"] = [{"id": i, "name": n} for i, n in CATEGORIES]
    for old_id, new_id in MERGED_CATS.items():
        if any(c["id"] == old_id for c in obj["categories"]):
            obj["categories"] = [c for c in obj["categories"] if c["id"] != old_id]
            if not any(c["id"] == new_id for c in obj["categories"]):
                obj["categories"].insert(0, {"id": new_id, "name": dict(CATEGORIES).get(new_id, new_id)})
            changed = True
        moving = [it for it in obj["items"] if it.get("cat") == old_id]
        if moving:
            obj["items"] = [it for it in obj["items"] if it.get("cat") != old_id]
            for it in moving:
                it["cat"] = new_id
                it["moved_from"] = old_id
                insert_with_article(obj["items"], it, new_id)
            changed = True
    for c in obj["categories"]:
        if c["id"] in RENAMED_CATS and c.get("name") == RENAMED_CATS[c["id"]][0]:
            c["name"] = RENAMED_CATS[c["id"]][1]
            changed = True
    for cid in RETIRED_CATS:
        if any(c["id"] == cid for c in obj["categories"]) and not any(it.get("cat") == cid for it in obj["items"]):
            obj["categories"] = [c for c in obj["categories"] if c["id"] != cid]
            changed = True
    known = {c["id"] for c in obj["categories"]}
    for it in obj["items"]:
        if "title" not in it:
            it["title"] = it.pop("text", "") or ""
        if "status" not in it:
            it["status"] = "done" if it.pop("done", False) else "new"
        it.pop("done", None)
        if it.get("cat") not in known:
            it["cat"] = "mine"
        if "links" not in it or not isinstance(it["links"], dict):
            it["links"] = {}
        if it.get("link") and "editor" not in it["links"] and "url" not in it["links"]:
            it["links"]["url" if re.match(r"^https?://", it["link"]) else "editor"] = it.pop("link")
        it.pop("link", None)
        for k in ("summary", "note", "reply", "due", "created", "done_at", "seen_at"):
            it.setdefault(k, None)
        it.setdefault("kind", "review" if it.get("shots") else "todo")
        it.setdefault("id", uuid.uuid4().hex[:10])
    if group_runs(obj):
        changed = True
    return changed


GROUPED_CATS = ("rounds",)


def group_runs(obj):
    """Keep each country's items of a grouped category next to each other in the stored order (countries in the order
    they first appear, items keeping their own order; items with no country last), so the stored order is exactly the
    order the tab draws. New rounds and Shadow items are seeded beside their article, but a country's later articles
    landed at the end of the category, so Türkiye/Greece/North Macedonia items alternated in the store (2026-11-08) and
    the per-country arrows and country drags (which move contiguous runs) misbehaved. Returns True if it reordered."""
    moved = False
    for cat in GROUPED_CATS:
        idx = [i for i, it in enumerate(obj["items"]) if it.get("cat") == cat]
        if not idx:
            continue
        items = [obj["items"][i] for i in idx]
        order, buckets = [], {}
        for it in items:
            k = item_country(it) or "~other"
            if k not in buckets:
                buckets[k] = []
                order.append(k)
            buckets[k].append(it)
        order.sort(key=lambda k: k == "~other")            # stable: only pushes 'Other' to the end
        grouped = [it for k in order for it in buckets[k]]
        if [id(x) for x in grouped] != [id(x) for x in items]:
            for i, it in zip(idx, grouped):
                obj["items"][i] = it
            moved = True
    return moved


def todo_payload(obj, version, with_items=True):
    """the GET answer. with_items=False leaves the items out (todo_delta sends only the ones that changed)"""
    counts = {}
    items = []
    for it in obj["items"]:
        if with_items:
            items.append(dict(it, group=item_group(it)))    # the country group is derived on every read, never stored
        c = counts.setdefault(it["cat"], {"open": 0, "new": 0, "done": 0, "needs": 0})
        if it["status"] == "done":
            c["done"] += 1
        else:
            c["open"] += 1
            if it["status"] == "new":
                c["new"] += 1
            if it["status"] == "needs-changes":
                c["needs"] += 1
    out = {"ok": True, "version": version, "categories": obj["categories"], "items": items, "counts": counts,
           "statuses": list(STATUSES), "shots_dir": SHOTS_DIR, "flags_dir": FLAGS_DIR, "grouped": ["rounds"],
           # the review countries split like the Drafts folders (Kevin, 2026-11-11: "the country review should be split
           # into upcoming and backlog"): a country with a Drafts/Upcoming/<country>/ folder is Upcoming, unless he dragged
           # it ("let me drag between upcoming and backlog"): his drag is kept in upcoming_override and wins. The folders
           # never move from here.
           "upcoming": upcoming_keys(obj)}
    if not with_items:
        del out["items"]
    return out


def item_sigs(obj):
    """id -> the item as text: what todo_delta compares to tell which items a write changed"""
    return {it.get("id"): json.dumps(it, sort_keys=True, ensure_ascii=False, default=str) for it in obj["items"]}


def todo_delta(obj, base, version, ids0, sigs0):
    """The answer to a write that asked for `delta` (the Queue tab; Fable's stress test 2026-11-23, O9 / idea 9, Kevin
    2026-11-30). The store is ~560 items and the full answer ~480 KB, which took 120-420 ms on this machine's loopback for
    every move. The write's version check proves the tab holds the list as of `base`, so it only needs what this write
    changed: the new version, the items that differ (with their derived group), the ids that left, and the whole id order
    only when the order moved. Everything else in the GET answer (categories, counts, upcoming, ...) is small and comes
    along as it is. The tab lays it over its list; the result is exactly what a GET would answer (tools/test_queue_fast.py)."""
    out = todo_payload(obj, version, with_items=False)
    ids = [it.get("id") for it in obj["items"]]
    have = set(ids)
    out.update(delta=True, base=base,
               changed=[dict(it, group=item_group(it)) for it in obj["items"]
                        if sigs0.get(it.get("id")) != json.dumps(it, sort_keys=True, ensure_ascii=False, default=str)],
               removed=[i for i in ids0 if i not in have])
    if ids != ids0:
        out["order"] = ids
    return out


def resolve_cat(obj, raw):
    """(category id | None, hint | None) for the category an agent or the tab names. An id that was merged away maps to
    where its items live now ("upgrades" -> "rounds": the module's own docstring told agents to use "upgrades", and those
    items fell through to "mine", stress test 2026-11-15); a different case or the category's name is matched too."""
    cats = obj["categories"]
    ids = {c["id"] for c in cats}
    if not isinstance(raw, str) or not raw.strip():
        return None, None
    c = raw.strip()
    if c in ids:
        return c, None
    low = c.lower()
    if MERGED_CATS.get(low) in ids:
        return MERGED_CATS[low], None
    hit = next((x["id"] for x in cats if x["id"].lower() == low or str(x.get("name", "")).lower() == low), None)
    if hit:
        return hit, None
    return None, f"category {c[:40]!r} is not one of {', '.join(sorted(ids))}"


def _clean_str(v, n=2000):
    return str(v).replace("\r", " ").replace("\n", " ").strip()[:n] if v is not None else ""


def _clean_text(v, n=2000):
    """A note or a reply keeps its line breaks (Shift+Enter in the Queue tab's boxes, 2026-11-21): CRLF and CR become LF,
    trailing spaces go, and three or more line breaks in a row become one blank line. Titles and the rest stay one line
    (_clean_str)."""
    if v is None:
        return ""
    t = re.sub(r"\n{3,}", "\n\n", str(v).replace("\r\n", "\n").replace("\r", "\n"))
    return "\n".join(x.rstrip() for x in t.split("\n")).strip()[:n]


def _clean_links(v):
    if isinstance(v, str):
        v = {"url" if re.match(r"^https?://", v) else "editor": v}
    if not isinstance(v, dict):
        return {}
    return {_clean_str(k, 40): _clean_str(x, 600) for k, x in v.items() if _clean_str(x, 600) and _clean_str(k, 40)}


def _clean_shots(v):
    if not isinstance(v, dict):
        return None
    out = {k: _clean_str(x, 300).replace("\\", "/") for k, x in v.items() if k in ("desktop", "phone") and _clean_str(x, 300)}
    return out or None


ID_RE = re.compile(r"^[\w.:-]{1,80}$")          # letters, digits, _ . : - (what every id in use looks like); no spaces or markup


def _text_fields(body, keys):
    """an error when one of the named fields is there and is not text (a dict or a list used to be stored as its repr)"""
    for k in keys:
        if body.get(k) is not None and not isinstance(body[k], (str, int, float)) or isinstance(body.get(k), bool):
            return f"{k} must be text"
    return None


def _bad_links(v):
    if v is None or isinstance(v, str):
        return None
    if not isinstance(v, dict) or not all(isinstance(k, str) and isinstance(x, str) for k, x in v.items()):
        return "links must be an object of text values, like {\"editor\": \"greece/athens.html\"}"
    return None


def new_item(body, now):
    err = _text_fields(body, ("id", "cat", "title", "text", "summary", "note", "due", "cat_name")) or _bad_links(body.get("links") if "links" in body else body.get("link"))
    if err:
        return None, err
    if body.get("id") is not None and not ID_RE.match(str(body["id"])):
        return None, "id must be 1 to 80 letters, digits, dashes, dots or underscores"
    cat = _clean_str(body.get("cat"), 40) or "mine"
    it = {"id": _clean_str(body.get("id"), 80) or uuid.uuid4().hex[:10], "cat": cat,
          "kind": body.get("kind") if body.get("kind") in ("todo", "review", "question") else ("review" if body.get("shots") else "todo"),
          "title": _clean_str(body.get("title") or body.get("text"), 500), "summary": _clean_str(body.get("summary")) or None,
          "status": body.get("status") if body.get("status") in STATUSES else "new",
          "note": _clean_text(body.get("note")) or None, "reply": None, "due": None,
          "links": _clean_links(body.get("links") or body.get("link")), "shots": _clean_shots(body.get("shots")),
          "created": now, "done_at": None, "seen_at": None}
    for k in ("country", "article", "round", "source"):
        if body.get(k) is not None:
            it[k] = body[k]
    due = _clean_str(body.get("due"), 12)
    if due:
        if not valid_date(due):
            return None, "due must be a real date, YYYY-MM-DD"
        it["due"] = due
    if not it["title"]:
        return None, "the item needs a title"
    return it, None


def _id_list(order):
    return isinstance(order, list) and all(isinstance(x, str) for x in order)


def apply_todo_op(obj, body, hints=None):
    """one operation on the store; returns an error sentence or None. `hints` (a list) collects what the caller should
    know about a write that went through differently than asked (an unknown category)."""
    op = body.get("op")
    items = obj["items"]
    cats = obj["categories"]
    hints = hints if hints is not None else []
    now = datetime.now().isoformat(timespec="seconds")
    if op == "add":
        it, err = new_item(body, now)
        if err:
            return err
        cat, why = resolve_cat(obj, it["cat"])
        if cat:
            it["cat"] = cat
        elif body.get("cat_name") and ID_RE.match(it["cat"]) and _clean_str(body["cat_name"], 60):
            cats.append({"id": it["cat"], "name": _clean_str(body["cat_name"], 60)})
        else:
            hints.append(f"{it['id']}: {why or 'no category named'}; it went to My own to-dos (mine). Move it with op update, cat.")
            it["cat"] = "mine"
        if any(x["id"] == it["id"] for x in items):
            return f"an item {it['id']!r} exists; use update"
        if body.get("position") == "top":
            first = next((i for i, x in enumerate(items) if x["cat"] == it["cat"]), len(items))
            items.insert(first, it)
        elif it["cat"] in GROUPED_CATS and it["kind"] == "review":
            insert_with_article(items, it, it["cat"])   # a review lands beside its article's rounds, like the live ones
        else:
            items.append(it)                      # the end of its category: Kevin's order is never reshuffled
        return None
    if op == "reorder_cats":
        order = body.get("order")
        ids = [c["id"] for c in cats]
        if not _id_list(order) or sorted(order) != sorted(ids):
            return "the order must list every category exactly once"
        by = {c["id"]: c for c in cats}
        obj["categories"] = [by[i] for i in order]
        return None
    if op == "set_upcoming":                                # his drag between Upcoming and Backlog
        key = body.get("key").strip() if isinstance(body.get("key"), str) else ""
        if not key or key == "_other" or key not in COUNTRIES:
            return f"no country {str(body.get('key'))[:40]!r}"
        if not isinstance(body.get("upcoming"), bool):
            return "say upcoming: true or false"
        ov = obj.setdefault("upcoming_override", {})
        if bool(body.get("upcoming")) == (key in _upcoming_folders()):
            ov.pop(key, None)                                  # back to what the folder says: no override needed
        else:
            ov[key] = bool(body.get("upcoming"))
        return None
    if op == "rename_cat":
        c = next((c for c in cats if c["id"] == body.get("id")), None)
        if not c:
            return f"no category {body.get('id')!r}"
        name = _clean_str(body.get("name"), 60) if isinstance(body.get("name"), str) else ""
        if not name:
            return "the category needs a name"
        c["name"] = name
        return None
    if op == "reorder":
        order = body.get("order")
        cat = body.get("cat")
        if cat:                                   # the order inside one category; other categories keep theirs
            mine = [x["id"] for x in items if x["cat"] == cat]
            if not _id_list(order) or sorted(order) != sorted(mine) or len(set(order)) != len(mine):
                return "the order must list every item of the category exactly once"
            by = {x["id"]: x for x in items}
            seq = iter(order)
            obj["items"] = [by[next(seq)] if x["cat"] == cat else x for x in items]
            return None
        ids = [x["id"] for x in items]
        if not _id_list(order) or sorted(order) != sorted(ids) or len(set(order)) != len(ids):
            return "the order must list every to-do's id exactly once"
        by = {x["id"]: x for x in items}
        obj["items"] = [by[i] for i in order]
        return None
    it = next((x for x in items if x.get("id") == body.get("id")), None) if isinstance(body.get("id"), str) else None
    if not it:
        return f"no to-do {str(body.get('id'))[:80]!r}"
    if op == "update":
        err = _text_fields(body, ("title", "text", "summary", "note", "reply", "due")) or _bad_links(body.get("links") if "links" in body else body.get("link"))
        if err:
            return err
        for k in ("title", "text"):
            if k in body:
                t = _clean_str(body[k], 500)
                if not t:
                    return "the item needs a title"
                it["title"] = t
        if "due" in body:
            due = _clean_str(body["due"], 12)
            if due and not valid_date(due):
                return "due must be a real date, YYYY-MM-DD"
            it["due"] = due or None
        for k in ("summary", "note", "reply"):
            if k in body:
                it[k] = (_clean_str if k == "summary" else _clean_text)(body[k]) or None
                if k == "reply":
                    it["replied_at"] = now if it[k] else None
        if "links" in body or "link" in body:
            it["links"] = _clean_links(body.get("links") if "links" in body else body.get("link"))
        if "shots" in body:
            it["shots"] = _clean_shots(body["shots"])
        if "cat" in body:
            cat, why = resolve_cat(obj, body["cat"])
            if not cat:
                hints.append(f"{it['id']}: {why or 'cat must name a category'}; it stays in {it['cat']}.")
            elif cat != it["cat"]:
                it["moved_from"] = it["cat"]
                it["cat"] = cat
                items.remove(it)
                if cat in GROUPED_CATS:
                    insert_with_article(items, it, cat)
                else:
                    items.append(it)
        if "status" in body:
            st = body["status"]
            if st not in STATUSES:
                return f"status must be one of {', '.join(STATUSES)}"
            _set_status(it, st, now)
    elif op == "toggle":
        if "done" in body and not isinstance(body["done"], bool):
            return "say done: true or false"                  # "false" (text) used to count as true
        done = bool(body.get("done", it["status"] != "done"))
        _set_status(it, "done" if done else "seen", now)
    elif op == "delete":
        items.remove(it)
    else:
        return f"unknown op {op!r}"
    it["updated"] = now
    return None


def _set_status(it, st, now):
    it["status"] = st
    it["done_at"] = now if st == "done" else None
    if st in ("seen", "done", "needs-changes") and not it.get("seen_at"):
        it["seen_at"] = now
    if st in ("done", "needs-changes"):
        it["decided_at"] = now


# ---- what is waiting on him, read live: pending rounds and the Shadow reviewer's unanswered threads
def live_rounds():
    """{slug: {rel, changes, left, title}} for every round with a proposal and no applied.json"""
    out = {}
    d = redline_dir()
    if not d.is_dir():
        return out
    for r in sorted(d.iterdir()):
        pj = r / "proposal.json"
        if not r.is_dir() or not pj.is_file() or (r / "applied.json").is_file() or not re.search(r"-r\d+$", r.name):
            continue
        try:
            p = json.loads(pj.read_text(encoding="utf-8-sig"))
            dec = json.loads((r / "decisions.json").read_text(encoding="utf-8-sig")) if (r / "decisions.json").is_file() else {}
        except Exception:
            continue
        rel = f"{p.get('article_dir', '').rstrip('/')}/{p.get('article', '')}".strip("/")
        n = len(p.get("changes") or [])
        out[r.name] = {"rel": rel, "changes": n, "left": max(0, n - len(dec)), "title": p.get("title") or r.name,
                       "created": p.get("created")}
    return out


def _rel_for_comments(stem):
    """turkiye__istanbul -> the article's repo path (a draft first, then live)"""
    parts = stem.split("__")
    if len(parts) != 2:
        return None
    country, slug = parts
    for base in ("Drafts/Upcoming", "Drafts/Full Articles", "Drafts/Field Notes", ""):
        p = ROOT / base / country / f"{slug}.html" if base else ROOT / country / f"{slug}.html"
        if p.is_file():
            return str(p.relative_to(ROOT)).replace("\\", "/")
    return None


def live_shadow():
    """{comments stem: {rel, open}} = articles with Shadow reviewer threads Kevin has not answered"""
    out = {}
    d = redline_dir() / "_comments"
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.json")):
        try:
            th = json.loads(f.read_text(encoding="utf-8-sig")).get("threads") or []
        except Exception:
            continue
        n = sum(1 for t in th if not t.get("resolved") and (t.get("author") == "Shadow reviewer" or t.get("shadow") or str(t.get("id", "")).startswith("sr-"))
                and not any((r.get("author") or "").lower().startswith("kevin") for r in t.get("replies") or []))
        if n:
            out[f.stem] = {"rel": _rel_for_comments(f.stem), "open": n}
    return out


def _slug_name(slug):
    return slug.replace("-", " ").title().replace("Naxos Ios", "Naxos and Ios")


def _shots_for(iid):
    base = ROOT / SHOTS_DIR
    d, p = base / f"{iid}-desktop.jpg", base / f"{iid}-phone.jpg"
    if d.is_file() or p.is_file():
        return {k: f"{SHOTS_DIR}/{iid}-{k}.jpg" for k, f in (("desktop", d), ("phone", p)) if f.is_file()}
    return None


def sync_live(obj):
    """upsert the live round and Shadow items; returns True when anything changed"""
    now = datetime.now().isoformat(timespec="seconds")
    changed = False
    # 2026-11-15: two comment files whose names end in the same slug feed one "shadow-<slug>" item, and each pass set its
    # count to the first and back to the second, so this said "changed" on every read and every GET rewrote the store
    # with nothing new but its `updated` stamp. What counts is whether the items differ at the end.
    snapshot = json.dumps(obj["items"], sort_keys=True, default=str)
    by_id = {x["id"]: x for x in obj["items"]}
    rounds = live_rounds()
    for slug, r in rounds.items():
        iid = "round-" + slug
        art, rn = slug.rsplit("-r", 1)
        summary = (f"{r['left']} of {r['changes']} changes waiting" if r["left"] != r["changes"] else f"{r['changes']} changes waiting") + " in the editor's review pane."
        it = by_id.get(iid)
        if not it:
            it = {"id": iid, "cat": "rounds", "kind": "review", "title": f"{_slug_name(art)}, round {rn}", "summary": summary, "status": "new",
                  "note": None, "reply": None, "due": None, "links": {"editor": r["rel"]}, "shots": _shots_for(iid), "created": now,
                  "done_at": None, "seen_at": None, "round": {"slug": slug, "changes": r["changes"], "left": r["left"]}, "source": "live: .tmp/redline"}
            ck = _key_from_path(r["rel"])
            if ck:
                it["country"] = COUNTRIES[ck][0]
            insert_with_article(obj["items"], it, "rounds")
            by_id[iid] = it
            changed = True
        else:
            rd = it.get("round") or {}
            if (rd.get("changes"), rd.get("left")) != (r["changes"], r["left"]) or (it["status"] == "done" and r["left"]):
                it["round"] = {"slug": slug, "changes": r["changes"], "left": r["left"]}
                it["summary"] = summary
                if it["status"] == "done" and r["left"]:
                    _set_status(it, "seen", now)
                changed = True
            if not it.get("shots") and _shots_for(iid):
                it["shots"] = _shots_for(iid)
                changed = True
    for it in obj["items"]:            # a round applied or deleted since is finished
        if it["cat"] == "rounds" and it.get("round") and it["id"].startswith("round-") and it["round"]["slug"] not in rounds and it["status"] != "done":
            _set_status(it, "done", now)
            it["summary"] = (it.get("summary") or "").split(" waiting")[0].strip(" .") + ". Applied."
            changed = True
    # Any other item that names a round (the Review Hub's "upgrade-*" articles) carried the count from the day it was
    # imported, so a round applied since still showed "20 changes" (QA 2026-11-10: Cappadocia, cappadocia-r3, applied).
    # Now its count follows the live round while it is open, and once the round is applied it says so and counts nothing.
    # Its status is left alone: the item is about the article, not only that round.
    for it in obj["items"]:
        rd = it.get("round")
        if it["id"].startswith("round-") or not isinstance(rd, dict) or not rd.get("slug"):
            continue
        live = rounds.get(rd["slug"])
        if live:
            want = {"slug": rd["slug"], "changes": live["changes"], "left": live["left"]}
        elif (redline_dir() / rd["slug"] / "applied.json").is_file():
            want = {"slug": rd["slug"], "changes": rd.get("changes"), "left": 0, "applied": True}
        else:
            want = {"slug": rd["slug"], "changes": None, "left": None, "gone": True}    # no such round any more: no count
        if want != rd:
            it["round"] = want
            changed = True
    shadow = live_shadow()
    for stem, s in shadow.items():
        iid = "shadow-" + stem.split("__")[-1]
        it = by_id.get(iid)
        summary = f"{s['open']} Shadow reviewer thread{'s' if s['open'] != 1 else ''} (sr-) without your yes/no. Answer them in the editor's review pane."
        if not it:
            # the Shadow pass is part of the article's review (Kevin, 2026-11-07): it lives in "rounds", beside the article's rounds
            it = {"id": iid, "cat": "rounds", "kind": "todo", "title": f"{_slug_name(stem.split('__')[-1])}: answer the Shadow reviewer", "summary": summary,
                  "status": "new", "note": None, "reply": None, "due": None, "links": {"editor": s["rel"]} if s["rel"] else {}, "shots": None,
                  "created": now, "done_at": None, "seen_at": None, "shadow_open": s["open"], "source": "live: .tmp/redline/_comments"}
            ck = country_key(stem.split("__")[0]) or _key_from_path(s["rel"])
            if ck:
                it["country"] = COUNTRIES[ck][0]
            insert_with_article(obj["items"], it, "rounds")
            by_id[iid] = it
            changed = True
        elif it.get("shadow_open") != s["open"] or it["status"] == "done":
            it["shadow_open"] = s["open"]
            it["summary"] = summary
            if it["status"] == "done":
                _set_status(it, "seen", now)
            changed = True
    for it in obj["items"]:
        if it["id"].startswith("shadow-") and it.get("shadow_open") is not None and it["status"] != "done" and not any(k.split("__")[-1] == it["id"][7:] for k in shadow):
            _set_status(it, "done", now)
            it["summary"] = "All answered."
            changed = True
    # (2026-12-06) a new item whose article is on no disk here (no draft, no live page: always so in a fresh clone) went
    # to the END of rounds, out of its country's run, and the next read's migrate() regrouped it and rewrote the store
    # with nothing new. Grouped now, before this save, as every write already is.
    if changed:
        group_runs(obj)
    return changed and json.dumps(obj["items"], sort_keys=True, default=str) != snapshot


_sync_at = {"t": 0.0}


def save_todo(obj):
    """writes the store; returns the bytes written (version_of(them) is the store's new version)"""
    obj.pop("_migrated", None)
    obj["updated"] = datetime.now().isoformat(timespec="seconds")
    data = json.dumps(obj, indent=1, ensure_ascii=False).encode("utf-8")
    write_bytes_atomic(todo_path(), data)
    # (2026-12-06) R2 keeps exactly the open to-dos' screenshots, so the cloud editor shows them and a done one's go
    # (tools/cloud_shots.py, in the background, at most every 30 s; nothing unless the cloud is on and this is the real store)
    try:
        import cloud_shots
        cloud_shots.kick("review")
    except Exception:
        pass
    return data


def import_review_hub(obj, docs_dir=None):
    """the Review Hub artifact's items (its builder left .tmp/review_hub/docs/*.json) become inbox items;
    screenshots are the local files in .tmp/review_hub/shots. Existing ids are left alone."""
    from urllib.parse import unquote
    docs_dir = Path(docs_dir or (ROOT / ".tmp" / "review_hub" / "docs"))
    have = {x["id"] for x in obj["items"]}
    cat_of = {"map": "maps", "round": "rounds", "upgrade": "rounds", "social": "social", "fix": "mine", "other": "mine"}
    n = 0
    for f in sorted(docs_dir.glob("*.json"), key=lambda f: json.loads(f.read_text(encoding="utf-8-sig")).get("order", 0)):
        d = json.loads(f.read_text(encoding="utf-8-sig"))
        if d["id"] in have:
            continue
        links = {}
        path = (d.get("article") or {}).get("path") or ""
        if path:
            links["editor"] = path
        pv = (d.get("links") or {}).get("preview") or ""
        m = re.search(r"/site/(.+)$", pv)
        if m and unquote(m.group(1)) != path:
            links["preview"] = unquote(m.group(1))
        status = d.get("status") if d.get("status") in STATUSES else ("done" if d.get("status") == "approved" else "new")
        obj["items"].append({"id": d["id"], "cat": cat_of.get(d.get("type"), "mine"), "kind": "review", "title": d["title"], "summary": d.get("summary"),
                             "status": status, "note": d.get("notes") or None, "reply": None, "due": None, "links": links, "shots": _shots_for(d["id"]),
                             "country": d.get("country"), "article": d.get("article"), "round": d.get("round"), "source": d.get("source"),
                             "created": d.get("created"), "done_at": None, "seen_at": None})
        have.add(d["id"])
        n += 1
    return n


def repair_cats(obj):
    """One-time repair (stress test 2026-11-15). Agents were told to file rewritten articles under "upgrades", an id the
    store dropped on 2026-11-08, so those items fell into "mine" (My own to-dos) instead of Review. Moves, in place:
    every "upgrade-*" item, and every other agent review item (kind "review") that names a country, from "mine" to
    "rounds", each right after the last item of its article there. Status, note, reply and everything else are untouched.
    Returns [{id, title, status, country}] of what moved (call it on a copy for a dry run: it changes obj)."""
    moving = [it for it in obj["items"] if it.get("cat") == "mine"
              and (str(it.get("id", "")).startswith("upgrade-") or (it.get("kind") == "review" and item_country(it)))]
    if not moving or not any(c["id"] == "rounds" for c in obj["categories"]):
        return []
    ids = {id(it) for it in moving}
    obj["items"] = [it for it in obj["items"] if id(it) not in ids]
    out = []
    for it in moving:
        it["cat"] = "rounds"
        it["moved_from"] = "mine"
        insert_with_article(obj["items"], it, "rounds")
        k = item_country(it)
        out.append({"id": it.get("id"), "title": it.get("title") or "", "status": it.get("status"), "country": COUNTRIES[k][0] if k else None})
    group_runs(obj)
    return out


# ------------------------------------------------------------------------------------- routes
def _json():
    b = request.get_json(force=True, silent=True)
    return b if isinstance(b, dict) else {}             # a body that is not an object names no op: refused with 400, not a 500


@bp.route("/api/queue", methods=["GET", "POST", "OPTIONS"])
def api_queue():
    if request.method == "OPTIONS":
        return "", 204
    if request.method == "GET":
        try:
            doc = load_doc()
        except OSError as e:
            return jsonify({"ok": False, "error": f"{queue_path().name} could not be read: {e}"}), 423
        if doc is None:
            return jsonify({"ok": False, "error": f"{queue_path()} does not exist"}), 404
        return jsonify(dict(parse(doc), path=str(queue_path())))
    if readonly():
        return jsonify({"ok": False, "error": "this server is read-only for the queue"}), 403
    body = _json()
    try:
        with FileLock(queue_path()):
            doc = load_doc()
            if doc is None:
                return jsonify({"ok": False, "error": f"{queue_path()} does not exist"}), 404
            if body.get("version") != doc.version:
                return jsonify(dict(parse(doc), ok=False, stale=True, path=str(queue_path()),
                                    error="The queue changed since this page read it (Claude or another tab edited "
                                          "the file). Nothing was written; here is the current list, try again on it.")), 409
            before = doc.to_bytes()
            try:
                err = apply_queue_op(doc, body)
            except (TypeError, ValueError, KeyError, AttributeError, IndexError):
                err = "that request could not be read: check the fields and their types"
            if err:
                return jsonify({"ok": False, "error": err}), 400
            after = doc.to_bytes()
            if after != before:
                write_bytes_atomic(queue_path(), after)
            doc = load_doc()
            return jsonify(dict(parse(doc), path=str(queue_path())))
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 423


@bp.route("/api/todo", methods=["GET", "POST", "OPTIONS"])
def api_todo():
    if request.method == "OPTIONS":
        return "", 204
    try:
        if request.method == "GET":
            # the live view of rounds and Shadow threads is folded into the file (so Kevin's status and order
            # stick to them), at most every 30 s and only when something moved
            if (time.time() - _sync_at["t"] > 30 or request.args.get("sync") == "1") and not readonly() and request.args.get("sync") != "0":
                with FileLock(todo_path()):
                    obj, _v = load_todo()
                    if sync_live(obj) or obj.get("_migrated"):
                        save_todo(obj)
                _sync_at["t"] = time.time()
            obj, v = load_todo()
            return jsonify(todo_payload(obj, v))
        if readonly():
            return jsonify({"ok": False, "error": "this server is read-only for the to-do list"}), 403
        body = _json()
        with FileLock(todo_path()):
            obj, v = load_todo()
            if body.get("version") is not None and body.get("version") != v:
                return jsonify(dict(todo_payload(obj, v), ok=False, stale=True,
                                    error="The to-do list changed since this page read it. Nothing was written.")), 409
            hints = []
            # delta: true (the Queue tab) -> only what changed comes back (todo_delta); without it, the whole list, as always
            # (agents' scripts and anything else that reads the answer as the list). Ids must be unique for a delta to be
            # read back unambiguously; a store where they are not gets the whole list.
            ids0 = [it.get("id") for it in obj["items"]] if body.get("delta") is True else None
            if ids0 is not None and len(set(ids0)) != len(ids0):
                ids0 = None
            sigs0 = item_sigs(obj) if ids0 is not None else None

            def run(o):
                try:
                    return apply_todo_op(obj, o, hints)
                except (TypeError, ValueError, KeyError, AttributeError, IndexError):   # a field of the wrong type: a sentence, not a trace
                    return "that request could not be read: check the fields and their types"
            if body.get("op") == "batch":
                ops = body.get("ops")
                if not isinstance(ops, list) or not all(isinstance(o, dict) for o in ops):
                    return jsonify({"ok": False, "error": "a batch needs ops: a list of operations"}), 400
                for i, o in enumerate(ops):
                    err = run(o)
                    if err:
                        return jsonify({"ok": False, "error": f"op {i}: {err}"}), 400
            else:
                err = run(body)
                if err:
                    return jsonify({"ok": False, "error": err}), 400
            group_runs(obj)                       # a moved or added review keeps its country's items together in the file
            data = save_todo(obj)
            ids = [it.get("id") for it in obj["items"]]
            if ids0 is not None and len(set(ids)) == len(ids):
                out = todo_delta(obj, v, version_of(data), ids0, sigs0)
            else:
                obj, v = load_todo()
                out = todo_payload(obj, v)
            if hints:
                out["hint"] = " ".join(hints)
            return jsonify(out)
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 423


# ------------------------------------------------------------------------------------- plan
# The country categories (Working on now / Up next / Later) and the article statuses (draft / in progress / finished / live)
# that the Queue tab and the editor's Open page both show and both set, from one small store beside the to-do list, so a
# change in one shows in the other (Kevin, 2026-12-17: "set same categories for open page, they should match when I change
# them"; "let me be able to set category and article status by clicking pill + drop down menu"). Only what he set is
# stored: a country not listed is Later, an article not listed takes its default from its folder (the pages do that).
PLAN_CATS = ("now", "next", "later")
PLAN_STATUSES = ("draft", "in progress", "finished", "live")
PLAN_SEED = {"tunisia": "now", "turkiye": "next", "greece": "next"}   # his order of 2026-12-17, until he moves one
PLAN_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
PLAN_REL_RE = re.compile(r"^[\w .()'&,-]+(?:/[\w .()'&,-]+){0,4}\.html$")


def plan_path():
    return queue_dir() / "plan.json"


def load_plan():
    """(plan, version): {countries: {key: cat}, articles: {rel: status}}; a missing or unreadable file is the seed"""
    p = plan_path()
    try:
        data = p.read_bytes()
    except FileNotFoundError:
        data = b""
    try:
        obj = json.loads(data.decode("utf-8")) if data.strip() else {}
    except ValueError:
        obj = {}
    if not isinstance(obj, dict):
        obj = {}
    cs = obj.get("countries")
    cs = {k: v for k, v in cs.items() if v in PLAN_CATS} if isinstance(cs, dict) else dict(PLAN_SEED)
    arts = obj.get("articles")
    arts = {k: v for k, v in arts.items() if v in PLAN_STATUSES} if isinstance(arts, dict) else {}
    return {"countries": cs, "articles": arts}, version_of(data)


def order_path():
    return queue_dir() / "order.json"


def load_order():
    """Kevin's writing order beside plan.json (Kevin, 2026-12-25: "can you reorder the open page in the editor to match
    this? keep the field notes pages separate"): {countries: [folder, ...], field_notes: [folder, ...]}, each in his rank
    order. A file of its own, read-only here: plan.json is rewritten with only countries and articles (api_archive, the
    cloud's plan route), so an order kept inside it would be dropped. Claude writes it in the drafts repo; missing or
    unreadable is no order (the Open page then sorts by recency, as before)."""
    try:
        obj = json.loads(order_path().read_text(encoding="utf-8"))
    except Exception:
        obj = {}
    if not isinstance(obj, dict):
        obj = {}

    def keys(v):
        out = []
        for k in v if isinstance(v, list) else []:
            if isinstance(k, str) and PLAN_KEY_RE.match(k) and k not in out:
                out.append(k)
        return out
    return {"countries": keys(obj.get("countries")), "field_notes": keys(obj.get("field_notes"))}


def plan_payload(obj, v):
    return {"ok": True, "version": v, "countries": obj["countries"], "articles": obj["articles"],
            "cats": [["now", "Working on now"], ["next", "Up next"], ["later", "Later"]], "statuses": list(PLAN_STATUSES),
            "order": load_order()}


@bp.route("/api/plan", methods=["GET", "POST", "OPTIONS"])
def api_plan():
    """GET: the categories and statuses. POST {country, cat} or {rel, status}: set one (no version check: each write
    names one key, and the last click wins, as a dropdown should)"""
    if request.method == "OPTIONS":
        return "", 204
    if request.method == "GET":
        obj, v = load_plan()
        return jsonify(plan_payload(obj, v))
    if readonly():
        return jsonify({"ok": False, "error": "this server is read-only for the queue"}), 403
    body = _json()
    country, cat, rel, st = body.get("country"), body.get("cat"), body.get("rel"), body.get("status")
    if country is not None:
        if not isinstance(country, str) or not PLAN_KEY_RE.match(country) or cat not in PLAN_CATS:
            return jsonify({"ok": False, "error": "a country needs its folder name and a cat: now, next or later"}), 400
    elif rel is not None:
        if not isinstance(rel, str) or ".." in rel or not PLAN_REL_RE.match(rel) or st not in PLAN_STATUSES + (None,):
            return jsonify({"ok": False, "error": "an article needs its path and a status: " + ", ".join(PLAN_STATUSES)}), 400
    else:
        return jsonify({"ok": False, "error": "name a country (with cat) or an article rel (with status)"}), 400
    try:
        with FileLock(plan_path()):
            obj, _v = load_plan()
            if country is not None:
                obj["countries"][country] = cat
            elif st is None:
                obj["articles"].pop(rel, None)               # back to the folder's default
            else:
                obj["articles"][rel] = st
            data = (json.dumps({"countries": obj["countries"], "articles": dict(sorted(obj["articles"].items()))},
                               indent=1, ensure_ascii=False) + "\n").encode("utf-8")
            write_bytes_atomic(plan_path(), data)
            return jsonify(plan_payload(obj, version_of(data)))
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 423


def register(app):
    """photo_editor.py calls this: the Queue tab's API lives on the photo server, the Push package's too"""
    app.register_blueprint(bp)
    import push_package                     # GET/POST /api/push: the Queue tab's Push package section (2026-11-10)
    push_package.register(app)
    import queue_status                     # /api/queue/status + /api/queue/held: running now, system line, waiting, held back (2026-11-11)
    queue_status.register(app)


# ------------------------------------------------------------------------------------- standalone
def make_app():
    from flask import Flask
    app = Flask("queue_tab")
    register(app)

    @app.after_request
    def in_pieces(resp):
        # the photo server's rule (photo_editor._send_in_pieces, stress test 2026-10-09): on this machine's loopback a big
        # body written in one go and then closed loses its tail. The to-do list is ~200 KB, so the test suites that run on
        # this standalone server read half an answer now and then (test_queue_rounds_by_country U9, 2026-11-11).
        try:
            if not (resp.direct_passthrough or resp.is_streamed):
                data = resp.get_data()
                if len(data) > 65536:
                    resp.response = [data[i:i + 65536] for i in range(0, len(data), 65536)]
                    resp.headers["Content-Length"] = str(len(data))
        except Exception:
            pass
        return resp

    @app.after_request
    def cors(resp):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        return resp

    @app.route("/site/<path:rel>")                 # the screenshots and articles the items link to, as the photo server serves them
    def site(rel):
        from flask import send_from_directory
        return send_from_directory(ROOT, rel)
    return app


if __name__ == "__main__":
    if "--serve" in sys.argv:
        port = int(sys.argv[sys.argv.index("--serve") + 1])
        print(f"queue tab api: http://127.0.0.1:{port}  store: {queue_dir()}" + ("  READ-ONLY" if readonly() else ""), flush=True)
        make_app().run(port=port, debug=False, threaded=True)
    elif "--replies" in sys.argv or "--replied" in sys.argv:
        # Kevin, 2026-11-11: every to-do takes a reply now, not only questions. Claude reads them here and records what
        # it did in replies_done.json beside the store (his reply field stays his; a changed reply shows up again).
        side = queue_dir() / "todo_replies_done.json"
        done = json.loads(side.read_text(encoding="utf-8")) if side.is_file() else {}
        import hashlib as _hl
        _tag = lambda s: _hl.sha1(s.encode("utf-8")).hexdigest()[:8]
        if "--replied" in sys.argv:
            # stress test 2026-12-18 (routines B2): --tag is the tag `--replies` printed beside the reply that was READ. Without it
            # the reply was recorded as it is when this runs, so one he changed while Claude worked was logged as handled, unread.
            want = None
            if "--tag" in sys.argv:
                k = sys.argv.index("--tag")
                want = sys.argv[k + 1]; del sys.argv[k:k + 2]
            i = sys.argv.index("--replied")
            iid, text = sys.argv[i + 1], " ".join(sys.argv[i + 2:])
            obj, _v = load_todo()
            it = next((x for x in obj["items"] if x["id"] == iid), None)
            if not it or not it.get("reply"):
                sys.exit(f"no item {iid!r} with a reply")
            if want is not None and _tag(it["reply"]) != want:
                sys.exit(f"{iid}: his reply has changed since you read it (tag {_tag(it['reply'])} now); nothing recorded. Read it again with --replies.")
            done[iid] = {"reply": it["reply"], "did": text, "at": datetime.now().isoformat(timespec="seconds")}
            side.write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
            print(f"{iid}: recorded")
        else:
            obj, _v = load_todo()
            new = [x for x in obj["items"] if x.get("reply") and (done.get(x["id"]) or {}).get("reply") != x["reply"]]
            out_ = [f"{len(new)} replies waiting"] + [f"  {x['id']} [{x.get('cat')}/{x.get('kind')}, {x.get('status')}] {x.get('title', '')[:70]}\n      reply (tag {_tag(x['reply'])}): {x['reply'].replace(chr(10), chr(10) + ' ' * 13)}" for x in new]
            sys.stdout.buffer.write(("\n".join(out_) + "\n").encode("utf-8"))
    elif "--repair-cats" in sys.argv:
        dry = "--dry-run" in sys.argv
        say = lambda t: sys.stdout.buffer.write((t + "\n").encode("utf-8"))     # this box's redirected stdout is cp1252
        if dry:
            obj, _v = load_todo()                 # read only: no lock file, nothing written
            moves = repair_cats(obj)
        else:
            if readonly():
                sys.exit("this store is read-only (QUEUE_TAB_READONLY=1)")
            with FileLock(todo_path()):
                obj, _v = load_todo()
                moves = repair_cats(obj)
                if moves:
                    save_todo(obj)
        say(f"{todo_path()}: {len(moves)} item{'' if len(moves) == 1 else 's'} {'would move' if dry else 'moved'} from My own to-dos to Review" + (" (dry run, nothing written)" if dry else ""))
        for m in moves:
            say(f"  {m['id']}  [{m['status']}]  {m['country'] or 'no country: Other'}  {m['title'][:70]}")
    elif "--import-hub" in sys.argv:
        with FileLock(todo_path()):
            obj, _v = load_todo()
            n = import_review_hub(obj)
            sync_live(obj)
            save_todo(obj)
        print(f"{n} hub items imported into {todo_path()} ({len(obj['items'])} items now)")
    else:
        d = load_doc()
        sys.stdout.buffer.write(json.dumps(parse(d) if d else {"ok": False}, indent=1, ensure_ascii=False).encode("utf-8"))

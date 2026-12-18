"""Where the editor's state lives: one helper for every reader and writer (cloud editor v2, phase 2, 2026-12-01).

The editor's state (margin comments, review rounds, Kevin's to-do list, Claude's away queue, the push package and its
answers, photo picks and stars, the Social tab's documents, Shadow's predictions) used to be named inline by each tool,
under .tmp/ and ~/Backup/_meta/ on the XPS only. Plan section 3 (get apps/.tmp/cloud_editor_v2/plan.md) moves it into
the private drafts repo, Drafts/_state/, so a Claude cloud session, the Mac and the cloud Worker see the same state.
Every tool asks this module, and ONE setting decides where it is:

    BLOG_STATE=tmp      (the default) every store where it has always been. Nothing changes.
    BLOG_STATE=drafts   every store under Drafts/_state/ (BLOG_STATE_DIR names another folder: a copy, a test)

The setting is read from the environment first, then from the repo's .env (a line BLOG_STATE=drafts), so the photo
server, the away-queue tick, the get apps sync and a hand-run tool all agree. The live :5003 server reads it at start.

    store     BLOG_STATE=tmp (logical name, also the cloud sync's key)   BLOG_STATE=drafts
    comments  .tmp/redline/_comments/<key>.json                          _state/redline/_comments/<key>.json
    rounds    .tmp/redline/<slug>/...                                    _state/redline/<slug>/...
    queue     .tmp/away_queue.md, .tmp/kevin_todo.json,                  _state/queue/...
              .tmp/todo_replies_done.json
    push      .tmp/push_package/...                                      _state/push_package/...
    picks     ~/Backup/_meta/picks.json, ratings.json                    _state/picks/picks.json, ratings.json
    social    .tmp/ig/<slug>/state/<coll>/<doc>.json                     _state/social/<slug>/<coll>/<doc>.json
    shadow    .tmp/kevin_reviewer/<page>_comments*.json,                 _state/shadow/...
              <page>_old_private*.json, fallback.json  (predictions)
    covers    .tmp/hero_picks.json, hero_stars.json, thumb_picks.json     _state/covers/...          (added 2026-12-04)
    photos    .tmp/straighten.json                                       _state/photos/straighten.json  (2026-12-04)
    launch    .tmp/prelaunch/plan.json, ticks.json                       _state/launch/...          (2026-12-04)

The three stores added 2026-12-04 (get apps/.tmp/cloud_editor_v2/box_state: the cloud editor's box lost them when it
slept) are LATE stores: in the drafts position a tool uses one only once the state folder's STATE_ROOT.json lists it in
"layout" (`python tools/state_migrate.py --add` copies them in and lists them). Until then it keeps the old .tmp file, so
a server restarted on this code before the copy reads and writes exactly what it did before.

CARRIED is what travels between the laptop, the cloud's D1 and the editor box (get apps' blog_cloud_sync.py,
worker/blog_box.mjs, box/box_app.py), each named by its tmp-position repo path; the stars file lives outside the repo, so
the cloud names it .tmp/_meta/ratings.json.

Each caller keeps its own old default and passes it in (`redline_dir(default=...)`), so in the tmp position every path
is byte for byte what the tool used before. The tests' own overrides (QUEUE_TAB_DIR, QUEUE_TAB_REDLINE,
PUSH_PACKAGE_DIR, SOCIAL_IG_DIR, BLOG_META_DIR) still win in both positions.

In the drafts position a missing _state/ is an ERROR, never "empty": a server that found no to-do list would start a
new one over the real one. `python tools/state_migrate.py` makes the folder (it writes _state/STATE_ROOT.json).

    python tools/state_paths.py             where every store is now, and the setting
    python tools/state_paths.py where push  one store's folder (for a brief or a script: Shadow, the queue runbook)
    python tools/state_paths.py check       exit 1 when the drafts position is set and _state/ is not ready
    python tools/state_paths.py commit      commit Drafts/_state/ changes to the drafts repo (drafts position only)
"""
import json
import os
import re
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODES = ("tmp", "drafts")
MARKER = "STATE_ROOT.json"                 # written by state_migrate.py; its presence means "this _state/ is real"
# the drafts-position layout, relative to the state root
LAYOUT = {"redline": "redline", "queue": "queue", "push": "push_package", "picks": "picks", "social": "social",
          "shadow": "shadow", "covers": "covers", "photos": "photos", "launch": "launch"}
# added after the phase 2 migration (2026-12-04): used in the drafts position only once STATE_ROOT.json lists them
LATE = ("covers", "photos", "launch")
COVERS_FILES = ("hero_picks.json", "hero_stars.json", "thumb_picks.json")
LAUNCH_FILES = ("plan.json", "ticks.json")
# what travels between the laptop, D1 and the editor box: logical name (the tmp-position repo path: the cloud's D1 rel and
# the syncs' key) -> (store, file under the store's folder in the drafts position)
CARRIED = OrderedDict([
    (".tmp/hero_picks.json", ("covers", "hero_picks.json")),
    (".tmp/hero_stars.json", ("covers", "hero_stars.json")),
    (".tmp/thumb_picks.json", ("covers", "thumb_picks.json")),
    (".tmp/straighten.json", ("photos", "straighten.json")),
    (".tmp/prelaunch/plan.json", ("launch", "plan.json")),
    (".tmp/prelaunch/ticks.json", ("launch", "ticks.json")),
    (".tmp/_meta/ratings.json", ("picks", "ratings.json")),    # tmp position: ~/Backup/_meta/ratings.json
])
# Shadow's prediction files among the work files in .tmp/kevin_reviewer (corpus, caches, practice runs stay in .tmp)
SHADOW_PRED = re.compile(r"^(?:[A-Za-z0-9-]+_(?:[A-Za-z0-9]+_)?(?:comments|old_private)(?:\.[A-Za-z0-9-]+)?\.json|fallback\.json)$")
# never part of a store: lock files, a writer's temp file, editor/OS litter
TRANSIENT = re.compile(r"(?:\.lock|\.tmp|\.Fswap|~)$|^\.cloudsync-|^__pycache__$|^desktop\.ini$|^Thumbs\.db$", re.I)


class StateNotReady(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ the setting
def _dotenv(root=ROOT):
    f = Path(root) / ".env"
    # BLOG_STATE_DOTENV names another file to read instead of the checkout's .env ("none" or empty: read none). Unset in
    # production; the tests set it so their "no setting" cases see no setting, whatever the real .env says.
    alt = os.environ.get("BLOG_STATE_DOTENV")
    if alt is not None and _same(root, ROOT):
        if alt.strip().lower() in ("", "none"):
            return
        f = Path(alt).expanduser()
    try:
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            m = re.match(r"\s*(?:export\s+)?(BLOG_STATE(?:_DIR)?)\s*=\s*(.*?)\s*$", line)
            if m:
                v = m.group(2)
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                yield m.group(1), v
    except OSError:
        return


def _setting(name, root=ROOT):
    if os.environ.get(name) is not None:
        return os.environ[name]
    found = None
    for k, v in _dotenv(root):
        if k == name:
            found = v
    return found


def mode():
    """'tmp' (default) or 'drafts'. Anything else is refused, loudly: a typo must not quietly mean the old place."""
    m = (_setting("BLOG_STATE") or "tmp").strip().lower()
    if m not in MODES:
        raise ValueError("BLOG_STATE=%r: use tmp or drafts" % m)
    return m


def drafts_mode():
    return mode() == "drafts"


def state_root(root=None, check=True):
    """the drafts-position folder: BLOG_STATE_DIR for the real checkout, else <root>/Drafts/_state. A scratch root
    (a test's copy of the blog) always uses its own Drafts/_state."""
    r = Path(root) if root is not None else ROOT
    override = _setting("BLOG_STATE_DIR")
    if override and _same(r, ROOT):
        out = Path(override).expanduser()
    else:
        out = r / "Drafts" / "_state"
    # the guard is for the real checkout (a server that found no to-do list would start a new one over the real one); a
    # test's scratch copy of the blog lays its stores out itself
    if check and _same(r, ROOT) and not (out / MARKER).is_file():
        raise StateNotReady("BLOG_STATE=drafts, but %s is not a migrated state folder (no %s). Run "
                            "`python tools/state_migrate.py` first, or set BLOG_STATE=tmp." % (out, MARKER))
    return out


def _same(a, b):
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except OSError:
        return os.path.normcase(str(a)) == os.path.normcase(str(b))


def _home_meta():
    try:
        import paths
        return paths.META
    except Exception:
        return Path.home() / "Backup" / "_meta"


# ------------------------------------------------------------------------------------------------ the stores
# each takes the caller's own tmp-position default (so the tmp position is exactly the old path) and a root (a test's
# scratch copy of the blog; None = this checkout)
def _pick(tmp_default, part, root=None):
    if not drafts_mode():
        return Path(tmp_default)
    return state_root(root) / part


def redline_dir(default=None, root=None):
    """review rounds (<slug>/proposal.json, decisions.json, baseline/...) and, in _comments/, the comment stores"""
    r = Path(root) if root is not None else ROOT
    return _pick(default if default is not None else r / ".tmp" / "redline", LAYOUT["redline"], root)


def comments_dir(default=None, root=None):
    return redline_dir(None if default is None else Path(default).parent, root) / "_comments"


def queue_dir(default=None, root=None):
    """away_queue.md, kevin_todo.json, todo_replies_done.json"""
    r = Path(root) if root is not None else ROOT
    return _pick(default if default is not None else r / ".tmp", LAYOUT["queue"], root)


def push_dir(default=None, root=None):
    r = Path(root) if root is not None else ROOT
    return _pick(default if default is not None else r / ".tmp" / "push_package", LAYOUT["push"], root)


def picks_file(default=None, root=None):
    """the photo shortlist, {"<album>/<file>": note}"""
    if not drafts_mode():
        return Path(default) if default is not None else _home_meta() / "picks.json"
    return state_root(root) / LAYOUT["picks"] / "picks.json"


def ratings_file(default=None, root=None):
    """the photo stars, {"<album>/<file>": 1-5}"""
    if not drafts_mode():
        return Path(default) if default is not None else _home_meta() / "ratings.json"
    return state_root(root) / LAYOUT["picks"] / "ratings.json"


def social_state_dir(slug, default=None, root=None):
    r = Path(root) if root is not None else ROOT
    if not drafts_mode():
        return Path(default) if default is not None else r / ".tmp" / "ig" / slug / "state"
    return state_root(root) / LAYOUT["social"] / slug


# ---- the late stores (2026-12-04) ----
_LAYOUT_SEEN = {}


def _listed(root=None):
    """the stores the state folder's STATE_ROOT.json lists in "layout" (None: no readable marker)"""
    try:
        p = state_root(root, check=False) / MARKER
        st = p.stat()
        hit = _LAYOUT_SEEN.get(str(p))
        if hit and hit[0] == (st.st_mtime_ns, st.st_size):
            return hit[1]
        lay = set(json.loads(p.read_text(encoding="utf-8-sig")).get("layout") or {})
        _LAYOUT_SEEN[str(p)] = ((st.st_mtime_ns, st.st_size), lay)
        return lay
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def store_ready(store, root=None):
    """True when the drafts position may use this store's _state/ folder: a phase 2 store always, a LATE one once
    `state_migrate.py --add` listed it in STATE_ROOT.json (a test's scratch copy with no marker lays its stores out itself)"""
    if store not in LATE:
        return True
    lay = _listed(root)
    if lay is None:
        return root is not None and not _same(root, ROOT)
    return store in lay


def _late(store, name, tmp_default, root=None):
    if not drafts_mode():
        return Path(tmp_default)
    st = state_root(root)                     # the drafts position's guard: a real checkout with no _state/ is an error
    if not store_ready(store, root):
        return Path(tmp_default)              # not migrated yet: the old file, exactly as before
    return st / LAYOUT[store] / name


def covers_file(name, default=None, root=None):
    """Covers' records (tools/hero_picker.py): hero_picks.json (the hero per article: photo, crops, angle, sharpen),
    hero_stars.json (the shortlist per country), thumb_picks.json (the cards' photo and crops per article)"""
    if name not in COVERS_FILES:
        raise ValueError("not a Covers store: %r" % (name,))
    r = Path(root) if root is not None else ROOT
    return _late("covers", name, default if default is not None else r / ".tmp" / name, root)


def straighten_file(default=None, root=None):
    """the photo server's straighten records ({Images/... file: {angle, src}}, tools/photo_editor.py)"""
    r = Path(root) if root is not None else ROOT
    return _late("photos", "straighten.json", default if default is not None else r / ".tmp" / "straighten.json", root)


def launch_file(name, default=None, root=None):
    """the Launch tab's own choices (tools/prelaunch.py): plan.json (home tile on purpose, field notes kept or retired),
    ticks.json (the checks Kevin ticked by hand). Its last-run results stay in .tmp/prelaunch (a cache)."""
    if name not in LAUNCH_FILES:
        raise ValueError("not a Launch store: %r" % (name,))
    r = Path(root) if root is not None else ROOT
    return _late("launch", name, default if default is not None else r / ".tmp" / "prelaunch" / name, root)


def carried(rel):
    """is this logical name one of the files that travel between the laptop, D1 and the editor box?"""
    return isinstance(rel, str) and rel.replace("\\", "/") in CARRIED


def carried_path(rel, root=None):
    """the file on disk for a CARRIED logical name, in the current position. The stars file in the tmp position: the real
    checkout's ~/Backup/_meta/ratings.json; a scratch copy's own <root>/.tmp/_meta/ratings.json, never the real one."""
    rel = rel.replace("\\", "/")
    store, name = CARRIED[rel]
    if store == "covers":
        return covers_file(name, root=root)
    if store == "photos":
        return straighten_file(root=root)
    if store == "launch":
        return launch_file(name, root=root)
    if not drafts_mode() and root is not None and not _same(root, ROOT):
        return Path(root) / rel
    return ratings_file(root=root)


def carried_layout(rel):
    """a CARRIED logical name's path in the drafts repo (_state/<store>/<file>): what state_merge.kind_for reads"""
    store, name = CARRIED[rel.replace("\\", "/")]
    return "_state/%s/%s" % (LAYOUT[store], name)


def shadow_dir(default=None, root=None):
    """Shadow's prediction files (the work files, corpus and practice runs stay in .tmp/kevin_reviewer)"""
    r = Path(root) if root is not None else ROOT
    return _pick(default if default is not None else r / ".tmp" / "kevin_reviewer", LAYOUT["shadow"], root)


def shadow_file(name, root=None):
    """a prediction file by name, or by its old repo path (.tmp/kevin_reviewer/<name>): the brief and post_margin.py
    keep naming the old path, this finds it in either position"""
    n = str(name).replace("\\", "/")
    if n.startswith(".tmp/kevin_reviewer/"):
        n = n[len(".tmp/kevin_reviewer/"):]
    old = (Path(root) if root is not None else ROOT) / ".tmp" / "kevin_reviewer" / n
    if "/" in n:                                   # anything deeper is a work file, not a prediction
        return old
    new = shadow_dir(root=root) / n
    # a prediction file is written once and then only read: one an agent still wrote to the old place (a brief not yet
    # updated after the flip) is found there rather than missed
    return old if drafts_mode() and not new.exists() and old.exists() else new


# ------------------------------------------------------------------------------------------------ logical paths
# The cloud sync and the cloud's D1 rows name the stores by their tmp-position repo path (".tmp/redline/_comments/x.json"),
# and keep doing so after the move, so the first sync in the drafts position reports every file "same".
def disk(rel, root=None):
    """the file on disk for a logical repo path, in the current position; None for a path that is not a store (the
    caller then joins it to the root itself)"""
    rel = rel.replace("\\", "/")
    r = Path(root) if root is not None else ROOT
    if rel in CARRIED:                         # both positions (the stars file is not under the repo in the tmp one)
        return carried_path(rel, root)
    if not drafts_mode():
        return None
    rel = rel.rstrip("/")
    if rel == ".tmp/redline":
        return redline_dir(root=root)
    if rel == ".tmp/push_package":
        return push_dir(root=root)
    for prefix, fn in ((".tmp/redline/", lambda rest: redline_dir(root=root) / rest),
                       (".tmp/push_package/", lambda rest: push_dir(root=root) / rest)):
        if rel.startswith(prefix):
            return fn(rel[len(prefix):])
    if rel in (".tmp/away_queue.md", ".tmp/kevin_todo.json", ".tmp/todo_replies_done.json"):
        return queue_dir(root=root) / rel[len(".tmp/"):]
    m = re.match(r"^\.tmp/ig/([^/]+)/state/(.+)$", rel)
    if m:
        return social_state_dir(m.group(1), root=root) / m.group(2)
    m = re.match(r"^\.tmp/kevin_reviewer/([^/]+)$", rel)
    if m and SHADOW_PRED.match(m.group(1)):
        return shadow_dir(root=root) / m.group(1)
    return None


def disk_path(rel, root=None):
    """disk(rel) or, for anything else, <root>/<rel>"""
    d = disk(rel, root)
    return d if d is not None else (Path(root) if root is not None else ROOT) / rel


# ------------------------------------------------------------------------------------------------ store inventory
def stores(root=None, home_meta=None):
    """[(store, tmp-position source path, drafts-position path under the state root, kind)] for the migration and the
    round trip. kind: 'dir' (every file below, transient ones skipped) or 'file'. Paths are absolute; the drafts side
    is relative to the state root."""
    r = Path(root) if root is not None else ROOT
    meta = Path(home_meta) if home_meta is not None else _home_meta()
    out = [("redline", r / ".tmp" / "redline", LAYOUT["redline"], "dir"),
           ("queue", r / ".tmp" / "away_queue.md", LAYOUT["queue"] + "/away_queue.md", "file"),
           ("queue", r / ".tmp" / "kevin_todo.json", LAYOUT["queue"] + "/kevin_todo.json", "file"),
           ("queue", r / ".tmp" / "todo_replies_done.json", LAYOUT["queue"] + "/todo_replies_done.json", "file"),
           ("push", r / ".tmp" / "push_package", LAYOUT["push"], "dir"),
           ("picks", meta / "picks.json", LAYOUT["picks"] + "/picks.json", "file"),
           ("picks", meta / "ratings.json", LAYOUT["picks"] + "/ratings.json", "file")]
    ig = r / ".tmp" / "ig"
    if ig.is_dir():
        for d in sorted(ig.iterdir()):
            if d.is_dir() and (d / "state").is_dir():
                out.append(("social", d / "state", LAYOUT["social"] + "/" + d.name, "dir"))
    kr = r / ".tmp" / "kevin_reviewer"
    if kr.is_dir():
        for f in sorted(kr.iterdir()):
            if f.is_file() and SHADOW_PRED.match(f.name):
                out.append(("shadow", f, LAYOUT["shadow"] + "/" + f.name, "file"))
    # the late stores (2026-12-04; `state_migrate.py --add` copies only these into an existing _state/)
    for rel, (store, name) in CARRIED.items():
        if store in LATE:
            out.append((store, r / rel, LAYOUT[store] + "/" + name, "file"))
    return out


def transient(name):
    return bool(TRANSIENT.search(name))


# ------------------------------------------------------------------------------------------------ the command line
def _git(*a, cwd):
    return subprocess.run(["git", *a], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                          creationflags=0x08000000 if sys.platform == "win32" else 0)


def commit_state(repo=None, message=None):
    """commit every change under _state/ in the drafts repo (the drafts position only). The only files it ever adds are
    under _state/ (`git add -- _state`, the .gitignore there keeps locks and temp files out). Returns the new commit's
    short id, or None when there was nothing to commit."""
    if not drafts_mode():
        return None
    repo = Path(repo) if repo is not None else ROOT / "Drafts"
    st = state_root()
    try:
        rel = st.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        raise StateNotReady("the state folder %s is not inside the drafts repo %s; nothing committed" % (st, repo))
    for i in range(4):          # "unable to index file": a file a scanner still holds right after it was written; again
        # Finder's .DS_Store and the ._* twins macOS writes on an exFAT or network volume are never state: they were
        # committed to the private repo with the editor's stores (stress test 2026-12-18, S11)
        r = _git("add", "-A", "--", rel, ":(exclude,glob)**/.DS_Store", ":(exclude,glob)**/._*", cwd=repo)
        if not r.returncode:
            break
        import time
        time.sleep(1.5 * (i + 1))
    if r.returncode:
        raise RuntimeError("git add %s failed in %s: %s" % (rel, repo, (r.stderr or r.stdout).strip()[-400:]))
    if _git("diff", "--cached", "--quiet", "--", rel, cwd=repo).returncode == 0:
        return None
    r = _git("-c", "user.name=getawayguide", "-c", "user.email=noreply@getawayguide.io", "commit", "--quiet",
             "-m", message or "Editor state", "--", rel, cwd=repo)
    if r.returncode:
        raise RuntimeError("git commit failed: %s" % (r.stderr or r.stdout).strip()[-300:])
    return _git("rev-parse", "--short", "HEAD", cwd=repo).stdout.strip()


def driver_ok(drv):
    """a merge.blogstate.driver line whose python and state_merge.py both exist HERE (a Drafts folder copied from another
    computer keeps that computer's paths, and git then merges nothing; 2026-12-18)"""
    import shlex
    try:
        words = [w for w in shlex.split(drv or "")[:2] if not w.startswith("%")]
    except ValueError:
        return False
    return len(words) == 2 and "state_merge.py" in words[1] and all(os.path.exists(w) for w in words)


def readiness():
    """[(item, ok, detail)]: what must be true before BLOG_STATE=drafts (phase2/morning.md runs `check --flip`)"""
    out = []
    override = _setting("BLOG_STATE_DIR")
    st = Path(override).expanduser() if override else ROOT / "Drafts" / "_state"
    out.append(("state folder migrated", (st / MARKER).is_file(), str(st)))
    drafts = ROOT / "Drafts"
    try:
        inside = st.resolve().relative_to(drafts.resolve()) is not None
    except ValueError:
        inside = False
    out.append(("state folder inside the drafts repo", inside, "commit_state and the sync need it there"))
    tracked = _git("ls-files", "--error-unmatch", "_state/" + MARKER, cwd=drafts).returncode == 0 if inside else False
    out.append(("_state/ committed in the drafts repo", tracked, "git add _state; commit (morning.md step 4)"))
    drv = _git("config", "--get", "merge.blogstate.driver", cwd=drafts).stdout.strip()
    out.append(("merge driver installed in Drafts", driver_ok(drv), (drv + ("" if driver_ok(drv) or not drv else "  <- names files that are not on this computer: python tools/state_migrate.py --install-driver Drafts")) or "python tools/state_migrate.py --install-driver Drafts"))
    ga = ROOT.parent / "get apps" / "tools"
    for f, needle in (("blog_cloud_sync.py", "state_disk"), ("blog_jobs.py", "state_dir(root, \"comments\""),
                      ("blog_inbox.py", "QUEUE_TAB_STATE"), ("blog_voice.py", "state_dir(root, \"comments\"")):
        p = ga / f
        txt = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
        out.append(("get apps %s routed" % f, needle in txt or not p.is_file(), "phase2/deferred_edits.py --apply" if needle not in txt else "yes"))
    lay = _listed() if (st / MARKER).is_file() else None
    missing = [x for x in LATE if lay is None or x not in lay]
    out.append(("late stores in _state (covers, photos, launch)", not missing,
                "python tools/state_migrate.py --add --real" if missing else "yes"))
    fs = (ROOT / "tools" / "fill_slots.py").read_text(encoding="utf-8", errors="replace")
    out.append(("fill_slots.py routed", "state_paths" in fs, "phase2/deferred_edits.py --apply" if "state_paths" not in fs else "yes"))
    return out


def describe():
    m = mode()
    rows = [("setting", "BLOG_STATE=%s%s" % (m, "" if os.environ.get("BLOG_STATE") is not None else " (from .env or the default)"))]
    if m == "drafts":
        try:
            rows.append(("state root", str(state_root())))
        except StateNotReady as e:
            rows.append(("state root", "NOT READY: %s" % e))
            return rows
    for name, fn in (("comments", comments_dir), ("rounds", redline_dir), ("queue", queue_dir), ("push", push_dir),
                     ("picks", picks_file), ("ratings", ratings_file), ("shadow", shadow_dir)):
        rows.append((name, str(fn())))
    rows.append(("social", str(social_state_dir("<slug>"))))
    for name, fn in (("covers", lambda: covers_file("hero_picks.json").parent), ("straighten", straighten_file),
                     ("launch", lambda: launch_file("plan.json").parent)):
        rows.append((name, str(fn())))
    return rows


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if not a:
        for k, v in describe():
            print("%-11s %s" % (k, v))
        return 0
    if a[0] == "where":
        fn = {"comments": comments_dir, "rounds": redline_dir, "redline": redline_dir, "queue": queue_dir,
              "push": push_dir, "picks": picks_file, "ratings": ratings_file, "shadow": shadow_dir,
              "covers": lambda: covers_file("hero_picks.json").parent, "straighten": straighten_file,
              "launch": lambda: launch_file("plan.json").parent}.get(a[1] if len(a) > 1 else "")
        if not fn:
            print("where comments|rounds|queue|push|picks|ratings|shadow|covers|straighten|launch", file=sys.stderr)
            return 2
        print(fn())
        return 0
    if a[0] == "check":
        flip = "--flip" in a
        if not drafts_mode() and not flip:
            print("BLOG_STATE=tmp: the stores are in their old places (`check --flip`: is everything ready for drafts?)")
            return 0
        bad = 0
        for name, good, detail in readiness():
            late = name.startswith("late stores")     # informational: until --add the tools keep the old .tmp files
            bad += not good and not late
            print("  %-4s %-34s %s" % ("ok" if good else ("--" if late else "NO"), name, detail))
        print("ready for BLOG_STATE=drafts" if not bad else "NOT ready: %d item(s) above" % bad)
        return 1 if bad else 0
    if a[0] == "commit":
        sha = commit_state(message=a[1] if len(a) > 1 else None)
        print(sha or "nothing to commit")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())

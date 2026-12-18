"""Copy the editor's state into the drafts repo's _state/ folder, and prove the copy byte for byte (cloud editor v2,
phase 2, 2026-12-01). It COPIES: the old places under .tmp/ and ~/Backup/_meta/ are left as they are, so flipping
BLOG_STATE back to tmp is the rollback (plan section 7: both copies kept for two weeks).

    python tools/state_migrate.py --target <copy>/_state         copy every store there, then verify it
    python tools/state_migrate.py --verify --target <dir>         compare an existing copy with the old places
    python tools/state_migrate.py --back --target <dir> --dest-root <scratch>
                                                                  the other way: a _state/ folder back into the old
                                                                  layout under <scratch> (the round trip; the rollback
                                                                  after changes were made in the drafts position)
    python tools/state_migrate.py --install-driver <repo>         git config for tools/state_merge.py in that clone
    python tools/state_migrate.py --real                          the real Drafts/_state (Kevin's flip, morning.md)
    python tools/state_migrate.py --add --target <dir>            the LATE stores (covers, photos, launch; 2026-12-04)
    python tools/state_migrate.py --add --real                    into an ALREADY migrated _state/ (see below)

--add (get apps/.tmp/cloud_editor_v2/box_state): copies only the late stores' files into an existing state folder, never
over a file already there, proves each copy byte for byte, then lists the stores in STATE_ROOT.json's "layout". The tools
resolve these stores at each use, so they switch to _state/ the moment the marker lists them, without a restart. A write
that lands in the old file while --add runs is caught (the source is hashed again after the marker is written) and
carried over (copied when _state/'s copy is untouched, merged by state_merge.py when both moved). With --real it first
asks the live photo server (:5003) and Covers (:5004), read-only (/api/build), whether they run the code on disk: one
running older code still names the old files, so --add refuses until it is restarted (--ignore-servers overrides).

Without --real the target must not be the real Drafts/_state: an agent's run happens on a copy. --back never writes into
the real .tmp/ or ~/Backup/_meta/ unless --real is given too. Every run prints one line per store (files, bytes, same).
Lock files, writers' temp files and __pycache__ are not state and are skipped (tools/state_paths.py TRANSIENT).
"""
import argparse
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import state_paths as sp  # noqa: E402

KEEP_DAYS = 14
GITIGNORE = """# tools/state_migrate.py: what in _state/ is never committed
*.lock
*.tmp
*.Fswap
.cloudsync-*
__pycache__/
# macOS litter (Finder's folder settings, the ._ twins it writes on exFAT and network volumes)
.DS_Store
._*
# the editor's repair copies of a torn store, and the merge driver's clash copies: local only
*.corrupt-*
conflicts/
# screenshots are rebuilt by `push_package.py shoot` (plan: from R2 later)
push_package/shots/
"""
GITATTRIBUTES = """# stored byte for byte on every computer (no line-end conversion, whatever core.autocrlf says), so a store
# round-trips exactly between the XPS, the Mac and a cloud session
* -text
# tools/state_merge.py: merged the way the editor merges (the driver is set per clone by
# `python tools/state_migrate.py --install-driver <repo>`; without it git merges these as text)
*.json merge=blogstate
*.md merge=blogstate
*.txt merge=blogstate
*.html -merge
"""
README = """# Editor state (do not edit by hand while the editor is open)

The editor's stores, moved here from the XPS's `.tmp/` by `tools/state_migrate.py` (cloud editor v2, phase 2).
Every tool finds them through `tools/state_paths.py` (`BLOG_STATE=drafts`); `python tools/state_paths.py` lists them.

| Folder | What |
|---|---|
| `redline/_comments/<key>.json` | margin comments, one store per article |
| `redline/<round>/` | review rounds (proposal, decisions, baseline copies) |
| `queue/` | `kevin_todo.json` (Kevin's to-do list), `away_queue.md` (Claude's queue) |
| `push_package/` | the push package and its answers |
| `picks/` | photo picks and stars |
| `social/<slug>/` | the Social tab's documents |
| `shadow/` | Shadow reviewer predictions |
| `covers/` | Covers' hero picks, stars and thumbnail picks (`state_migrate.py --add`, 2026-12-04) |
| `photos/` | the straighten records (2026-12-04) |
| `launch/` | the Launch tab's plan and ticks (2026-12-04) |

Merges go through `tools/state_merge.py` (comments thread by thread, decisions key by key, the rest field by field).
Writes from code only: the editor and the tools take a lock beside each store.
"""


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def files_of(src, kind):
    """[(path under the store, absolute source)] of one store, transient files skipped"""
    src = Path(src)
    if kind == "file":
        return [("", src)] if src.is_file() else []
    out = []
    if not src.is_dir():
        return out
    for d, dirs, names in os.walk(src):
        dirs[:] = sorted(x for x in dirs if not sp.transient(x))
        for n in sorted(names):
            if sp.transient(n):
                continue
            p = Path(d) / n
            out.append((p.relative_to(src).as_posix(), p))
    return out


def plan(root=None, home_meta=None):
    """[(store, source abs, target rel under the state root)] for every file"""
    out = []
    for store, src, dst, kind in sp.stores(root, home_meta):
        for sub, p in files_of(src, kind):
            out.append((store, p, dst + ("/" + sub if sub else "")))
    return out


def is_real_state(target):
    try:
        return sp._same(Path(target), ROOT / "Drafts" / "_state")
    except Exception:
        return False


def write_scaffold(target, counts):
    target = Path(target)
    (target / ".gitignore").write_text(GITIGNORE, encoding="utf-8", newline="\n")
    (target / ".gitattributes").write_text(GITATTRIBUTES, encoding="utf-8", newline="\n")
    (target / "README.md").write_text(README, encoding="utf-8", newline="\n")
    now = datetime.datetime.now()
    marker = {"made": now.isoformat(timespec="seconds"), "by": "tools/state_migrate.py",
              "keep_old_copies_until": (now + datetime.timedelta(days=KEEP_DAYS)).date().isoformat(),
              "layout": sp.LAYOUT, "stores": counts}
    (target / sp.MARKER).write_text(json.dumps(marker, indent=1) + "\n", encoding="utf-8", newline="\n")


def copy_in(target, root=None, home_meta=None):
    target = Path(target)
    counts = OrderedDict()
    for store, src, rel in plan(root, home_meta):
        dst = target / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        c = counts.setdefault(store, {"files": 0, "bytes": 0})
        c["files"] += 1
        c["bytes"] += src.stat().st_size
    write_scaffold(target, counts)
    return counts


def verify(target, root=None, home_meta=None):
    """per store: files, bytes, same, differ, missing (in the old place, not in the copy); and extras (in the copy only)"""
    target = Path(target)
    res = OrderedDict()
    seen = set()
    for store, src, rel in plan(root, home_meta):
        r = res.setdefault(store, {"files": 0, "bytes": 0, "same": 0, "differ": [], "missing": []})
        r["files"] += 1
        r["bytes"] += src.stat().st_size
        dst = target / rel
        seen.add(rel)
        if not dst.is_file():
            r["missing"].append(rel)
        elif sha(src) == sha(dst):
            r["same"] += 1
        else:
            r["differ"].append(rel)
    extras = []
    for d, dirs, names in os.walk(target):
        dirs[:] = [x for x in dirs if not sp.transient(x) and x != "conflicts"]
        for n in names:
            rel = (Path(d) / n).relative_to(target).as_posix()
            if sp.transient(n) or "/" not in rel and rel in (".gitignore", ".gitattributes", "README.md", sp.MARKER):
                continue
            if rel not in seen:
                extras.append(rel)
    return res, extras


def copy_back(target, dest_root, dest_meta):
    """_state/ -> the old layout under dest_root (and dest_meta for picks): the inverse of copy_in, by the same table"""
    target, dest_root, dest_meta = Path(target), Path(dest_root), Path(dest_meta)
    n = 0
    for store, src, dst, kind in sp.stores(ROOT):
        # the same table, re-rooted: ROOT -> dest_root, the real _meta -> dest_meta
        try:
            old = dest_root / Path(src).relative_to(ROOT)
        except ValueError:
            old = dest_meta / Path(src).name
        here = target / dst
        if kind == "file":
            if here.is_file():
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(here, old)
                n += 1
            continue
        for sub, p in files_of(here, "dir"):
            q = old / sub
            q.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, q)
            n += 1
    return n


def _servers_on_old_code():
    """[label] of the live photo server / Covers that run code older than the files on disk (read-only: /api/build)"""
    try:
        import photo_suite as ps
    except Exception as e:                       # the suite's module is not importable: say so rather than guess
        return ["the photo suite could not be asked (%s)" % e]
    out = []
    for name in ("server", "heroes"):
        try:
            c = ps.check_server(name)
        except Exception as e:
            out.append("%s: %s" % (name, e))
            continue
        if c.get("answers") and c.get("stale"):
            out.append("%s on :%d (runs %s, disk %s)" % (ps.SERVICES[name]["label"], c["port"], c.get("live") or "pre-fingerprint", c.get("disk")))
    return out


def add_late(target, root=None, log=print):
    """the late stores into an existing state folder (module docstring, --add). Returns {store: counts}; raises SystemExit
    when the folder is not a migrated one."""
    target = Path(target)
    marker = target / sp.MARKER
    if not marker.is_file():
        raise SystemExit("  %s has no %s: run the full migration first (this adds stores to a migrated folder)" % (target, sp.MARKER))
    res, copied = OrderedDict(), {}
    for store, src, rel, kind in sp.stores(root):
        if store not in sp.LATE:
            continue
        r = res.setdefault(store, {"copied": 0, "same": 0, "kept": [], "absent": 0, "late_copy": 0, "merged": 0, "clash": []})
        src, dst = Path(src), target / rel
        if not src.is_file():
            r["absent"] += 1                     # nothing in the old place: the tool makes it in _state/ on its first write
            continue
        if dst.is_file():
            if sha(src) == sha(dst):
                r["same"] += 1
            else:
                r["kept"].append(rel)            # never over a file already in _state/
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        data = src.read_bytes()
        tmp = dst.with_name(dst.name + ".migrate.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, dst)
        if dst.read_bytes() != data:
            raise SystemExit("  the copy of %s does not read back the same: stopped before the marker" % rel)
        copied[rel] = (src, data)
        r["copied"] += 1
    m = json.loads(marker.read_text(encoding="utf-8-sig"))
    m["layout"] = dict(m.get("layout") or {}, **{s: sp.LAYOUT[s] for s in sp.LATE})
    m["stores"] = dict(m.get("stores") or {}, **{s: {"files": res[s]["copied"] + res[s]["same"] + len(res[s]["kept"]),
                                                       "bytes": sum((target / rel).stat().st_size for st_, _s, rel, _k in sp.stores(root)
                                                                    if st_ == s and (target / rel).is_file())} for s in res})
    m.setdefault("added", []).append({"at": datetime.datetime.now().isoformat(timespec="seconds"), "stores": list(sp.LATE),
                                      "by": "tools/state_migrate.py --add"})
    tmp = marker.with_name(marker.name + ".migrate.tmp")
    tmp.write_text(json.dumps(m, indent=1) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, marker)
    # a write to the old file between its copy and the marker: carried over now (the tools use _state/ from here on)
    import state_merge as sm
    for rel, (src, data) in copied.items():
        store = rel.split("/", 1)[0]
        try:
            now = src.read_bytes()
        except OSError:
            continue
        if now == data:
            continue
        dst = target / rel
        cur = dst.read_bytes()
        if cur == data:
            dst.write_bytes(now)
            res[store]["late_copy"] += 1
            continue
        try:
            out = sm.merge(sm.kind_for("_state/" + rel) or "json", data.decode("utf-8"), cur.decode("utf-8"), now.decode("utf-8"))
            dst.write_bytes(out.encode("utf-8"))
            res[store]["merged"] += 1
        except Exception as e:                   # both kept: _state/'s copy stays, the old file is where it was
            res[store]["clash"].append("%s (%s)" % (rel, e))
    for s, r in res.items():
        log("  %-7s copied %d, already there and the same %d, absent %d%s%s%s%s" % (
            s, r["copied"], r["same"], r["absent"], ", KEPT (already in _state, differs; left as it is): %s" % ", ".join(r["kept"]) if r["kept"] else "",
            ", written meanwhile and carried over %d" % r["late_copy"] if r["late_copy"] else "", ", merged %d" % r["merged"] if r["merged"] else "",
            ", CLASH (both kept, the old file is where it was): %s" % "; ".join(r["clash"]) if r["clash"] else ""))
    return res


def install_driver(repo):
    py = Path(sys.executable).as_posix()
    tool = (HERE / "state_merge.py").as_posix()
    cmd = '"%s" "%s" %%O %%A %%B %%P' % (py, tool)
    for k, v in (("merge.blogstate.name", "editor state merge (tools/state_merge.py)"), ("merge.blogstate.driver", cmd)):
        r = subprocess.run(["git", "config", k, v], cwd=str(repo), capture_output=True, text=True)
        if r.returncode:
            raise SystemExit("git config %s failed in %s: %s" % (k, repo, r.stderr.strip()))
    return cmd


def report(res, extras):
    bad = 0
    for store, r in res.items():
        flag = "OK" if not r["differ"] and not r["missing"] else "DIFF"
        bad += flag != "OK"
        print("  %-9s %5d files %9.1f MB  same %5d%s%s  %s" % (store, r["files"], r["bytes"] / 1e6, r["same"],
              "  differ %d" % len(r["differ"]) if r["differ"] else "", "  missing %d" % len(r["missing"]) if r["missing"] else "", flag))
        for x in (r["differ"] + r["missing"])[:5]:
            print("            " + x)
    if extras:
        print("  extra in the copy (not in the old places): %d, e.g. %s" % (len(extras), ", ".join(extras[:3])))
    tot = sum(r["files"] for r in res.values())
    same = sum(r["same"] for r in res.values())
    print("  total: %d files, %.1f MB, same %d" % (tot, sum(r["bytes"] for r in res.values()) / 1e6, same))
    return bad == 0 and same == tot


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--target", help="the state folder to fill or check (default with --real: Drafts/_state)")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--back", action="store_true")
    ap.add_argument("--dest-root")
    ap.add_argument("--dest-meta")
    ap.add_argument("--install-driver", metavar="REPO")
    ap.add_argument("--real", action="store_true", help="allow the real Drafts/_state (and, with --back, the real .tmp)")
    ap.add_argument("--add", action="store_true", help="the late stores (covers, photos, launch) into a migrated folder")
    ap.add_argument("--ignore-servers", action="store_true", help="--add --real without asking the live servers")
    a = ap.parse_args(argv)
    if a.install_driver:
        print("  merge.blogstate.driver = " + install_driver(a.install_driver))
        if not a.target:
            return 0
    target = Path(a.target) if a.target else (ROOT / "Drafts" / "_state" if a.real else None)
    if target is None:
        ap.error("--target <dir> (a copy), or --real for the real Drafts/_state")
    if is_real_state(target) and not a.real:
        sys.exit("  %s is the REAL drafts state folder; an agent migrates into a copy (add --real only for the flip)" % target)
    if a.add:
        if is_real_state(target) and not a.ignore_servers:
            old = _servers_on_old_code()
            if old:
                sys.exit("  --add refused: %s still runs code that names the old files. Restart it (the editor's shortcut "
                         "restarts what is stale), then run this again." % "; ".join(old))
        res = add_late(target)
        bad = [x for r in res.values() for x in r["clash"]]
        print("  late stores listed in %s: %s" % (target / sp.MARKER, ", ".join(sp.LATE)))
        return 1 if bad else 0
    if a.back:
        if not a.dest_root:
            ap.error("--back needs --dest-root")
        dest_root = Path(a.dest_root)
        dest_meta = Path(a.dest_meta) if a.dest_meta else dest_root / "_meta"
        if (sp._same(dest_root, ROOT) or sp._same(dest_meta, sp._home_meta())) and not a.real:
            sys.exit("  --back would write into the real .tmp/ or ~/Backup/_meta; refused without --real")
        print("  copied back %d files into %s" % (copy_back(target, dest_root, dest_meta), dest_root))
        return 0
    if not a.verify:
        if (target / sp.MARKER).exists():
            print("  %s already holds a migrated state (%s); copying over it" % (target, sp.MARKER))
        counts = copy_in(target)
        print("  copied into %s: %s" % (target, ", ".join("%s %d" % (k, v["files"]) for k, v in counts.items())))
    res, extras = verify(target)
    ok = report(res, extras)
    print("  ROUND TRIP " + ("OK: every store byte-equal" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

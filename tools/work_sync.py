#!/usr/bin/env python3
"""Keep this computer's `main` and the private twin's `work` in step (cloud editor v2, site saves, 2026-12-04).

Kevin, 2026-12-04: "fix these: Map edits, Explore pins, home page cards and published-page edits in the cloud". The cloud
editor now saves those to `work` on getawayguide/getawayguide-work (get apps worker/blog_site.mjs commits them, author
getawayguide <noreply@getawayguide.io>), and `work` is what a push takes to the public site (cloud_push.py, Kevin's Approve,
push-gate). This tool is the laptop's half:

    twin work  --fetch-->  refs/work-sync/work --+
                                                  +-- merged into main (a commit, never a rebase) and the CHANGED FILES of the
    this computer's main (+ uncommitted edits) --+   working tree brought up to it without losing a single uncommitted edit
    main ------------------------------------------- push --> twin work (a plain fast-forward: never forced)

  - Only `work` on the twin is ever pushed to. A remote that is the public site repo (or this checkout's origin) is refused,
    and so is any branch named main/master. Nothing here moves the public `main`: that is cloud_push.py's job alone.
  - The working tree routinely holds uncommitted edits, and the index other sessions' staged files. So: no `git merge`, no
    checkout, no reset, no stash. The merge is `git merge-tree` (no working tree); then, file by file, ONLY the files work
    changed are brought up to it:
        index = HEAD's, file = HEAD's         -> work's copy (index and file)
        index = HEAD's, file edited here      -> three-way merge of the edit onto work's copy (state_merge.py, the editor's
                                                 merge); the edit stays uncommitted, the index moves to work's
        index staged by someone (not HEAD's)  -> the staged copy and the file merged onto work's copy the same way (their
                                                 staged change stays staged, on top of work's)
    Every file is planned first. If ANY file clashes (the same lines changed on both sides, a deleted file changed on the
    other side, a binary changed on both), NOTHING is touched: `main`, the index and the working tree stay exactly as they
    were, the three copies go to .tmp/work_sync/clashes/<stamp>/ (base, laptop, work), and --status says what to do.
    `--resolve PATH --take laptop|work` settles one file (the other copy stays in the clash folder).
  - Photos: the box writes a cloud page edit's tier files to R2, never to git; r2_web_pull.py brings them to Images/web/ here.
    A page a cloud commit changed that points at an Images/web/ file git does not have gets that file committed here as
    soon as it is on disk (`git commit -- <those files>` only), so the push never ships a page without its photos.

    python tools/work_sync.py --once [--dry-run] [--no-push] [--no-photos]   one pass (get apps blog_cloud_sync.py runs it
                                                                              every tick while blog_cloud.json "site_work" is on)
    python tools/work_sync.py --status
    python tools/work_sync.py --resolve PATH --take laptop|work
    Tests: --repo <a scratch clone> --remote <a local bare twin>   (tools/test_work_sync.py)

Exit: 0 done or nothing to do, 2 a clash waits (nothing touched), 1 an error. Never prints a secret (git's own credential
helper does the network).
"""
import argparse
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import state_merge  # noqa: E402   (the editor's own merges: git merge-file, the line pass, the block pass)

NOWIN = 0x08000000 if sys.platform == "win32" else 0
TWIN = "https://github.com/getawayguide/getawayguide-work.git"
PUBLIC = re.compile(r"github\.com[/:]+getawayguide/getawayguide(?:\.git)?/*$", re.I)
CLOUD_EMAIL = "noreply@getawayguide.io"
IDENT = ["-c", "user.name=getawayguide", "-c", "user.email=" + CLOUD_EMAIL]
FETCH_REF = "refs/work-sync/work"
ZERO = "0" * 40
SHA = re.compile(r"^[0-9a-f]{40}$")
IMG_REF = re.compile(r"""(?:src|href|srcset|content|data-[a-z-]+)\s*=\s*["']([^"']*Images/web/[^"']*)["']|url\(\s*['"]?([^'")]*Images/web/[^'")]*)""", re.I)


class Fail(Exception):
    pass


class Git:
    def __init__(self, repo):
        self.repo = str(repo)
        self.env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1")
        self.env.pop("GIT_INDEX_FILE", None)

    def run(self, *args, input=None, check=True, env=None):
        r = subprocess.run(["git", "-C", self.repo, *args], input=input, capture_output=True, creationflags=NOWIN,
                           env=dict(self.env, **(env or {})))
        if check and r.returncode:
            raise Fail("git %s: %s" % (" ".join(a for a in args[:3] if not a.startswith("-c")),
                                       r.stderr.decode("utf-8", "replace").strip()[-400:]))
        return r

    def out(self, *args, **kw):
        return self.run(*args, **kw).stdout.decode("utf-8", "replace").strip()

    def rev(self, ref):
        r = self.run("rev-parse", "--verify", "-q", ref + "^{commit}", check=False)
        return r.stdout.decode().strip() if r.returncode == 0 else None

    def ancestor(self, a, b):
        return self.run("merge-base", "--is-ancestor", a, b, check=False).returncode == 0

    def blob(self, sha):
        return self.run("cat-file", "blob", sha).stdout

    def smudged(self, sha, path):
        """the blob as this checkout writes it to disk (core.autocrlf, .gitattributes)"""
        return self.run("cat-file", "--filters", "--path=" + path, sha).stdout

    def hash_blob(self, data, write=False):
        args = ["hash-object", "--no-filters", "--stdin"] + (["-w"] if write else [])
        return self.out(*args, input=data)

    def tree_entries(self, commit, paths):
        """{path: (mode, sha)} of these paths in a commit (absent paths left out)"""
        out = {}
        for i in range(0, len(paths), 200):
            raw = self.run("ls-tree", "-r", "-z", "--full-tree", commit, "--", *paths[i:i + 200]).stdout
            for rec in raw.split(b"\0"):
                if rec:
                    meta, _, p = rec.partition(b"\t")
                    mode, _typ, sha = meta.decode().split()
                    out[p.decode("utf-8", "surrogateescape")] = (mode, sha)
        return out

    def index_entries(self, paths):
        """{path: [(mode, sha, stage)]} of the index"""
        out = {}
        for i in range(0, len(paths), 200):
            raw = self.run("ls-files", "-s", "-z", "--", *paths[i:i + 200]).stdout
            for rec in raw.split(b"\0"):
                if rec:
                    meta, _, p = rec.partition(b"\t")
                    mode, sha, stage = meta.decode().split()
                    out.setdefault(p.decode("utf-8", "surrogateescape"), []).append((mode, sha, int(stage)))
        return out

    def wt_hash(self, path):
        """the working file's blob id as `git add` would store it (clean filters applied), None when there is no file"""
        f = Path(self.repo) / path
        if not f.is_file():
            return None
        return self.out("hash-object", "--path=" + path, "--", str(f))


# ---------------------------------------------------------------------------------------------------------------- helpers
def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def say(msg):
    try:
        print(msg, flush=True)
    except Exception:
        pass


def text_of(b):
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return None


def merge_kind(path):
    return "html" if path.lower().endswith((".html", ".htm")) else "text"


def merge3(path, base, ours, theirs):
    """state_merge's merge of three byte strings -> bytes, or raises state_merge.Clash"""
    t = [text_of(x) for x in (base, ours, theirs)]
    if any(x is None for x in t):
        raise state_merge.Clash("not text")
    return state_merge.merge(merge_kind(path), t[0], t[1], t[2]).encode("utf-8")


def same_remote(a, b):
    n = lambda u: re.sub(r"(\.git)?/*$", "", str(u or "").strip().lower().replace("\\", "/"))
    return bool(a) and bool(b) and n(a) == n(b)


def guard_remote(g, remote, branch):
    """only the twin's work branch: never the public repo, never this checkout's origin, never main/master"""
    if PUBLIC.search(remote or ""):
        raise Fail("refused: %s is the public site repo; work_sync only talks to the private twin" % remote)
    origin = g.out("remote", "get-url", "origin", check=False)
    if origin and same_remote(origin, remote):
        raise Fail("refused: %s is this checkout's origin (the public repo); work_sync only talks to the private twin" % remote)
    if branch in ("main", "master", "gh-pages") or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}", branch):
        raise Fail("refused: the twin's branch must be work, not %r" % branch)


class Lock:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if time.time() - self.path.stat().st_mtime > 15 * 60:
                self.path.unlink()
        except OSError:
            pass
        try:
            fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise Fail("another work_sync is running (%s)" % self.path)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return self

    def __exit__(self, *a):
        try:
            self.path.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------------------------------------------- the sync
class WorkSync:
    def __init__(self, repo, remote=TWIN, branch="main", work="work", dry=False, push=True, photos=True):
        self.repo = Path(repo).resolve()
        self.g = Git(self.repo)
        self.remote, self.branch, self.work = remote, branch, work
        self.dry, self.do_push, self.do_photos = dry, push, photos
        self.dir = self.repo / ".tmp" / "work_sync"
        self.state_path = self.dir / "state.json"
        self.state = self.load()
        self.log = []

    def load(self):
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save(self):
        if self.dry:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_name("state.json.tmp")
        tmp.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def note(self, msg):
        self.log.append(msg)
        say("  " + msg)

    # ---- one pass ----
    def once(self):
        guard_remote(self.g, self.remote, self.work)
        with Lock(self.dir / "lock"):
            try:
                res = self._once()
            except Fail as e:
                res = {"result": "error", "error": str(e)}
            res["at"] = now()
            res["log"] = self.log[-30:]
            self.state["last"] = res
            self.save()
            return res

    def _once(self):
        g = self.g
        head_ref = g.out("symbolic-ref", "-q", "HEAD", check=False)
        if head_ref != "refs/heads/" + self.branch:
            return {"result": "skipped", "why": "%s is not checked out here (HEAD is %s)" % (self.branch, head_ref or "detached")}
        g.run("fetch", "--no-tags", "--quiet", self.remote, "+refs/heads/%s:%s" % (self.work, FETCH_REF))
        L, W = g.rev("refs/heads/" + self.branch), g.rev(FETCH_REF)
        if not L or not W:
            raise Fail("no %s here or no %s on the twin" % (self.branch, self.work))
        out = {"main": L, "work": W}
        if L == W:
            self.state.pop("clash", None)
            out.update(self.photos(L, L))
            if out.get("photos_committed") and self.do_push:
                out["push"] = self.push(self.state_main(), W)
            return dict(out, result="same")
        if g.ancestor(W, L):                                   # only this computer has new commits: up to work
            self.state.pop("clash", None)
            out.update(self.photos(L, L))
            return dict(out, result=self.push(self.state_main(), W) if self.do_push else "ahead")
        if g.ancestor(L, W):                                   # only work has new commits: a fast-forward of main
            N, how = W, "fast-forward"
        else:                                                  # both: one merge commit, made without the working tree
            N = self.merge_commit(L, W)
            if isinstance(N, dict):
                return dict(out, **N)
            how = "merge"
        plan = self.plan(L, N)
        if plan["clashes"]:
            return dict(out, **self.clash("files", L, W, N, plan))
        if self.dry:
            return dict(out, result="would-adopt", how=how, files=len(plan["items"]), commit=N)
        self.apply(L, N, plan)
        self.state.pop("clash", None)
        self.note("main %s -> %s (%s of work %s; %d file(s) brought up)" % (L[:10], N[:10], how, W[:10], len(plan["items"])))
        out.update(adopted=N, how=how, files=[i["path"] for i in plan["items"]], late=plan.get("late", []))
        out.update(self.photos(L, N))
        cur = self.state_main()
        if self.do_push and cur != W:
            out["push"] = self.push(cur, W)
        return dict(out, result="adopted")

    def state_main(self):
        return self.g.rev("refs/heads/" + self.branch)

    # ---- up: main -> twin work ----
    def push(self, sha, W):
        if self.dry:
            return "would-push"
        if not self.g.ancestor(W, sha):
            return "not-a-fast-forward"                         # work moved again: the next pass merges it first
        r = self.g.run("push", "--porcelain", "--quiet", self.remote, "%s:refs/heads/%s" % (sha, self.work), check=False)
        if r.returncode:
            self.note("push to work refused (%s); the next pass merges first" % r.stderr.decode("utf-8", "replace").strip()[-200:])
            return "rejected"
        self.g.run("update-ref", FETCH_REF, sha)
        self.note("work %s -> %s" % (W[:10], sha[:10]))
        return "pushed"

    # ---- the merge commit (no working tree) ----
    def merge_commit(self, L, W):
        g = self.g
        r = g.run("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", L, W, check=False)
        if r.returncode not in (0, 1):
            raise Fail("merge-tree: %s" % r.stderr.decode("utf-8", "replace")[-300:])
        parts = r.stdout.split(b"\0")
        tree, conflicted = parts[0].decode().strip(), [p.decode("utf-8", "surrogateescape") for p in parts[1:] if p]
        if r.returncode == 1:
            res = self.state.get("resolutions") or {}
            todo = [p for p in conflicted if p not in res]
            if todo:
                base = g.out("merge-base", L, W)
                return self.clash("commits", L, W, None, {"clashes": [{"path": p, "why": "changed on both sides (committed here and on work)",
                                                                       "base": base, "laptop": L, "work": W} for p in todo]})
            tree = self.resolved_tree(tree, conflicted, L, W, res)
        if self.dry:
            return tree
        msg = "Merge the cloud's work into this computer's main (work_sync)\n\nwork %s, main %s" % (W[:12], L[:12])
        return g.out(*IDENT, "commit-tree", tree, "-p", L, "-p", W, "-m", msg)

    def resolved_tree(self, tree, conflicted, L, W, res):
        """merge-tree's tree with each conflicted file taken whole from the side Kevin chose (--resolve)"""
        g = self.g
        with tempfile.TemporaryDirectory(prefix="worksync-") as td:
            env = {"GIT_INDEX_FILE": os.path.join(td, "index")}
            g.run("read-tree", tree, env=env)
            lines = []
            for p in conflicted:
                side = L if res[p] == "laptop" else W
                e = g.tree_entries(side, [p]).get(p)
                lines.append(("%s %s\t%s" % (e[0], e[1], p)) if e else ("0 %s\t%s" % (ZERO, p)))
            g.run("update-index", "--index-info", input=("\n".join(lines) + "\n").encode("utf-8", "surrogateescape"), env=env)
            t = g.out("write-tree", env=env)
        for p in conflicted:
            self.note("clash on %s settled: %s's copy" % (p, res[p]))
            res.pop(p, None)
        return t

    # ---- the files work changed: a plan, then all or nothing ----
    def plan(self, L, N):
        g = self.g
        raw = g.run("diff", "--name-only", "--no-renames", "-z", L, N).stdout
        paths = [p.decode("utf-8", "surrogateescape") for p in raw.split(b"\0") if p]
        h_ent, n_ent, i_ent = g.tree_entries(L, paths), g.tree_entries(N, paths), g.index_entries(paths)
        res = self.state.get("resolutions") or {}
        items, clashes = [], []
        for p in paths:
            h, n = h_ent.get(p), n_ent.get(p)
            hs, ns = (h[1] if h else None), (n[1] if n else None)
            idx = i_ent.get(p) or []
            if any(st for _m, _s, st in idx):
                clashes.append({"path": p, "why": "the index holds an unfinished merge of this file"})
                continue
            i = idx[0][1] if idx else None
            w = g.wt_hash(p)
            item = {"path": p, "h": hs, "n": ns, "mode": n[0] if n else None, "i": i, "w": w}
            choice = res.get(p) if isinstance(res.get(p), str) else None
            try:
                if i == hs:
                    if w == hs or w == ns:                     # untouched here (or already work's text)
                        item.update(new_i=ns, new_w=("smudge" if w != ns else None))
                    else:                                      # an uncommitted edit here
                        item.update(new_i=ns, new_w=self.merged_wt(p, hs, ns, w, choice))
                else:                                          # staged by another session
                    if i == ns:
                        item.update(new_i=i, new_w=None)
                    else:
                        si = self.merged_index(p, hs, i, ns, choice)
                        item.update(new_i=si, new_w=self.wt_after_index(p, i, si, w, choice) if w != si else None)
            except state_merge.Clash as e:
                clashes.append({"path": p, "why": str(e), "h": hs, "n": ns, "i": i, "w": w})
                continue
            items.append(item)
        return {"items": items, "clashes": clashes}

    def merged_wt(self, p, hs, ns, w, choice):
        """the working file's new bytes: the edit made here, on top of work's copy"""
        if choice == "laptop":
            return None                                        # keep the file; work's copy is still in the clash folder
        if choice == "work":
            return "smudge"
        if hs is None or ns is None or w is None:
            raise state_merge.Clash("%s on one side, changed on the other" % ("added" if hs is None else "deleted"))
        cur = (self.repo / p).read_bytes()
        return merge3(p, self.g.smudged(hs, p), cur, self.g.smudged(ns, p))

    def merged_index(self, p, hs, i, ns, choice):
        """the staged copy's new blob: its staged change on top of work's copy"""
        if choice == "laptop":
            return i
        if choice == "work":
            return ns
        if hs is None or ns is None or i is None:
            raise state_merge.Clash("staged here and %s on work" % ("added" if hs is None else "deleted" if ns is None else "changed"))
        data = merge3(p, self.g.blob(hs), self.g.blob(i), self.g.blob(ns))
        return ("new", data)

    def wt_after_index(self, p, i, si, w, choice):
        """the working file after its staged copy moved: the file's own edits (relative to the staged copy) on top"""
        if w == i or choice == "work":                         # the file is the staged copy: it becomes the new staged copy
            return "smudge-new"
        if choice == "laptop":
            return None
        if w is None:
            raise state_merge.Clash("staged here, the file deleted here, changed on work")
        cur = (self.repo / p).read_bytes()
        new = si[1] if isinstance(si, tuple) else self.g.blob(si)
        return merge3(p, self.g.smudged(i, p), cur, self.smudge_bytes(p, new))

    def apply(self, L, N, plan):
        """index first, then main (compare-and-swap), then the files; a moved main undoes the index entries"""
        g = self.g
        # re-check: nothing changed since the plan
        paths = [it["path"] for it in plan["items"]]
        idx = g.index_entries(paths)
        for it in plan["items"]:
            cur_i = (idx.get(it["path"]) or [(None, None, 0)])[0][1]
            if cur_i != it["i"] or g.wt_hash(it["path"]) != it["w"]:
                raise Fail("%s changed while the sync looked at it; the next pass tries again" % it["path"])
        if g.rev("refs/heads/" + self.branch) != L:
            raise Fail("main moved while the sync looked at it; the next pass tries again")
        lines, undo, writes = [], [], []
        for it in plan["items"]:
            p, mode = it["path"], it["mode"] or "100644"
            ni = it["new_i"]
            if isinstance(ni, tuple):                          # a merged staged copy: a new blob
                ni_sha = g.hash_blob(ni[1], write=True)
            else:
                ni_sha = ni
            it["ni_sha"] = ni_sha
            if ni_sha != it["i"]:
                lines.append(("%s %s\t%s" % (mode, ni_sha, p)) if ni_sha else ("0 %s\t%s" % (ZERO, p)))
                old = idx.get(p)
                undo.append(("%s %s\t%s" % (old[0][0], old[0][1], p)) if old else ("0 %s\t%s" % (ZERO, p)))
            nw = it["new_w"]
            if nw == "smudge":
                writes.append((p, it["w"], None if it["n"] is None else g.smudged(it["n"], p)))
            elif nw == "smudge-new":
                writes.append((p, it["w"], None if ni_sha is None else g.smudged(ni_sha, p)))
            elif isinstance(nw, bytes):
                writes.append((p, it["w"], nw))
        enc = lambda ls: ("\n".join(ls) + "\n").encode("utf-8", "surrogateescape")
        if lines:
            g.run("update-index", "--index-info", input=enc(lines))
        r = g.run("update-ref", "-m", "work_sync: %s of work" % ("merge" if N != self.g.rev(FETCH_REF) else "fast-forward"),
                  "refs/heads/" + self.branch, N, L, check=False)
        if r.returncode:
            if undo:
                g.run("update-index", "--index-info", input=enc(undo))
            raise Fail("main moved at the last moment; nothing was changed, the next pass tries again")
        late = []
        for p, w_was, data in writes:
            f = self.repo / p
            if g.wt_hash(p) != w_was:                          # edited during these milliseconds: keep it, save work's beside
                late.append(p)
                self.keep(p, "late", data)
                continue
            if data is None:
                if f.exists():
                    f.unlink()
                continue
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_name(f.name + ".work-sync.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, f)
        g.run("update-index", "-q", "--refresh", check=False)
        res = self.state.get("resolutions") or {}
        for it in plan["items"]:                               # a --resolve choice is used once
            res.pop(it["path"], None)
        if late:
            self.note("edited during the sync (kept as they are; work's copy beside them in the clash folder): " + ", ".join(late))
        plan["late"] = late

    def smudge_bytes(self, p, data):
        """bytes in the repository's form -> as this checkout writes them"""
        sha = self.g.hash_blob(data, write=True)
        return self.g.smudged(sha, p)

    # ---- a clash: nothing touched, three copies kept ----
    def clash(self, kind, L, W, N, plan):
        key = "%s:%s:%s" % (kind, L, W)
        items = plan["clashes"]
        prev = self.state.get("clash") or {}
        if prev.get("key") == key:
            return {"result": "clash", "kind": kind, "files": [c["path"] for c in items], "folder": prev.get("folder"), "same": True}
        stamp = time.strftime("%Y%m%d-%H%M%S")
        folder = self.dir / "clashes" / stamp
        if not self.dry:
            for c in items:
                p = c["path"]
                try:
                    base = c.get("h") if kind == "files" else self.g.tree_entries(c["base"], [p]).get(p, (None, None))[1]
                    work = c.get("n") if kind == "files" else self.g.tree_entries(W, [p]).get(p, (None, None))[1]
                    for side, sha in (("base", base), ("work", work)):
                        if sha:
                            self.write(folder / side / p, self.g.smudged(sha, p))
                    if kind == "files":
                        f = self.repo / p
                        if f.is_file():
                            self.write(folder / "laptop" / p, f.read_bytes())
                        if c.get("i") and c.get("i") != c.get("h"):
                            self.write(folder / "staged" / p, self.g.smudged(c["i"], p))
                    else:
                        lap = self.g.tree_entries(L, [p]).get(p)
                        if lap:
                            self.write(folder / "laptop" / p, self.g.smudged(lap[1], p))
                except Fail:
                    pass
            self.write(folder / "clash.json", json.dumps({"kind": kind, "main": L, "work": W, "items": items}, indent=1).encode())
        self.state["clash"] = {"key": key, "kind": kind, "at": now(), "folder": str(folder.relative_to(self.repo)).replace(os.sep, "/"),
                               "files": [c["path"] for c in items], "why": {c["path"]: c.get("why") for c in items}}
        for c in items:
            self.note("CLASH %s: %s" % (c["path"], c.get("why")))
        self.note("nothing was changed; the copies are in %s. Settle each with: python tools/work_sync.py --resolve <path> --take laptop|work"
                  % self.state["clash"]["folder"])
        return {"result": "clash", "kind": kind, "files": [c["path"] for c in items], "folder": self.state["clash"]["folder"]}

    def keep(self, p, why, data):
        folder = self.dir / "clashes" / (time.strftime("%Y%m%d-%H%M%S") + "-" + why)
        if data is not None:
            self.write(folder / "work" / p, data)

    @staticmethod
    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    # ---- the photos a cloud page edit points at ----
    def photos(self, L, N):
        """Images/web/ files that pages changed by cloud commits (L..N) point at and git lacks: committed once they are here"""
        if not self.do_photos:
            return {}
        g = self.g
        pending = dict(self.state.get("photos") or {})          # page -> first seen
        if L != N:
            raw = g.out("log", "--format=%H %ae", "%s..%s" % (L, N), check=False)
            for line in raw.splitlines():
                sha, _, mail = line.partition(" ")
                if mail.strip().lower() != CLOUD_EMAIL:
                    continue
                raw = g.run("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "-z", sha).stdout
                for p in (x.decode("utf-8", "surrogateescape") for x in raw.split(b"\0") if x):
                    if p.lower().endswith(".html"):
                        pending.setdefault(p, now())
        if not pending:
            return {}
        head = self.state_main()
        add, missing = [], {}
        for page, seen in list(pending.items()):
            r = g.run("show", "%s:%s" % (head, page), check=False)
            if r.returncode:
                pending.pop(page)                              # the page is gone
                continue
            want = set()
            for m in IMG_REF.finditer(r.stdout.decode("utf-8", "replace")):
                for part in re.split(r",\s*", m.group(1) or m.group(2) or ""):
                    ref = urllib.parse.unquote(part.strip().split(" ")[0].split("?")[0].split("#")[0])
                    ref = re.sub(r"^https?://(?:www\.)?getawayguide\.io/", "/", ref, flags=re.I)   # og:image and the like
                    if not ref or re.match(r"^[a-z]+:", ref, re.I):
                        continue
                    q = posixpath.normpath(posixpath.join(posixpath.dirname(page), ref)) if not ref.startswith("/") else ref.lstrip("/")
                    if q.startswith("Images/web/"):
                        want.add(q)
            lacking = [q for q in sorted(want) if g.run("cat-file", "-e", "%s:%s" % (head, q), check=False).returncode]
            here = [q for q in lacking if (self.repo / q).is_file()]
            add += here
            left = [q for q in lacking if q not in here]
            if left:
                missing[page] = left
            else:
                pending.pop(page)
        out = {}
        if add and not self.dry:
            add = sorted(set(add))
            g.run("add", "--", *add)
            msg = "Photos for the cloud editor's page edits (work_sync)\n\n" + "\n".join(add[:40]) + (
                "\n... and %d more" % (len(add) - 40) if len(add) > 40 else "")
            r = g.run(*IDENT, "commit", "-q", "-m", msg, "--only", "--", *add, check=False)
            if r.returncode:
                self.note("could not commit the photos yet (%s); the next pass tries again"
                          % r.stderr.decode("utf-8", "replace").strip()[-200:])
            else:
                out["photos_committed"] = len(add)
                self.note("committed %d photo file(s) the cloud's page edits point at" % len(add))
        if missing:
            out["photos_waiting"] = {p: len(v) for p, v in missing.items()}
            old = [p for p, seen in pending.items() if seen < time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 86400))]
            if old:
                self.note("photos still not here after a day for: %s (is the laptop's photo step pulling from R2?)" % ", ".join(old[:5]))
        self.state["photos"] = pending
        return out

    # ---- --resolve ----
    def resolve(self, path, take):
        c = self.state.get("clash") or {}
        if path not in (c.get("files") or []):
            raise Fail("no clash waiting on %s (--status lists them)" % path)
        res = self.state.setdefault("resolutions", {})
        res[path] = take
        self.save()
        say("  %s: %s's copy will be taken at the next pass (the other copy stays in %s)" % (path, take, c.get("folder")))


def status(repo):
    ws = WorkSync(repo)
    st = ws.state
    last = st.get("last") or {}
    say("work_sync: last pass %s: %s%s" % (last.get("at", "never"), last.get("result", "-"),
                                           (" (" + last["error"] + ")") if last.get("error") else ""))
    if st.get("clash"):
        c = st["clash"]
        say("  CLASH waiting since %s (%s): nothing was changed. Copies: %s" % (c["at"], c["kind"], c["folder"]))
        for f in c["files"]:
            say("    %s: %s%s" % (f, c["why"].get(f), "  -> resolving: " + st.get("resolutions", {}).get(f) if f in st.get("resolutions", {}) else ""))
        say("  settle each: python tools/work_sync.py --resolve <path> --take laptop|work")
    if st.get("photos"):
        say("  pages waiting for their photos to reach this computer: %s" % ", ".join(sorted(st["photos"])[:8]))
    return 2 if st.get("clash") else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--resolve")
    ap.add_argument("--take", choices=("laptop", "work"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--no-photos", action="store_true")
    ap.add_argument("--repo", default=str(HERE.parent))
    ap.add_argument("--remote", default=TWIN)
    ap.add_argument("--branch", default="main")
    ap.add_argument("--work", default="work")
    ap.add_argument("--json", action="store_true", help="print the pass's result as JSON")
    a = ap.parse_args(argv)
    try:
        if a.status:
            return status(a.repo)
        ws = WorkSync(a.repo, a.remote, a.branch, a.work, dry=a.dry_run, push=not a.no_push, photos=not a.no_photos)
        if a.resolve:
            if not a.take:
                raise Fail("--resolve needs --take laptop|work")
            ws.resolve(a.resolve.replace("\\", "/"), a.take)
            return 0
        if not a.once:
            ap.print_help()
            return 0
        res = ws.once()
        if a.json:
            say(json.dumps(res))
        else:
            say("work_sync: %s" % res.get("result") + (" (%s)" % res["error"] if res.get("error") else ""))
        return {"clash": 2, "error": 1}.get(res.get("result"), 0)
    except Fail as e:
        say("work_sync: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())

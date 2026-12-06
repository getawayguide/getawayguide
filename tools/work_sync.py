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
    `--resolve PATH --take laptop|work` settles one file (the other copy stays in the clash folder); the choices are kept
    until a pass has applied them, even when it stops on another file's clash first.
    A file both sides COMMITTED that git's line merge cannot join gets the editor's merge too (paragraphs; .json key by key
    in the file's own formatting) before it counts as a clash. A generated file (GENERATED: search-index.js, the sitemaps)
    is never merged: work's copy is taken, the laptop's kept, and --status names the generator to run.
  - A journal (state "apply") is written before the index and main move; a pass killed half way is finished (or undone)
    by the next one before anything else, so a later `git commit -a` cannot revert the cloud's edit.
  - Photos: the box writes a cloud page edit's tier files to R2, never to git; r2_web_pull.py brings them to Images/web/ here.
    A page a cloud commit changed that points at an Images/web/ file git does not have gets that file committed here as
    soon as it is on disk (`git commit -- <those files>` only, the paths on stdin), so the push never ships a page without
    its photos. The page stays on record (state "photos") until that commit is made.
  - The remote is compared in every spelling (repo_id: ssh/scp forms, case, .git, slashes, www./ssh., a query).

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
# a path a script BUILDS is no file (2026-12-06, editor.html's flags: new URL('Images/web/flags/' + iso + '.png') read as a
# missing "Images/web/flags"): a template placeholder, a string the script goes on concatenating, or a last segment with
# no file extension is skipped (the same rule in get apps' worker/blog_live.mjs pagePhotos)
BUILT = re.compile(r"\$\{|\{\{|\{%|<%")
CONCAT_AFTER = re.compile(r"""^['"]?\s*\+""")
HAS_EXT = re.compile(r"\.[A-Za-z0-9]{2,5}$")


def page_photos(page, text):
    """the Images/web/ files a page points at (relative, root-relative or getawayguide.io links), as sorted repo paths"""
    want = set()
    for m in IMG_REF.finditer(text):
        # only a srcset is a list ("url 576w, url 1728w"); a src, an href or a CSS url('...') is ONE path, which may hold
        # raw spaces (url('../Images/web/El Salvador/...')): split at the space, it named "Images/web/El" and the page's
        # photos never counted as here (2026-12-05, found by the cloud editor's live pages, which share this rule)
        multi = m.group(1) is not None and re.match(r"(?:data-)?srcset\s*=", m.group(0), re.I)
        if not multi and CONCAT_AFTER.match(text[m.end():m.end() + 8]):
            continue
        for part in (re.split(r",\s*", m.group(1) or "") if multi else [m.group(1) or m.group(2) or ""]):
            part = part.strip().split(" ")[0] if multi else part.strip()
            if BUILT.search(part):
                continue
            ref = urllib.parse.unquote(part.split("?")[0].split("#")[0])
            if not HAS_EXT.search(ref.split("/")[-1]):
                continue
            ref = re.sub(r"^https?://(?:www\.)?getawayguide\.io/", "/", ref, flags=re.I)   # og:image and the like
            if not ref or re.match(r"^[a-z]+:", ref, re.I):
                continue
            q = posixpath.normpath(posixpath.join(posixpath.dirname(page), ref)) if not ref.startswith("/") else ref.lstrip("/")
            if q.startswith("Images/web/"):
                want.add(q)
    return sorted(want)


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
        for part in chunks(paths):
            raw = self.run("ls-tree", "-r", "-z", "--full-tree", commit, "--", *part).stdout
            for rec in raw.split(b"\0"):
                if rec:
                    meta, _, p = rec.partition(b"\t")
                    mode, _typ, sha = meta.decode().split()
                    out[p.decode("utf-8", "surrogateescape")] = (mode, sha)
        return out

    def index_entries(self, paths):
        """{path: [(mode, sha, stage)]} of the index"""
        out = {}
        for part in chunks(paths):
            raw = self.run("ls-files", "-s", "-z", "--", *part).stdout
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
def chunks(paths, limit=16000):
    """paths in groups whose command line stays far below Windows' 32,767 characters (WinError 206 at ~400 photo paths,
    launch test 2026-12-05); a command that can read its paths from stdin does that instead (--pathspec-from-file)"""
    part, size = [], 0
    for p in paths:
        if part and (size + len(p) + 3 > limit or len(part) >= 200):
            yield part
            part, size = [], 0
        part.append(p)
        size += len(p) + 3
    if part:
        yield part


def nul_list(paths):
    return "\0".join(paths).encode("utf-8", "surrogateescape")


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
    p = path.lower()
    return "html" if p.endswith((".html", ".htm")) else "json" if p.endswith(".json") else "text"


# Files a generator writes from the whole site. Two copies of one are never merged (search-index.js is one 1 MB line,
# so any two edits clash): when both sides changed it, work's copy is taken, the laptop's is kept in the clash folder, and
# the file is listed in state "regen" (and --status) for its generator to rewrite. The generators are NOT run here: they
# read every page and cut thumbnails (gen_search_index.py calls build_search_thumbs.py), which is no job for a sync that
# must not touch the working tree beyond the files work changed. The launch steps run them (publish_country.py, the
# Launch tab's fix, push_package.py's checks).
GENERATED = {
    "search-index.js": "python tools/gen_search_index.py",
    "search-index.json": "python tools/gen_search_index.py",
    "sitemap.xml": "python tools/gen_sitemap.py",
    "sitemap-images.xml": "python tools/image_sitemap.py",
}


def merge3(path, base, ours, theirs):
    """state_merge's merge of three byte strings -> bytes, or raises state_merge.Clash. A .json file is merged as lines
    first (its formatting kept), and when that clashes or does not parse, key by key (state_merge's JSON merge; a key both
    sides set differently is still a clash), written in work's formatting."""
    t = [text_of(x) for x in (base, ours, theirs)]
    if any(x is None for x in t):
        raise state_merge.Clash("not text")
    kind = merge_kind(path)
    if kind != "json":
        return state_merge.merge(kind, t[0], t[1], t[2]).encode("utf-8")
    try:
        out = state_merge.merge("text", t[0], t[1], t[2])
        json.loads(out.lstrip("﻿"))
        return out.encode("utf-8")
    except (state_merge.Clash, ValueError):
        pass
    return merge_json(t[0], t[1], t[2]).encode("utf-8")


def merge_json(base, ours, theirs):
    """key by key; the result in the formatting of work's copy (or ours), with its line ends and BOM, or a Clash when
    neither copy's formatting is one json.dumps reproduces (a hand-formatted file is never reformatted)"""
    eol = "\r\n" if theirs.count("\r\n") > theirs.count("\n") / 2 else "\n"
    lf = [x.replace("\r\n", "\n") for x in (base, ours, theirs)]
    try:
        merged = state_merge.merge_json(lf[0], lf[1], lf[2])
        obj = json.loads(merged)
    except ValueError as e:
        raise state_merge.Clash("not JSON (%s)" % e)
    for sample in (lf[2], lf[1]):
        bom = "﻿" if sample.startswith("﻿") else ""
        try:
            cur = json.loads(sample.lstrip("﻿"))
        except ValueError:
            continue
        if state_merge.dump_like(cur, sample.lstrip("﻿")) == sample.lstrip("﻿"):
            out = bom + state_merge.dump_like(obj, sample.lstrip("﻿"))
            return out.replace("\n", eol) if eol != "\n" else out
    raise state_merge.Clash("changed on both sides, and the file's formatting is not one the merge can write back")


PUBLIC_ID = "github.com/getawayguide/getawayguide"


def repo_id(url):
    """'host/owner/repo' of a git URL in any spelling: https, ssh://, scp-like [user@]host:path, a user, a port, www. or
    ssh. before github.com, any case, .git, trailing slashes, '/.', doubled slashes, %-escapes, a query or fragment. A local
    path comes back with its slashes and case evened out the same way. (Launch test 2026-12-05, K5: four spellings of the
    public repo got past the old pattern.)"""
    u = str(url or "").strip().replace("\\", "/")
    m = re.match(r"^([a-z][a-z0-9+.-]*)://(.*)$", u, re.I)
    if m:
        rest = m.group(2)
    else:
        m = re.match(r"^(?:[^@/]+@)?([^:/]{2,}):(?!//)(.*)$", u)           # scp-like (a Windows drive is one letter)
        rest = (m.group(1) + "/" + m.group(2)) if m else u
    rest = re.split(r"[?#]", rest, maxsplit=1)[0]
    if m or "://" in u:
        host, _, path = rest.partition("/")
        host = host.rsplit("@", 1)[-1].split(":")[0].lower().rstrip(".")
        if host.endswith("github.com"):
            host = re.sub(r"^(?:www\.|ssh\.)+", "", host)
    else:
        host, path = "", rest
    out = []
    for part in urllib.parse.unquote(path).split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if out:
                out.pop()
            continue
        out.append(part)
    name = re.sub(r"(?:\.git)+$", "", "/".join(out).lower()).rstrip("/")
    return host + "/" + name if host else name


def same_remote(a, b):
    return bool(a) and bool(b) and repo_id(a) == repo_id(b)


def guard_remote(g, remote, branch):
    """only the twin's work branch: never the public repo, never this checkout's origin, never main/master. The remote is
    checked as given, as git resolves it (a remote name, url.<base>.insteadOf) and, for a remote name, as its push URL."""
    forms = [remote or ""]
    resolved = g.out("ls-remote", "--get-url", remote or "", check=False)
    if resolved:
        forms.append(resolved)
    if remote and re.fullmatch(r"[A-Za-z0-9._-]+", remote):
        forms += [u for u in g.out("remote", "get-url", "--push", "--all", remote, check=False).splitlines() if u.strip()]
    for u in forms:
        if PUBLIC.search(u) or repo_id(u) == PUBLIC_ID:
            raise Fail("refused: %s is the public site repo; work_sync only talks to the private twin" % remote)
    origin = g.out("remote", "get-url", "origin", check=False)
    if origin and any(same_remote(origin, u) for u in forms):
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
        self.auto_res = {}                                     # generated files a commit clash took from work this pass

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
        self.auto_res = {}
        if not self.dry:
            self.recover()
        g.run("fetch", "--no-tags", "--quiet", self.remote, "+refs/heads/%s:%s" % (self.work, FETCH_REF))
        L, W = g.rev("refs/heads/" + self.branch), g.rev(FETCH_REF)
        if not L or not W:
            raise Fail("no %s here or no %s on the twin" % (self.branch, self.work))
        out = {"main": L, "work": W}
        self.regen_check(L, out)
        if L == W:
            self.settled()
            out.update(self.photos(L, L))
            if out.get("photos_committed") and self.do_push:
                out["push"] = self.push(self.state_main(), W)
            return dict(out, result="same")
        if g.ancestor(W, L):                                   # only this computer has new commits: up to work
            self.settled()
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
        self.regen_mark(plan, N, out)
        self.settled()
        self.note("main %s -> %s (%s of work %s; %d file(s) brought up)" % (L[:10], N[:10], how, W[:10], len(plan["items"])))
        out.update(adopted=N, how=how, files=[i["path"] for i in plan["items"]], late=plan.get("late", []))
        out.update(self.photos(L, N))
        cur = self.state_main()
        if self.do_push and cur != W:
            out["push"] = self.push(cur, W)
        return dict(out, result="adopted")

    def state_main(self):
        return self.g.rev("refs/heads/" + self.branch)

    def settled(self):
        """no clash stands any more: the --resolve choices were applied (or are moot) and go with it. Until then they are
        kept, even when a pass stops on another file's clash (launch test K3: the first choice used to be lost)."""
        self.state.pop("clash", None)
        self.state.pop("resolutions", None)

    # ---- generated files: work's copy taken, the file listed for its generator ----
    def regen_mark(self, plan, N, out):
        regen = self.state.setdefault("regen", {})
        took = self.g.tree_entries(N, sorted(set(plan.get("regen", [])) | set(self.auto_res))) if (plan.get("regen") or self.auto_res) else {}
        for p in sorted(set(plan.get("regen", [])) | set(self.auto_res)):
            regen[p] = {"at": now(), "took": (took.get(p) or (None, None))[1], "run": GENERATED.get(p, "")}
            self.note("%s changed on both sides: work's copy taken (the laptop's stays in main's history, or in the clash "
                      "folder when it was uncommitted); rewrite it with: %s"
                      % (p, GENERATED.get(p, "its generator")))
        if not regen:
            self.state.pop("regen", None)
        else:
            out["regen"] = sorted(regen)

    def regen_check(self, L, out):
        """a generated file listed for its generator leaves the list once main holds another copy of it (rewritten)"""
        regen = self.state.get("regen") or {}
        if not regen:
            return
        cur = self.g.tree_entries(L, sorted(regen))
        for p in list(regen):
            if (cur.get(p) or (None, None))[1] != regen[p].get("took"):
                regen.pop(p)
        if regen:
            out["regen"] = sorted(regen)
        else:
            self.state.pop("regen", None)

    # ---- a pass killed after main moved: the journal brings the files left behind up ----
    def recover(self):
        """apply() writes a journal (state "apply") BEFORE it touches the index or main. A pass killed after that (the
        900 s timeout of blog_cloud_sync, a power cut) left main at work's commit with the files still the old ones, and
        the next `git commit -a` reverted the cloud's edit (launch test K1). Here, under the lock, before anything else:
          main still the old commit -> the index entries this sync wrote (and only those still as written) are put back
          main at the new commit (or a commit on top that left the file alone) -> each file still as it was before is
              written now; one edited since stays, work's copy beside it in the clash folder"""
        j = self.state.get("apply")
        if not j:
            return
        g = self.g
        cur = g.rev("refs/heads/" + self.branch)
        enc = lambda ls: ("\n".join(ls) + "\n").encode("utf-8", "surrogateescape")
        if cur == j.get("L"):
            wrote = {line.split("\t", 1)[1]: line.split("\t", 1)[0].split()[1] for line in j.get("lines", [])}
            idx = g.index_entries(sorted(wrote))
            back = []
            for line in j.get("undo", []):
                p = line.split("\t", 1)[1]
                now_i = (idx.get(p) or [(None, ZERO, 0)])[0][1]
                if now_i == wrote.get(p):
                    back.append(line)
            if back:
                g.run("update-index", "--index-info", input=enc(back))
            self.note("an earlier pass stopped before main moved: %d index entr%s put back" % (len(back), "y" if len(back) == 1 else "ies"))
        elif cur and j.get("N") and (cur == j["N"] or g.ancestor(j["N"], cur)):
            paths = [w[0] for w in j.get("writes", [])]
            same = None
            if cur != j["N"]:
                a, b = g.tree_entries(cur, paths), g.tree_entries(j["N"], paths)
                same = {p for p in paths if a.get(p) == b.get(p)}
            fixed, late, left = [], [], []
            for p, w_was, data_sha in j.get("writes", []):
                f = self.repo / p
                tmp = f.with_name(f.name + ".work-sync.tmp")
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                data = None if data_sha is None else g.blob(data_sha)
                have = f.read_bytes() if f.is_file() else None
                if have == data:
                    continue
                if same is not None and p not in same:
                    left.append(p)                             # committed again since: that commit stands
                    self.keep(p, "late", data)
                    continue
                if g.wt_hash(p) != w_was:
                    late.append(p)                             # edited since: kept, work's copy beside it
                    self.keep(p, "late", data)
                    continue
                if data is None:
                    f.unlink()
                else:
                    f.parent.mkdir(parents=True, exist_ok=True)
                    tmp.write_bytes(data)
                    os.replace(tmp, f)
                fixed.append(p)
            g.run("update-index", "-q", "--refresh", check=False)
            self.note("an earlier pass stopped after main moved: %d file(s) brought up now%s%s" % (
                len(fixed), ("; edited since, kept (work's copy in the clash folder): " + ", ".join(late)) if late else "",
                ("; committed again since, left as committed: " + ", ".join(left)) if left else ""))
        else:
            self.note("an earlier pass's journal was dropped: main is no longer where it left it")
        self.state.pop("apply", None)
        self.save()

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
            bases = g.out("merge-base", "--all", L, W).split()
            base = bases[0] if bases else None
            merged, todo = {}, []
            for p in conflicted:
                if p in res:
                    continue
                how = self.settle_commit_clash(p, base if len(bases) == 1 else None, L, W)
                if how is None:
                    todo.append(p)
                else:
                    merged[p] = how
            if todo:
                return self.clash("commits", L, W, None, {"clashes": [{"path": p, "why": "changed on both sides (committed here and on work)",
                                                                       "base": base, "laptop": L, "work": W} for p in todo]})
            tree = self.resolved_tree(tree, conflicted, L, W, res, merged)
        if self.dry:
            return tree
        msg = "Merge the cloud's work into this computer's main (work_sync)\n\nwork %s, main %s" % (W[:12], L[:12])
        return g.out(*IDENT, "commit-tree", tree, "-p", L, "-p", W, "-m", msg)

    def settle_commit_clash(self, p, base, L, W):
        """a file both sides COMMITTED differently that git's line merge could not join: the editor's merge (paragraphs,
        JSON key by key) as for an uncommitted edit -> ("blob", mode, sha); a generated file -> ("work",) and listed for its
        generator; else None (a clash for Kevin)"""
        g = self.g
        ents = [g.tree_entries(c, [p]).get(p) if c else None for c in (base, L, W)]
        if p in GENERATED:
            self.auto_res[p] = "work"
            return ("work",)
        if not base or not all(ents):
            return None
        try:
            data = merge3(p, g.blob(ents[0][1]), g.blob(ents[1][1]), g.blob(ents[2][1]))
        except state_merge.Clash:
            return None
        self.note("%s committed on both sides: joined by the editor's merge" % p)
        return ("blob", ents[2][0], g.hash_blob(data, write=True))

    def resolved_tree(self, tree, conflicted, L, W, res, merged=None):
        """merge-tree's tree with each conflicted file merged (settle_commit_clash) or taken whole from the side Kevin chose
        (--resolve). The choices stay in the state until a pass has applied them (settled())."""
        g = self.g
        merged = merged or {}
        with tempfile.TemporaryDirectory(prefix="worksync-") as td:
            env = {"GIT_INDEX_FILE": os.path.join(td, "index")}
            g.run("read-tree", tree, env=env)
            lines = []
            for p in conflicted:
                how = merged.get(p)
                if how and how[0] == "blob":
                    lines.append("%s %s\t%s" % (how[1], how[2], p))
                    continue
                side = L if (res.get(p) == "laptop" and not how) else W
                e = g.tree_entries(side, [p]).get(p)
                lines.append(("%s %s\t%s" % (e[0], e[1], p)) if e else ("0 %s\t%s" % (ZERO, p)))
            g.run("update-index", "--index-info", input=("\n".join(lines) + "\n").encode("utf-8", "surrogateescape"), env=env)
            t = g.out("write-tree", env=env)
        for p in conflicted:
            if p in res and p not in merged:
                self.note("clash on %s settled: %s's copy" % (p, res[p]))
        return t

    # ---- the files work changed: a plan, then all or nothing ----
    def plan(self, L, N):
        g = self.g
        raw = g.run("diff", "--name-only", "--no-renames", "-z", L, N).stdout
        paths = [p.decode("utf-8", "surrogateescape") for p in raw.split(b"\0") if p]
        h_ent, n_ent, i_ent = g.tree_entries(L, paths), g.tree_entries(N, paths), g.index_entries(paths)
        res = self.state.get("resolutions") or {}
        items, clashes, regen = [], [], []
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
                item.update(self.plan_item(p, hs, ns, i, w, choice))
            except state_merge.Clash as e:
                if p in GENERATED and choice is None:          # a generated file: work's copy, rewritten later by its generator
                    item.update(self.plan_item(p, hs, ns, i, w, "work"), regen=True)
                    regen.append(p)
                else:
                    clashes.append({"path": p, "why": str(e), "h": hs, "n": ns, "i": i, "w": w})
                    continue
            items.append(item)
        return {"items": items, "clashes": clashes, "regen": regen}

    def plan_item(self, p, hs, ns, i, w, choice):
        if i == hs:
            if w == hs or w == ns:                             # untouched here (or already work's text)
                return dict(new_i=ns, new_w=("smudge" if w != ns else None))
            return dict(new_i=ns, new_w=self.merged_wt(p, hs, ns, w, choice))   # an uncommitted edit here
        if i == ns:                                            # staged by another session
            return dict(new_i=i, new_w=None)
        si = self.merged_index(p, hs, i, ns, choice)
        return dict(new_i=si, new_w=self.wt_after_index(p, i, si, w, choice) if w != si else None)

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
        regen = [it for it in plan["items"] if it.get("regen")]
        if regen:                                              # the laptop's copies of generated files: kept beside
            folder = self.dir / "clashes" / (time.strftime("%Y%m%d-%H%M%S") + "-generated")
            for it in regen:
                f = self.repo / it["path"]
                if f.is_file() and it["w"] not in (it["h"], it["n"]):
                    self.write(folder / "laptop" / it["path"], f.read_bytes())
                if it["i"] and it["i"] not in (it["h"], it["n"]):
                    self.write(folder / "staged" / it["path"], g.smudged(it["i"], it["path"]))
        # the journal first: a pass killed from here on is finished (or undone) by the next one (recover)
        self.state["apply"] = {"L": L, "N": N, "at": now(), "lines": lines, "undo": undo,
                               "writes": [[p, w_was, None if data is None else g.hash_blob(data, write=True)]
                                          for p, w_was, data in writes]}
        self.save()
        if lines:
            g.run("update-index", "--index-info", input=enc(lines))
        r = g.run("update-ref", "-m", "work_sync: %s of work" % ("merge" if N != self.g.rev(FETCH_REF) else "fast-forward"),
                  "refs/heads/" + self.branch, N, L, check=False)
        if r.returncode:
            if undo:
                g.run("update-index", "--index-info", input=enc(undo))
            self.state.pop("apply", None)
            self.save()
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
        self.state.pop("apply", None)                          # done: the journal goes (once() saves the state)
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
        # on record before any step that can fail (launch test M6: a `git add` that died left the pages forgotten, so
        # their photos were never committed); a page leaves the list only once its photos are in a commit
        self.state["photos"] = pending
        self.save()
        head = self.state_main()
        add, missing, ready = [], {}, []
        for page, seen in list(pending.items()):
            r = g.run("show", "%s:%s" % (head, page), check=False)
            if r.returncode:
                pending.pop(page)                              # the page is gone
                continue
            want = set(page_photos(page, r.stdout.decode("utf-8", "replace")))
            tracked = g.tree_entries(head, sorted(want)) if want else {}
            lacking = [q for q in sorted(want) if q not in tracked]
            here = [q for q in lacking if (self.repo / q).is_file()]
            add += here
            left = [q for q in lacking if q not in here]
            if left:
                missing[page] = left
            else:
                ready.append(page)
        out = {}
        if add and not self.dry:
            add = sorted(set(add))
            spec = nul_list(add)                               # on stdin: 400+ paths overflow Windows' command line
            msg = "Photos for the cloud editor's page edits (work_sync)\n\n" + "\n".join(add[:40]) + (
                "\n... and %d more" % (len(add) - 40) if len(add) > 40 else "")
            try:
                g.run("add", "--pathspec-from-file=-", "--pathspec-file-nul", input=spec)
                r = g.run(*IDENT, "commit", "-q", "-m", msg, "--only", "--pathspec-from-file=-", "--pathspec-file-nul",
                          input=spec, check=False)
                err = r.stderr.decode("utf-8", "replace").strip()[-200:] if r.returncode else None
            except (Fail, OSError) as e:
                err = str(e)[-200:]
            if err is not None:
                self.note("could not commit the photos yet (%s); the next pass tries again" % err)
            else:
                for page in ready:
                    pending.pop(page, None)
                out["photos_committed"] = len(add)
                self.note("committed %d photo file(s) the cloud's page edits point at" % len(add))
        elif not add:
            for page in ready:                                 # everything they point at is in git already
                pending.pop(page, None)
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
    for p, r in sorted((st.get("regen") or {}).items()):
        say("  generated file taken from work after both sides changed it, to rewrite: %s  (%s)" % (p, r.get("run") or "its generator"))
    if st.get("apply"):
        say("  an earlier pass stopped mid-way (%s); the next pass finishes it first" % st["apply"].get("at"))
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

#!/usr/bin/env python3
"""Keep the Drafts repo in step with its PRIVATE GitHub copy (Blog Cloud Plan phase H, Kevin 2026-11-30:
"The private drafts repo on GitHub: ... yes").

    python tools/drafts_remote_sync.py              one sync: fetch, bring main up to date, push
    python tools/drafts_remote_sync.py --status     fetch and say where main stands; changes nothing
    python tools/drafts_remote_sync.py --install-hook   copy tools/drafts_pre_push.sh into Drafts/.git/hooks/pre-push

It never commits, never stashes, never force-pushes and never touches a file someone left uncommitted.
Kevin's agents commit to Drafts themselves (git -c user.name=getawayguide -c user.email=noreply@getawayguide.io
commit -- <paths>); this only moves commits between the PC and GitHub, where Claude Code on the web works.

One sync, on branch main only:
  1. skip quietly if Drafts has no `origin`, and refuse if origin is anything but the private repo
  2. skip if git is busy here (index.lock, a rebase/merge/cherry-pick in progress, HEAD not on main)
  3. git fetch origin main
  4. remote ahead only      -> git merge --ff-only origin/main (git refuses, changing nothing, if a file it
                               would update has uncommitted edits; that is an alert, never a stash)
     both have new commits -> the `git pull --rebase`, done in a throwaway worktree so the uncommitted files
                               other agents leave in Drafts are never in the way: rebase main's new commits
                               onto origin/main there. A file whose PC change clashes with GitHub's (the same
                               paragraph changed differently, after the editor's merge driver tried) is SET
                               ASIDE and the rebase goes on: GitHub's text stays in the file, the PC's text
                               (and GitHub's, for comparing) are written to .tmp/drafts_remote/conflicts/
                               <path with / as __>.laptop-<stamp>.<ext> and .cloud-<stamp>.<ext>, listed in
                               conflicts/pending.json, the log and ALERT.txt. Every other cloud edit and
                               every other laptop draft still moves (launch test 2026-12-05, M11: one clash
                               used to freeze the whole repo). Then move main to the result with
                               `git reset --keep` (keeps every uncommitted edit; refuses, changing nothing,
                               if one of those files would have to change)
  5. git push origin main   (plain push; Drafts/.git/hooks/pre-push re-checks the URL, that the repo is not
                             public, and that the push is a fast-forward)
  6. queue the image pipeline on the photo server for any draft that shows full-size originals (a photo placed
     in the cloud editor), once those originals are on this computer: tools/drafts_bare_photos.py

Problems are written to .tmp/drafts_remote/sync.log and .tmp/drafts_remote/ALERT.txt, and a Windows notification is
shown once per new first line. ALERT.txt's FIRST LINE is the summary other tools read (get apps blog_cloud_sync's
health record):
    PROBLEM: <what stopped the sync>                 cleared by the next good sync
    CLASH: <n> Drafts file(s) set aside ...          while conflicts/pending.json lists any; settle one after merging
                                                     the PC's text back by hand:
                                                     python tools/drafts_remote_sync.py --settled <path>|all
A PROBLEM line comes first when both stand (the clash list follows in the body). Scheduled every 5 minutes as the Windows task
"drafts-remote-sync", installed by tools/drafts_remote_setup.ps1 after it has created the private repo, verified
it is private and done the first push. It is its own task, not part of getblog-cloud-sync (that script lives in
get apps, is another agent's, and is documented as never pushing). The first push is the setup script's job.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRAFTS = ROOT / "Drafts"
ALLOWED_URL = "https://github.com/getawayguide/getawayguide-drafts.git"
BRANCH = "main"
HOOK_SRC = ROOT / "tools" / "drafts_pre_push.sh"
HOOK_MARK = "Drafts pre-push guard"
STATE = ROOT / ".tmp" / "drafts_remote"
LOG = STATE / "sync.log"
ALERT = STATE / "ALERT.txt"
LOCK = STATE / "sync.lock"
WT = STATE / "rebase-worktree"

NOWIN = 0x08000000 if sys.platform == "win32" else 0          # CREATE_NO_WINDOW under pythonw
ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", LC_ALL="C", GIT_EDITOR="true")
IDENT = ["-c", "user.name=getawayguide", "-c", "user.email=noreply@getawayguide.io"]


def conflicts_dir():
    """where a set-aside file's two texts go (STATE is read at call time: the tests point it at a scratch folder)"""
    return STATE / "conflicts"


def load_pending():
    try:
        d = json.loads((conflicts_dir() / "pending.json").read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def save_pending(items):
    d = conflicts_dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "pending.json.tmp"
    tmp.write_text(json.dumps(items, indent=1), encoding="utf-8")
    os.replace(tmp, d / "pending.json")


class Skip(Exception):
    """nothing wrong, just not this time"""


class Problem(Exception):
    """needs Kevin (or an agent) to look"""


def log(msg):
    STATE.mkdir(parents=True, exist_ok=True)
    line = "%s  %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if sys.stdout and sys.stdout.isatty() or "--status" in sys.argv or os.environ.get("DRAFTS_SYNC_ECHO"):
        try:
            print(line)
        except Exception:
            pass


def git(*args, cwd=None, check=True, timeout=180):
    r = subprocess.run(["git", *args], cwd=str(cwd or DRAFTS), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, env=ENV, creationflags=NOWIN)
    if check and r.returncode != 0:
        raise Problem("git %s failed (%d): %s" % (" ".join(args), r.returncode, (r.stderr or r.stdout).strip()[-800:]))
    return r


def out(*args, cwd=None):
    return git(*args, cwd=cwd).stdout.strip()


def notify(title, text):
    """a Windows toast through PowerShell's built-in WinRT API; on a Mac a Notification Center banner through
    osascript (2026-12-18: an alert used to reach nobody at the Mac, only ALERT.txt and the phone's health line);
    silently nothing elsewhere"""
    if sys.platform == "darwin":
        q = lambda x: '"' + x.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")[:220] + '"'
        try:
            subprocess.run(["osascript", "-e", "display notification %s with title %s" % (q(text), q(title))],
                           capture_output=True, timeout=15)
        except Exception:
            pass
        return
    if sys.platform != "win32":
        return
    safe = lambda s: s.replace("'", "''").replace("\n", " ")[:220]
    ps = ("[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]|Out-Null;"
          "$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
          "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
          "$t=$x.GetElementsByTagName('text');$t.Item(0).InnerText='%s';$t.Item(1).InnerText='%s';"
          "$app='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show("
          "[Windows.UI.Notifications.ToastNotification]::new($x))") % (safe(title), safe(text))
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                       timeout=30, creationflags=NOWIN)
    except Exception:
        pass


def clash_line(pending):
    paths = list(dict.fromkeys(p["path"] for p in pending))
    return ("CLASH: %d Drafts change(s) set aside after the PC and GitHub changed the same text (%s%s); GitHub's text is "
            "in the file, the PC's in .tmp/drafts_remote/conflicts/" % (len(pending), ", ".join(paths[:3]),
                                                                          ", ..." if len(paths) > 3 else ""))


def clash_body(pending):
    if not pending:
        return ""
    rows = ["  %s  (%s)\n      the PC's text:  .tmp/drafts_remote/conflicts/%s\n      GitHub's text:  .tmp/drafts_remote/conflicts/%s"
            % (p["path"], p.get("at", ""), p.get("laptop") or "(the PC deleted the file)", p.get("cloud") or "(GitHub deleted the file)")
            for p in pending]
    return ("\nSet aside (merge the PC's text back by hand, commit, then: python tools/drafts_remote_sync.py --settled "
            "<path>|all):\n" + "\n".join(rows) + "\n")


def write_alert(first, extra=""):
    STATE.mkdir(parents=True, exist_ok=True)
    first = " ".join(str(first).split())                   # one line, always: the first line is what other tools read
    old = ALERT.read_text(encoding="utf-8") if ALERT.exists() else ""
    body = first + "\n" + extra + "\nWritten by tools/drafts_remote_sync.py. Log: .tmp/drafts_remote/sync.log\n"
    tmp = ALERT.with_name("ALERT.txt.tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, ALERT)
    if old.split("\n", 1)[0] != first:                     # one notification per new problem, not every run
        notify("Drafts sync needs a look", first)


def alert(msg):
    """a PROBLEM: the sync stopped (cleared by the next good sync)"""
    log("ALERT: " + msg)
    write_alert("PROBLEM: " + msg, clash_body(load_pending()))


def settle_alert():
    """after a good sync: the CLASH line while set-aside files wait, else no ALERT.txt"""
    pending = load_pending()
    if pending:
        write_alert(clash_line(pending), clash_body(pending))
    else:
        clear_alert()


def clear_alert():
    if ALERT.exists():
        ALERT.unlink()
        log("alert cleared")


def refresh_hook(hook):
    """2026-12-18 (F21): an OLDER copy of the guard (hooks are copies, never updated by a pull) is replaced by the canonical
    one, so a fix to the guard reaches every clone at its next sync. Only a hook that already is the guard is touched."""
    try:
        want = HOOK_SRC.read_bytes().replace(b"\r\n", b"\n")
        have = hook.read_bytes()
        # an older copy of the guard as installed: it names the private repo itself (a test's or a person's own variant,
        # with another URL, is left as it is)
        canon_url = b'ALLOWED_URL="https://github.com/getawayguide/getawayguide-drafts.git"'
        if have.replace(b"\r\n", b"\n") != want and HOOK_MARK.encode() in have and canon_url in have and b"(F21)" not in have:
            hook.write_bytes(want)
            try:
                os.chmod(hook, 0o755)
            except OSError:
                pass
            log("pre-push guard updated from %s" % HOOK_SRC.name)
    except OSError:
        pass


def install_hook():
    dst = Path(out("rev-parse", "--absolute-git-dir")) / "hooks" / "pre-push"
    if dst.exists() and HOOK_MARK not in dst.read_text(encoding="utf-8", errors="replace"):
        bak = dst.with_name("pre-push.bak")
        if not bak.exists():
            shutil.copy2(dst, bak)
    data = HOOK_SRC.read_bytes().replace(b"\r\n", b"\n")
    dst.write_bytes(data)
    try:
        os.chmod(dst, 0o755)
    except OSError:
        pass
    print("installed %s -> %s" % (HOOK_SRC, dst))


def preflight():
    if not (DRAFTS / ".git").exists():
        raise Skip("no Drafts repo here")
    remotes = out("remote").split()
    if "origin" not in remotes:
        raise Skip("Drafts has no origin remote yet (private repo not set up)")
    url = out("remote", "get-url", "--push", "origin")
    fetch_url = out("remote", "get-url", "origin")
    if url != ALLOWED_URL or fetch_url != ALLOWED_URL:
        raise Problem("Drafts origin is %s (push %s), not the private repo %s. Not syncing." % (fetch_url, url, ALLOWED_URL))
    hook = Path(out("rev-parse", "--absolute-git-dir")) / "hooks" / "pre-push"
    if not hook.exists() or HOOK_MARK not in hook.read_text(encoding="utf-8", errors="replace"):
        raise Problem("Drafts/.git/hooks/pre-push is missing the privacy guard. Run: python tools/drafts_remote_sync.py --install-hook")
    refresh_hook(hook)
    check_driver()
    gd = Path(out("rev-parse", "--absolute-git-dir"))
    busy = [n for n in ("index.lock", "rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")
            if (gd / n).exists()]
    if busy:
        if "index.lock" in busy and time.time() - (gd / "index.lock").stat().st_mtime > 3600:
            raise Problem("Drafts/.git/index.lock is over an hour old; a git command probably died. Not syncing.")
        raise Skip("git is busy in Drafts (%s)" % ", ".join(busy))
    head = git("symbolic-ref", "-q", "HEAD", check=False).stdout.strip()
    if head != "refs/heads/" + BRANCH:
        raise Skip("Drafts HEAD is %s, not %s" % (head or "detached", BRANCH))


def driver_paths(cmd):
    """the program and script a `merge.blogstate.driver` line names (its first two words, quoted or not)"""
    import shlex
    try:
        words = shlex.split(cmd)
    except ValueError:
        return []
    return [w for w in words[:2] if not w.startswith("%")]


def check_driver():
    """The editor's merge driver is set per clone, as two absolute paths (the python and tools/state_merge.py). A Drafts
    folder copied from another computer (the Mac's came from the XPS's backup drive, .git included) still names that
    computer's paths: git then cannot run the driver, treats every store both sides changed as a conflict, and each one
    is set aside instead of merged (stress test 2026-12-18, S10). A missing or dead driver is pointed at this checkout's
    own state_merge.py, with this python: the same two settings `state_migrate.py --install-driver` writes."""
    if not (DRAFTS / "_state" / ".gitattributes").is_file():
        return                                              # no state in this repo: nothing asks for the driver
    cur = git("config", "--get", "merge.blogstate.driver", check=False).stdout.strip()
    parts = driver_paths(cur)
    if cur and len(parts) == 2 and all(os.path.exists(x) for x in parts):
        return
    tool = Path(__file__).resolve().parent / "state_merge.py"
    if not tool.is_file():
        return
    cmd = '"%s" "%s" %%O %%A %%B %%P' % (Path(sys.executable).as_posix(), tool.as_posix())
    git("config", "merge.blogstate.name", "editor state merge (tools/state_merge.py)")
    git("config", "merge.blogstate.driver", cmd)
    log("merge driver %s: now %s" % ("was not installed" if not cur else "named files that are not on this computer (%s)" % cur[:160], cmd))


def counts():
    ahead, behind = out("rev-list", "--left-right", "--count", "%s...origin/%s" % (BRANCH, BRANCH)).split()
    return int(ahead), int(behind)


def remote_has_branch():
    return bool(git("ls-remote", "--heads", "origin", BRANCH, timeout=120).stdout.strip())


def fetch():
    git("fetch", "--quiet", "origin", "+refs/heads/%s:refs/remotes/origin/%s" % (BRANCH, BRANCH), timeout=300)


def drop_copies(aside):
    """the copies of a rebase that main did not move to (the next sync makes them again)"""
    for rec in aside:
        for side in ("laptop", "cloud"):
            if rec.get(side):
                try:
                    (conflicts_dir() / rec[side]).unlink()
                except OSError:
                    pass


def gitb(*args, cwd=None, timeout=180):
    """git's stdout as bytes (a file's text, byte for byte)"""
    r = subprocess.run(["git", *args], cwd=str(cwd or DRAFTS), capture_output=True, timeout=timeout, env=ENV,
                       creationflags=NOWIN)
    if r.returncode != 0:
        raise Problem("git %s failed (%d): %s" % (" ".join(args), r.returncode, r.stderr.decode("utf-8", "replace").strip()[-400:]))
    return r.stdout


def copy_name(path, side, stamp):
    """Upcoming/x/a.html -> Upcoming__x__a.laptop-<stamp>.html (the editor's <page>.<side>-<stamp>.html clash copies)"""
    stem, dot, ext = path.rpartition(".")
    if not dot or "/" in ext:
        stem, ext = path, ""
    flat = re.sub(r"[^A-Za-z0-9._-]+", "__", stem).strip("_") or "file"
    return "%s.%s-%s%s" % (flat, side, stamp, ("." + ext) if ext else "")


def set_aside(path, stamp, commit):
    """a file the rebase could not merge: GitHub's text resolves it (the deletion, when GitHub deleted it), and both texts
    are written to conflicts/. During a rebase, index stage 2 is GitHub's side (origin/main and the commits already
    replayed) and stage 3 the PC's commit being replayed."""
    stages = {}
    for rec in git("ls-files", "-u", "-z", "--", path, cwd=WT).stdout.split("\0"):
        if rec:
            meta, _, _p = rec.partition("\t")
            mode, sha, st = meta.split()
            stages[int(st)] = sha
    d = conflicts_dir()
    d.mkdir(parents=True, exist_ok=True)
    rec = {"path": path, "at": stamp, "commit": commit, "laptop": None, "cloud": None}
    for side, st in (("laptop", 3), ("cloud", 2)):
        if stages.get(st):
            name = copy_name(path, side, stamp)
            (d / name).write_bytes(gitb("cat-file", "--filters", "--path=" + path, stages[st], cwd=WT))
            rec[side] = name
    f = WT / path
    if stages.get(2):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(gitb("cat-file", "--filters", "--path=" + path, stages[2], cwd=WT))
        git("add", "--", path, cwd=WT)
    else:
        git("rm", "-q", "--force", "--", path, cwd=WT)
    try:
        rec["subject"] = out("log", "-1", "--format=%s", commit, cwd=WT)[:200]
    except Problem:
        pass
    return rec


# Files where GitHub's side always wins a clash, with no copy set aside and no alert (Kevin, 2026-12-21: "yes"). The to-do
# list is rebuilt from the rounds by whichever editor saves next (round counts, seen/done stamps), and both the Mac's editor
# and the cloud editor write it, so it clashed on most days: 4 of the 7 files set aside by 12-21 were this file, and none held
# anything to merge back. Only files whose content is DERIVED belong here, never a draft or a comment store.
GITHUB_WINS = {"_state/queue/kevin_todo.json"}


def take_github(path):
    """a GITHUB_WINS file in a stopped rebase: GitHub's text (index stage 2), or its deletion, resolves it"""
    sha = None
    for rec in git("ls-files", "-u", "-z", "--", path, cwd=WT).stdout.split("\0"):
        meta, _, _p = rec.partition("\t")
        if rec and meta.split()[2] == "2":
            sha = meta.split()[1]
    if sha:
        f = WT / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(gitb("cat-file", "--filters", "--path=" + path, sha, cwd=WT))
        git("add", "--", path, cwd=WT)
    else:
        git("rm", "-q", "--force", "--", path, cwd=WT)
    log("clash on %s: GitHub's side kept (rebuilt by the editor; nothing set aside)" % path)


def rebase_onto_remote(local):
    """main's own commits replayed onto origin/main in a throwaway worktree; returns (the new tip, the files set aside)"""
    if WT.exists():
        git("worktree", "remove", "--force", str(WT), check=False)
        shutil.rmtree(WT, ignore_errors=True)
    git("worktree", "prune")
    git("worktree", "add", "--detach", "--quiet", str(WT), local)
    aside = []
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    try:
        r = git(*IDENT, "rebase", "--quiet", "origin/" + BRANCH, cwd=WT, check=False, timeout=300)
        for _ in range(1000):
            if r.returncode == 0:
                break
            conflicted = [c for c in git("diff", "--name-only", "--diff-filter=U", "-z", cwd=WT, check=False).stdout.split("\0") if c]
            rebasing = any((Path(out("rev-parse", "--path-format=absolute", "--git-path", n, cwd=WT))).exists()
                           for n in ("rebase-merge", "rebase-apply"))
            if not conflicted or not rebasing:
                git("rebase", "--abort", cwd=WT, check=False)
                raise Problem("the rebase onto GitHub's Drafts stopped without a file to set aside (%s). Nothing was "
                              "changed; resolve by hand: cd Drafts; git pull --rebase origin main"
                              % (r.stderr or r.stdout).strip()[-300:])
            commit = git("rev-parse", "-q", "--verify", "REBASE_HEAD", cwd=WT, check=False).stdout.strip()
            for p in conflicted:
                if p in GITHUB_WINS:
                    take_github(p)
                else:
                    aside.append(set_aside(p, stamp, commit))
            if git("diff", "--cached", "--quiet", cwd=WT, check=False).returncode == 0:
                r = git(*IDENT, "rebase", "--skip", cwd=WT, check=False, timeout=300)          # nothing of it left
            else:
                r = git(*IDENT, "-c", "core.editor=true", "rebase", "--continue", cwd=WT, check=False, timeout=300)
        else:
            git("rebase", "--abort", cwd=WT, check=False)
            raise Problem("the rebase onto GitHub's Drafts did not finish. Nothing was changed")
        return out("rev-parse", "HEAD", cwd=WT), aside
    except BaseException:
        drop_copies(aside)
        raise
    finally:
        git("worktree", "remove", "--force", str(WT), check=False)
        shutil.rmtree(WT, ignore_errors=True)
        git("worktree", "prune", check=False)


def commit_editor_state():
    """BLOG_STATE=drafts (cloud editor v2 phase 2): the editor's stores live in Drafts/_state/ and change many times an
    hour, so each sync first commits them (tools/state_paths.py commit_state: only _state/, author getawayguide). With the
    default BLOG_STATE=tmp it does nothing. A failure here is logged and never stops the drafts sync."""
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import state_paths
        if not state_paths.drafts_mode():
            return None
        sha = state_paths.commit_state(DRAFTS)
        if sha:
            log("committed the editor state (_state/) as %s" % sha)
        return sha
    except Exception as e:
        log("editor state not committed: %s: %s" % (type(e).__name__, e))
        return None
    finally:
        try:
            sys.path.remove(str(ROOT / "tools"))
        except ValueError:
            pass


def mac_twins(names):
    """groups of tracked names that are the same file on a Mac (APFS ignores case and Unicode form: "T\u00fcrkiye" typed
    composed and decomposed, or "Istanbul.html" and "istanbul.html", are ONE file there), each group sorted"""
    import unicodedata
    groups = {}
    for n in names:
        if n:
            groups.setdefault(unicodedata.normalize("NFC", n).casefold(), []).append(n)
    return [sorted(g) for g in groups.values() if len(g) > 1]


def mac_twins_guard():
    """2026-12-18 (laptop stress test F7, S21): nothing refused two tracked names that are the same file on a Mac. Both reached
    GitHub, and on the Mac one file held both: git status never settled there. The push stops when it would ADD such a twin
    (a name origin does not have yet); a twin already on GitHub is logged, not blocked, so the sync keeps working while it is
    renamed by hand."""
    def tree(ref):
        r = git("ls-tree", "-r", "--name-only", "-z", ref, check=False)
        return set((r.stdout or "").split("\0")) - {""} if r.returncode == 0 else set()
    mine, theirs = tree(BRANCH), tree("origin/" + BRANCH)
    twins = mac_twins(mine)
    new = [g for g in twins if any(n not in theirs for n in g)]
    for g in twins:
        if g not in new:
            log("WARNING: GitHub's Drafts holds names that are the same file on a Mac: %s (rename one)" % ", ".join(ascii(n) for n in g))
    if new:
        raise Problem("not pushed: these names are the same file on a Mac (case or accents written two ways): %s. "
                      "Rename one with git mv so only one is tracked, commit, and the next sync pushes"
                      % "; ".join(" and ".join(ascii(n) for n in g) for g in new[:5]))


def sync(status_only=False):
    preflight()
    if not status_only:
        commit_editor_state()
    if not remote_has_branch():
        if status_only:
            log("origin has no %s yet" % BRANCH)
            return
        raise Problem("origin has no %s branch yet; the first push is done by hand%s" % (
            BRANCH, " (tools/drafts_remote_setup.ps1)" if sys.platform == "win32" else
            ": check the repo is private, then `git -C Drafts push -u origin main`"))
    fetch()
    ahead, behind = counts()
    log("main is %d ahead / %d behind origin/main" % (ahead, behind))
    if status_only:
        return
    if behind:
        local = out("rev-parse", BRANCH)
        if not ahead:
            r = git("merge", "--ff-only", "--quiet", "origin/" + BRANCH, check=False)
            if r.returncode != 0:
                raise Problem("GitHub has new Drafts commits that touch files with uncommitted edits on the PC, so they "
                              "were not brought in (nothing changed): " + (r.stderr or r.stdout).strip()[-400:])
            log("fast-forwarded main by %d commit(s) from GitHub" % behind)
        else:
            new, aside = rebase_onto_remote(local)
            if out("rev-parse", BRANCH) != local:
                drop_copies(aside)
                raise Skip("main moved while rebasing (someone committed); next run")
            # recovery drill 2026-12-18 (P5): the list is written BEFORE main moves. A sync killed between the two (the lid
            # closed) left the PC's text in conflicts/ with nothing listing it, and the next sync was clean: a dropped
            # change nobody was told about. Listed first, a kill leaves at worst an entry for a move that did not happen,
            # which the next sync makes again.
            before_pending = load_pending()
            if aside:
                save_pending(before_pending + aside)
            r = git("reset", "--keep", new, check=False)
            if r.returncode != 0:
                if aside:
                    save_pending(before_pending)
                drop_copies(aside)
                raise Problem("rebased%s, but GitHub's changes touch files with uncommitted edits on the PC, so "
                              "main was left as it was: %s" % (" (setting %d file(s) aside)" % len(aside) if aside else " cleanly",
                                                               (r.stderr or r.stdout).strip()[-400:]))
            prev = out("rev-parse", "HEAD@{1}")
            if prev != local:
                raise Problem("main moved during the sync; commit %s may need re-applying (git cherry-pick %s)" % (prev, prev))
            if aside:
                for rec in aside:
                    log("SET ASIDE %s: the PC's change clashed with GitHub's; GitHub's text kept in the file, the PC's in "
                        ".tmp/drafts_remote/conflicts/%s (commit %s %s)" % (rec["path"], rec.get("laptop") or "(deleted on the PC)",
                                                                             (rec.get("commit") or "")[:8], rec.get("subject", "")))
            log("rebased %d local commit(s) onto %d from GitHub (main %s -> %s)%s" % (
                ahead, behind, local[:8], new[:8], ("; %d file(s) set aside" % len(aside)) if aside else ""))
        ahead, behind = counts()
    if ahead:
        mac_twins_guard()
        r = git("push", "--quiet", "origin", "%s:refs/heads/%s" % (BRANCH, BRANCH), check=False, timeout=600)
        if r.returncode != 0:
            raise Problem("push refused or failed: " + (r.stderr or r.stdout).strip()[-600:])
        log("pushed %d commit(s)" % ahead)
    settle_alert()


def settled(which):
    """--settled PATH|all: Kevin (or an agent) merged a set-aside file's PC text back by hand; it leaves the list (its
    copies stay in conflicts/)"""
    pending = load_pending()
    import unicodedata
    nfc = lambda x: unicodedata.normalize("NFC", x or "")
    which = nfc((which or "").replace("\\", "/"))        # a Mac shell hands a typed or completed name over decomposed (NFD)
    keep = [] if which == "all" else [p for p in pending if nfc(p["path"]) != which]
    if len(keep) == len(pending):
        print("nothing set aside for %s (%d waiting: %s)" % (which, len(pending), ", ".join(p["path"] for p in pending) or "none"))
        return 1
    save_pending(keep)
    log("settled by hand: %s (%d still set aside)" % (which, len(keep)))
    settle_alert()
    return 0


def queue_bare_photos():
    """6. a draft that came home showing full-size originals (a photo placed in the cloud editor) gets the image
    pipeline queued on the photo server (tools/drafts_bare_photos.py; Tunis round 2, 2026-12-12). Best effort: it never
    fails the sync."""
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import drafts_bare_photos
        drafts_bare_photos.run(say=log)
    except Exception as e:                                  # noqa: BLE001
        log("bare photos: skipped (%s: %s)" % (type(e).__name__, e))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--install-hook", action="store_true")
    ap.add_argument("--settled", metavar="PATH|all", help="a set-aside file was merged back by hand: take it off the list")
    a = ap.parse_args()
    if a.install_hook:
        install_hook()
        return 0
    STATE.mkdir(parents=True, exist_ok=True)
    try:                                                    # one sync at a time (a stale lock is 30 min old)
        fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError:
        if time.time() - LOCK.stat().st_mtime < 1800:
            log("skip: another sync is running")
            return 0
        LOCK.unlink()
        return main()
    try:
        if a.settled:
            return settled(a.settled)
        sync(status_only=a.status)
        if a.status:
            for p in load_pending():
                log("set aside: %s (%s); the PC's text: .tmp/drafts_remote/conflicts/%s" % (p["path"], p.get("at"), p.get("laptop")))
        else:
            queue_bare_photos()
        return 0
    except Skip as e:
        log("skip: %s" % e)
        return 0
    except Problem as e:
        alert(str(e))
        return 2
    except Exception as e:                                  # timeouts, git missing, ...
        alert("%s: %s" % (type(e).__name__, e))
        return 3
    finally:
        try:
            LOCK.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())

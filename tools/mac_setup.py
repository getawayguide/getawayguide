#!/usr/bin/env python3
"""Phase M: set up the MacBook Air for the blog, as one checked list (2026-12-11).

    python3 tools/mac_setup.py                    check every step, change nothing (run it any time)
    python3 tools/mac_setup.py --apply            do the steps still to do, then check again
    python3 tools/mac_setup.py --apply --only git,venv      just those steps
    python3 tools/mac_setup.py --drive "/Volumes/<drive>/Projects"    the backup drive's Projects folder
                                                  (default: the first /Volumes/*/Projects with _offline_backup in it)

First run, from the drive itself (the copy is not on the Mac yet):
    python3 "/Volumes/<drive>/Projects/Travel Blog/tools/mac_setup.py" --apply --only copy
then from the Mac's copy:
    cd ~/Projects/"Travel Blog" && python3 tools/mac_setup.py --apply

Each step says ok, TODO or FAIL; --apply runs the TODO ones in order and stops at the first FAIL it cannot fix.
What it does, step by step (the drive's _offline_backup/RESTORE.md is the same list written out by hand):

  where     macOS, the repos in ~/Projects (not Documents/Desktop, where macOS asks before a background job reads)
  tools     git, gh, node/npx, Python 3.11+ and Chrome are installed (Homebrew; the setup page's step 2)
  copy      Travel Blog (with Drafts) and get apps from the drive to ~/Projects, .git and uncommitted work included
  albums    the album originals, without the videos, from the drive's Photo Library to ~/Backup
  git       core.autocrlf=input in the three repos (the XPS had true: the working files are CRLF; input reads
            them as the LF the repos hold, so `git status` is clean, and writes LF from now on)
  venv      ~/Projects/.venv: Homebrew's Python refuses `pip install` outside a virtual environment (PEP 668)
  packages  the drive's pip freeze (Windows-only lines dropped), or the list below if the drive has none
  browser   Playwright's Chromium (screenshots, render checks, the editor's tests)
  whisper   the dictation model faster-whisper-small.en (the drive leaves it out: it is downloaded again)
  launcher  "Editor Suite.command" executable, so a double-click starts the suite with the venv's Python
  shell     ~/.zshrc activates the venv, so `python` (no 3) works in Terminal, VS Code and Claude Code
  memory    Claude's memory: the drive's copy (named after the XPS path) into the Mac's folder; skills and agents
  secrets   the key files (.env and friends) from the drive's _secrets/ to their places; never overwritten, never shown
  journals  the Travel Journals folder into iCloud Drive (the Mac drops OneDrive; tools/paths.py reads iCloud first)
  drafts    the Drafts repo in step with its private GitHub copy (drafts_remote_sync.py --status) and its pre-push
            privacy hook in place and executable, before any job goes in. Since 2026-12-06 GitHub is the drafts' master:
            drafts and comment stores reach the cloud editor through that repo and blog_cloud_sync moves no files, so its
            --dry-run (against an index frozen at the switch) is no gate (2026-12-11: it reported 20 "changed" files that
            were all on GitHub)
  jobs      the background jobs (tools/install_jobs.py --install: launchd; drafts-remote-sync and the blog sync's own
            LaunchAgent included)
  home      a note: the XPS stays "home" for the sync until `python get apps/tools/blog_cloud_sync.py --claim` here

Not done here, on purpose: reformatting the backup drive to exFAT (copy everything off, verify, reformat in Disk
Utility, copy back, verify: Claude walks through it by hand), signing in (gh auth login, claude login, npx wrangler
login), and taking the sync lease (--claim) while the XPS is still the one doing the work.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths        # noqa: E402

LABEL = "io.getawayguide."
VIDEO_EXT = (".mov", ".mp4", ".m4v", ".3gp", ".avi", ".mts")
# import name -> pip name; what tools/ and get apps/tools import (2026-12-11), for a drive without a pip freeze
PACKAGES = {"PIL": "pillow", "pillow_heif": "pillow-heif", "flask": "flask", "playwright": "playwright",
            "numpy": "numpy", "cryptography": "cryptography", "cv2": "opencv-python", "soundfile": "soundfile",
            "av": "av", "boto3": "boto3", "truststore": "truststore", "scipy": "scipy", "certifi": "certifi",
            "spellchecker": "pyspellchecker", "faster_whisper": "faster-whisper", "spylls": "spylls", "pypdf": "pypdf",
            "tokenizers": "tokenizers"}
CORE = ("PIL", "pillow_heif", "flask", "playwright", "numpy", "faster_whisper", "cryptography", "cv2")
WIN_ONLY = re.compile(r"^(pywin|comtypes|pywinauto|win|wmi\b)", re.I)
ZSH_BEGIN, ZSH_END = "# >>> getawayguide venv (tools/mac_setup.py) >>>", "# <<< getawayguide venv <<<"
SECRET_SETS = (("Travel Blog", "Travel Blog"), ("get apps", "get apps"))


def find_drive(volumes=Path("/Volumes")):
    try:
        hits = sorted(p / "Projects" for p in volumes.iterdir() if (p / "Projects" / "_offline_backup").is_dir())
    except OSError:
        hits = []
    return hits[0] if hits else None


class Ctx:
    def __init__(self, home=None, drive=None, run=None, platform=None, log=print):
        self.home = Path(home) if home else Path.home()
        self.projects = self.home / "Projects"
        self.root = self.projects / "Travel Blog"
        self.getapps = self.projects / "get apps"
        self.venv = self.projects / ".venv"
        self.vpy = self.venv / "bin" / "python3"
        self.drive = Path(drive) if drive else find_drive()
        self.platform = platform or sys.platform
        self._run = run or (lambda argv, **kw: subprocess.run(argv, capture_output=True, text=True, **kw))
        self.log = log
        self.sync_clean = None

    def run(self, argv, **kw):
        return self._run([str(a) for a in argv], **kw)

    def need_drive(self, what):
        if not self.drive or not self.drive.is_dir():
            raise Fail("the backup drive is not mounted (or pass --drive): needed for " + what)
        return self.drive


class Fail(Exception):
    pass


def copy_missing(src, dst):
    """copy every file under src that dst lacks; never overwrite. Returns the number copied."""
    n = 0
    for p in sorted(src.rglob("*")):
        if p.is_file():
            t = dst / p.relative_to(src)
            if not t.exists():
                t.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, t)
                n += 1
    return n


# ------------------------------------------------------------------------------------------------------- the steps
def s_where(c):
    if c.platform != "darwin":
        raise Fail("this is not a Mac (%s): the list is for the MacBook Air" % c.platform)
    bad = [d for d in ("Documents", "Desktop", "Library") if c.projects.is_relative_to(c.home / d)]
    if bad:
        raise Fail("~/Projects must not be inside ~/%s" % bad[0])
    return True, "the repos go in %s" % c.projects


def s_tools(c):
    need = [n for n in ("git", "gh", "node", "npx") if not shutil.which(n)]
    if sys.version_info < (3, 11):
        need.append("python (3.11+; this is %d.%d)" % sys.version_info[:2])
    if not Path("/Applications/Google Chrome.app").exists() and c.platform == "darwin":
        need.append("google-chrome")
    if need:
        raise Fail("install first (setup page, step 2): " + ", ".join(need))
    return True, "git, gh, node, Python %d.%d, Chrome" % sys.version_info[:2]


def s_copy(c, fix=False):
    have = [(c.root / ".git").is_dir(), (c.root / "Drafts" / ".git").is_dir(), (c.getapps / ".git").is_dir()]
    if all(have):
        return True, "Travel Blog, Drafts and get apps are in ~/Projects"
    if not fix:
        return False, "copy the repos from the drive"
    d = c.need_drive("the repos")
    c.projects.mkdir(parents=True, exist_ok=True)
    for name in ("Travel Blog", "get apps"):
        if not (d / name / ".git").is_dir():
            raise Fail("the drive has no %s/.git" % name)
        c.log("  copying %s (this is the long one) ..." % name)
        r = c.run(["rsync", "-a", "%s/" % (d / name), "%s/" % (c.projects / name)])
        if r.returncode:
            raise Fail("rsync %s: %s" % (name, (r.stderr or "")[-300:]))
    return None, "copied"


def s_albums(c, fix=False):
    b = paths.BACKUP if c.home == Path.home() else c.home / "Backup"
    if b.is_dir() and any(p.is_dir() and not p.name.startswith("_") for p in b.iterdir()):
        return True, "albums in %s" % b
    if not fix:
        return False, "copy the albums (no videos) to %s" % b
    d = c.need_drive("the albums")
    src = d / "Photo Library"
    if not src.is_dir():
        raise Fail("the drive has no Photo Library")
    ex = []
    for e in VIDEO_EXT:
        ex += ["--exclude", "*" + e, "--exclude", "*" + e.upper()]
    r = c.run(["rsync", "-a", *ex, "%s/" % src, "%s/" % b])
    if r.returncode:
        raise Fail("rsync albums: %s" % (r.stderr or "")[-300:])
    return None, "copied"


def _repos(c):
    return [c.root, c.root / "Drafts", c.getapps]


def s_git(c, fix=False):
    off = []
    for r in _repos(c):
        v = c.run(["git", "-C", r, "config", "--local", "core.autocrlf"])
        if (v.stdout or "").strip() != "input":
            off.append(r)
    if not off:
        return True, "core.autocrlf=input in all three"
    if not fix:
        return False, "core.autocrlf is not input in " + ", ".join(r.name for r in off)
    for r in off:
        if c.run(["git", "-C", r, "config", "--local", "core.autocrlf", "input"]).returncode:
            raise Fail("git config failed in %s" % r)
    return None, "set"


def s_venv(c, fix=False):
    if c.vpy.exists():
        return True, str(c.venv)
    if not fix:
        return False, "make %s" % c.venv
    r = c.run([sys.executable, "-m", "venv", c.venv])
    if r.returncode:
        raise Fail("venv: %s" % (r.stderr or "")[-300:])
    return None, "made"


def _freeze_lines(c):
    f = c.drive / "_offline_backup" / "environment" / "pip-freeze.txt" if c.drive else None
    if not f or not f.is_file():
        return None
    return [ln for ln in f.read_text(encoding="utf-8", errors="replace").splitlines()
            if ln.strip() and not ln.startswith("#") and not WIN_ONLY.match(ln) and " @ " not in ln]


def s_packages(c, fix=False):
    if not c.vpy.exists():
        return False, "after venv"
    r = c.run([c.vpy, "-c", "import " + ", ".join(CORE)])
    if r.returncode == 0:
        return True, "the tools' packages import"
    if not fix:
        return False, "pip install (missing: %s)" % ((r.stderr or "").strip().splitlines() or ["?"])[-1][:120]
    pip = [c.vpy, "-m", "pip", "install", "--disable-pip-version-check"]
    c.run(pip + ["--upgrade", "pip"])
    lines = _freeze_lines(c)
    how = []
    if lines:
        req = c.venv / "requirements-mac.txt"
        req.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if c.run(pip + ["-r", req]).returncode == 0:
            how.append("the drive's %d packages" % len(lines))
        else:
            # pins from the XPS's Python can be missing for this one: the same names, newest versions
            names = sorted({re.split(r"[=<>~!]", ln)[0].strip() for ln in lines})
            if c.run(pip + names).returncode == 0:
                how.append("%d packages unpinned (a pin had no Mac build)" % len(names))
        if how and c.run([c.vpy, "-c", "import " + ", ".join(CORE)]).returncode == 0:
            return None, "installed " + how[0]
    # no freeze on the drive, or it lacked something the tools import: the tools' own list on top
    r = c.run(pip + sorted(set(PACKAGES.values())))
    if r.returncode:
        raise Fail("pip install: %s" % (r.stderr or r.stdout or "")[-400:])
    return None, "installed " + " + ".join(how + ["the tools' list"])


def s_browser(c, fix=False):
    if not c.vpy.exists():
        return False, "after venv"
    probe = ("from playwright.sync_api import sync_playwright\nimport os\np=sync_playwright().start()\n"
             "x=p.chromium.executable_path\np.stop()\nprint(x if os.path.exists(x) else '')")
    r = c.run([c.vpy, "-c", probe])
    if r.returncode == 0 and (r.stdout or "").strip():
        return True, "Playwright's Chromium is there"
    if not fix:
        return False, "playwright install chromium"
    if c.run([c.vpy, "-m", "playwright", "install", "chromium"]).returncode:
        raise Fail("playwright install chromium failed")
    return None, "installed"


def whisper_dir(c):
    return c.root / ".tmp" / "photo_editor" / "models" / "faster-whisper-small.en"


def s_whisper(c, fix=False):
    w = whisper_dir(c)
    if (w / "model.bin").is_file():
        return True, "dictation model present"
    if not fix:
        return False, "download faster-whisper-small.en"
    if not c.vpy.exists():
        raise Fail("needs the venv first")
    r = c.run([c.vpy, "-c", "import sys, faster_whisper; faster_whisper.download_model('small.en', output_dir=sys.argv[1])",
               w])
    if r.returncode:
        raise Fail("model download: %s" % (r.stderr or "")[-300:])
    return None, "downloaded"


def s_launcher(c, fix=False):
    f = c.root / "Editor Suite.command"
    if not f.is_file():
        raise Fail("Editor Suite.command is missing from the repo")
    if os.access(f, os.X_OK):
        return True, "double-click Editor Suite.command"
    if not fix:
        return False, "make it executable"
    os.chmod(f, f.stat().st_mode | 0o111)
    return None, "chmod +x"


def zsh_block(c):
    act = "$HOME/" + str(c.venv.relative_to(c.home)).replace(os.sep, "/") + "/bin/activate"
    return "\n".join([ZSH_BEGIN, '[ -f "%s" ] && source "%s"' % (act, act), ZSH_END])


def s_shell(c, fix=False):
    z = c.home / ".zshrc"
    txt = z.read_text(encoding="utf-8") if z.is_file() else ""
    if ZSH_BEGIN in txt:
        return True, "~/.zshrc activates the venv"
    if not fix:
        return False, "add the venv to ~/.zshrc"
    with open(z, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(("\n" if txt and not txt.endswith("\n") else "") + zsh_block(c) + "\n")
    return None, "added (open a new terminal)"


def mem_dirs(c):
    mac = c.home / ".claude" / "projects" / paths.claude_project_slug(c.root) / "memory"
    src = None
    if c.drive:
        base = c.drive / "Claude" / "projects"
        if base.is_dir():
            hits = sorted(p / "memory" for p in base.iterdir()
                          if p.name.lower().endswith("-projects-travel-blog") and (p / "memory" / "MEMORY.md").is_file())
            src = hits[0] if hits else None
    return mac, src


def s_memory(c, fix=False):
    mac, src = mem_dirs(c)
    if (mac / "MEMORY.md").is_file():
        return True, "memory at %s" % mac
    if not fix:
        return False, "copy Claude's memory to %s" % mac
    if not src:
        raise Fail("the drive has no Claude/projects/*-Projects-Travel-Blog/memory")
    n = copy_missing(src, mac)
    user = c.drive / "Claude" / "user"
    m = 0
    for sub in ("skills", "agents"):
        if (user / sub).is_dir():
            m += copy_missing(user / sub, c.home / ".claude" / sub)
    return None, "copied %d memory files, %d skill/agent files (settings.json left for review: it has Windows paths)" % (n, m)


def secret_pairs(c):
    out = []
    if c.drive and (c.drive / "_secrets").is_dir():
        for set_name, folder in SECRET_SETS:
            base = c.drive / "_secrets" / set_name
            if base.is_dir():
                for p in sorted(base.rglob("*")):
                    if p.is_file():
                        out.append((p, c.projects / folder / p.relative_to(base)))
    return out


def s_secrets(c, fix=False):
    pairs = secret_pairs(c)
    if not pairs:
        have = [(c.root / ".env").is_file(), (c.getapps / ".env").is_file()]
        if all(have):
            return True, "both .env files present"
        if fix:
            raise Fail("the drive's _secrets/ is needed for the key files")
        return False, "the key files are not here and the drive is not mounted"
    missing = [(s, d) for s, d in pairs if not d.exists()]
    if not missing:
        return True, "%d key files in place" % len(pairs)
    if not fix:
        return False, "%d key files to put back" % len(missing)
    for s, d in missing:
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(s, d)
        os.chmod(d, 0o600)
    return None, "put back %d key files (%s)" % (len(missing), ", ".join(str(d.relative_to(c.projects)) for _, d in missing))


def icloud(c):
    return paths.ICLOUD if c.home == Path.home() else c.home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"


def s_journals(c, fix=False):
    ic = icloud(c)
    dst = ic / "Travel Journals"
    if (dst / "Travel Journals.html").is_file():
        return True, "journals in iCloud Drive"
    if not ic.is_dir():
        raise Fail("iCloud Drive is off: System Settings > Apple Account > iCloud > iCloud Drive")
    if not fix:
        return False, "copy the journals into iCloud Drive"
    src = c.need_drive("the journals") / "Travel Journals"
    if not (src / "Travel Journals.html").is_file():
        raise Fail("the drive has no Travel Journals/Travel Journals.html")
    return None, "copied %d files" % copy_missing(src, dst)


HOOK_MARK = "Drafts pre-push guard"      # tools/drafts_remote_sync.py HOOK_MARK
STATUS_RE = re.compile(r"main is (\d+) ahead / (\d+) behind")


def hook_ok(c):
    h = c.root / "Drafts" / ".git" / "hooks" / "pre-push"
    try:
        return h.is_file() and HOOK_MARK in h.read_text(encoding="utf-8", errors="replace") and os.access(h, os.X_OK)
    except OSError:
        return False


def s_drafts(c, fix=False):
    if not c.vpy.exists():
        return False, "after venv"
    if not hook_ok(c):
        if not fix:
            c.sync_clean = False
            return False, "the Drafts repo's pre-push privacy hook is missing or not executable"
        r = c.run([c.vpy, c.root / "tools" / "drafts_remote_sync.py", "--install-hook"], cwd=str(c.root))
        if r.returncode or not hook_ok(c):
            raise Fail("could not install the Drafts pre-push hook: %s" % (r.stderr or r.stdout or "")[-300:])
    r = c.run([c.vpy, c.root / "tools" / "drafts_remote_sync.py", "--status"], cwd=str(c.root))
    m = STATUS_RE.search(r.stdout or "")
    if r.returncode or not m:
        c.sync_clean = False
        raise Fail("the Drafts repo's check against GitHub failed (signed in? `gh auth login`): %s"
                   % ((r.stderr or r.stdout or "").strip()[-300:]))
    ahead, behind = map(int, m.groups())
    c.sync_clean = True
    return True, "Drafts is %d ahead / %d behind GitHub (the drafts job brings it level every 5 minutes)" % (ahead, behind)


def mac_jobs(c):
    import json
    for p in (c.root / "tools" / "jobs.json", c.root / "Drafts" / "cloud" / "tools" / "jobs.json"):
        if p.is_file():
            jobs = json.loads(p.read_text(encoding="utf-8"))["jobs"]
            return [j for j in jobs if "macos" in j.get("os", []) and j.get("status") != "expired"]
    return []


def s_jobs(c, fix=False):
    agents = c.home / "Library" / "LaunchAgents"
    want = []
    for j in mac_jobs(c):
        want.append(LABEL + ("blogsync" if (j.get("installer") or {}).get("macos") else j["name"]) + ".plist")
    missing = [w for w in want if not (agents / w).is_file()]
    if want and not missing:
        return True, "%d LaunchAgents" % len(want)
    if not want:
        raise Fail("no jobs.json found (it lives in Drafts/cloud/tools)")
    if not fix:
        return False, "install " + ", ".join(missing)
    if c.sync_clean is not True:
        raise Fail("the drafts step must pass first")
    r = c.run([c.vpy, c.root / "tools" / "install_jobs.py", "--install"], cwd=str(c.root))
    if r.returncode:
        raise Fail("install_jobs: %s" % (r.stderr or r.stdout or "")[-300:])
    return None, (r.stdout or "").strip().replace("\n", "; ")[:300]


def s_home(c, fix=False):
    return True, ("the XPS stays home for the cloud sync; when the Mac takes over: "
                  "python get\\ apps/tools/blog_cloud_sync.py --claim (from ~/Projects)")


STEPS = [("where", s_where), ("tools", s_tools), ("copy", s_copy), ("albums", s_albums), ("git", s_git),
         ("venv", s_venv), ("packages", s_packages), ("browser", s_browser), ("whisper", s_whisper),
         ("launcher", s_launcher), ("shell", s_shell), ("memory", s_memory), ("secrets", s_secrets),
         ("journals", s_journals), ("drafts", s_drafts), ("jobs", s_jobs), ("home", s_home)]
CHECK_ONLY = {"where", "tools", "home"}


def run_steps(c, apply=False, only=None):
    """[(name, 'ok'|'TODO'|'FAIL', message)]"""
    out = []
    for name, fn in STEPS:
        if only and name not in only:
            continue
        try:
            done, msg = fn(c) if name in CHECK_ONLY else fn(c, False)
            if not done and apply and name not in CHECK_ONLY:
                _, how = fn(c, True)
                done, msg = fn(c, False)
                msg = how + "; " + msg
            st = "ok" if done else "TODO"
        except Fail as e:
            st, msg = "FAIL", str(e)
        out.append((name, st, msg))
        c.log("%-4s %-9s %s" % (st, name, msg))
        if st == "FAIL" and apply and name in ("where", "copy", "venv"):
            c.log("     stopping: the steps after %s need it" % name)
            break
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="do the steps still to do")
    ap.add_argument("--only", default="", help="comma-separated step names")
    ap.add_argument("--drive", help="the backup drive's Projects folder")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    only = [s for s in a.only.split(",") if s]
    bad = [s for s in only if s not in dict(STEPS)]
    if bad:
        ap.error("unknown step(s): %s (steps: %s)" % (", ".join(bad), ", ".join(n for n, _ in STEPS)))
    c = Ctx(drive=a.drive)
    print("drive: %s" % (c.drive or "not mounted"))
    res = run_steps(c, a.apply, only)
    left = [n for n, st, _ in res if st != "ok"]
    print("\nall done" if not left else "\nstill to do: " + ", ".join(left) + ("" if a.apply else "  (run with --apply)"))
    return 0 if not left else 1


if __name__ == "__main__":
    sys.exit(main())

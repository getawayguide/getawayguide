"""Tests for tools/mac_setup.py (phase M, 2026-12-11). Nothing here touches the network, a real drive or ~/.

    python tools/test_mac_setup.py

In plain words: a pretend Mac home folder and a pretend backup drive are built in a temp folder; the commands the
setup would run (rsync, pip, the sync's dry run, install_jobs) are recorded instead of run, except git, which runs for
real on three throwaway repos. It checks that:
  * a plain check changes nothing at all (no file written, no command that changes anything);
  * each --apply step does its one job: the right rsync, autocrlf=input, the venv, pip without the Windows-only
    packages, the dictation model into the editor's folder, the ~/.zshrc block once, Claude's memory into the folder
    named after the Mac path, the key files put back without overwriting one or printing its contents, the
    journals into iCloud Drive;
  * the jobs go in only after the Drafts repo checks out against GitHub, with its privacy hook in place (since the
    2026-12-06 switch to GitHub as the drafts' master the cloud sync's dry run is never consulted).
"""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
import mac_setup as ms  # noqa: E402

FAILS = []
SECRET = "sk-test-DO-NOT-PRINT-7731"


def ok(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(detail)[:400]))
    if not cond:
        FAILS.append(name)


def git(*a, cwd=None):
    return subprocess.run(["git", *map(str, a)], capture_output=True, text=True, cwd=cwd)


class World:
    """a pretend Mac: home/, drive/Projects/ (the backup), a recording runner"""

    def __init__(self, td, repos=True, status_out="2026-12-11 18:14:44  main is 0 ahead / 3 behind origin/main",
                 status_code=0, import_ok=False, pin_ok=True, hook=True):
        self.td = Path(td)
        self.home = self.td / "home"
        self.drive = self.td / "drive" / "Projects"
        self.calls = []
        self.status_out, self.status_code, self.import_ok, self.pin_ok, self.hook = status_out, status_code, import_ok, pin_ok, hook
        self.home.mkdir()
        d = self.drive
        (d / "_offline_backup" / "environment").mkdir(parents=True)
        (d / "_offline_backup" / "environment" / "pip-freeze.txt").write_text(
            "pillow==12.0.0\npywin32==311\ncomtypes==1.4\nflask==3.1.0\nfoo @ file:///C:/x\n", encoding="utf-8")
        for name in ("Travel Blog", "get apps"):
            (d / name / ".git").mkdir(parents=True)
        (d / "Travel Blog" / "Drafts" / ".git").mkdir(parents=True)
        (d / "Photo Library" / "Armenia").mkdir(parents=True)
        (d / "_secrets" / "Travel Blog").mkdir(parents=True)
        (d / "_secrets" / "Travel Blog" / ".env").write_text("A=" + SECRET + "\n")
        (d / "_secrets" / "get apps").mkdir(parents=True)
        (d / "_secrets" / "get apps" / ".env").write_text("B=" + SECRET + "\n")
        mem = d / "Claude" / "projects" / "c--Users-kevin-Projects-Travel-Blog" / "memory"
        mem.mkdir(parents=True)
        (mem / "MEMORY.md").write_text("# Memory Index\n", encoding="utf-8")
        (mem / "user_writing_style.md").write_text("x", encoding="utf-8")
        (d / "Claude" / "user" / "skills" / "publish-country").mkdir(parents=True)
        (d / "Claude" / "user" / "skills" / "publish-country" / "SKILL.md").write_text("s", encoding="utf-8")
        (d / "Claude" / "user" / "settings.json").write_text("{}", encoding="utf-8")
        (d / "Travel Journals").mkdir()
        (d / "Travel Journals" / "Travel Journals.html").write_text("<p>j</p>", encoding="utf-8")
        (d / "Travel Journals" / "Travel Journals.docx").write_bytes(b"w")
        if repos:
            self.make_repos()

    def make_repos(self):
        p = self.home / "Projects"
        for r in (p / "Travel Blog", p / "Travel Blog" / "Drafts", p / "get apps"):
            r.mkdir(parents=True, exist_ok=True)
            git("init", "-q", r)
            git("-C", r, "config", "--local", "core.autocrlf", "true")
        (p / "Travel Blog" / "Editor Suite.command").write_text("#!/bin/sh\n", encoding="utf-8")
        if self.hook:
            self.write_hook()
        (p / "Travel Blog" / "tools").mkdir(exist_ok=True)
        (p / "Travel Blog" / "tools" / "jobs.json").write_text(
            '{"jobs": [{"name": "blog-cloud-sync", "os": ["windows", "macos"], "installer": {"macos": ["x"]}},'
            ' {"name": "drafts-backup", "os": ["macos", "linux"]}, {"name": "away-keeper", "os": ["windows"]},'
            ' {"name": "old", "os": ["macos"], "status": "expired"}]}', encoding="utf-8")

    def write_hook(self):
        h = self.home / "Projects" / "Travel Blog" / "Drafts" / ".git" / "hooks" / "pre-push"
        h.parent.mkdir(parents=True, exist_ok=True)
        h.write_text("#!/bin/sh\n# Drafts pre-push guard\n", encoding="utf-8")
        h.chmod(0o755)   # the real --install-hook makes it executable, and hook_ok checks that

    def run(self, argv, **kw):
        self.calls.append(argv)
        if argv[0] == "git":
            return subprocess.run(argv, capture_output=True, text=True)
        if argv[0] == "rsync":
            src, dst = Path(argv[-2]), Path(argv[-1])
            for f in src.rglob("*"):
                if f.is_dir():
                    (dst / f.relative_to(src)).mkdir(parents=True, exist_ok=True)
            dst.mkdir(parents=True, exist_ok=True)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if len(argv) > 2 and argv[1:3] == ["-m", "venv"]:
            vpy = Path(argv[3]) / "bin" / "python3"
            vpy.parent.mkdir(parents=True)
            vpy.write_text("")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1:2] == ["-c"] and "download_model" in argv[2]:
            (Path(argv[-1])).mkdir(parents=True, exist_ok=True)
            (Path(argv[-1]) / "model.bin").write_bytes(b"m")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1:2] == ["-c"] and argv[2].startswith("import "):
            # the drive's freeze here has no opencv: only the tools' own list brings every import
            good = self.import_ok or any("opencv-python" in a for a in self.calls)
            return subprocess.CompletedProcess(argv, 0 if good else 1, "",
                                               "" if good else "ModuleNotFoundError: No module named 'cv2'")
        if "pip" in argv and "-r" in argv:
            return subprocess.CompletedProcess(argv, 0 if self.pin_ok else 1, "", "")
        if any(a.endswith("drafts_remote_sync.py") for a in argv) and "--install-hook" in argv:
            self.write_hook()
            return subprocess.CompletedProcess(argv, 0, "installed", "")
        if any(a.endswith("drafts_remote_sync.py") for a in argv) and "--status" in argv:
            return subprocess.CompletedProcess(argv, self.status_code, self.status_out + "\n", "")
        if any(a.endswith("blog_cloud_sync.py") for a in argv):
            raise AssertionError("the cloud sync's dry run is no gate under the git master")
        if any(a.endswith("install_jobs.py") for a in argv):
            agents = self.home / "Library" / "LaunchAgents"
            agents.mkdir(parents=True, exist_ok=True)
            for n in ("blogsync", "drafts-backup"):
                (agents / ("io.getawayguide.%s.plist" % n)).write_text("p")
            return subprocess.CompletedProcess(argv, 0, "installed", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def ctx(self, platform="darwin"):
        self.out = io.StringIO()
        return ms.Ctx(home=self.home, drive=self.drive, run=self.run, platform=platform,
                      log=lambda s: self.out.write(s + "\n"))


def tree(p):
    return sorted((str(f.relative_to(p)), f.stat().st_size) for f in p.rglob("*") if ".git" not in f.parts)


def steps(res):
    return {n: (st, msg) for n, st, msg in res}


WRITES = ("rsync", "install", "venv", "download_model")

# ---------------------------------------------------------------------------------------- a check changes nothing
with tempfile.TemporaryDirectory() as td:
    w = World(td)
    before = tree(Path(td))
    c = w.ctx()
    res = steps(ms.run_steps(c, apply=False, only=[n for n, _ in ms.STEPS if n != "tools"]))
    after = tree(Path(td))
    ok("check: no file written or changed anywhere", before == after, set(after) ^ set(before))
    ran = [" ".join(a) for a in w.calls]
    ok("check: no command that changes anything", not [r for r in ran if any(x in r for x in WRITES)
                                                       or (" config " in r and r.rstrip().endswith("input"))], ran)
    ok("check: the to-do steps say TODO, not ok", all(res[n][0] == "TODO" for n in ("git", "venv", "shell", "memory",
                                                                                     "secrets")), res)
    ok("check: no key value printed", SECRET not in w.out.getvalue())

# ---------------------------------------------------------------------------------------- where
with tempfile.TemporaryDirectory() as td:
    w = World(td, repos=False)
    res = steps(ms.run_steps(w.ctx(platform="win32"), apply=True, only=["where", "copy"]))
    ok("where: not a Mac is a FAIL and --apply stops there", res["where"][0] == "FAIL" and "copy" not in res, res)

# ---------------------------------------------------------------------------------------- copy + albums
with tempfile.TemporaryDirectory() as td:
    w = World(td, repos=False)
    c = w.ctx()
    res = steps(ms.run_steps(c, apply=True, only=["copy", "albums"]))
    rs = [a for a in w.calls if a[0] == "rsync"]
    want = [str(w.drive / "Travel Blog") + "/", str(w.home / "Projects" / "Travel Blog") + "/"]
    ok("copy: rsync -a the drive's Travel Blog/ into ~/Projects/Travel Blog/", rs and rs[0][:2] == ["rsync", "-a"]
       and rs[0][-2:] == want, rs)
    ok("copy: and get apps", any(a[-1] == str(w.home / "Projects" / "get apps") + "/" for a in rs), rs)
    ok("copy: ok after", res["copy"][0] == "ok", res)
    alb = [a for a in rs if a[-1] == str(w.home / "Backup") + "/"]
    ok("albums: Photo Library to ~/Backup, videos left out (both cases)",
       alb and all(x in alb[0] for x in ("*.mov", "*.MOV", "*.mp4", "*.MP4")) and res["albums"][0] == "ok", (alb, res))

# ---------------------------------------------------------------------------------------- the rest, applied
with tempfile.TemporaryDirectory() as td:
    w = World(td)
    proj = w.home / "Projects"
    (proj / "Travel Blog" / ".env").write_text("KEEP=mine\n")          # already there: never overwritten
    (w.home / ".zshrc").write_text("export X=1")                        # no newline at the end
    ic = w.home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    ic.mkdir(parents=True)
    c = w.ctx()
    res = steps(ms.run_steps(c, apply=True, only=["git", "venv", "packages", "whisper", "launcher", "shell", "memory",
                                                    "secrets", "journals", "drafts", "jobs"]))
    for r in (proj / "Travel Blog", proj / "Travel Blog" / "Drafts", proj / "get apps"):
        v = git("-C", r, "config", "--local", "core.autocrlf").stdout.strip()
        ok("git: autocrlf=input in %s" % r.name, v == "input", v)
    ok("venv: ~/Projects/.venv made with this Python", any(a[1:3] == ["-m", "venv"] and a[3] == str(proj / ".venv")
                                                           for a in w.calls), w.calls)
    req = proj / ".venv" / "requirements-mac.txt"
    txt = req.read_text(encoding="utf-8") if req.is_file() else ""
    ok("packages: the drive's freeze without pywin32/comtypes or file URLs", "pillow==12.0.0" in txt and "flask==3.1.0"
       in txt and "pywin32" not in txt and "comtypes" not in txt and " @ " not in txt, txt)
    ok("packages: a freeze missing an import gets the tools' list on top", any("opencv-python" in a for a in w.calls)
       and res["packages"][0] == "ok", res["packages"])
    ok("packages: installed into the venv's pip", any(a[0] == str(proj / ".venv" / "bin" / "python3") and "-r" in a
                                                      for a in w.calls))
    wd = [a for a in w.calls if any("download_model('small.en'" in x for x in a)]
    ok("whisper: small.en into the editor's models folder", wd and wd[0][-1] == str(
        proj / "Travel Blog" / ".tmp" / "photo_editor" / "models" / "faster-whisper-small.en"), wd)
    z = (w.home / ".zshrc").read_text(encoding="utf-8")
    ok("shell: block added after a line without a newline", z.startswith("export X=1\n" + ms.ZSH_BEGIN) and
       '$HOME/Projects/.venv/bin/activate' in z, z)
    ms.run_steps(w.ctx(), apply=True, only=["shell"])
    ok("shell: a second run adds nothing", (w.home / ".zshrc").read_text(encoding="utf-8").count(ms.ZSH_BEGIN) == 1)
    mem = w.home / ".claude" / "projects" / ms.paths.claude_project_slug(proj / "Travel Blog") / "memory"
    ok("memory: copied into the folder named after this machine's path", (mem / "MEMORY.md").is_file() and
       (mem / "user_writing_style.md").is_file(), res["memory"])
    ok("memory: skills copied, settings.json left alone", (w.home / ".claude" / "skills" / "publish-country" / "SKILL.md")
       .is_file() and not (w.home / ".claude" / "settings.json").exists())
    ok("secrets: an existing .env is never overwritten", (proj / "Travel Blog" / ".env").read_text() == "KEEP=mine\n")
    ok("secrets: a missing one is put back", (proj / "get apps" / ".env").read_text() == "B=" + SECRET + "\n")
    ok("secrets: no key value printed", SECRET not in w.out.getvalue(), w.out.getvalue()[-300:])
    ok("journals: into iCloud Drive/Travel Journals, Word file too",
       (ic / "Travel Journals" / "Travel Journals.html").is_file() and (ic / "Travel Journals" / "Travel Journals.docx").is_file())
    ok("drafts: the Drafts repo's --status against GitHub is the gate (behind is fine)",
       res["drafts"][0] == "ok" and "3 behind" in res["drafts"][1], res["drafts"])
    ok("drafts: the cloud sync's dry run is never run", not any(any(x.endswith("blog_cloud_sync.py") for x in a) for a in w.calls))
    ij = [a for a in w.calls if any(x.endswith("install_jobs.py") for x in a)]
    ok("jobs: install_jobs --install with the venv's Python", ij and ij[0][0] == str(proj / ".venv" / "bin" / "python3")
       and ij[0][-1] == "--install" and res["jobs"][0] == "ok", (ij, res["jobs"]))
    bad = [n for n, (st, _) in res.items() if st != "ok"]
    ok("every applied step ends ok", not bad, {n: res[n] for n in bad})

# ---------------------------------------------------------------------------------------- jobs wait for the drafts check
with tempfile.TemporaryDirectory() as td:
    w = World(td, status_out="fatal: could not read Username for 'https://github.com'", status_code=1, import_ok=True)
    (w.home / "Projects" / ".venv" / "bin").mkdir(parents=True)
    (w.home / "Projects" / ".venv" / "bin" / "python3").write_text("")
    res = steps(ms.run_steps(w.ctx(), apply=True, only=["drafts", "jobs"]))
    ok("drafts: a failed check against GitHub is a FAIL that says to sign in", res["drafts"][0] == "FAIL" and
       "gh auth login" in res["drafts"][1], res)
    ok("jobs: refused while the drafts check fails, install_jobs never ran",
       res["jobs"][0] == "FAIL" and not any(any(x.endswith("install_jobs.py") for x in a) for a in w.calls), res)

# ---------------------------------------------------------------------------------------- the privacy hook
with tempfile.TemporaryDirectory() as td:
    w = World(td, hook=False, import_ok=True)
    (w.home / "Projects" / ".venv" / "bin").mkdir(parents=True)
    (w.home / "Projects" / ".venv" / "bin" / "python3").write_text("")
    chk = steps(ms.run_steps(w.ctx(), apply=False, only=["drafts"]))
    ok("drafts: a missing pre-push privacy hook is a TODO in a check", chk["drafts"][0] == "TODO" and "hook" in chk["drafts"][1], chk)
    res = steps(ms.run_steps(w.ctx(), apply=True, only=["drafts"]))
    ok("drafts: --apply installs it with drafts_remote_sync.py --install-hook, then checks GitHub",
       any("--install-hook" in a for a in w.calls) and res["drafts"][0] == "ok", res)

# ---------------------------------------------------------------------------------------- pip pins without a Mac build
with tempfile.TemporaryDirectory() as td:
    w = World(td, pin_ok=False)
    (w.home / "Projects" / ".venv" / "bin").mkdir(parents=True)
    (w.home / "Projects" / ".venv" / "bin" / "python3").write_text("")
    ms.run_steps(w.ctx(), apply=True, only=["packages"])
    un = [a for a in w.calls if "pip" in a and "install" in a and "-r" not in a and "--upgrade" not in a]
    ok("packages: a failed pinned install retries the same names unpinned",
       un and "pillow" in un[0] and "flask" in un[0] and not any("==" in x for x in un[0]), un)

# ---------------------------------------------------------------------------------------- journals need iCloud Drive
with tempfile.TemporaryDirectory() as td:
    w = World(td)
    res = steps(ms.run_steps(w.ctx(), apply=True, only=["journals"]))
    ok("journals: iCloud Drive off is a FAIL that says where to turn it on",
       res["journals"][0] == "FAIL" and "iCloud Drive" in res["journals"][1], res)

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)

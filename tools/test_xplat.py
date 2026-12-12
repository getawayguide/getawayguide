"""Tests for the cross-platform layer (tools/xplat.py, tools/paths.py, tools/install_jobs.py) and the tools ported
to it (Blog Cloud Plan, 2026-11-30). Nothing here touches the network, a server, a browser or a real photo.

    python tools/test_xplat.py

What it checks, in plain words:
  * On Windows, every helper hands back EXACTLY what the tools used before (the same window flags, the same
    folders), so the XPS behaves as it always did.
  * Pretending to be a Mac and a Linux box (sys.platform swapped, the system calls caught before they run), each
    helper picks that OS's way: `open` / xdg-open instead of os.startfile, lsof instead of netstat, a new session
    instead of Windows process flags, the Mac's OneDrive folder, the Claude memory folder named after the Mac path.
  * fix_case on a "Mac" whose photo names are decomposed Unicode (Finder's NFD "Türkiye") still finds them and
    never writes the decomposed form into a page; on Windows it acts exactly as before.
  * The job installer writes a valid launchd plist and crontab lines, and on Windows changes nothing.
"""
import contextlib
import importlib.util
import io
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

FAILS = []


def ok(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(detail)[:300]))
    if not cond:
        FAILS.append(name)


def load(name, platform=None, path=None):
    """a fresh copy of tools/<name>.py, optionally imported as if on another OS (sys.platform swapped while it loads
    and while the test runs; stdlib modules are already imported, so only this module's own checks see the swap)"""
    spec = importlib.util.spec_from_file_location("_t_" + name + "_" + (platform or "here"), path or TOOLS / (name + ".py"))
    m = importlib.util.module_from_spec(spec)
    # the module's own `import xplat` / `import paths` must load fresh under the pretend OS, and must not leave
    # that pretend copy in sys.modules for the next test (that once sent a Windows run down the macOS branch)
    saved = {k: sys.modules.pop(k) for k in ("xplat", "paths") if k in sys.modules}
    try:
        spec.loader.exec_module(m)
    finally:
        for k in ("xplat", "paths"):
            sys.modules.pop(k, None)
        sys.modules.update(saved)
    return m


@contextlib.contextmanager
def pretend(platform):
    real = sys.platform
    sys.platform = platform
    try:
        yield
    finally:
        sys.platform = real


# ------------------------------------------------------------------------------------------------ this machine
x = load("xplat")
p = load("paths")
if sys.platform == "win32":
    ok("WIN nowin() is the CREATE_NO_WINDOW the tools passed", x.nowin() == {"creationflags": 0x08000000})
    ok("WIN detached() is photo_suite's DETACHED", x.detached() == {"creationflags": 0x08000000 | 0x00000200})
    ok("WIN font parity sheet is empty (renders unchanged)", x.font_parity_css() == "")
    ok("WIN fold_name is plain lower()", x.fold_name("Türkiye.JPG") == "türkiye.jpg")
    home = Path.home()
    ok("WIN BACKUP = ~/Backup", p.BACKUP == home / "Backup")
    ok("WIN META = ~/Backup/_meta", p.META == home / "Backup" / "_meta")
    ok("WIN ONEDRIVE = ~/OneDrive", p.ONEDRIVE == home / "OneDrive")
    ok("WIN JOURNALS = OneDrive's master, the Projects copy, then the drafts repo's copy",
       p.JOURNALS == [home / "OneDrive" / "Documents" / "Travel Journals" / "Travel Journals.html",
                      home / "Projects" / "Travel Journals" / "Travel Journals.html",
                      p.ROOT / "Drafts" / "_state" / "journals" / "Travel Journals.html"])
    # the folder claude_answer named: ~/.claude/projects/<the main checkout's path, drive letter in lower case>/memory
    ok("WIN CLAUDE_MEMORY = the folder claude_answer named",
       p.CLAUDE_MEMORY == home / ".claude" / "projects" / p.win_slug(home / "Projects" / "Travel Blog") / "memory")
    ok("WIN pid_alive(own pid)", x.pid_alive(os.getpid()) is True)
    ok("WIN find_chrome is photo_suite's chrome.exe (or None)", x.find_chrome() is None or x.find_chrome().name == "chrome.exe")
else:
    ok("POSIX nowin() is empty (non-zero creationflags raises here)", x.nowin() == {})
    ok("POSIX pid_alive(own pid)", x.pid_alive(os.getpid()) is True)
# a real POSIX run of a child with the kwargs, wherever this runs
r = subprocess.run([sys.executable, "-c", "print(1)"], capture_output=True, text=True, **x.nowin())
ok("nowin() kwargs run a child here", r.stdout.strip() == "1", r.stderr)
ok("http_request rejects nothing at import (no network used)", callable(x.http_request))

# ------------------------------------------------------------------------------------------------ pretend macOS
with pretend("darwin"):
    xm = load("xplat", "darwin")
    ok("MAC nowin() is empty", xm.nowin() == {})
    ok("MAC detached() starts a new session", xm.detached() == {"start_new_session": True})
    css = xm.font_parity_css()
    ok("MAC parity sheet maps Helvetica/Hanken to Arial, Newsreader to Georgia",
       '"Helvetica"' in css and '"Hanken Grotesk"' in css and 'local("Arial Bold")' in css and '"Newsreader"' in css
       and 'local("Georgia")' in css and "550 950" in css)
    nfd = unicodedata.normalize("NFD", "Türkiye")
    ok("MAC fold_name composes NFD", xm.fold_name(nfd + ".JPG") == "türkiye.jpg")
    with mock.patch("subprocess.Popen") as P:
        xm.open_url("http://127.0.0.1:5003/site/index.html")
        ok("MAC open_url runs `open`", P.call_args[0][0] == ["open", "http://127.0.0.1:5003/site/index.html"], P.call_args)
    with mock.patch("shutil.which", side_effect=lambda n: "/usr/sbin/lsof" if n == "lsof" else None), \
            mock.patch("subprocess.run") as R:
        R.return_value = subprocess.CompletedProcess([], 0, "4242\n4343\n", "")
        got = xm.listening_pids(5003)
        ok("MAC listening_pids asks lsof", got == [4242, 4343] and R.call_args[0][0][0] == "lsof"
           and "creationflags" not in R.call_args[1], R.call_args)
    with mock.patch("os.kill") as K:          # never a real os.kill(pid, 0) on Windows: it would terminate the pid
        ok("MAC pid_alive uses kill 0", xm.pid_alive(1234) is True and K.call_args[0] == (1234, 0))
        K.side_effect = ProcessLookupError()
        ok("MAC pid_alive: gone -> False", xm.pid_alive(1234) is False)
    with mock.patch.object(Path, "is_file", lambda self: self.as_posix().startswith("/Applications/Google Chrome.app")):
        c = xm.find_chrome()
        ok("MAC find_chrome -> /Applications/Google Chrome.app", c is not None and c.as_posix() ==
           "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", c)
    import urllib.error
    import ssl
    with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError(ssl.SSLError("bad cert"))):
        try:
            xm.http_request("https://example.invalid/")
            ok("MAC http_request: a TLS failure raises (no PowerShell)", False)
        except urllib.error.URLError:
            ok("MAC http_request: a TLS failure raises (no PowerShell)", True)

    # paths on a Mac with OneDrive under CloudStorage and Claude's memory named after the Mac path
    with tempfile.TemporaryDirectory() as td:
        h = Path(td)
        (h / "Library" / "CloudStorage" / "OneDrive-Personal").mkdir(parents=True)
        with mock.patch.object(Path, "home", classmethod(lambda cls: h)):
            pm = load("paths", "darwin")
            ok("MAC ONEDRIVE -> ~/Library/CloudStorage/OneDrive-Personal",
               pm.ONEDRIVE == h / "Library" / "CloudStorage" / "OneDrive-Personal", pm.ONEDRIVE)
            ok("MAC BACKUP -> ~/Backup", pm.BACKUP == h / "Backup")
            ok("MAC claude slug of /Users/someone/Projects/Travel Blog",
               pm.claude_project_slug("/Users/someone/Projects/Travel Blog") == "-Users-someone-Projects-Travel-Blog")
        with mock.patch.dict(os.environ, {"BLOG_BACKUP_DIR": str(h / "Albums")}):
            pe = load("paths", "darwin")
            ok("env BLOG_BACKUP_DIR wins (and META follows it)", pe.BACKUP == h / "Albums" and pe.META == h / "Albums" / "_meta")

# ------------------------------------------------------------------------------------------------ pretend Linux
with pretend("linux"):
    xl = load("xplat", "linux")
    ok("LINUX detached() starts a new session", xl.detached() == {"start_new_session": True})
    with mock.patch("shutil.which", side_effect=lambda n: "/usr/bin/ss" if n == "ss" else None), \
            mock.patch("subprocess.run") as R:
        R.return_value = subprocess.CompletedProcess([], 0, 'LISTEN 0 128 0.0.0.0:5003 users:(("python",pid=77,fd=3))\n', "")
        ok("LINUX listening_pids falls back to ss", xl.listening_pids(5003) == [77], R.call_args)
    with mock.patch.dict(os.environ, {"DISPLAY": ""}, clear=False), mock.patch("webbrowser.open_new_tab") as W:
        xl.open_url("http://x/")
        ok("LINUX open_url without a display -> webbrowser", W.called)
    with mock.patch("shutil.which", return_value=None):
        with xl.keep_awake():
            pass
        ok("LINUX keep_awake without systemd is a clean no-op", True)

# ------------------------------------------------------------------------------------------------ fix_case and NFD
def run_fix_case(platform, names_on_disk, page_srcs):
    """fix_case.py copied into a sandbox repo; returns (stdout, page after)"""
    with tempfile.TemporaryDirectory() as td:
        sb = Path(td)
        (sb / "tools").mkdir()
        for f in ("fix_case.py", "xplat.py"):
            shutil.copy2(TOOLS / f, sb / "tools" / f)
        d = sb / "Images" / "Türkiye"
        d.mkdir(parents=True)
        for n in names_on_disk:
            (d / n).write_bytes(b"")
        (sb / "turkiye").mkdir()
        page = sb / "turkiye" / "istanbul.html"
        page.write_text("".join('<img src="%s">\n' % s for s in page_srcs), encoding="utf-8")
        code = ("import sys, runpy, subprocess, ssl, urllib.request, tempfile, json, contextlib, shutil;"
                "sys.platform=%r; sys.argv=['fix_case.py']; runpy.run_path(%r, run_name='__main__')"
                % (platform, str(sb / "tools" / "fix_case.py")))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        return r.stdout + r.stderr, page.read_text(encoding="utf-8")


nfd_name = unicodedata.normalize("NFD", "Çay Bahçesi.jpg")
nfc_src = "../Images/T%C3%BCrkiye/" + "Çay Bahçesi.JPG".replace(" ", "%20")
nfc_src_plain = "../Images/Türkiye/Çay%20Bahçesi.JPG"
out_m, page_m = run_fix_case("darwin", [nfd_name], [nfc_src_plain])
ok("MAC fix_case finds an NFD file from an NFC page and fixes only the case",
   'src="../Images/Türkiye/Çay%20Bahçesi.jpg"' in page_m and unicodedata.is_normalized("NFC", page_m), out_m + page_m)
if sys.platform == "win32":
    out_w, page_w = run_fix_case("win32", ["Çay Bahçesi.jpg"], [nfc_src_plain])
    ok("WIN fix_case fixes the case as before", 'src="../Images/Türkiye/Çay%20Bahçesi.jpg"' in page_w, out_w + page_w)
    out_w2, page_w2 = run_fix_case("win32", [nfd_name], [nfc_src_plain])
    ok("WIN fix_case with an NFD file still reports MISSING, exactly as before", "MISSING" in out_w2 and page_w2.count(
        "Çay%20Bahçesi.JPG") == 1, out_w2)

# ------------------------------------------------------------------------------------------------ the job installer
with pretend("darwin"):
    ij = load("install_jobs", "darwin")
    jobs = {j["name"]: j for j in ij.load()}
    pl = plistlib.loads(ij.plist(jobs["blog-cloud-sync"]))
    ok("MAC plist: every 5 minutes, label, log paths", pl["StartInterval"] == 300 and pl["Label"] ==
       "io.getawayguide.blog-cloud-sync" and pl["StandardOutPath"].endswith("blog-cloud-sync.log"), pl)
    pl2 = plistlib.loads(ij.plist(jobs["drafts-backup"]))
    ok("MAC plist: weekly Sunday 10:00", pl2["StartCalendarInterval"] == {"Weekday": 0, "Hour": 10, "Minute": 0}, pl2)
    ok("MAC expired jobs do not apply", not ij.applies(jobs["away-keeper"]) and not ij.applies(jobs["keep-awake"]))
    # 2026-12-11: since the drafts moved to GitHub as master (12-06) the Drafts repo sync is what carries them; the
    # Mac's list lacked it, so a Mac would never have sent or received a draft
    ok("MAC drafts-remote-sync is a Mac job, every 5 minutes", "drafts-remote-sync" in jobs and ij.applies(jobs["drafts-remote-sync"])
       and jobs["drafts-remote-sync"]["schedule"] == {"every_minutes": 5}, sorted(jobs))
    # 2026-12-11: blog-cloud-sync is installed by get apps/tools/sync_service.py (its own LaunchAgent, --log, low-priority
    # I/O); install_jobs used to write a second plist for it, so two agents ran the sync every 5 minutes
    with tempfile.TemporaryDirectory() as td:
        h = Path(td)
        agents = h / "Library" / "LaunchAgents"
        agents.mkdir(parents=True)
        (agents / "io.getawayguide.blog-cloud-sync.plist").write_bytes(b"old")      # left by the old installer
        calls = []

        def fake_run(argv, **kw):
            calls.append([str(a) for a in argv])
            return subprocess.CompletedProcess(argv, 0, "", "")
        with mock.patch.object(Path, "home", classmethod(lambda cls: h)), mock.patch.object(ij, "LOGS", h / "logs"), \
                mock.patch.object(ij.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(ij.os, "getuid", create=True, return_value=501), \
                contextlib.redirect_stdout(io.StringIO()):
            ij.install_mac([jobs["blog-cloud-sync"], jobs["drafts-backup"]])
        svc = [c for c in calls if c[-2:-1] and c[-2].endswith("sync_service.py")]
        ok("MAC blog-cloud-sync: installed once, by sync_service.py install",
           len(svc) == 1 and svc[0][-1] == "install" and svc[0][-2].replace("\\", "/").endswith("get apps/tools/sync_service.py"),
           calls)
        ok("MAC blog-cloud-sync: no plist of install_jobs' own (the old one is gone)",
           not (agents / "io.getawayguide.blog-cloud-sync.plist").exists(), sorted(p.name for p in agents.iterdir()))
        ok("MAC the other jobs still get their plist", (agents / "io.getawayguide.drafts-backup.plist").is_file())

    # the Mac drops OneDrive for iCloud Drive: the journals and the drafts bundles must follow (2026-12-11; before,
    # a Mac without OneDrive read the frozen 2026-10-08 Projects copy of the journals)
    with tempfile.TemporaryDirectory() as td:
        h = Path(td)
        ic = h / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
        ic.mkdir(parents=True)
        with mock.patch.object(Path, "home", classmethod(lambda cls: h)):
            pm = load("paths", "darwin")
            ok("MAC JOURNALS: iCloud Drive's copy first", pm.JOURNALS[0] == ic / "Travel Journals" / "Travel Journals.html",
               pm.JOURNALS)
            ok("MAC CLOUD_DOCS and JOURNALS_DIR are iCloud Drive", pm.CLOUD_DOCS == ic and
               pm.JOURNALS_DIR == ic / "Travel Journals", (pm.CLOUD_DOCS, pm.JOURNALS_DIR))
            bd = load("backup_drafts", "darwin")
            ok("MAC drafts bundles go to iCloud Drive/Backups", Path(bd.DEST) == ic / "Backups" / "Drafts repo", bd.DEST)
            ic.rmdir()
            pm2 = load("paths", "darwin")
            ok("MAC without iCloud Drive: CLOUD_DOCS stays OneDrive/Documents",
               pm2.CLOUD_DOCS == pm2.ONEDRIVE / "Documents", pm2.CLOUD_DOCS)
        vol = Path("/Volumes")
        real_glob = Path.glob

        def fake_glob(self, pat):
            if self == vol:
                return iter([vol / "Seagate Backup Plus Drive" / "Projects" / "Photo Library"])
            return real_glob(self, pat)
        with mock.patch.object(Path, "glob", fake_glob), mock.patch.object(Path, "is_dir", lambda self: True), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BLOG_VIDEO_DIR", None)
            pv = load("paths", "darwin")
        ok("MAC VIDEO_DIR: the mounted drive's Photo Library",
           pv.VIDEO_DIR == vol / "Seagate Backup Plus Drive" / "Projects" / "Photo Library", pv.VIDEO_DIR)
if sys.platform == "win32":
    pw = load("paths")
    ok("WIN CLOUD_DOCS/JOURNALS_DIR = OneDrive/Documents, as before", pw.CLOUD_DOCS == pw.ONEDRIVE / "Documents" and
       pw.JOURNALS_DIR == pw.ONEDRIVE / "Documents" / "Travel Journals")
    ok("WIN drafts bundles stay in OneDrive/Backups", Path(load("backup_drafts").DEST) == pw.ONEDRIVE / "Backups" / "Drafts repo")
with pretend("linux"):
    ij = load("install_jobs", "linux")
    jobs = {j["name"]: j for j in ij.load()}
    # a made-up daily job: gethousing-daily, the only real one, was retired 2026-12-12 (Kevin)
    sample = {"name": "sample-daily", "what": "a test job", "command": ["{python}", "{projects}/get apps/tools/sample_daily.py"],
              "cwd": "{projects}/get apps", "schedule": {"daily": "07:00"}, "os": ["linux"], "owner": "get apps"}
    cl = ij.cron_line(sample)
    ok("LINUX cron: daily 07:00, logs, tagged", cl.startswith("0 7 * * * cd ") and cl.endswith("# sample-daily")
       and "sample_daily.py" in cl, cl)
    ok("LINUX blog-cloud-sync is not a Linux job", not ij.applies(jobs["blog-cloud-sync"]))
if sys.platform == "win32":
    with mock.patch("subprocess.run", wraps=subprocess.run) as R:
        ij = load("install_jobs")
        import io
        buf = io.StringIO()
        boom = mock.Mock(side_effect=AssertionError("an installer ran on Windows"))
        with contextlib.redirect_stdout(buf), mock.patch.object(ij, "install_mac", boom), \
                mock.patch.object(ij, "install_cron", boom):
            ij.main(["--install"])
        cmds = [c[0][0][0] for c in R.call_args_list]
        ok("WIN --install only queries Task Scheduler, never changes it", set(cmds) <= {"schtasks"} and
           all("/query" in c[0][0] for c in R.call_args_list), cmds)

# ------------------------------------------------------------------------------------------------ the static check
r = subprocess.run([sys.executable, str(TOOLS / "xplat_check.py"), "--json"], capture_output=True, text=True,
                   encoding="utf-8")
found = json.loads(r.stdout or "[]")
risky = [f for f in found if not f["ok"]]
ok("static check: no unguarded Windows-only call in tools/", not risky, risky[:5])

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)

"""Small OS shims so the blog tools run on Windows (the XPS), macOS (the MacBook) and Linux (Cloudflare
Containers, Claude Code cloud sessions) alike (Blog Cloud Plan, 2026-11-30).

The rule for every helper here: ON WINDOWS IT DOES EXACTLY WHAT THE TOOLS DID BEFORE (the same flags, the
same PowerShell fallback, the same probes); macOS and Linux get the closest equivalent, or a clean
"not on this OS" answer (None / False / a no-op), never a crash.

    IS_WIN / IS_MAC / IS_LINUX
    NO_WINDOW                    CREATE_NO_WINDOW on Windows, 0 elsewhere (a non-zero creationflags RAISES on POSIX)
    nowin()                      {"creationflags": CREATE_NO_WINDOW} on Windows, {} elsewhere: subprocess.run(..., **nowin())
    detached()                   Popen kwargs for a background helper that outlives its parent
    open_url(url_or_path)        the default browser / app (os.startfile on Windows, `open`, `xdg-open`)
    find_chrome()                Google Chrome's executable, or None
    pid_alive(pid)               is that process running (Windows: OpenProcess; POSIX: kill 0)
    listening_pids(port)         PIDs listening on a local TCP port (netstat / lsof / ss)
    http_request(...)            one HTTP(S) request -> (status, bytes); on Windows a TLS trust failure falls back to
                                 tools/_ps_fetch.ps1 (Python's TLS is broken on the XPS: Norton intercepts it)
    keep_awake()                 context manager: no idle sleep while the block runs
    font_parity_css()            CSS that makes headless Chromium on macOS/Linux pick the fonts Windows picks
    stdout_utf8()                print non-ASCII safely (the XPS console is cp1252)
    nfc(s) / fold_name(s)        Unicode-normalized names (macOS hands back NFD)

Run `python tools/xplat.py` for a report of what this machine has.
"""
import contextlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
OS_NAME = "windows" if IS_WIN else "macos" if IS_MAC else "linux" if IS_LINUX else sys.platform

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
NO_WINDOW = CREATE_NO_WINDOW if IS_WIN else 0

# A generic client name for every request a tool makes. Never Kevin's name or e-mail (an agent once copied an
# OSM-style "contact" User-Agent and sent his address to Wikipedia).
UA_BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")


# ----------------------------------------------------------------------------------------------- processes
def nowin():
    """kwargs that keep a child console program from flashing a window on Windows; nothing elsewhere"""
    return {"creationflags": CREATE_NO_WINDOW} if IS_WIN else {}


def detached():
    """Popen kwargs for a helper that keeps running after its parent exits and never shows a window:
    Windows CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP (what photo_suite has always used); POSIX a new session."""
    if IS_WIN:
        return {"creationflags": CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def pid_alive(pid):
    """True while the process runs. (Never os.kill(pid, 0) on Windows: any signal but the two console ones
    TERMINATES the process there.)"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if not IS_WIN:
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:             # it exists, it just is not ours
            return True
        except OSError:
            return False
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)              # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def listening_pids(port, timeout=15):
    """PIDs with a TCP socket LISTENING on `port` ([] when none or unknown)."""
    port = str(int(port))
    pids = set()
    try:
        if IS_WIN:
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                                 timeout=timeout, **nowin()).stdout
            for line in out.splitlines():
                f = line.split()
                if len(f) >= 5 and f[0] == "TCP" and f[3] == "LISTENING" and f[1].rsplit(":", 1)[-1] == port:
                    if f[4].isdigit() and f[4] != "0":
                        pids.add(int(f[4]))
        elif shutil.which("lsof"):
            out = subprocess.run(["lsof", "-nP", "-iTCP:" + port, "-sTCP:LISTEN", "-t"], capture_output=True,
                                 text=True, timeout=timeout).stdout
            pids.update(int(x) for x in out.split() if x.isdigit())
        elif shutil.which("ss"):
            out = subprocess.run(["ss", "-ltnpH", "sport = :" + port], capture_output=True, text=True,
                                 timeout=timeout).stdout
            import re
            pids.update(int(m) for m in re.findall(r"pid=(\d+)", out))
    except (OSError, subprocess.TimeoutExpired):
        return []
    return sorted(pids)


# ----------------------------------------------------------------------------------------------- desktop
def open_url(target):
    """Open a URL or a file the way a double-click would. Returns True when something was asked to open it."""
    target = str(target)
    try:
        if IS_WIN:
            os.startfile(target)
            return True
        if IS_MAC:
            subprocess.Popen(["open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if shutil.which("xdg-open") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return True
    except OSError:
        pass
    import webbrowser
    try:
        return bool(webbrowser.open_new_tab(target))
    except Exception:
        return False


def find_chrome():
    """Google Chrome's executable (a Path), or None. Windows: the three places photo_suite always looked."""
    if IS_WIN:
        cands = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
                 Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
                 Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe"]
    elif IS_MAC:
        app = "Google Chrome.app/Contents/MacOS/Google Chrome"
        cands = [Path("/Applications") / app, Path.home() / "Applications" / app]
    else:
        cands = [Path(p) for p in (shutil.which(n) for n in ("google-chrome", "google-chrome-stable",
                                                            "chromium", "chromium-browser")) if p]
    return next((p for p in cands if p.is_file()), None)


@contextlib.contextmanager
def keep_awake(reason="getawayguide job"):
    """Hold off idle sleep while the block runs (the display may still turn off).
    Windows: SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED); macOS: caffeinate -i -w <pid>;
    Linux: systemd-inhibit when present (a container never sleeps anyway), else nothing."""
    proc = None
    if IS_WIN:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    elif IS_MAC and shutil.which("caffeinate"):
        proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    elif IS_LINUX and shutil.which("systemd-inhibit") and os.path.isdir("/run/systemd/system"):
        proc = subprocess.Popen(["systemd-inhibit", "--what=idle:sleep", "--who=getawayguide", "--why=" + reason,
                                 "sleep", "infinity"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield
    finally:
        if IS_WIN:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        elif proc is not None:
            proc.terminate()


# ----------------------------------------------------------------------------------------------- network
def _is_tls_trust_error(e):
    r = getattr(e, "reason", e)
    return isinstance(r, ssl.SSLError) or isinstance(e, ssl.SSLError)


def http_request(url, method="GET", headers=None, body=None, timeout=60, ps_fallback=True):
    """One HTTP(S) request -> (status, body bytes). An HTTP error status comes back as (status, body), a network
    failure raises. `body` may be bytes, str, or a dict (sent as JSON). Python's own stack everywhere; on
    Windows a TLS trust failure (the XPS: Norton's interception CA, which OpenSSL rejects) is retried through
    tools/_ps_fetch.ps1, which uses Windows' Schannel."""
    hdrs = {"User-Agent": UA_BROWSER}
    hdrs.update(headers or {})
    if isinstance(body, dict):
        body = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif isinstance(body, str):
        body = body.encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read() or b""
    except (urllib.error.URLError, ssl.SSLError) as e:
        if not (IS_WIN and ps_fallback and _is_tls_trust_error(e)):
            raise
    return ps_fetch(url, method, hdrs, body, timeout)


def ps_fetch(url, method="GET", headers=None, body=None, timeout=60):
    """The request through Windows PowerShell (tools/_ps_fetch.ps1) -> (status, bytes). Windows only."""
    if not IS_WIN:
        raise OSError("ps_fetch is the Windows TLS fallback; this is %s" % OS_NAME)
    script = TOOLS / "_ps_fetch.ps1"
    with tempfile.TemporaryDirectory() as tmp:
        spec, out = Path(tmp) / "spec.json", Path(tmp) / "body.bin"
        spec.write_text(json.dumps({"url": url, "method": method, "headers": headers or {},
                                    "body": body.decode("utf-8") if isinstance(body, bytes) else body}),
                        encoding="utf-8")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                            str(script), "-Spec", str(spec), "-Out", str(out)], capture_output=True, text=True,
                           timeout=timeout + 30, **nowin())
        status = 200 if r.returncode == 0 else 0
        import re
        m = re.search(r"STATUS[:=]\s*(\d{3})", (r.stdout or "") + (r.stderr or ""))
        if m:
            status = int(m.group(1))
        if not out.exists():
            raise OSError("powershell fetch failed: " + ((r.stderr or r.stdout) or "").strip()[:400])
        return status, out.read_bytes()


# ----------------------------------------------------------------------------------------------- rendering
# Headless Chromium resolves a font-family list against the fonts the OS has. The city maps' baked street
# layer asks for "Hanken Grotesk,Helvetica,Arial" and "Newsreader,Georgia" WITHOUT loading the web fonts, so
# on the XPS it has always come out in Arial (Windows maps Helvetica to Arial) and Georgia. macOS has a real
# Helvetica, and Linux falls back to whatever fontconfig likes, so the same PNG would come out different.
# This sheet pins those names to the faces Windows uses (Arial/Georgia, or their metric twins Liberation
# Sans / Arimo and Gelasio on Linux). Windows gets nothing: it already resolves them that way.
_SANS_FACES = {
    (400, "normal"): ("Arial", "ArialMT", "Liberation Sans", "LiberationSans", "Arimo"),
    (700, "normal"): ("Arial Bold", "Arial-BoldMT", "Liberation Sans Bold", "LiberationSans-Bold", "Arimo Bold"),
    (400, "italic"): ("Arial Italic", "Arial-ItalicMT", "Liberation Sans Italic", "LiberationSans-Italic", "Arimo Italic"),
    (700, "italic"): ("Arial Bold Italic", "Arial-BoldItalicMT", "Liberation Sans Bold Italic",
                      "LiberationSans-BoldItalic", "Arimo Bold Italic"),
}
_SERIF_FACES = {
    (400, "normal"): ("Georgia", "Gelasio", "Gelasio Regular", "Gelasio-Regular"),   # the regular face's full name is "Gelasio Regular" (2026-12-04)
    (700, "normal"): ("Georgia Bold", "Georgia-Bold", "Gelasio Bold"),
    (400, "italic"): ("Georgia Italic", "Georgia-Italic", "Gelasio Italic"),
    (700, "italic"): ("Georgia Bold Italic", "Georgia-BoldItalic", "Gelasio Bold Italic"),
}
_SANS_NAMES = ("Hanken Grotesk", "Helvetica", "Arial")
_SERIF_NAMES = ("Newsreader", "Georgia")


def _faces(names, faces):
    out = []
    for fam in names:
        for (wt, style), locs in faces.items():
            rng = "100 549" if wt == 400 else "550 950"     # 500 -> regular and 600 -> bold, as with an installed Arial
            src = ",".join('local("%s")' % n for n in locs)
            out.append('@font-face{font-family:"%s";font-style:%s;font-weight:%s;src:%s}' % (fam, style, rng, src))
    return "".join(out)


def font_parity_css(force=False):
    """The <style> body for headless renders, '' on Windows (unless force, which the parity test uses)."""
    if IS_WIN and not force:
        return ""
    return _faces(_SANS_NAMES, _SANS_FACES) + _faces(_SERIF_NAMES, _SERIF_FACES)


# ----------------------------------------------------------------------------------------------- text
def stdout_utf8():
    """Make print() safe for ', ı, Đ ... (the XPS console is cp1252; a pipe there is cp1252 too)."""
    for s in (sys.stdout, sys.stderr):
        try:
            if (getattr(s, "encoding", "") or "").lower().replace("-", "") != "utf8":
                s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def nfc(s):
    return unicodedata.normalize("NFC", s) if isinstance(s, str) else s


def fold_name(s):
    """A file name as a case-insensitive lookup key. Windows: s.lower(), as the tools always did. macOS/Linux:
    NFC first, so a decomposed "Tu\u0308rkiye" from Finder finds the composed "T\u00fcrkiye" in a page."""
    return s.lower() if IS_WIN else nfc(s).lower()


# ----------------------------------------------------------------------------------------------- report
def report():
    import platform
    rows = [("os", "%s (%s %s)" % (OS_NAME, platform.system(), platform.release())),
            ("python", sys.version.split()[0] + "  " + sys.executable),
            ("stdout encoding", getattr(sys.stdout, "encoding", "?")),
            ("chrome", str(find_chrome() or "-")),
            ("git", shutil.which("git") or "-"),
            ("powershell", shutil.which("powershell") or shutil.which("pwsh") or "-"),
            ("lsof / ss / netstat", " ".join(n for n in ("lsof", "ss", "netstat") if shutil.which(n)) or "-")]
    from importlib.metadata import version
    for dist in ("playwright", "pillow", "flask", "faster-whisper", "ctranslate2", "pillow-heif"):
        try:
            rows.append((dist, version(dist)))
        except Exception:
            rows.append((dist, "-"))
    for k, v in rows:
        print("%-20s %s" % (k, v))


def awake(hours, stop_file=None, log_file=None):
    """The cross-platform twin of .tmp/keep_awake.ps1: no idle sleep for `hours`, or until `stop_file` appears."""
    import time
    stop = Path(stop_file) if stop_file else ROOT / ".tmp" / "keep_awake.stop"
    logf = Path(log_file) if log_file else ROOT / ".tmp" / "keep_awake.log"

    def log(msg):
        try:
            logf.parent.mkdir(parents=True, exist_ok=True)
            with open(logf, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        except OSError:
            pass
    log("awake for %g h (%s)" % (hours, OS_NAME))
    end = time.time() + hours * 3600
    with keep_awake():
        while time.time() < end and not stop.exists():
            time.sleep(min(60, max(0.0, end - time.time())))
    if stop.exists():
        try:
            stop.unlink()
        except OSError:
            pass
    log("released")


if __name__ == "__main__":
    stdout_utf8()
    if len(sys.argv) > 1 and sys.argv[1] == "awake":
        h = float(sys.argv[sys.argv.index("--hours") + 1]) if "--hours" in sys.argv[:-1] else 4.0
        awake(h)
    else:
        report()

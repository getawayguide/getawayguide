"""Static check: which tools would break on macOS/Linux (Blog Cloud Plan, 2026-11-30).

    python tools/xplat_check.py [files...]          every tools/**/*.py by default
    python tools/xplat_check.py --risks             only the unguarded findings
    python tools/xplat_check.py --json

It reads the source (nothing is imported or run) and flags Windows-only constructs, each marked
  ok    guarded: the enclosing function (or statement) checks the OS, or falls back in a try/except
  RISK  unguarded: on macOS/Linux this line raises, or does the wrong thing

What it looks for: creationflags (a non-zero value RAISES ValueError on POSIX), powershell / netstat / powercfg /
schtasks / Get-CimInstance subprocesses, os.startfile, ctypes.windll / WinDLL, winreg, msvcrt, hard-coded
C:\\Users paths, .exe paths, and Windows-only font file names. It is a heuristic: a RISK is a line to look at,
and an `ok` means the file thought about it, not that the other branch was tested.
"""
import ast
import json
import re
import sys
import warnings
from pathlib import Path

TOOLS = Path(__file__).resolve().parent

PATTERNS = [
    ("creationflags", re.compile(r"creationflags\s*=\s*(?!getattr\(subprocess,\s*[\"']CREATE_NO_WINDOW[\"'],\s*0\))(?![^,)]*\bif\b[^,)]*\belse\s+0)")),
    ("powershell", re.compile(r"[\"'](?:powershell|pwsh)(?:\.exe)?[\"']", re.I)),
    ("win-cli", re.compile(r"[\"'](?:netstat|powercfg|schtasks|tasklist|taskkill|reg|wmic|icacls)[\"']")),
    ("cim", re.compile(r"Get-CimInstance|Get-Process|Get-ScheduledTask")),
    ("startfile", re.compile(r"\bos\.startfile\(")),
    ("ctypes-win", re.compile(r"\bctypes\.(?:windll|WinDLL|oledll|WINFUNCTYPE)\b|\bwintypes\b")),
    ("winreg", re.compile(r"^\s*(?:import|from)\s+(?:winreg|_winreg|msvcrt|win32\w*|pywintypes)\b")),
    ("c-users", re.compile(r"[\"'](?:[A-Za-z]:[\\/]+Users[\\/]|[A-Za-z]:\\\\)", re.I)),
    ("exe-path", re.compile(r"[\w)\]][\"']?\s*/\s*[\"'][^\"']*\.exe[\"']|[\"'][^\"'\s]*[\\/][^\"']*\.exe[\"']")),
    ("win-font", re.compile(r"truetype\(\s*[\"'](?:arial|segoe\w*|calibri|consola|tahoma|verdana)\.ttf", re.I)),
]
OS_CHECK = re.compile(r"sys\.platform|os\.name\b|IS_WIN\b|IS_MAC\b|IS_LINUX\b|platform\.system|xplat\.(?:IS_|nowin|detached|"
                      r"open_url|find_chrome|pid_alive|listening_pids|http_request)|xplat: windows-only")
FALLBACK = re.compile(r"except\s*(?:\(|Exception|OSError|AttributeError|FileNotFoundError|ImportError)")
GUARDS = {   # what counts as handled, per kind
    "creationflags": re.compile(OS_CHECK.pattern + r"|getattr\(subprocess|\bNOWIN\b|_NOWIN\b|NO_WINDOW\b"),
    "startfile": re.compile(OS_CHECK.pattern + "|" + FALLBACK.pattern),
    "ctypes-win": re.compile(OS_CHECK.pattern + "|" + FALLBACK.pattern),
    "winreg": re.compile(OS_CHECK.pattern + "|" + FALLBACK.pattern),
    "win-font": re.compile(FALLBACK.pattern),
}   # everything else (powershell, Windows CLIs, paths, .exe) needs an explicit OS check


# Sites read by hand and found safe off Windows, with why (2026-11-30). Still listed, marked "reviewed".
REVIEWED = {
    ("tools/photo_suite.py", "_ps"): "called only under xplat.IS_WIN (refresh_link_scan)",
    ("tools/youtube_transcript.py", "ps_fetch"): "its one caller re-raises off Windows before calling it",
    ("tools/fix_links.py", "_scan_powershell"): "scan() takes the urllib path off Windows (the cloud routine's)",
    ("tools/currency_widget.py", "_fetch_powershell"): "the second fetcher; refresh_rates catches its failure",
    ("tools/currency_widget.py", "refresh_rates"): "python fetcher first; the PowerShell one fails cleanly",
    ("tools/queue_status.py", "read"): "a probe inside try/except: None ('unknown') off Windows",
    ("tools/queue_status.py", "watchdog_running"): "a probe inside try/except: None ('unknown') off Windows",
    ("tools/r2_photos.py", "__init__"): "ROOT.anchor is '/' on POSIX; the C: is only a fallback",
    ("tools/test_dictation.py", "*"): "a Windows test harness (the XPS dictation server)",
    ("tools/test_suite_autorestart.py", "*"): "a Windows test harness for the keeper",
    ("tools/test_xplat.py", "*"): "the tests of this layer name the Windows commands they check for",
    ("tools/offline_backup.py", "write_restore"): "RESTORE.md text: the restore command for each OS, printed, never run",
}


def _spans(tree):
    """(start, end, name) of every function"""
    return [(n.lineno, n.end_lineno, n.name) for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def check(path):
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    lines = src.splitlines()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")          # a tool's own invalid escape is not this report's business
            spans = _spans(ast.parse(src))
    except SyntaxError:
        spans = []
    try:
        rel = path.relative_to(TOOLS.parent).as_posix()
    except ValueError:
        rel = path.as_posix()
    found = []
    for i, line in enumerate(lines, 1):
        code = line.split("#", 1)[0] if not line.lstrip().startswith(("'", '"')) else line
        stripped = line.strip()
        if not code.strip() or stripped.startswith("#"):
            continue
        for kind, rx in PATTERNS:
            if not rx.search(code):
                continue
            if kind == "creationflags" and re.search(r"creationflags\s*=\s*0\b", code):
                continue
            inner = [sp for sp in spans if sp[0] <= i <= sp[1]]
            if inner:
                a, b, fname = min(inner, key=lambda sp: sp[1] - sp[0])
                ctx = "\n".join(lines[a - 1:b])
            else:
                fname = None
                ctx = "\n".join(lines[max(0, i - 6):i + 3])
            if kind in ("ctypes-win", "winreg") and not inner:          # a module-level try: block around it
                ctx = "\n".join(lines[max(0, i - 12):i + 25])
            guarded = bool(GUARDS.get(kind, OS_CHECK).search(ctx)) and kind != "c-users"
            why = None if guarded else (REVIEWED.get((rel, fname)) or REVIEWED.get((rel, "*")))
            found.append({"file": rel, "line": i, "kind": kind, "ok": guarded or bool(why), "reviewed": why,
                          "text": stripped[:150]})
    return found


def main(argv):
    risks_only = "--risks" in argv
    as_json = "--json" in argv
    files = [Path(a).resolve() for a in argv if not a.startswith("--")]
    if not files:
        files = sorted(p for p in TOOLS.rglob("*.py") if "__pycache__" not in p.parts and p.name != "xplat_check.py")
    allf = []
    for f in files:
        allf += check(f)
    if risks_only:
        allf = [f for f in allf if not f["ok"]]
    if as_json:
        print(json.dumps(allf, indent=1))
        return 0
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    for f in allf:
        print("%-4s %s:%d  [%s]  %s" % ("ok" if f["ok"] else "RISK", f["file"], f["line"], f["kind"], f["text"]))
        if f.get("reviewed"):
            print("       reviewed: " + f["reviewed"])
    risky = sorted({f["file"] for f in allf if not f["ok"]})
    print("\n%d finding(s), %d unguarded in %d file(s)" % (len(allf), sum(not f["ok"] for f in allf), len(risky)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

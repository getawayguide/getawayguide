"""Sleep watchdog for the Mac: the port of the XPS's .tmp/sleep_watchdog.ps1 v8 (-Rest), Mac-first (2026-12-12).

Design agreed in the Mac<->XPS artifact (XPS reply 3). It changes NO system setting: it only holds the system awake with
caffeinate and turns the screen off with `pmset displaysleepnow`, so there is nothing to record or restore (the PC's
12-04 bug, a saved "never" replaced by 7200, cannot happen here).

Two modes (Kevin, 2026-12-04, memory feedback_screen_home_vs_watchdog):
  away   ("I'm away", the watchdog is on): system held (caffeinate -i), the screen goes off after --screen-off-min minutes
         of no keyboard/mouse input. When the work is done it RESTS: the system stays held so the session's own crons
         resume the work after a limit reset, the screen stays off. Rest ends on .tmp/rest_end (Claude resumed), the stop
         file, or input (Kevin is back); then it releases the hold and exits.
  home   (he is here): system AND screen held (caffeinate -di), so the screen never turns off while agents work. When the
         work is done it releases the hold and exits; the Mac's own settings take over.

Idle (the v6 rule; a subagent's transcript stays silent through a long tool call, so transcripts alone are not enough):
ALL of these quiet for --idle-min minutes:
  1. no write to a Claude transcript (~/.claude/projects/*/*.jsonl and subagents, or only --session's)
  2. worker CPU under --cpu-sec-per-min: python, node, claude, shells, git, rsync and Playwright's Chromium /
     Chrome for Testing. Never Kevin's own Chrome or VS Code.
  3. no file written under Drafts/, Images/web/ or .tmp/ (logs, locks, pids and the flag files left out)
Backstop: transcripts quiet 60 min and no worker CPU for --idle-min also counts as done.

Flag files in .tmp/ (the same names as the PC, so queue_status, the runbook and the phone's toggle work unchanged):
  sleep_watchdog.stop   exit now (the Queue tab's Off creates it with watchdog_off)
  sleep_now             "Claude is done": rest after --grace-sec without waiting --idle-min
  rest_end              end a rest (Claude resumed)
  wake_bridge.release   created at rest, as on the PC
  watchdog_off          Kevin turned the watchdog off on the phone: refuse to start (unless --force)
Stale stop / sleep_now / rest_end left from before this start are removed at start (the PC's 11-07 trap).
Log: .tmp/sleep_watchdog.log.

Mac only: closing the lid sleeps the Air whatever caffeinate says, unless it is on power with an external display.
Away mode says so at start when the lid is closed or it is on battery. `pmset schedule wake` is not used.

    python tools/sleep_watchdog.py --mode away      # Kevin leaves
    python tools/sleep_watchdog.py --mode home      # Kevin is here, agents working
    touch .tmp/sleep_watchdog.stop                  # stop it
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = Path.home() / ".claude" / "projects"
VERSION = "mac v1"
TEST = os.environ.get("SLEEP_WATCHDOG_TEST") == "1"   # tests: no caffeinate/pmset; input idle read from a file
STARTED = time.time()   # flags made before this start are stale

WORKER_NAMES = re.compile(r"^(python[\d.]*|node|claude|bash|zsh|sh|git|rsync)$")
SKIP_EXT = {".log", ".lock", ".pid"}
FLAGS = ("sleep_watchdog.stop", "sleep_now", "rest_end", "wake_bridge.release", "watchdog_off")


# ------------------------------------------------------------------------------------------------- parsing (unit tested)
def parse_cputime(s):
    """ps's TIME column: [[dd-]hh:]mm:ss[.cc] -> seconds"""
    s = s.strip()
    days = 0
    if "-" in s:
        d, s = s.split("-", 1)
        days = int(d)
    sec = 0.0
    for part in s.split(":"):
        sec = sec * 60 + float(part)
    return days * 86400 + sec


def is_worker(command):
    """a process agents run work in. Kevin's own Chrome and VS Code are not."""
    exe = command.split(" ")[0] if command else ""
    if "ms-playwright" in command or "Google Chrome for Testing" in command:
        return True
    if "/Applications/Google Chrome.app" in command or "Visual Studio Code" in command or "Code Helper" in command:
        if "/native-binary/claude" not in exe:
            return False
    name = os.path.basename(exe).lower().lstrip("-")
    return bool(WORKER_NAMES.match(name))


def parse_ps(text, own_pids=()):
    """`ps -axo pid=,time=,command=` -> {pid: cpu seconds} of the worker processes"""
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*(\d+)\s+(\S+)\s+(.*)$", line)
        if not m:
            continue
        pid = int(m.group(1))
        if pid in own_pids or not is_worker(m.group(3)):
            continue
        try:
            out[pid] = parse_cputime(m.group(2))
        except ValueError:
            pass
    return out


def cpu_delta(prev, now):
    """CPU used since the last look: per process, so one that exits does not make the total go down"""
    return sum(max(0.0, t - prev.get(pid, 0.0)) for pid, t in now.items())


def parse_hid_idle(text):
    """ioreg's HIDIdleTime (nanoseconds) -> seconds since the last keyboard/mouse input, None if absent"""
    m = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', text or "")
    return int(m.group(1)) / 1e9 if m else None


# ------------------------------------------------------------------------------------------------- the machine
class Mac:
    def __init__(self, tmp):
        self.tmp = tmp
        self.hold = None

    def worker_cpu(self):
        try:
            r = subprocess.run(["ps", "-axo", "pid=,time=,command="], capture_output=True, text=True, timeout=20)
            return parse_ps(r.stdout, own_pids={os.getpid()})
        except Exception:
            return {}

    def input_idle(self):
        if TEST:
            f = self.tmp / "_test_input_idle"
            try:
                return float(f.read_text())
            except (OSError, ValueError):
                return 1e9
        try:
            r = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True, timeout=10)
            return parse_hid_idle(r.stdout)
        except Exception:
            return None

    def screen_off(self):
        if not TEST:
            subprocess.run(["pmset", "displaysleepnow"], capture_output=True, timeout=10)

    def hold_on(self, display):
        if TEST or not shutil.which("caffeinate"):
            self.hold = "test"
            return
        self.hold = subprocess.Popen(["caffeinate", "-di" if display else "-i", "-w", str(os.getpid())])

    def hold_off(self):
        if self.hold not in (None, "test"):
            self.hold.terminate()
        self.hold = None

    def power_warning(self):
        if TEST:
            return ""
        warn = []
        try:
            b = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=10).stdout
            if "AC Power" not in b:
                warn.append("on battery: plug it in")
            c = subprocess.run(["ioreg", "-r", "-k", "AppleClamshellState", "-d", "4"], capture_output=True, text=True, timeout=10).stdout
            if re.search(r'"AppleClamshellState"\s*=\s*Yes', c):
                warn.append("the lid is closed: it sleeps unless on power with an external display")
        except Exception:
            pass
        return "; ".join(warn)


def is_watchdog(pid):
    """is that pid a sleep watchdog? None when ps cannot say. A pid file outlives a watchdog that died without cleaning up
    (power loss, kill -9), and after a restart its number belongs to some other program (stress test 2026-12-18, W2)."""
    try:
        r = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=10)
    except Exception:
        return None
    if r.returncode != 0 and not r.stdout.strip():
        return False
    return "sleep_watchdog" in r.stdout


def other_watchdogs(tmp):
    """live watchdogs of this repo: each one keeps .tmp/sleep_watchdog-<pid>.pid while it runs (dead ones' files go,
    and so does one whose pid is some other program now)"""
    out = []
    for f in tmp.glob("sleep_watchdog-*.pid"):
        try:
            pid = int(f.stem.split("-", 1)[1])
        except ValueError:
            continue
        if pid == os.getpid():
            continue
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            f.unlink(missing_ok=True)
            continue
        except PermissionError:
            pass
        if is_watchdog(pid) is False:
            f.unlink(missing_ok=True)
            continue
        out.append(pid)
    return out


# ------------------------------------------------------------------------------------------------- the watchdog
class Watchdog:
    def __init__(self, a, mac=None):
        self.a = a
        self.root = Path(a.root)
        self.tmp = self.root / ".tmp"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.logf = self.tmp / "sleep_watchdog.log"
        self.stop = self.tmp / "sleep_watchdog.stop"
        self.sleep_now = self.tmp / "sleep_now"
        self.rest_end = self.tmp / "rest_end"
        self.release = self.tmp / "wake_bridge.release"
        self.projects = Path(a.projects)
        self.mac = mac or Mac(self.tmp)
        self.step = a.step

    def log(self, m):
        with open(self.logf, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {m}\n")

    def take_stop(self):
        """the stop file is an order to EVERY watchdog. The first one to see it used to delete it, so a second one (two
        `awake on`, or the runbook's overlap at the end of a rest) never saw it and kept the Mac awake (stress test
        2026-12-18, W1). Now each one gives up its own pid file first and the last one out removes the stop file."""
        try:
            self.pidf.unlink(missing_ok=True)
        except (AttributeError, OSError):
            pass
        if not other_watchdogs(self.tmp):
            self.take(self.stop)

    def take(self, p):
        """True (and the file removed) if the flag is there"""
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass
            return True
        return False

    @staticmethod
    def older(p):
        try:
            return p.stat().st_mtime < STARTED
        except OSError:
            return False

    def last_transcript(self):
        if self.a.session:
            files = list(self.projects.glob(f"*/{self.a.session}.jsonl")) + list(self.projects.glob(f"*/{self.a.session}/subagents/*.jsonl"))
        else:
            files = list(self.projects.glob("*/*.jsonl")) + list(self.projects.glob("*/*/subagents/*.jsonl"))
        return max((f.stat().st_mtime for f in files if f.exists()), default=0.0)

    def last_file_write(self):
        cutoff = time.time() - self.a.idle_min * 60
        newest = 0.0
        skip = {self.tmp / n for n in FLAGS} | {self.logf}
        for d in (self.root / "Drafts", self.root / "Images" / "web", self.tmp):
            for dirpath, dirnames, filenames in os.walk(d):
                dirnames[:] = [n for n in dirnames if n != ".git"]
                for n in filenames:
                    p = Path(dirpath) / n
                    if p.suffix in SKIP_EXT or p in skip or n.startswith("_test_"):
                        continue
                    try:
                        t = p.stat().st_mtime
                    except OSError:
                        continue
                    if cutoff < t > newest:
                        newest = t
        return newest

    def wait(self, seconds, screen=True):
        """sleep in short steps; True if the stop file appeared. Away mode turns the screen off after input idle."""
        end = time.time() + seconds
        while time.time() < end:
            if self.stop.exists():
                return True
            if screen:
                self.screen_tick()
            time.sleep(min(self.step, max(0.0, end - time.time())))
        return self.stop.exists()

    def screen_tick(self):
        if self.a.mode != "away" or self.a.screen_off_min <= 0:
            return
        ii = self.mac.input_idle()
        if ii is None:
            return
        if self._last_ii is not None and ii < self._last_ii:
            self._blanked = False          # new input since the screen went off
        self._last_ii = ii
        if not self._blanked and ii >= self.a.screen_off_min * 60:
            self.mac.screen_off()
            self._blanked = True

    def run(self):
        a = self.a
        self._last_ii, self._blanked = None, False
        if (self.tmp / "watchdog_off").exists() and not a.force:
            print("watchdog_off is set (Kevin turned the watchdog off on the phone); not starting. --force to override.")
            self.log("not started: watchdog_off is set")
            return 3
        # Another watchdog may be running: that is allowed on purpose. To end a rest the runbook starts the NEW watchdog
        # FIRST and only then creates rest_end, so nothing is ever left holding the system (the PC slept 23 h on 11-14
        # when it went the other way round). Only a resting one reads rest_end; a watching one never does.
        # So with another one running, rest_end and the stop file are ITS orders: leave them. Alone, anything older than
        # this start is a leftover (the PC's 11-07 trap: a stale stop file quit a fresh watchdog a minute in).
        others = other_watchdogs(self.tmp)
        mine = os.getpid()
        self.pidf = self.tmp / f"sleep_watchdog-{mine}.pid"
        self.pidf.write_text(str(mine))
        flags = (self.sleep_now,) if others else (self.stop, self.sleep_now, self.rest_end)
        stale = [p.name for p in flags if self.older(p) and self.take(p)]
        self.mac.hold_on(display=(a.mode == "home"))
        warn = self.mac.power_warning() if a.mode == "away" else ""
        self.log(f"start {VERSION}: mode {a.mode}, session {a.session or 'any'}, idle>{a.idle_min:g} min (transcripts + worker "
                 f"CPU<{a.cpu_sec_per_min:g} s/min + no output writes), "
                 + (f"screen off after {a.screen_off_min:g} min input idle, system held" if a.mode == "away"
                    else "system and screen held (home)")
                 + (f"; stale {', '.join(stale)} removed" if stale else "")
                 + (f"; another watchdog still running (pid {', '.join(map(str, others))})" if others else "")
                 + (f"; WARNING: {warn}" if warn else ""))
        if warn:
            print("WARNING:", warn)
        def _term(signum, frame):
            # `kill <pid>`, a logout or launchd: without this Python died on the spot, the pid file stayed and the log
            # never said the watchdog had stopped (stress test 2026-12-18, W3)
            self.log("signal %d: hold released; exiting" % signum)
            raise SystemExit(0)
        try:
            import signal
            signal.signal(signal.SIGTERM, _term)
            signal.signal(signal.SIGHUP, _term)
        except (ValueError, AttributeError, OSError):       # not the main thread (a test), or no such signal
            pass
        try:
            return self._loop()
        finally:
            self.mac.hold_off()
            self.pidf.unlink(missing_ok=True)

    def _loop(self):
        a = self.a
        cpu_prev = self.mac.worker_cpu()
        busy_at = time.time()
        last_reason = ""
        while True:
            if self.wait(a.tick):
                self.take_stop()
                self.log("stop file seen; hold released; exiting")
                return 0
            done_now = False
            if self.take(self.sleep_now):
                self.log(f"sleep_now seen: Claude is done; resting in {a.grace_sec:g} s")
                if self.wait(a.grace_sec):
                    self.take_stop()
                    self.log("stop file seen; hold released; exiting")
                    return 0
                done_now = True
            cpu_now = self.mac.worker_cpu()
            used = cpu_delta(cpu_prev, cpu_now)
            cpu_prev = cpu_now
            per_min = used * 60.0 / a.tick
            reason = ""
            if per_min >= a.cpu_sec_per_min:
                reason = f"worker CPU {per_min:.1f}s/min"
                busy_at = time.time()
            last_t = self.last_transcript()
            last_f = self.last_file_write()
            now = time.time()
            quiet = now - max(busy_at, last_t, last_f)
            backstop = (now - last_t) >= 60 * 60 and (now - busy_at) >= a.idle_min * 60
            if reason and reason != last_reason:
                self.log(f"busy: {reason}")
            last_reason = reason
            if done_now or quiet >= a.idle_min * 60 or backstop:
                why = "sleep_now" if done_now else "idle" if quiet >= a.idle_min * 60 else "backstop: transcripts quiet 60 min"
                return self.finish(why)

    def finish(self, why):
        a = self.a
        if a.mode == "home":
            self.log(f"done ({why}); home mode: hold released, the Mac's own settings take over; exiting")
            return 0
        if a.hand_off:
            self.release.touch()
            self.log(f"done ({why}); hand-off: hold released, the Mac may sleep on its own settings; exiting")
            return 0
        self.log(f"rest ({why}): screen off, system held, nothing changed")
        self.mac.screen_off()
        self.release.touch()
        t0 = time.time()
        why_end = f"{a.rest_max_hours:g} h cap"
        while time.time() - t0 < a.rest_max_hours * 3600:
            if self.wait(a.rest_check, screen=False):
                self.take_stop()
                why_end = "stop file"
                break
            if self.take(self.rest_end):
                why_end = "rest_end (Claude resumed)"
                break
            ii = self.mac.input_idle()
            if ii is not None and ii < (time.time() - t0) - 5 and ii < 60:
                why_end = f"input {ii:.0f} s ago: Kevin is back"
                break
        self.log(f"rest over: {why_end}; hold released; exiting")
        return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="Sleep watchdog for the Mac (see the module docstring)")
    p.add_argument("--mode", choices=("away", "home"), default="away")
    p.add_argument("--session", default="", help="only this Claude session's transcripts (default: any session)")
    p.add_argument("--idle-min", type=float, default=20)
    p.add_argument("--cpu-sec-per-min", type=float, default=25)
    p.add_argument("--screen-off-min", type=float, default=2)
    p.add_argument("--grace-sec", type=float, default=90)
    p.add_argument("--rest-max-hours", type=float, default=400)
    p.add_argument("--hand-off", action="store_true", help="when done, release the hold and let the Mac sleep instead of resting")
    p.add_argument("--force", action="store_true", help="start even though watchdog_off is set")
    p.add_argument("--tick", type=float, default=60, help=argparse.SUPPRESS)
    p.add_argument("--step", type=float, default=5, help=argparse.SUPPRESS)
    p.add_argument("--rest-check", type=float, default=30, help=argparse.SUPPRESS)
    p.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    p.add_argument("--projects", default=str(PROJECTS), help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    if sys.platform != "darwin" and not TEST:
        print("sleep_watchdog.py is the Mac's watchdog; on Windows use .tmp/sleep_watchdog.ps1")
        return 2
    return Watchdog(a).run()


if __name__ == "__main__":
    sys.exit(main())

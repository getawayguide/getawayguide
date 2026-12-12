"""Tests for tools/sleep_watchdog.py (the Mac's watchdog, 2026-12-12). Scratch only: a temp root and a temp projects folder;
SLEEP_WATCHDOG_TEST=1 runs no caffeinate or pmset, and input idle comes from <root>/.tmp/_test_input_idle.

  UNIT  ps TIME parsing; worker processes (python, node, claude, Playwright's Chromium) vs Kevin's Chrome and VS Code;
        CPU delta per process (an exit does not go negative); ioreg HIDIdleTime
  RUN   away: idle -> rest (screen off, wake_bridge.release) -> rest_end ends it; Kevin's input ends a rest;
        sleep_now rests without waiting idle-min; a stop file exits; stale flags from before the start are removed
        (the PC's 11-07 trap); watchdog_off refuses to start (3) unless --force; home mode exits when done, no rest;
        a fresh transcript write keeps it watching; the screen goes off after input idle in away mode, never at home

    python tools/test_sleep_watchdog.py
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ["SLEEP_WATCHDOG_TEST"] = "1"
import sleep_watchdog as sw  # noqa: E402

FAILS = []


def ok(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"   [{detail}]"))
    if not cond:
        FAILS.append(name)


def unit():
    ok("UNIT ps TIME: 0:01.50, 12:34.00, 1:02:03.00, 2-01:00:00", sw.parse_cputime("0:01.50") == 1.5 and sw.parse_cputime("12:34.00") == 754
       and sw.parse_cputime("1:02:03.00") == 3723 and sw.parse_cputime("2-01:00:00") == 2 * 86400 + 3600)
    workers = ["/opt/homebrew/Cellar/python@3.14/3.14.11/Frameworks/Python.framework/Versions/3.14/Resources/Python.app/Contents/MacOS/Python tools/x.py",
               "/usr/local/bin/node server.js", "/Users/k/.vscode/extensions/anthropic.claude-code-2/resources/native-binary/claude -p",
               "/Users/k/Library/Caches/ms-playwright/chromium-1200/chrome-mac/Chromium.app/Contents/MacOS/Chromium --headless",
               "python3 -m pytest", "-zsh", "/bin/zsh -c ls", "rsync -a a b"]
    others = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Visual Studio Code.app/Contents/MacOS/Electron",
              "/Applications/Visual Studio Code.app/Contents/Frameworks/Code Helper (Plugin).app/Contents/MacOS/Code Helper (Plugin)",
              "/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder", "/usr/libexec/nodeless"]
    ok("UNIT workers: python, node, claude, Playwright's Chromium, shells, rsync", all(sw.is_worker(c) for c in workers), [c for c in workers if not sw.is_worker(c)])
    ok("UNIT not workers: Kevin's Chrome, VS Code, Finder", not any(sw.is_worker(c) for c in others), [c for c in others if sw.is_worker(c)])
    ps = "  101  0:10.00 /usr/bin/python3 a.py\n  102  1:00.00 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome\n  103 0:05.00 node x\n"
    ok("UNIT parse_ps keeps workers, drops Chrome and our own pid", sw.parse_ps(ps, own_pids={103}) == {101: 10.0})
    ok("UNIT cpu_delta per process: growth counted, an exited process does not subtract, a new one counts in full",
       sw.cpu_delta({1: 10.0, 2: 50.0}, {1: 12.5, 3: 4.0}) == 6.5)
    ok("UNIT HIDIdleTime ns -> s; absent -> None", sw.parse_hid_idle('  |   "HIDIdleTime" = 2500000000\n') == 2.5 and sw.parse_hid_idle("nope") is None)


class Run:
    """one watchdog in a subprocess against a scratch tree"""

    def __init__(self, *extra, flags=(), input_idle=1e9, d=None):
        self.d = d or Path(tempfile.mkdtemp(prefix="swd-"))
        self.root, self.proj = self.d / "root", self.d / "projects"
        self.tmp = self.root / ".tmp"
        for p in (self.tmp, self.root / "Drafts", self.root / "Images" / "web", self.proj / "p"):
            p.mkdir(parents=True, exist_ok=True)
        old = time.time() - 3600
        for n in flags:
            (self.tmp / n).write_text("x")
            os.utime(self.tmp / n, (old, old))
        self.set_input(input_idle)
        args = [sys.executable, str(HERE / "sleep_watchdog.py"), "--root", str(self.root), "--projects", str(self.proj),
                "--tick", "0.3", "--step", "0.05", "--rest-check", "0.1", "--grace-sec", "0.2", "--idle-min", "0.02",
                "--cpu-sec-per-min", "1e9", "--screen-off-min", "0.01", *extra]
        self.p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=dict(os.environ, SLEEP_WATCHDOG_TEST="1"))

    def set_input(self, sec):
        (self.tmp / "_test_input_idle").write_text(str(sec))

    def log(self):
        f = self.tmp / "sleep_watchdog.log"
        return f.read_text() if f.exists() else ""

    def until(self, text, timeout=8):
        end = time.time() + timeout
        while time.time() < end:
            if text in self.log():
                return True
            time.sleep(0.05)
        return False

    def done(self, timeout=8):
        try:
            return self.p.wait(timeout)
        except subprocess.TimeoutExpired:
            self.p.kill()
            return None


def runs():
    r = Run()
    rested = r.until("rest (idle)")
    released = (r.tmp / "wake_bridge.release").exists()
    (r.tmp / "rest_end").write_text("")
    code = r.done()
    ok("RUN away: idle -> rest (wake_bridge.release made) -> rest_end ends it, exit 0",
       rested and released and code == 0 and "rest over: rest_end (Claude resumed)" in r.log() and not (r.tmp / "rest_end").exists(), r.log())

    r = Run()
    r.until("rest (idle)")
    time.sleep(0.3)
    r.set_input(1)
    code = r.done()
    ok("RUN away: Kevin's input ends a rest", code == 0 and "Kevin is back" in r.log(), r.log())

    r = Run("--idle-min", "50")
    time.sleep(0.2)
    (r.tmp / "sleep_now").write_text("")
    rested = r.until("rest (sleep_now)")
    (r.tmp / "sleep_watchdog.stop").write_text("")
    code = r.done()
    ok("RUN sleep_now rests without waiting idle-min; a stop file ends the rest", rested and code == 0 and "rest over: stop file" in r.log(), r.log())

    r = Run("--idle-min", "50")
    started = r.until("start mac")
    (r.tmp / "sleep_watchdog.stop").write_text("")
    code = r.done()
    ok("RUN a stop file while watching exits 0 and is removed", started and code == 0 and "stop file seen" in r.log()
       and not (r.tmp / "sleep_watchdog.stop").exists(), r.log())

    r = Run("--idle-min", "50", flags=("sleep_watchdog.stop", "sleep_now", "rest_end"))
    started = r.until("start mac")
    time.sleep(1.0)
    alive = r.p.poll() is None
    (r.tmp / "sleep_watchdog.stop").write_text("")
    r.done()
    first = r.log().splitlines()[0] if r.log() else ""
    ok("RUN stale stop/sleep_now/rest_end from before the start are removed, and do not stop or rest this one",
       started and alive and "stale sleep_watchdog.stop, sleep_now, rest_end removed" in first and "rest (" not in r.log(), r.log())

    r = Run(flags=("watchdog_off",))
    code = r.done()
    ok("RUN watchdog_off set (the phone's Off): refuses to start, exit 3", code == 3 and "not started: watchdog_off" in r.log(), r.log())
    r = Run("--force", "--idle-min", "50", flags=("watchdog_off",))
    started = r.until("start mac")
    (r.tmp / "sleep_watchdog.stop").write_text("")
    r.done()
    ok("RUN --force starts despite watchdog_off", started, r.log())

    a = Run()
    rested = a.until("rest (idle)")
    b = Run("--idle-min", "50", d=a.d)
    (a.tmp / "rest_end").write_text("")          # at once, while the new one may still be starting: it must not eat it
    end = time.time() + 8
    while time.time() < end and b.log().count("start mac") < 2:
        time.sleep(0.05)
    b_started = b.log().count("start mac") == 2 and "stale rest_end" not in b.log()
    a_code = a.done()
    b_alive = b.p.poll() is None
    (b.tmp / "sleep_watchdog.stop").write_text("")
    b.done()
    ok("RUN ending a rest the runbook's way: a NEW watchdog starts while the old one rests, rest_end ends only the old one",
       rested and b_started and a_code == 0 and b_alive and a.log().count("rest over: rest_end") == 1, a.log())

    r = Run("--mode", "home")
    code = r.done()
    ok("RUN home: done -> exits, no rest, no screen off", code == 0 and "home mode: hold released" in r.log() and "rest (" not in r.log(), r.log())

    r = Run("--idle-min", "0.05")
    tr = r.proj / "p" / "s.jsonl"
    end = time.time() + 2.0
    while time.time() < end:
        tr.write_text("x")
        time.sleep(0.1)
    still = "rest (" not in r.log()
    rested = r.until("rest (idle)")
    (r.tmp / "rest_end").write_text("")
    r.done()
    ok("RUN a transcript being written keeps it watching; quiet afterwards -> rest", still and rested, r.log())

    r = Run("--idle-min", "0.05")
    d = r.root / "Drafts" / "a.html"
    end = time.time() + 2.0
    while time.time() < end:
        d.write_text("x")
        time.sleep(0.1)
    still = "rest (" not in r.log()
    r.until("rest (idle)")
    (r.tmp / "rest_end").write_text("")
    r.done()
    ok("RUN an output file being written (Drafts/) keeps it watching", still, r.log())


def screen():
    """the screen logic in-process with a fake Mac"""
    import argparse

    class Fake(sw.Mac):
        def __init__(self, idle):
            self.idle, self.offs, self.hold = idle, 0, None

        def input_idle(self):
            return self.idle

        def screen_off(self):
            self.offs += 1

    for mode, want in (("away", 1), ("home", 0)):
        d = Path(tempfile.mkdtemp(prefix="swd-"))
        a = argparse.Namespace(root=str(d), projects=str(d), mode=mode, screen_off_min=2, step=0.01, idle_min=20, session="")
        f = Fake(130)
        w = sw.Watchdog(a, mac=f)
        w._last_ii, w._blanked = None, False
        for _ in range(3):
            w.screen_tick()
        f.idle = 5
        w.screen_tick()
        f.idle = 125
        w.screen_tick()
        ok(f"RUN screen ({mode}): off after 2 min input idle, once per idle stretch, again after new input" if mode == "away"
           else "RUN screen (home): never turned off", f.offs == (2 if mode == "away" else 0), f.offs)


if __name__ == "__main__":
    unit()
    runs()
    screen()
    print(f"\n{'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAILED'}")
    sys.exit(1 if FAILS else 0)

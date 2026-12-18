"""Install the blog's scheduled jobs (tools/jobs.json) on this machine (Blog Cloud Plan, 2026-11-30).

    python tools/install_jobs.py                 the plan: each job, whether it applies here, the exact command
    python tools/install_jobs.py --print         also print the launchd plist / crontab lines it would write
    python tools/install_jobs.py --install [--only a,b]     write them (macOS: ~/Library/LaunchAgents + launchctl;
                                                             Linux: a marked block in the user's crontab)
    python tools/install_jobs.py --uninstall [--only a,b]   remove only what this tool installed

A job whose "installer" names this OS (blog-cloud-sync on macOS: get apps/tools/sync_service.py, which writes its
own LaunchAgent io.getawayguide.blogsync with --log and low-priority I/O) is installed by running that tool with
install / remove, never as a second plist of this tool's (2026-12-11: both would have run the sync every 5 minutes).

Windows: the jobs already exist in Task Scheduler (windows_task in jobs.json) and this tool never creates,
changes or deletes a task there; it only reports whether each one is present. Nothing in the plan touches
the network or starts a job.
"""
import argparse
import json
import os
import plistlib
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths        # noqa: E402
import xplat        # noqa: E402

# the list names personal jobs beside the blog's, so it lives in the private drafts repo (Drafts/cloud/tools/jobs.json);
# a copy in tools/ (the XPS, a link the cloud setup makes) still wins
JOBS = next((p for p in (paths.ROOT / "tools" / "jobs.json", paths.ROOT / "Drafts" / "cloud" / "tools" / "jobs.json")
             if p.is_file()), paths.ROOT / "tools" / "jobs.json")
LABEL = "io.getawayguide."
CRON_BEGIN, CRON_END = "# >>> getawayguide jobs (tools/install_jobs.py) >>>", "# <<< getawayguide jobs <<<"
LOGS = paths.META / "jobs"
DAYS = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}


def load(only=None):
    jobs = json.loads(JOBS.read_text(encoding="utf-8"))["jobs"]
    if only:
        want = set(only)
        jobs = [j for j in jobs if j["name"] in want]
    return jobs


def _x(s, python=None):
    sub = {"{python}": python or sys.executable, "{repo}": str(paths.ROOT), "{projects}": str(paths.PROJECTS)}
    for k, v in sub.items():
        s = s.replace(k, v)
    return str(Path(s)) if ("/" in s or "\\" in s) and not s.startswith("-") else s


def expand(job, python=None):
    return [_x(a, python) for a in job["command"]], _x(job.get("cwd") or "{repo}", python)


def installer(job, python=None):
    """the argv of the tool that installs this job on this OS itself (append install / remove), or None"""
    argv = (job.get("installer") or {}).get(xplat.OS_NAME)
    return [_x(a, python) for a in argv] if argv else None


def applies(job):
    return xplat.OS_NAME in job.get("os", []) and job.get("status") != "expired"


def _hm(s):
    h, m = s.split(":")
    return int(h), int(m)


MAC_PATH = "/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


def plist(job):
    argv, cwd = expand(job)
    sch = job["schedule"]
    d = {"Label": LABEL + job["name"], "ProgramArguments": argv, "WorkingDirectory": cwd,
         "StandardOutPath": str(LOGS / (job["name"] + ".log")), "StandardErrorPath": str(LOGS / (job["name"] + ".err")),
         "ProcessType": "Background",
         # laptop stress test 2026-12-18 (F21): launchd starts a job with PATH=/usr/bin:/bin:/usr/sbin:/sbin, so Homebrew's
         # tools (gh, git-lfs, node) were not found and the pre-push guard's private-repo check was skipped without a word
         "EnvironmentVariables": {"PATH": MAC_PATH}}
    if "every_minutes" in sch:
        d["StartInterval"] = int(sch["every_minutes"]) * 60
    if "daily" in sch:
        h, m = _hm(sch["daily"])
        d["StartCalendarInterval"] = {"Hour": h, "Minute": m}
    if "weekly" in sch:
        day, hm = sch["weekly"].split()
        h, m = _hm(hm)
        d["StartCalendarInterval"] = {"Weekday": DAYS[day.lower()[:3]], "Hour": h, "Minute": m}
    if sch.get("at_login"):
        d["RunAtLoad"] = True
    if sch.get("on_mount"):             # whenever a volume mounts (the offline backup drive)
        d["StartOnMount"] = True
    return plistlib.dumps(d)


def cron_line(job):
    argv, cwd = expand(job)
    sch = job["schedule"]
    if "every_minutes" in sch:
        n = int(sch["every_minutes"])
        when = "*/%d * * * *" % n if n < 60 else "0 */%d * * *" % (n // 60)
    elif "daily" in sch:
        h, m = _hm(sch["daily"])
        when = "%d %d * * *" % (m, h)
    elif "weekly" in sch:
        day, hm = sch["weekly"].split()
        h, m = _hm(hm)
        when = "%d %d * * %d" % (m, h, DAYS[day.lower()[:3]])
    else:
        return None
    log = shlex.quote(str(LOGS / (job["name"] + ".log")))
    return "%s cd %s && %s >> %s 2>&1  # %s" % (when, shlex.quote(cwd), " ".join(shlex.quote(a) for a in argv), log,
                                             job["name"])


def windows_tasks():
    try:
        r = subprocess.run(["schtasks", "/query", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=60,
                           **xplat.nowin())
    except (OSError, subprocess.TimeoutExpired):
        return None
    names = set()
    for line in r.stdout.splitlines():
        f = line.split('","')
        if f:
            names.add(f[0].strip('"').lstrip("\\"))
    return names


def plan(jobs, show=False):
    have = windows_tasks() if xplat.IS_WIN else None
    for j in jobs:
        argv, cwd = expand(j)
        here = applies(j)
        state = "applies here" if here else ("not on %s" % xplat.OS_NAME if j.get("status") != "expired" else "expired")
        if xplat.IS_WIN:
            wt = j.get("windows_task")
            state = ("Task Scheduler: '%s' %s (left alone)" % (wt, "present" if have and wt in have else "NOT FOUND")
                     if wt else "no Windows task (by design)")
        print("%-16s %-14s %s" % (j["name"], json.dumps(j["schedule"]), state))
        print("%16s cmd: %s" % ("", " ".join(shlex.quote(a) for a in argv)))
        inst = installer(j)
        if inst and here and not xplat.IS_WIN:
            print("%16s installed by: %s install" % ("", " ".join(shlex.quote(a) for a in inst)))
        elif show and here and not xplat.IS_WIN:
            print(plist(j).decode() if xplat.IS_MAC else (cron_line(j) or "(no cron form)"))


def install_mac(jobs, remove=False):
    agents = Path.home() / "Library" / "LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    uid = os.getuid()
    for j in jobs:
        p = agents / (LABEL + j["name"] + ".plist")
        inst = installer(j)
        if p.exists():
            subprocess.run(["launchctl", "bootout", "gui/%d" % uid, str(p)], capture_output=True)
            if remove or inst:              # a job with its own installer keeps no plist of this tool's
                p.unlink()
                print("removed", p)
        if inst and (applies(j) or remove):
            r = subprocess.run(inst + ["remove" if remove else "install"], capture_output=True, text=True)
            print(("%s by %s" % ("removed" if remove else "installed", Path(inst[-1]).name)) if r.returncode == 0 else
                  "%s failed: %s" % (Path(inst[-1]).name, (r.stderr or r.stdout).strip()[-300:]))
            continue
        if remove or not applies(j):
            continue
        p.write_bytes(plist(j))
        r = subprocess.run(["launchctl", "bootstrap", "gui/%d" % uid, str(p)], capture_output=True, text=True)
        print("installed" if r.returncode == 0 else "written, launchctl said: " + (r.stderr or "").strip(), p)


def install_cron(jobs, remove=False):
    LOGS.mkdir(parents=True, exist_ok=True)
    cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    lines = cur.stdout.splitlines() if cur.returncode == 0 else []
    names = {j["name"] for j in jobs}
    out, block, inside = [], [], False
    for ln in lines:
        if ln == CRON_BEGIN:
            inside = True
            continue
        if ln == CRON_END:
            inside = False
            continue
        (block if inside else out).append(ln)
    block = [ln for ln in block if ln.rsplit("# ", 1)[-1] not in names]      # ours, being replaced or removed
    if not remove:
        block += [c for c in (cron_line(j) for j in jobs if applies(j)) if c]
    if block:
        out += [CRON_BEGIN] + block + [CRON_END]
    r = subprocess.run(["crontab", "-"], input="\n".join(out) + "\n", text=True, capture_output=True)
    print("crontab updated" if r.returncode == 0 else "crontab failed: " + r.stderr.strip())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--print", dest="show", action="store_true")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--only", default="")
    a = ap.parse_args(argv)
    xplat.stdout_utf8()
    jobs = load([s for s in a.only.split(",") if s] or None)
    if not (a.install or a.uninstall):
        plan(jobs, a.show)
        return 0
    if xplat.IS_WIN:
        print("Windows: the jobs live in Task Scheduler and this tool does not change them.")
        plan(jobs)
        return 0
    if xplat.IS_MAC:
        install_mac(jobs, remove=a.uninstall)
    else:
        install_cron(jobs, remove=a.uninstall)
    return 0


if __name__ == "__main__":
    sys.exit(main())

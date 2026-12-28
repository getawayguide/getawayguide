#!/usr/bin/env python3
"""Offline backup of the blog, its drafts, the editor, Claude's memory, the get apps, the journals and the photo
library onto the external drive (Kevin, 2026-12-01: "build a tool to back up website draft and supporting files and
tools offline"; then "it should replace old versions of the files with the latest on Git. basically meant to tie to
it except for things like videos which we need to keep on the backup at all times"; then "secrets are fine since it
is my personal drive that we're saving to").

Offline means a full, restorable copy on the Seagate Backup Plus (D: on the XPS), no cloud involved: if the PC,
GitHub and the cloud were all lost, a fresh Windows PC or Mac can bring everything back from the drive alone
(D:\\Projects\\RESTORE.md says how, and is rewritten on every run).

    python tools/offline_backup.py                     back up every set (needs the drive)
    python tools/offline_backup.py --dry-run           sizes and counts only, nothing written to the drive
    python tools/offline_backup.py --sets site,git     only these sets
    python tools/offline_backup.py --if-due 7          for automation: exit 0 quietly when the drive is not plugged
                                                       in, or every set had a good backup in the last 7 days
    python tools/offline_backup.py status [--check]    last good backup per set and its age (--check: exit 1 if any
                                                       set is over 7 days old or never ran)
    options: --dest PATH (default D:\\Projects; BLOG_OFFLINE_DEST), --no-secrets, --allow-removals

THE SETS (each named, pick with --sets)
  site      MIRROR  the Travel Blog working tree -> Travel Blog\\ (Drafts\\, tools\\, workflows\\, .claude\\,
                    editor.html, .git\\, Images\\ ...). Drafts\\ is SHA-256 checked in full on every run.
                    Images\\ (the photo originals) is KEEP-ALWAYS inside it: never removed, never superseded; only
                    Images\\web\\ (regenerated tiers) mirrors. A changed original's old copy goes to
                    _replaced_originals\\<date>\\, which is never pruned.
  git       BUNDLES verified `git bundle create --all` of the site repo, the Drafts repo and the get apps repo (it has
                    no remote at all) -> _git\\. Only the newest verified bundle per repo is kept; a bundle whose repo
                    has not changed is re-hashed against its record instead of rebuilt.
  claude    MIRROR  every ~/.claude/projects/*/memory folder, and the user-level skills, agents, commands and
                    settings -> Claude\\. Session transcripts (*.jsonl) and the Claude login are never copied.
  getapps   MIRROR  ~/Projects/get apps -> get apps\\
  journals  KEEP    OneDrive/Documents/Travel Journals -> Travel Journals\\ (SHA-256 checked in full)
  photos    KEEP    ~/Backup -> Photo Library\\ , VIDEO FILES SKIPPED: they live only on the drive (tools/move_videos.py)
  anki      MIRROR  Anki's data folder (%APPDATA%\\Anki2): each profile's collection, collection.media\\ and Anki's own
                    backups\\, plus prefs21.db -> Anki2\\. The SQLite files are copied with the online backup API (never
                    raw, even with Anki open) and checked with PRAGMA integrity_check; everything else SHA-256.
  Secrets (.env, credentials*.json, token.json, *-token.json, client_secret*.json, .dev.vars) found in site and
  getapps go to _secrets\\<set folder>\\<same path>, mirrored like the rest. --no-secrets leaves them out.

MIRROR: the drive matches the PC (what is in git plus uncommitted work). Changed files are replaced, files deleted on
the PC are removed from the drive. KEEP: add and update, never remove. In both, a file that is replaced or removed is
MOVED to _superseded\\<yyyy-mm-dd>\\<same path>, never deleted; _superseded day folders older than 30 days are pruned
at the start of each run. Two guards so a wiped or broken PC folder cannot wipe the drive:
  * a mirror set that would remove more than 5% of its files, or more than 500, removes nothing: the list is printed
    and logged and the run exits 3. Look at it, then rerun with --allow-removals.
  * the video store (paths.VIDEO_DIR) and Photo Library\\ are never a mirror target; video files there are never touched.

VERIFICATION: every file's size is compared after the run. SHA-256 (source vs drive) for every new or changed file,
for all of Drafts\\, Claude\\ and Travel Journals\\, and every bundle (git-verified when made, re-hashed against its
record on every run). Logs (JSON + text: counts, bytes, time, failures, skipped files) go to
<dest>\\_offline_backup\\logs\\ and .tmp/offline_backup/. Exit codes: 0 ok, 1 failures, 2 refused (no drive, no space,
already running), 3 removals held by the guard.

Not copied (disposable or reproducible): see EXCLUDE_* below. Writes UTF-8 without a BOM. Never touches the PC side.
"""
import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths  # noqa: E402
import xplat  # noqa: E402

ROOT = paths.ROOT
SET_ORDER = ["site", "git", "claude", "getapps", "journals", "photos", "anki"]
SET_TITLES = {
    "site": "The site and the editor (Travel Blog working tree)",
    "git": "Git history (verified bundles)",
    "claude": "Claude's memory, skills and settings",
    "getapps": "The get apps folder",
    "journals": "Travel Journals",
    "photos": "Photo Library (videos skipped)",
    "anki": "Anki (collection, media, Anki's own backups)",
}
CASE_INSENSITIVE = xplat.IS_WIN or xplat.IS_MAC      # NTFS, APFS and exFAT as normally formatted
MTIME_SLACK_NS = 2_000_000_000                         # exFAT/FAT keep 2-second times
SUPERSEDED_DAYS = 30
GUARD_FILES, GUARD_FRACTION = 500, 0.05
DUE_DAYS = 7
PART = ".obk-part"                                     # a copy in progress; never a real file
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".3gp"}           # the same list tools/move_videos.py moves to the drive

# ---------------------------------------------------------------------------------------------- exclusions
# Anywhere in a tree: caches and build output that a tool or package manager rebuilds.
EXCLUDE_DIR_NAMES = {"__pycache__", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".wrangler",
                     ".venv", "venv", ".parcel-cache"}
# "._*": the AppleDouble files macOS writes beside every file with extended attributes on exFAT (the drive since
# 2026-12-12). Out of scope on both sides: never copied, never counted as extra on the drive, never moved away.
EXCLUDE_FILE_GLOBS = ["*.pyc", "*.pyo", "Thumbs.db", "desktop.ini", ".DS_Store", "._*", "~$*", "*" + PART]
# Per tree (paths relative to its root). The first three are the robocopy job's exclusions; the rest are caches.
EXCLUDE_SITE = [".tmp/hero_picker_cache", ".tmp/craft", ".tmp/screenshots",     # as the robocopy job had them
                ".tmp/bgfit_cache", ".tmp/outline_cache",                       # rebuilt by fit_backgrounds / outline
                ".tmp/photo_editor/thumbs",                                     # the photo server's thumbnail cache
                ".tmp/photo_editor/models",                                     # the dictation model, re-downloaded
                ".tmp/offline_backup"]                                          # this tool's own logs
# Inside a MIRROR set, these stay KEEP-ALWAYS: never removed, never moved to _superseded (Kevin's rule: photo
# originals are never modified, and an original deleted from the PC may exist nowhere else). A changed or case-renamed
# original's old copy goes to _replaced_originals/<date>/<path>, which is never pruned.
KEEP_SITE = ["images/"]
KEEP_SITE_EXCEPT = ["images/web/"]                      # the web tiers are regenerated: they mirror normally
REPLACED_ORIGINALS = "_replaced_originals"
ANKI_DBS = ["collection.anki2", "collection.media.db2", "prefs21.db"]     # SQLite: never copied raw
EXCLUDE_GETAPPS = [".tmp/deploy"]                                               # rebuilt by tools/deploy.py each deploy
# Files that hold keys. They go to _secrets/ (or nowhere with --no-secrets), never into the set folder.
SECRET_GLOBS = [".env", ".env.*", ".dev.vars", ".dev.vars.*", "credentials*.json", "token.json", "*-token.json",
                "*_token.json", "client_secret*.json", "service-account*.json"]
# ~/.claude: only these. Never *.jsonl (transcripts), never .credentials.json (the login: `claude login` again).
CLAUDE_USER_DIRS = ["skills", "agents", "commands", "output-styles", "hooks"]
CLAUDE_USER_FILES = ["settings.json", "settings.local.json", "CLAUDE.md", "keybindings.json",
                     "plugins/known_marketplaces.json", "plugins/installed_plugins.json"]


class Refused(Exception):
    """The run must not start (no drive, no space, a guard). Exit 2."""


# ---------------------------------------------------------------------------------------------- config
def default_dest():
    v = os.environ.get("BLOG_OFFLINE_DEST")
    if v:
        return Path(v).expanduser()
    if xplat.IS_WIN:
        return Path(r"D:\Projects")
    if xplat.IS_MAC:
        hits = sorted(Path("/Volumes").glob("Seagate*"))
        return (hits[0] if hits else Path("/Volumes/Seagate")) / "Projects"
    return Path("/media") / os.environ.get("USER", "user") / "Seagate" / "Projects"


def default_anki_dir():
    """Anki's data folder: %APPDATA%\\Anki2 on Windows, ~/Library/Application Support/Anki2 on a Mac."""
    if xplat.IS_WIN:
        return Path(os.environ.get("APPDATA") or paths.HOME / "AppData" / "Roaming") / "Anki2"
    if xplat.IS_MAC:
        return paths.HOME / "Library" / "Application Support" / "Anki2"
    return paths.HOME / ".local" / "share" / "Anki2"


class Config:
    """Every location the tool reads or writes. The defaults are the real ones; tests pass temp folders."""

    def __init__(self, dest=None, site_root=None, getapps_root=None, claude_home=None, journals_dir=None,
                 photos_dir=None, video_dir="default", local_dir=None, now=None, snapshot=True, anki_dir=None):
        self.dest = Path(dest) if dest else default_dest()
        self.site_root = Path(site_root) if site_root else paths.ROOT
        self.getapps_root = Path(getapps_root) if getapps_root else paths.PROJECTS / "get apps"
        self.claude_home = Path(claude_home) if claude_home else paths.HOME / ".claude"
        self.journals_dir = Path(journals_dir) if journals_dir else paths.JOURNALS_DIR   # OneDrive/Documents/...; iCloud Drive on a Mac
        self.photos_dir = Path(photos_dir) if photos_dir else paths.BACKUP
        self.anki_dir = Path(anki_dir) if anki_dir else default_anki_dir()
        self.video_dir = paths.VIDEO_DIR if video_dir == "default" else (Path(video_dir) if video_dir else None)
        self.local_dir = Path(local_dir) if local_dir else paths.ROOT / ".tmp" / "offline_backup"
        self.now = now or dt.datetime.now()
        self.snapshot = snapshot                  # pip freeze + versions into the drive's environment/

    @property
    def meta(self):
        return self.dest / "_offline_backup"

    @property
    def superseded(self):
        return self.dest / "_superseded"


class Target:
    """One source folder copied to one folder on the drive."""

    def __init__(self, set_name, src, dest_rel, mode, exclude=(), include=None, full_hash=None,
                 secrets_rel=None, skip_video=False, keep_always=(), keep_except=(), sqlite_names=()):
        self.set_name, self.src, self.dest_rel, self.mode = set_name, Path(src), dest_rel, mode
        self.exclude = [e.lower() for e in exclude]
        self.include = include                    # callable(rel, is_dir) -> bool, or None for everything
        self.full_hash = full_hash or (lambda rel: False)
        self.secrets_rel = secrets_rel            # where secret files go, relative to dest; None = not a secrets tree
        self.skip_video = skip_video
        self.keep_always = [k.lower() for k in keep_always]
        self.keep_except = [k.lower() for k in keep_except]
        self.sqlite_names = {n.lower() for n in sqlite_names}

    def is_db(self, rel):
        """A live SQLite database: copied with the online backup API and checked with PRAGMA integrity_check."""
        return rel.rsplit("/", 1)[-1].lower() in self.sqlite_names

    def is_kept(self, rel):
        """True for a path that is add-and-update only even inside a mirror set (photo originals)."""
        low = rel.lower()
        return any(low.startswith(k) for k in self.keep_always) and not any(low.startswith(k) for k in self.keep_except)

    def classify(self, rel, is_dir):
        """None (not part of the backup), "file" or "secret"; for a folder, truthy means walk into it."""
        name = rel.rsplit("/", 1)[-1]
        low = rel.lower()
        if is_dir:
            if name in EXCLUDE_DIR_NAMES:
                return None
            if any(low == e or low.startswith(e + "/") for e in self.exclude):
                return None
            if self.include and not self.include(rel, True):
                return None
            return "dir"
        if any(fnmatch.fnmatchcase(name, g) for g in EXCLUDE_FILE_GLOBS):
            return None
        if any(low.startswith(e + "/") for e in self.exclude):
            return None
        if self.include and not self.include(rel, False):
            return None
        if self.skip_video and os.path.splitext(name)[1].lower() in VIDEO_EXT:
            return "video"
        if self.secrets_rel is not None and any(fnmatch.fnmatch(name.lower(), g.lower()) for g in SECRET_GLOBS):
            return "secret"
        return "file"


def _claude_user_include(rel, is_dir):
    top = rel.split("/", 1)[0]
    if rel.endswith(".jsonl") or rel.split("/")[-1] == ".credentials.json":
        return False
    if is_dir:
        return top in CLAUDE_USER_DIRS or (rel == "plugins")
    return top in CLAUDE_USER_DIRS or rel in CLAUDE_USER_FILES


def _anki_include(root):
    """Anki2/: every profile folder (the ones holding collection.anki2: the collection, collection.media/, Anki's own
    backups/) plus prefs21.db, which lists the profiles. Not addons21/ (reinstalled from AnkiWeb) or logs/. Never a
    -wal/-shm/-journal file: the online backup copies the database's committed state, WAL included."""
    root = Path(root)
    profiles = {p.name for p in root.iterdir() if (p / "collection.anki2").is_file()} if root.is_dir() else set()

    def inc(rel, is_dir):
        top = rel.split("/", 1)[0]
        if rel.endswith(("-wal", "-shm", "-journal")):
            return False
        if top in profiles:
            return True
        return (not is_dir) and rel == "prefs21.db"
    return inc


def _no_jsonl(rel, is_dir):
    return is_dir or not rel.endswith(".jsonl")


def build_sets(cfg):
    """{set name: [Target, ...]} for the file sets, {"git": [(key, repo path), ...]} for the bundles."""
    sets = {
        "site": [Target("site", cfg.site_root, "Travel Blog", "mirror", EXCLUDE_SITE,
                        full_hash=lambda rel: rel.lower().startswith("drafts/"), secrets_rel="_secrets/Travel Blog",
                        keep_always=KEEP_SITE, keep_except=KEEP_SITE_EXCEPT)],
        "getapps": [Target("getapps", cfg.getapps_root, "get apps", "mirror", EXCLUDE_GETAPPS,
                           secrets_rel="_secrets/get apps")],
        "journals": [Target("journals", cfg.journals_dir, "Travel Journals", "keep", full_hash=lambda rel: True)],
        "photos": [Target("photos", cfg.photos_dir, "Photo Library", "keep", skip_video=True)],
        "anki": [Target("anki", cfg.anki_dir, "Anki2", "mirror", include=_anki_include(cfg.anki_dir),
                        full_hash=lambda rel: True, sqlite_names=ANKI_DBS)],
    }
    claude = []
    proj = cfg.claude_home / "projects"
    if proj.is_dir():
        for p in sorted(proj.iterdir()):
            if (p / "memory").is_dir():
                claude.append(Target("claude", p / "memory", "Claude/projects/%s/memory" % p.name, "mirror",
                                     include=_no_jsonl, full_hash=lambda rel: True))
    claude.append(Target("claude", cfg.claude_home, "Claude/user", "mirror", include=_claude_user_include,
                         full_hash=lambda rel: True))
    sets["claude"] = claude
    repos = [("travel-blog", cfg.site_root), ("drafts", cfg.site_root / "Drafts"), ("get-apps", cfg.getapps_root)]
    sets["git"] = [(k, p) for k, p in repos if (p / ".git").exists()]
    return sets


# ---------------------------------------------------------------------------------------------- small helpers
def now_iso(cfg=None):
    return (cfg.now if cfg else dt.datetime.now()).isoformat(timespec="seconds")


def key_of(rel):
    rel = paths.nfc(rel)
    return rel.casefold() if CASE_INSENSITIVE else rel


def sha256_file(path, buf=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(buf)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def write_text(path, text):
    """UTF-8, no BOM, LF line ends, atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".%d.tmp" % os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def gb(n):
    return "%.2f GB" % (n / 1e9) if n >= 1e8 else "%.1f MB" % (n / 1e6)


def inside(child, parent):
    try:
        Path(os.path.abspath(child)).relative_to(os.path.abspath(parent))
        return True
    except ValueError:
        return False


def _force_rm(func, p, *_):
    try:
        os.chmod(p, stat.S_IWRITE)
        func(p)
    except OSError:
        pass


def rmtree(path):
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_force_rm)
    else:                                                       # pragma: no cover
        shutil.rmtree(path, onerror=_force_rm)


def free_bytes(path):
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free


# ---------------------------------------------------------------------------------------------- the drive
def check_dest(cfg, write=True):
    """Refuse, with a clear message, unless the drive is plugged in and the folder is there (and writable)."""
    dest = cfg.dest
    if xplat.IS_WIN:
        anchor = Path(dest.drive + "\\") if dest.drive else None
        if anchor and not anchor.exists():
            raise Refused("The backup drive is not connected: %s is missing. Plug in the Seagate Backup Plus "
                          "(it mounts as %s) and run this again." % (anchor, dest.drive))
    elif str(dest).startswith("/Volumes/"):
        vol = Path("/Volumes") / Path(str(dest)[len("/Volumes/"):]).parts[0]
        if not vol.exists():
            raise Refused("The backup drive is not connected: %s is missing. Plug in the Seagate Backup Plus, "
                          "or pass --dest." % vol)
    if not dest.is_dir():
        raise Refused("%s does not exist. The drive is there but this folder is not: is it the right drive? "
                      "(For a new drive, make the folder by hand first.)" % dest)
    if write:
        probe = cfg.meta / (".write-test-%d" % os.getpid())
        try:
            probe.parent.mkdir(parents=True, exist_ok=True)
            probe.write_bytes(b"ok")
            probe.unlink()
        except OSError as e:
            raise Refused("Cannot write to %s (%s). On a Mac an NTFS drive is read-only: see RESTORE.md, "
                          "'Running the backup from a Mac'." % (dest, e))


def check_layout(cfg, sets):
    """The video store and Photo Library are never a mirror target, and no source holds the destination."""
    protected = [cfg.dest / "Photo Library"] + ([cfg.video_dir] if cfg.video_dir else [])
    for name, targets in sets.items():
        if name == "git":
            continue
        for t in targets:
            d = cfg.dest / t.dest_rel
            dests = [d] + ([cfg.dest / t.secrets_rel] if t.secrets_rel else [])
            if t.mode == "mirror":
                for dd in dests:
                    for p in protected:
                        if inside(dd, p) or inside(p, dd):
                            raise Refused("Refusing: mirror set '%s' would write into %s, which holds the videos "
                                          "and Photo Library. Mirror sets never touch it." % (name, p))
            if inside(cfg.dest, t.src):
                raise Refused("Refusing: the destination %s is inside the source %s." % (cfg.dest, t.src))


class Lock:
    def __init__(self, cfg):
        self.path = cfg.meta / "run.lock"

    def __enter__(self):
        if self.path.exists():
            try:
                pid = int(json.loads(self.path.read_text(encoding="utf-8")).get("pid", 0))
            except (OSError, ValueError):
                pid = 0
            if pid and pid != os.getpid() and xplat.pid_alive(pid):
                raise Refused("Another offline backup is running (pid %d). Wait for it to finish." % pid)
        write_text(self.path, json.dumps({"pid": os.getpid(), "started": now_iso()}))
        return self

    def __exit__(self, *a):
        try:
            self.path.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------------------------- scanning
def walk(root, classify):
    """{key: (rel, size, mtime_ns)} of files, the same of secrets, counts, and what could not be read."""
    files, secrets, skipped = {}, {}, []
    counts = {"excluded": 0, "videos": 0, "video_bytes": 0}
    if not Path(root).is_dir():
        return files, secrets, counts, skipped
    stack = [""]
    while stack:
        rel_dir = stack.pop()
        d = os.path.join(root, rel_dir) if rel_dir else str(root)
        try:
            it = os.scandir(d)
        except OSError as e:
            skipped.append({"path": rel_dir, "reason": "folder unreadable: %s" % e.strerror})
            continue
        with it:
            for e in it:
                rel = "%s/%s" % (rel_dir, e.name) if rel_dir else e.name
                try:
                    if e.is_symlink() or (getattr(e, "is_junction", None) and e.is_junction()):
                        if classify(rel, e.is_dir(follow_symlinks=True)):
                            skipped.append({"path": rel, "reason": "link (not followed)"})
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if classify(rel, True):
                            stack.append(rel)
                        else:
                            counts["excluded"] += 1
                        continue
                    kind = classify(rel, False)
                    if not kind:
                        counts["excluded"] += 1
                        continue
                    st = e.stat(follow_symlinks=False)
                    if kind == "video":
                        counts["videos"] += 1
                        counts["video_bytes"] += st.st_size
                        continue
                    (secrets if kind == "secret" else files)[key_of(rel)] = (rel, st.st_size, st.st_mtime_ns)
                except OSError as ex:
                    skipped.append({"path": rel, "reason": "unreadable: %s" % (ex.strerror or ex)})
    return files, secrets, counts, skipped


def dest_classifier(t, secrets_tree=False):
    """What counts as 'in the backup' on the drive side: the same rules as the source, so an excluded folder an
    older job left there is out of scope (never removed), and secret files never count as part of the set folder."""
    if secrets_tree:
        return lambda rel, is_dir: None if (not is_dir and rel.endswith(PART)) else ("dir" if is_dir else "file")

    def c(rel, is_dir):
        k = t.classify(rel, is_dir)
        return None if k in ("secret", "video") else k
    return c


class Pair:
    """A source listing against a drive folder: what to add, replace, check and remove."""

    def __init__(self, t, label, src_root, src_files, dest_root, dest_files, full_hash, mirror, kept=None):
        self.t, self.label, self.src_root, self.dest_root = t, label, Path(src_root), Path(dest_root)
        self.src, self.dst, self.full_hash, self.mirror = src_files, dest_files, full_hash, mirror
        self.new, self.changed, self.check, self.remove = [], [], [], []
        self.is_db = getattr(t, "is_db", lambda rel: False) if not label.startswith("_secrets/") else (lambda rel: False)
        for k, (rel, size, mt) in src_files.items():
            d = dest_files.get(k)
            if d is None:
                self.new.append(k)
            elif self.is_db(rel):        # a backup-API copy has its own size; the copy carries the source's time
                if abs(d[2] - mt) > MTIME_SLACK_NS or d[0] != rel:
                    self.changed.append(k)
                else:
                    self.check.append(k)
            elif d[1] != size or abs(d[2] - mt) > MTIME_SLACK_NS or d[0] != rel:
                self.changed.append(k)
            elif full_hash(rel):
                self.check.append(k)
        if mirror:
            kept = kept or (lambda rel: False)
            self.kept_only_on_drive = [k for k in dest_files if k not in src_files and kept(dest_files[k][0])]
            self.remove = [k for k in dest_files if k not in src_files and not kept(dest_files[k][0])]
        else:
            self.kept_only_on_drive = []
        self.kept = kept or (lambda rel: False)

    def bytes_of(self, keys):
        return sum(self.src[k][1] for k in keys)


def plan_set(cfg, name, targets, secrets_on):
    pairs, skipped, counts = [], [], {"excluded": 0, "videos": 0, "video_bytes": 0}
    for t in targets:
        if not t.src.is_dir():
            skipped.append({"path": str(t.src), "reason": "source folder missing"})
            continue
        sf, ss, c, sk = walk(t.src, t.classify)
        for k, (rel, size, mt) in list(sf.items()):       # a database's newest writes may sit in its -wal file
            if t.is_db(rel):
                try:
                    mt = max(mt, os.stat(str(t.src / rel) + "-wal").st_mtime_ns)
                except OSError:
                    pass
                sf[k] = (rel, size, mt)
        for k in counts:
            counts[k] += c[k]
        skipped += [dict(s, path="%s/%s" % (t.dest_rel, s["path"])) for s in sk]
        if not sf and t.mode == "mirror":
            # an empty folder whose drive copy is empty or missing has nothing to lose or to copy (the get apps project's
            # Claude memory folder, 2026-12-28: it has never held a file, and the claude set failed on it every run)
            droot = cfg.dest / t.dest_rel
            if not droot.is_dir() or not any(p.is_file() for p in droot.rglob("*")):
                skipped.append({"path": str(t.src), "reason": "source folder and its drive copy are both empty: nothing to back up"})
                continue
            skipped.append({"path": str(t.src), "reason": "source folder is EMPTY: refusing to mirror it"})
            continue
        droot = cfg.dest / t.dest_rel
        df, _, _, _ = walk(droot, dest_classifier(t))
        pairs.append(Pair(t, t.dest_rel, t.src, sf, droot, df, t.full_hash, t.mode == "mirror", kept=t.is_kept))
        if t.secrets_rel and secrets_on:
            sroot = cfg.dest / t.secrets_rel
            dsf, _, _, _ = walk(sroot, dest_classifier(t, secrets_tree=True))
            pairs.append(Pair(t, t.secrets_rel, t.src, ss, sroot, dsf, lambda rel: True, True))
    return pairs, skipped, counts


# ---------------------------------------------------------------------------------------------- writing
class Run:
    def __init__(self, cfg):
        self.cfg = cfg
        self.date = cfg.now.strftime("%Y-%m-%d")
        self.superseded = 0
        self.last_tick = time.time()

    def supersede(self, path, forever=False):
        """Move a file on the drive to _superseded/<date>/<its path under dest>. Never a delete. forever=True (a photo
        original) moves it to _replaced_originals/<date>/ instead, which nothing ever prunes."""
        path = Path(path)
        rel = os.path.relpath(path, self.cfg.dest)
        target = (self.cfg.dest / REPLACED_ORIGINALS if forever else self.cfg.superseded) / self.date / rel
        if target.exists() or os.path.exists(str(target)):
            stamp = self.cfg.now.strftime("%H%M%S")
            i = 1
            while True:
                alt = target.with_name("%s.~%s-%d" % (target.name, stamp, i))
                if not alt.exists():
                    target = alt
                    break
                i += 1
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(path, target)
        except PermissionError:
            os.chmod(path, stat.S_IWRITE)
            os.replace(path, target)
        self.superseded += 1
        return target

    def copy_file(self, src, dst, old=None, keep=False):
        """Copy src to dst through a part file, SHA-256 both sides, then move any old copy to _superseded.
        Returns (sha256, size) or raises; returns None if the source kept changing while it was copied."""
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_name(dst.name + PART)
        for attempt in (1, 2):
            st0 = os.stat(src)
            h = hashlib.sha256()
            try:
                with open(src, "rb") as fi, open(part, "wb") as fo:
                    while True:
                        b = fi.read(1 << 20)
                        if not b:
                            break
                        h.update(b)
                        fo.write(b)
                os.utime(part, ns=(st0.st_atime_ns, st0.st_mtime_ns))
                st1 = os.stat(src)
                if (st1.st_size, st1.st_mtime_ns) != (st0.st_size, st0.st_mtime_ns):
                    os.unlink(part)
                    if attempt == 2:
                        return None
                    time.sleep(1)
                    continue
                got = sha256_file(part)
                if got != h.hexdigest() or os.path.getsize(part) != st0.st_size:
                    raise IOError("SHA-256 or size mismatch after copy")
            except BaseException:
                if part.exists():
                    try:
                        os.chmod(part, stat.S_IWRITE)
                        os.unlink(part)
                    except OSError:
                        pass
                raise
            break
        for p in {str(old) if old else None, str(dst)}:
            if p and os.path.exists(p):
                self.supersede(p, forever=keep)
        os.replace(part, dst)
        return h.hexdigest(), st0.st_size

    def copy_sqlite(self, src, dst, mtime_ns):
        """Copy a live SQLite database with the online backup API (read-only on the source, so Anki's file is never
        written), PRAGMA integrity_check the copy, then move any old copy to _superseded. Returns (sha256, size).
        Raises OSError with a plain message when the database is locked (Anki open with an exclusive lock)."""
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_name(dst.name + PART)
        if part.exists():
            part.unlink()
        uri = "file:%s?mode=ro" % Path(src).resolve().as_posix().replace("?", "%3f").replace("#", "%23")
        had_sidecars = any(os.path.exists(str(src) + x) for x in ("-wal", "-shm"))
        try:
            return self._copy_sqlite(uri, part, dst, mtime_ns)
        finally:
            if not had_sidecars:
                drop_ro_sidecars(src)

    def _copy_sqlite(self, uri, part, dst, mtime_ns):
        deadline = time.time() + 600

        def progress(status, remaining, total):
            # Connection.backup() retries a BUSY/LOCKED step forever; this is the only way out of that loop
            if time.time() > deadline:
                raise sqlite3.OperationalError("database is locked: backup gave up after 10 minutes")
        try:
            s = sqlite3.connect(uri, uri=True, timeout=15)
            try:
                s.execute("select count(*) from sqlite_master").fetchone()   # honors the 15 s busy timeout
                deadline = time.time() + 120
                d = sqlite3.connect(str(part))
                try:
                    s.backup(d, pages=256, progress=progress)
                    d.execute("pragma journal_mode=delete")      # one self-contained file, as Anki leaves it on close
                finally:
                    d.close()
                for extra in ("-wal", "-shm", "-journal"):
                    try:
                        os.unlink(str(part) + extra)
                    except OSError:
                        pass
            finally:
                s.close()
            ok = sqlite_integrity(part)
            if ok != "ok":
                raise sqlite3.DatabaseError("integrity_check on the copy: " + ok[:200])
        except (sqlite3.Error, TimeoutError) as e:
            if part.exists():
                part.unlink()
            msg = str(e)
            if "locked" in msg or "busy" in msg:
                msg = "database is locked (is Anki open? close it and rerun): " + msg
            raise OSError(msg)
        os.utime(part, ns=(mtime_ns, mtime_ns))
        if dst.exists():
            self.supersede(dst)
        h = sha256_file(part)
        os.replace(part, dst)
        return h, dst.stat().st_size

    def tick(self, msg):
        if time.time() - self.last_tick > 20:
            print("    ... " + msg, flush=True)
            self.last_tick = time.time()


def drop_ro_sidecars(db):
    """A read-only connection to a WAL-mode database (Anki's collection) leaves an EMPTY -wal and a -shm behind,
    because only a writer may remove them. Called only when neither existed before this tool opened the database:
    remove them again, and only if the -wal is still empty (so it holds no data)."""
    wal, shm = str(db) + "-wal", str(db) + "-shm"
    try:
        if os.path.exists(wal) and os.path.getsize(wal) == 0:
            os.unlink(wal)
            if os.path.exists(shm):
                os.unlink(shm)
    except OSError:
        pass


def sqlite_integrity(path):
    """'ok' or the first problem PRAGMA integrity_check reports. Anki's collection sorts deck names with its own
    `unicase` collation, which plain sqlite3 lacks; register a case-folding stand-in so the index checks can run."""
    had_sidecars = any(os.path.exists(str(path) + x) for x in ("-wal", "-shm"))
    c = sqlite3.connect("file:%s?mode=ro" % Path(path).resolve().as_posix(), uri=True)
    try:
        c.create_collation("unicase", lambda a, b: (a.casefold() > b.casefold()) - (a.casefold() < b.casefold()))
        rows = c.execute("PRAGMA integrity_check").fetchall()
    finally:
        c.close()
        if not had_sidecars:
            drop_ro_sidecars(path)
    return "ok" if rows == [("ok",)] else "; ".join(str(r[0]) for r in rows[:5])


def prune_superseded(cfg, days=SUPERSEDED_DAYS):
    """Remove _superseded/<yyyy-mm-dd> folders older than `days`. Nothing else in that folder is touched."""
    removed = []
    root = cfg.superseded
    if not root.is_dir():
        return removed
    cutoff = cfg.now.date() - dt.timedelta(days=days)
    for p in sorted(root.iterdir()):
        if not p.is_dir() or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name):
            continue
        try:
            day = dt.date.fromisoformat(p.name)
        except ValueError:
            continue
        if day < cutoff and inside(p, root):
            rmtree(p)
            removed.append(p.name)
    return removed


def _rmdir_empty_up(path, stop, src_root, dest_root):
    """After a removal, drop drive folders that are empty and no longer exist on the PC."""
    p = Path(path).parent
    while inside(p, stop) and Path(p) != Path(stop):
        rel = os.path.relpath(p, dest_root)
        if (Path(src_root) / rel).exists():
            break
        try:
            os.rmdir(p)
        except OSError:
            break
        p = p.parent


def run_pairs(run, name, pairs, allow_removals, low_disk, rep):
    """Copy, check, remove (behind the guard), then compare every file's size."""
    cfg = run.cfg
    removals = sum(len(p.remove) for p in pairs)
    dest_total = sum(len(p.dst) for p in pairs)
    held = (removals > GUARD_FILES or removals > GUARD_FRACTION * max(dest_total, 1)) and not allow_removals
    rep.update(held=held, removals_planned=removals)
    if held:
        lst = ["%s/%s" % (p.label, p.dst[k][0]) for p in pairs for k in p.remove]
        rep["held_list"] = lst[:20000]
        print("  HELD: %s would remove %d of its %d files on the drive (limit: %d files or %d%%). Nothing removed."
              % (name, removals, dest_total, GUARD_FILES, GUARD_FRACTION * 100))
        for x in lst[:50]:
            print("    - " + x)
        if len(lst) > 50:
            print("    ... and %d more (full list in the log)" % (len(lst) - 50))
        print("  Check the list, then rerun with --allow-removals if it is right.")
    for p in pairs:
        todo = [(k, "new") for k in p.new] + [(k, "changed") for k in p.changed]
        for i, (k, why) in enumerate(todo):
            rel, size, _ = p.src[k]
            src = p.src_root / rel
            dst = p.dest_root / rel
            old = p.dest_root / p.dst[k][0] if k in p.dst and p.dst[k][0] != rel else None
            try:
                if p.is_db(rel):
                    r = run.copy_sqlite(src, dst, p.src[k][2])
                    rep["db_checked"] = rep.get("db_checked", 0) + 1
                else:
                    r = run.copy_file(src, dst, old, keep=p.kept(rel))
            except FileNotFoundError:
                rep["skipped"].append({"path": "%s/%s" % (p.label, rel), "reason": "deleted on the PC during the run"})
                continue
            except OSError as e:
                rep["failures"].append({"path": "%s/%s" % (p.label, rel), "error": str(e)})
                continue
            if r is None:
                rep["skipped"].append({"path": "%s/%s" % (p.label, rel), "reason": "kept changing while copied"})
                continue
            rep["copied_" + why] += 1
            rep["bytes_copied"] += r[1]
            rep["hashed"] += 1
            if len(rep["copied_list"]) < 5000:
                rep["copied_list"].append("%s/%s" % (p.label, rel))
            run.tick("%s: %d/%d copied (%s)" % (p.label, i + 1, len(todo), gb(rep["bytes_copied"])))
        if low_disk and p.check:
            rep["notes"].append("C: under 10 GB free: skipped the full SHA-256 re-check of %d unchanged files in %s"
                                % (len(p.check), p.label))
        else:
            for k in p.check:
                rel = p.src[k][0]
                if p.is_db(rel):          # an unchanged database copy: re-run its integrity check instead
                    try:
                        ok = sqlite_integrity(p.dest_root / p.dst[k][0])
                    except sqlite3.Error as e:
                        ok = str(e)
                    rep["db_checked"] = rep.get("db_checked", 0) + 1
                    if ok != "ok":
                        try:
                            r = run.copy_sqlite(p.src_root / rel, p.dest_root / rel, p.src[k][2])
                            rep["repaired"] += 1
                            rep["bytes_copied"] += r[1]
                        except OSError as e:
                            rep["failures"].append({"path": "%s/%s" % (p.label, rel), "error": "repair: %s" % e})
                    continue
                try:
                    a, b = sha256_file(p.src_root / rel), sha256_file(p.dest_root / p.dst[k][0])
                except FileNotFoundError:
                    continue
                except OSError as e:
                    rep["failures"].append({"path": "%s/%s" % (p.label, rel), "error": "hash: %s" % e})
                    continue
                rep["hashed"] += 1
                if a != b:
                    try:
                        r = run.copy_file(p.src_root / rel, p.dest_root / rel, keep=p.kept(rel))
                        if r:
                            rep["repaired"] += 1
                            rep["bytes_copied"] += r[1]
                    except OSError as e:
                        rep["failures"].append({"path": "%s/%s" % (p.label, rel), "error": "repair: %s" % e})
                run.tick("%s: SHA-256 check" % p.label)
        if p.remove and not held:
            for k in p.remove:
                rel = p.dst[k][0]
                f = p.dest_root / rel
                try:
                    run.supersede(f)
                    rep["removed"] += 1
                    if len(rep["removed_list"]) < 20000:
                        rep["removed_list"].append("%s/%s" % (p.label, rel))
                    _rmdir_empty_up(f, p.dest_root, p.src_root, p.dest_root)
                except FileNotFoundError:
                    pass
                except OSError as e:
                    rep["failures"].append({"path": "%s/%s" % (p.label, rel), "error": "remove: %s" % e})
    # every file's size, after the run
    for p in pairs:
        for k, (rel, size, _) in p.src.items():
            try:
                ds = os.stat(p.dest_root / rel).st_size
            except OSError:
                if not any(s["path"] == "%s/%s" % (p.label, rel) for s in rep["skipped"]) and \
                        not any(f["path"] == "%s/%s" % (p.label, rel) for f in rep["failures"]):
                    if (p.src_root / rel).exists():
                        rep["failures"].append({"path": "%s/%s" % (p.label, rel), "error": "missing on the drive"})
                continue
            rep["size_checked"] += 1
            if ds != size and not p.is_db(rel):         # a database copy is checked by integrity_check instead
                try:
                    st = os.stat(p.src_root / rel)
                    moved = (st.st_size, st.st_mtime_ns) != (size, p.src[k][2])
                except OSError:
                    moved = True
                if moved:          # a live log or a file an agent is editing: the copy is of a newer version
                    rep["skipped"].append({"path": "%s/%s" % (p.label, rel), "reason": "changed during the run"})
                else:
                    rep["failures"].append({"path": "%s/%s" % (p.label, rel),
                                            "error": "size differs: PC %s, drive %s" % (size, ds)})


# ---------------------------------------------------------------------------------------------- git bundles
def git(repo, *args, timeout=3600):
    exe = shutil.which("git") or "git"
    return subprocess.run([exe, "-C", str(repo)] + list(args), capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace", **xplat.nowin())


def repo_info(repo):
    refs = git(repo, "for-each-ref", "--format=%(objectname) %(refname)")
    head = git(repo, "rev-parse", "HEAD")
    if refs.returncode != 0:
        raise OSError("git for-each-ref failed: " + refs.stderr.strip()[-300:])
    text = refs.stdout + "HEAD " + (head.stdout.strip() if head.returncode == 0 else "-")
    status = git(repo, "status", "--porcelain")
    ahead = git(repo, "rev-list", "--count", "@{u}..HEAD")
    return {"refs_digest": hashlib.sha256(text.encode()).hexdigest(),
            "refs": len([x for x in refs.stdout.splitlines() if x.strip()]),
            "uncommitted": len([x for x in status.stdout.splitlines() if x.strip()]) if status.returncode == 0 else None,
            "unpushed": int(ahead.stdout.strip()) if ahead.returncode == 0 and ahead.stdout.strip().isdigit() else None,
            "remote": git(repo, "remote", "get-url", "origin").stdout.strip() or None}


def pack_size(repo):
    r = git(repo, "count-objects", "-v")
    kb = 0
    for line in r.stdout.splitlines():
        k, _, v = line.partition(":")
        if k.strip() in ("size", "size-pack"):
            try:
                kb += int(v.strip())
            except ValueError:
                pass
    return kb * 1024


def bundle_sets(run, repos, dry, rep):
    cfg = run.cfg
    gdir = cfg.dest / "_git"
    rep["bundles"] = []
    for key, repo in repos:
        b = {"repo": key, "path": str(repo)}
        rep["bundles"].append(b)
        try:
            info = repo_info(repo)
        except (OSError, subprocess.SubprocessError) as e:
            rep["failures"].append({"path": key, "error": str(e)})
            continue
        b.update({k: info[k] for k in ("refs", "uncommitted", "unpushed", "remote")})
        if info["refs"] == 0:
            rep["skipped"].append({"path": key, "reason": "repository has no commits"})
            continue
        existing = sorted(gdir.glob("%s-*.bundle" % key), key=lambda f: f.stat().st_mtime) if gdir.is_dir() else []
        last = existing[-1] if existing else None
        meta = {}
        if last and last.with_suffix(".json").exists():
            try:
                meta = json.loads(last.with_suffix(".json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
        same = bool(last and meta.get("refs_digest") == info["refs_digest"] and meta.get("size") == last.stat().st_size)
        if dry:
            b["action"] = "unchanged" if same else "create"
            b["estimate"] = 0 if same else pack_size(repo)
            continue
        if same:
            got = sha256_file(last)
            rep["hashed"] += 1
            if got == meta.get("sha256"):
                b.update(action="unchanged, re-verified", bundle=last.name, size=meta["size"], sha256=got)
                old = existing[:-1]
            else:
                rep["notes"].append("%s: SHA-256 of %s no longer matches its record; rebuilding" % (key, last.name))
                same = False
        if not same:
            gdir.mkdir(parents=True, exist_ok=True)
            out = gdir / ("%s-%s.bundle" % (key, run.date))
            if out.exists():
                out = gdir / ("%s-%s-%s.bundle" % (key, run.date, cfg.now.strftime("%H%M%S")))
            part = out.with_name(out.name + PART)
            t0 = time.time()
            c = git(repo, "bundle", "create", str(part), "--all")
            if c.returncode != 0:
                if part.exists():
                    part.unlink()
                rep["failures"].append({"path": key, "error": "bundle create: " + (c.stderr or c.stdout).strip()[-300:]})
                continue
            v = git(repo, "bundle", "verify", str(part))
            if v.returncode != 0:
                part.unlink()
                rep["failures"].append({"path": key, "error": "bundle verify: " + (v.stderr or v.stdout).strip()[-300:]})
                continue
            h1 = sha256_file(part)
            os.replace(part, out)
            h2 = sha256_file(out)
            rep["hashed"] += 2
            if h1 != h2:
                rep["failures"].append({"path": key, "error": "bundle SHA-256 changed after the rename"})
                continue
            size = out.stat().st_size
            write_text(out.with_suffix(".json"), json.dumps({
                "repo": key, "source": str(repo), "created": now_iso(cfg), "size": size, "sha256": h1,
                "refs_digest": info["refs_digest"], "refs": info["refs"], "remote": info["remote"],
                "verified": "git bundle verify: ok"}, indent=1))
            rep["bytes_copied"] += size
            b.update(action="created and verified", bundle=out.name, size=size, sha256=h1,
                     seconds=round(time.time() - t0, 1))
            old = [e for e in existing if e != out]
        for o in old:                         # keep only the newest verified bundle per repo
            for f in (o, o.with_suffix(".json")):
                if f.exists():
                    run.supersede(f)
                    b.setdefault("superseded", []).append(f.name)


# ---------------------------------------------------------------------------------------------- environment + restore notes
def env_names(path):
    """The KEY names in an env file. Never the values."""
    names = []
    try:
        for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
            if m:
                names.append(m.group(1))
    except OSError:
        pass
    return names


def snapshot_environment(cfg):
    """pip freeze and tool versions, so a new machine can install the same things."""
    out = cfg.meta / "environment"
    lines = ["# made %s on %s by tools/offline_backup.py" % (now_iso(cfg), xplat.OS_NAME),
             "python %s" % sys.version.split()[0]]

    def cmd(args, timeout=120):
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, encoding="utf-8",
                               errors="replace", **xplat.nowin())
            return r.stdout.strip() if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""
    freeze = cmd([sys.executable, "-m", "pip", "freeze"])
    if freeze:
        write_text(out / "pip-freeze.txt", freeze + "\n")
    for name, args in (("git", ["git", "--version"]), ("node", ["node", "--version"]),
                       ("npm global", [shutil.which("npm") or "npm", "ls", "-g", "--depth=0"])):
        exe = shutil.which(args[0]) or args[0]
        lines.append("%s: %s" % (name, cmd([exe] + args[1:]) or "(not found)"))
    write_text(out / "versions.txt", "\n".join(lines) + "\n")
    return bool(freeze)


SECRET_HELP = {
    "GEMINI_API_KEY": "Google AI Studio > API keys (tools/ask_gemini.py)",
    "BLOG_SYNC_KEY": "any long random string; set the SAME value in both .env files and as the Worker secret "
                     "(`npx wrangler secret put BLOG_SYNC_KEY` in get apps)",
    "CLAUDE_CODE_OAUTH_TOKEN": "`claude setup-token` (the cloud agents' token)",
    "CF_ANALYTICS_TOKEN": "Cloudflare dashboard > My Profile > API Tokens (Analytics read)",
    "VIATOR_PID": "Viator partner dashboard", "AFFILIATE_LINKS": "the affiliate dashboards (Viator, Hostelworld/Partnerize)",
    "GA_MEASUREMENT_ID": "public: G-55M3XLPFJN (Google Analytics 4 admin)",
    "GMAIL_SMTP_USER": "the Gmail address the Social tab sends from",
    "GMAIL_APP_PASSWORD": "Google Account > Security > App passwords (needs 2-step verification)",
    "IG_EMAIL_TO": "the address the Social tab mails posts to",
    "R2_ACCESS_KEY_ID": "Cloudflare dashboard > R2 > Manage API tokens (blog-photos bucket)",
    "R2_SECRET_ACCESS_KEY": "made with the R2 key above (shown once)", "R2_ENDPOINT": "the R2 bucket's S3 endpoint URL",
    "GF_EXPORT_KEY": "any random string; must match the getfluent export settings",
    "SCALE_ADDR": "the smart scale's address (HEALTH-SYNC.md)", "SCALE_MODEL": "the smart scale's model (HEALTH-SYNC.md)",
    "VAPID_PUBLIC": "Web Push key pair (get apps/workflows): a NEW pair means every phone re-subscribes to reminders",
    "VAPID_JWK": "the private half of the VAPID pair; also a Worker secret",
    "BLOG_READONLY": "the cloud editor's read-only switch (get apps/workflows/blog-editor-cloud.md)",
}


def write_restore(cfg, secrets_found, bundles, py_ok):
    d = cfg.dest
    b_lines = []
    for key, label in (("travel-blog", "the public site repo (github.com/getawayguide/getawayguide)"),
                       ("drafts", "the Drafts repo (private github.com/getawayguide/getawayguide-drafts)"),
                       ("get-apps", "the get apps repo (no remote anywhere: this bundle is its only off-PC history)")):
        hits = sorted((d / "_git").glob("%s-*.bundle" % key), key=lambda f: f.stat().st_mtime) if (d / "_git").is_dir() else []
        b_lines.append("- `_git/%s` — %s" % (hits[-1].name if hits else key + "-<date>.bundle", label))
    sec_lines = []
    for rel in sorted(secrets_found):
        set_folder, _, inner = rel.partition("/")
        names = env_names(d / "_secrets" / rel) if Path(inner).name.lower().startswith(".env") else []
        sec_lines.append("- `_secrets/%s` -> `%s/%s`%s" % (rel, set_folder, inner,
                                                         (" (keys: %s)" % ", ".join(names)) if names else ""))
    key_lines = []
    seen = set()
    for rel in sorted(secrets_found):
        if Path(rel).name.lower().startswith(".env"):
            for n in env_names(d / "_secrets" / rel):
                if n not in seen:
                    seen.add(n)
                    key_lines.append("| `%s` | %s |" % (n, SECRET_HELP.get(n, "see the comment above it in the .env file")))
    mproj = d / "Claude" / "projects"
    mem = sorted(p.name for p in mproj.iterdir() if p.is_dir()) if mproj.is_dir() else []
    mem_rows = "\n".join("| `Claude/projects/%s/memory` | `C:\\Users\\<you>\\.claude\\projects\\<slug>\\memory` | "
                         "`~/.claude/projects/<slug>/memory` |" % m for m in mem)
    slug_win = paths.win_slug(paths.HOME / "Projects" / "Travel Blog")     # the XPS folder, named from this machine's home
    text = f"""# Restoring getawayguide from this drive

Rewritten by `tools/offline_backup.py` on {now_iso(cfg)}. Everything below works with **only this drive**:
no GitHub, no OneDrive, no Cloudflare. `python tools/offline_backup.py status` (on the PC, drive plugged in) shows
how old each part is; `_offline_backup/logs/` has every run's record.

## What is here

| Folder | What | How it is kept |
|---|---|---|
| `Travel Blog/` | the site repo's whole working tree: pages, `Images/` (originals and web tiers), `Drafts/` (its own repo), `tools/`, `workflows/`, `.claude/`, `editor.html`, the `.git` folders, most of `.tmp/` | mirror of the PC, incl. uncommitted work |
| `get apps/` | the get apps folder (apps, worker, tools, workflows, `.git`) | mirror |
| `_git/` | one verified `git bundle --all` per repo (every branch, tag and the stash) + a `.json` record with its SHA-256 | newest only |
| `Claude/projects/<folder>/memory/` | Claude Code's memory for each project | mirror |
| `Claude/user/` | `~/.claude` skills, agents, `settings.json` | mirror |
| `_secrets/` | the key files (`.env` and friends), same paths as on the PC | mirror |
| `Travel Journals/` | the journals (HTML + Word), from OneDrive/Documents/Travel Journals | add and update, never removed |
| `Photo Library/` | `~/Backup`: every album, `_meta/` (picks, editor state) **and the only copy of the videos** | add and update, never removed |
| `Anki2/` | Anki's data folder: each profile (`collection.anki2`, `collection.media/`, Anki's own `backups/`) and `prefs21.db`. The databases are copied with SQLite's backup API and integrity-checked | mirror |
| `_superseded/<date>/` | anything the backup replaced or removed in the last 30 days, at its old path | pruned after 30 days |
| `_replaced_originals/<date>/` | the old copy of a photo original (`Travel Blog/Images/`, not `Images/web/`) that changed on the PC. Originals deleted on the PC stay in `Travel Blog/Images/` | never pruned |
| `_offline_backup/` | run logs, `environment/pip-freeze.txt` and `versions.txt` | |

Bundles:
{chr(10).join(b_lines)}

## 0. Copy it off the drive first

Work on a copy, never on the drive. The drive is exFAT (since 2026-12-12), so both Windows and a Mac read and write it.

**On a Mac, one command does sections 2 to 6 and checks each:** run
`python3 "<drive>/Projects/Travel Blog/tools/mac_setup.py" --apply --only copy`, then
`cd ~/Projects/"Travel Blog" && python3 tools/mac_setup.py --apply` (without `--apply` it only checks).
It puts Python in `~/Projects/.venv` (Homebrew's Python refuses `pip install` outside one) and the journals
in iCloud Drive. The rest of this page is the same list by hand.

## 1. Install the basics

- **Windows**: Python 3.14 (python.org, tick "Add to PATH"), Git (git-scm.com), Node.js LTS (nodejs.org).
- **Mac**: `xcode-select --install` (gives git), then Homebrew (brew.sh) and `brew install python@3.14 node`.
- Claude Code: `npm install -g @anthropic-ai/claude-code`, then `claude login` (the login is not on this drive).

## 2. Put the folders back

| From the drive | Windows | Mac |
|---|---|---|
| `Travel Blog/` | `C:\\Users\\<you>\\Projects\\Travel Blog` | `~/Projects/Travel Blog` |
| `get apps/` | `C:\\Users\\<you>\\Projects\\get apps` | `~/Projects/get apps` |
| `Photo Library/` (all but videos) | `C:\\Users\\<you>\\Backup` | `~/Backup` |
| `Travel Journals/` | `OneDrive\\Documents\\Travel Journals` | `~/Library/CloudStorage/OneDrive-*/Documents/Travel Journals` (or anywhere + `BLOG_JOURNALS`) |
| `Claude/user/*` | `C:\\Users\\<you>\\.claude\\` | `~/.claude/` |
| `Anki2/` (Anki closed) | `%APPDATA%\\Anki2` | `~/Library/Application Support/Anki2` |
{mem_rows}

The `<slug>` is the repo's path with every non-letter/digit turned into `-`: on the XPS `{slug_win}` (the
OneDrive one is an older location), on a Mac `-Users-<you>-Projects-Travel-Blog`. `python tools/paths.py` prints the folder it expects (`CLAUDE_MEMORY`).

Windows: `robocopy "D:\\Projects\\Travel Blog" "%USERPROFILE%\\Projects\\Travel Blog" /E /COPY:DAT /R:1 /W:1`
Mac: `rsync -a "/Volumes/Seagate/Projects/Travel Blog/" ~/Projects/"Travel Blog"/`
(the same for the other folders). Photo Library without the videos on a Mac:
`rsync -a --exclude '*.mov' --exclude '*.MOV' --exclude '*.mp4' --exclude '*.MP4' --exclude '*.m4v' --exclude '*.3gp' ".../Photo Library/" ~/Backup/`

Anki: install Anki, open it once and quit, then copy `Anki2/` over its data folder and reopen it (add-ons are not
here: reinstall them from AnkiWeb). If the collection will not open, `Anki2/<profile>/backups/` holds Anki's own
`.colpkg` backups (File > Import). Do not merge into AnkiWeb before checking which side is newer.

**Videos stay on the drive** (Kevin, 2026-11-30). The tools find them through `BLOG_VIDEO_DIR`: on Windows the
default is `D:\\Projects\\Photo Library`; on a Mac set `export BLOG_VIDEO_DIR="/Volumes/Seagate/Projects/Photo Library"`.

## 3. Git

The copied `Travel Blog/`, `Travel Blog/Drafts/` and `get apps/` folders are already working clones (their `.git`
is in the copy), **including uncommitted and unpushed work**, which the folder copy holds and the bundles do not.
Check with `git status` and `git log -1`.

If a `.git` folder is damaged, rebuild it from its bundle (a clone verifies the bundle as it reads it):

    git clone "<drive>/Projects/_git/travel-blog-<date>.bundle" "Travel Blog.fromBundle"
    cd "Travel Blog.fromBundle" && git remote set-url origin https://github.com/getawayguide/getawayguide.git
    git clone "<drive>/Projects/_git/drafts-<date>.bundle" "Travel Blog.fromBundle/Drafts"
    (cd "Travel Blog.fromBundle/Drafts" && git remote set-url origin https://github.com/getawayguide/getawayguide-drafts.git)
    git clone "<drive>/Projects/_git/get-apps-<date>.bundle" "get apps.fromBundle"     # get apps has no remote

then copy the working files (anything uncommitted, `Images/dest-cards/`, `.tmp/`) from the folder copy over it.
Keep the Drafts repo's pre-push hook: it refuses any remote but its own private one, because the site repo is public.
Before pushing anything from a restored repo, `git fetch` and compare: GitHub may be ahead of the drive.

## 4. Python and Node

    python -m pip install -r "<drive>/Projects/_offline_backup/environment/pip-freeze.txt"
    python -m playwright install chromium

On a Mac, drop the Windows-only lines first (`pywin32`, `pywin32-ctypes`, `comtypes`, `pywinauto`, anything `win`):
`grep -viE '^(pywin|comtypes|pywinauto|win)' pip-freeze.txt > mac.txt && python3 -m pip install -r mac.txt`.
`versions.txt` there lists the Python, Git and Node versions this backup was made with.
{'' if py_ok else 'pip freeze failed on the last run: install packages as the tools ask for them.' + chr(10)}Node: get apps runs Wrangler through `npx wrangler` (no package.json); `npx wrangler login` signs in to Cloudflare.
`python tools/xplat.py` reports what the machine has; `python tools/xplat_check.py --risks` lists Windows-only code.

## 5. Secrets

The key files are in `_secrets/`, each at its path inside its folder. Copy each back:

{chr(10).join(sec_lines) or "- (none were found on the last run, or it ran with --no-secrets)"}

If one is lost, where each key comes from (values are never written in this file or the logs):

| Key | Re-create it from |
|---|---|
{chr(10).join(key_lines) or "| - | - |"}

Not on this drive at all, sign in again: Claude Code (`claude login`), Cloudflare/Wrangler (`npx wrangler login`),
GitHub (`gh auth login`, or Git Credential Manager on the first push), Google OAuth for the Gmail/Photos tools
(`credentials.json` = an OAuth client from console.cloud.google.com; `token.json` / `gmail-token.json` are made by
the first sign-in). Cloudflare Worker secrets (`BLOG_SYNC_KEY`, `VAPID_JWK`, ...) live in Cloudflare; re-set them
with `npx wrangler secret put <NAME>` from the get apps folder if the Cloudflare account was lost.

## 6. Start the editor

- Windows: double-click `Editor Suite.cmd` in `Travel Blog` (or `python tools\\photo_suite.py`).
- Mac: `chmod +x "Editor Suite.command"` once, then double-click it (or `python3 tools/photo_suite.py`).

It starts the photo server (:5003), hero picker (:5004), map editor (:5002) and the keeper (:5009) and opens
`editor.html`. `python tools/photo_suite.py status` shows what is up. Use `http://127.0.0.1:5003/`, not `localhost`.

## 7. Running the backup itself

`python tools/offline_backup.py` (`--dry-run` first if in doubt; `--sets site,git`; `status`). Running the backup
from a Mac: the drive is exFAT (since 2026-12-12, volume `Seagate`), so the Mac writes to it directly and finds it as
the first `/Volumes/Seagate*` (`--dest "/Volumes/<drive>/Projects"` to name another). macOS leaves `._` files beside
copies on exFAT; the backup ignores them (`._*` is excluded on both sides). Only ONE computer backs up to the drive:
the Mac (the XPS's "Offline backup to D" task is disabled).
"""
    write_text(d / "RESTORE.md", text)


# ---------------------------------------------------------------------------------------------- state + logs
def load_state(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"sets": {}}


def save_state(cfg, results, dry):
    if dry:
        return
    for where in (cfg.meta / "state.json", cfg.local_dir / "state.json"):
        st = load_state(where)
        for name, r in results.items():
            s = st["sets"].setdefault(name, {})
            s["last_run"] = now_iso(cfg)
            s["result"] = r["result"]
            if r["result"] == "ok":
                s["last_ok"] = now_iso(cfg)
        st["dest"] = str(cfg.dest)
        try:
            write_text(where, json.dumps(st, indent=1))
        except OSError:
            pass


def text_log(report):
    L = ["offline backup %s  %s  -> %s" % (report["started"], "DRY RUN" if report["dry_run"] else "",
                                          report["dest"]),
         "result: %s   exit %d   %.0f s" % (report["result"], report["exit_code"], report["seconds"])]
    if report.get("pruned"):
        L.append("pruned _superseded: %s" % ", ".join(report["pruned"]))
    for name, r in report["sets"].items():
        L.append("")
        L.append("[%s] %s  (%s) -> %s" % (name, SET_TITLES[name], r.get("mode", ""), r["result"]))
        if name == "git":
            for b in r.get("bundles", []):
                L.append("  %-12s %-24s %s %s  uncommitted=%s unpushed=%s" % (
                    b["repo"], b.get("action", "?"), b.get("bundle", ""), gb(b.get("size") or b.get("estimate") or 0),
                    b.get("uncommitted"), b.get("unpushed")))
        else:
            L.append("  files %d (%s) | new %d (%s) | changed %d (%s) | remove %d%s | excluded items %d%s" % (
                r["files"], gb(r["bytes"]), r["new"], gb(r["new_bytes"]), r["changed"], gb(r["changed_bytes"]),
                r["removals_planned"], " HELD" if r.get("held") else "", r["excluded"],
                (" | videos skipped %d (%s)" % (r["videos"], gb(r["video_bytes"]))) if r.get("videos") else ""))
            if not report["dry_run"]:
                L.append("  copied new %d, changed %d, repaired %d, removed %d, %s written | sizes checked %d, "
                         "SHA-256 %d" % (r["copied_new"], r["copied_changed"], r["repaired"], r["removed"],
                                         gb(r["bytes_copied"]), r["size_checked"], r["hashed"]))
            if r.get("db_checked"):
                L.append("  SQLite databases copied with the backup API and PRAGMA integrity_check ok: %d" % r["db_checked"])
            if r.get("kept_only_on_drive"):
                L.append("  keep-always (photo originals): %d file(s) exist only on the drive, kept" % r["kept_only_on_drive"])
            if r.get("secrets") is not None:
                L.append("  secrets: %d file(s) -> _secrets/" % r["secrets"])
        for n in r.get("notes", []):
            L.append("  note: " + n)
        for f in r["failures"][:200]:
            L.append("  FAIL %s: %s" % (f["path"], f["error"]))
        for s in r["skipped"][:200]:
            L.append("  skip %s: %s" % (s["path"], s["reason"]))
        if len(r["skipped"]) > 200:
            L.append("  ... %d more skipped (JSON log)" % (len(r["skipped"]) - 200))
        for x in r.get("held_list", [])[:200]:
            L.append("  would remove: " + x)
    return "\n".join(L) + "\n"


def write_logs(cfg, report):
    stamp = cfg.now.strftime("%Y%m%d-%H%M%S") + ("-dry" if report["dry_run"] else "")
    j, t = json.dumps(report, indent=1, ensure_ascii=False), text_log(report)
    places = [cfg.local_dir / "logs"] + ([] if report["dry_run"] else [cfg.meta / "logs"])
    out = []
    for d in places:
        try:
            write_text(d / ("offline-backup-%s.json" % stamp), j)
            write_text(d / ("offline-backup-%s.txt" % stamp), t)
            out.append(str(d / ("offline-backup-%s.txt" % stamp)))
        except OSError as e:
            print("could not write the log in %s: %s" % (d, e))
    return out


# ---------------------------------------------------------------------------------------------- the run
def new_rep(mode):
    return {"mode": mode, "result": "ok", "files": 0, "bytes": 0, "new": 0, "new_bytes": 0, "changed": 0,
            "changed_bytes": 0, "removals_planned": 0, "kept_only_on_drive": 0, "excluded": 0, "videos": 0, "video_bytes": 0,
            "copied_new": 0, "copied_changed": 0, "repaired": 0, "removed": 0, "bytes_copied": 0,
            "size_checked": 0, "hashed": 0, "failures": [], "skipped": [], "notes": [], "copied_list": [],
            "removed_list": [], "held": False}


def run_backup(cfg, set_names, dry=False, allow_removals=False, secrets=True):
    t0 = time.time()
    report = {"started": now_iso(cfg), "dest": str(cfg.dest), "dry_run": dry, "sets": {}, "secrets": secrets,
              "host": xplat.OS_NAME}
    sets = build_sets(cfg)
    check_dest(cfg, write=not dry)
    check_layout(cfg, {k: v for k, v in sets.items() if k in set_names})
    run = Run(cfg)
    low_disk = free_bytes(cfg.site_root) < 10e9
    if low_disk:
        print("note: the PC's drive has under 10 GB free; unchanged files are size-checked only (no full SHA-256)")

    # 1. plan every set (reads only)
    plans = {}
    need = 0
    for name in set_names:
        if name == "git":
            continue
        print("scanning %s ..." % name, flush=True)
        pairs, skipped, counts = plan_set(cfg, name, sets[name], secrets)
        r = new_rep(sets[name][0].mode if sets[name] else "")
        r["skipped"] += skipped
        r.update(excluded=counts["excluded"], videos=counts["videos"], video_bytes=counts["video_bytes"])
        for p in pairs:
            r["files"] += len(p.src)
            r["bytes"] += sum(v[1] for v in p.src.values())
            r["new"] += len(p.new)
            r["new_bytes"] += p.bytes_of(p.new)
            r["changed"] += len(p.changed)
            r["changed_bytes"] += p.bytes_of(p.changed)
            r["removals_planned"] += len(p.remove)
            r["kept_only_on_drive"] += len(p.kept_only_on_drive)
        sec = [p for p in pairs if p.label.startswith("_secrets/")]
        r["secrets"] = sum(len(p.src) for p in sec) if sets[name] and sets[name][0].secrets_rel and secrets else None
        if any("EMPTY" in s["reason"] or s["reason"] == "source folder missing" for s in skipped):
            r["failures"].append({"path": name, "error": "; ".join(s["path"] + ": " + s["reason"] for s in skipped
                                                                   if "EMPTY" in s["reason"] or "missing" in s["reason"])})
        need += r["new_bytes"] + r["changed_bytes"]
        plans[name] = (pairs, r)
    if "git" in set_names:
        r = new_rep("bundles")
        bundle_sets(run, sets["git"], True, r)
        need += sum(b.get("estimate", 0) for b in r["bundles"])
        plans["git"] = (None, r)

    free = free_bytes(cfg.dest)
    report["drive_free_before"] = free
    report["bytes_needed_estimate"] = need
    if need + 2e9 > free:
        raise Refused("Not enough room on %s: this run needs about %s plus 2 GB headroom, %s is free."
                      % (cfg.dest, gb(need), gb(free)))

    if not dry:
        cfg.meta.mkdir(parents=True, exist_ok=True)
        report["pruned"] = prune_superseded(cfg)

    # 2. do it
    for name in set_names:
        pairs, r = plans[name]
        print("%s %s ..." % ("planned" if dry else "backing up", name), flush=True)
        if dry:
            report["sets"][name] = r
            if name != "git":
                dest_total = sum(len(p.dst) for p in pairs)
                if r["removals_planned"] > GUARD_FILES or r["removals_planned"] > GUARD_FRACTION * max(dest_total, 1):
                    r["held"] = not allow_removals
                    r["held_list"] = ["%s/%s" % (p.label, p.dst[k][0]) for p in pairs for k in p.remove][:20000]
            continue
        if name == "git":
            r = new_rep("bundles")
            bundle_sets(run, sets["git"], False, r)
        elif not r["failures"]:
            run_pairs(run, name, pairs, allow_removals, low_disk, r)
        r["result"] = "failed" if r["failures"] else ("held" if r.get("held") else "ok")
        report["sets"][name] = r
        print("  %s: %s" % (name, r["result"]), flush=True)
    if dry:
        for r in report["sets"].values():
            r["result"] = "failed" if r["failures"] else ("held" if r.get("held") else "ok")

    report["superseded_moved"] = run.superseded
    if not dry:
        secrets_found = []
        for name in ("site", "getapps"):
            if name in plans and plans[name][0]:
                for p in plans[name][0]:
                    if p.label.startswith("_secrets/"):
                        secrets_found += ["%s/%s" % (p.label[len("_secrets/"):], v[0]) for v in p.src.values()]
        if not secrets_found and (cfg.dest / "_secrets").is_dir():      # a run of other sets: list what is there
            for f in (cfg.dest / "_secrets").rglob("*"):
                if f.is_file():
                    secrets_found.append(f.relative_to(cfg.dest / "_secrets").as_posix())
        py_ok = snapshot_environment(cfg) if cfg.snapshot else True
        write_restore(cfg, secrets_found, report["sets"].get("git", {}).get("bundles", []), py_ok)
        report["drive_free_after"] = free_bytes(cfg.dest)
    report["seconds"] = round(time.time() - t0, 1)
    fails = any(r["failures"] for r in report["sets"].values())
    held = any(r.get("held") for r in report["sets"].values())
    report["exit_code"] = 1 if fails else (3 if held else 0)
    report["result"] = "FAILED" if fails else ("HELD" if held else "OK")
    report["logs"] = write_logs(cfg, report)
    save_state(cfg, report["sets"], dry)
    return report


def print_summary(report):
    print()
    print(text_log(report).split("\n[", 1)[0].strip())
    for name, r in report["sets"].items():
        if name == "git":
            for b in r.get("bundles", []):
                print("  git %-12s %s %s" % (b["repo"], b.get("action", "?"), gb(b.get("size") or b.get("estimate") or 0)))
        else:
            extra = "" if report["dry_run"] else "  -> copied %d, removed %d, sizes ok %d, SHA-256 %d" % (
                r["copied_new"] + r["copied_changed"] + r["repaired"], r["removed"], r["size_checked"], r["hashed"])
            print("  %-8s %-6s files %6d %10s | new %5d %9s | changed %5d %9s | remove %4d%s%s" % (
                name, r["result"], r["files"], gb(r["bytes"]), r["new"], gb(r["new_bytes"]), r["changed"],
                gb(r["changed_bytes"]), r["removals_planned"], " HELD" if r.get("held") else "", extra))
        for f in r["failures"][:10]:
            print("    FAIL %s: %s" % (f["path"], f["error"]))
    for p in report.get("logs", []):
        print("log: " + p)


def status(cfg, check=False, days=DUE_DAYS, out=print):
    st_path = cfg.meta / "state.json"
    on_drive = st_path.exists()
    st = load_state(st_path if on_drive else cfg.local_dir / "state.json")
    where = "the drive" if on_drive else ("the PC's copy; no record on the drive yet" if cfg.dest.is_dir()
                                          else "the PC's copy; drive not connected")
    out("Offline backup status (%s, from %s)" % (cfg.dest, where))
    due = []
    for name in SET_ORDER:
        s = st["sets"].get(name, {})
        if s.get("last_ok"):
            age = (cfg.now - dt.datetime.fromisoformat(s["last_ok"])).total_seconds() / 86400
            flag = "  DUE" if age > days else ""
            out("  %-8s last good %s  (%.1f days ago)%s%s" % (name, s["last_ok"], age, flag,
                                                             "" if s.get("result") == "ok" else "  last run: " + s.get("result", "?")))
            if age > days:
                due.append(name)
        else:
            if s.get("result") == "held":
                out("  %-8s HELD at %s: removals wait for review (log, then --allow-removals)" % (name, s.get("last_run")))
            else:
                out("  %-8s never%s" % (name, ("  (last run: %s)" % s["result"]) if s.get("result") else ""))
            due.append(name)
    return due if check else []


def main(argv=None, cfg=None):
    xplat.stdout_utf8()
    ap = argparse.ArgumentParser(description="Offline backup to the external drive. See the module docstring.")
    ap.add_argument("command", nargs="?", default="run", choices=["run", "status"])
    ap.add_argument("--dest")
    ap.add_argument("--sets", default=",".join(SET_ORDER), help="comma list of: " + ", ".join(SET_ORDER))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-secrets", action="store_true")
    ap.add_argument("--allow-removals", action="store_true")
    ap.add_argument("--if-due", type=float, metavar="DAYS")
    ap.add_argument("--check", action="store_true", help="status: exit 1 if any set is over 7 days old")
    a = ap.parse_args(argv)
    cfg = cfg or Config(dest=a.dest)
    names = [s.strip() for s in a.sets.split(",") if s.strip()]
    bad = [s for s in names if s not in SET_ORDER]
    if bad:
        print("unknown set(s): %s (choose from %s)" % (", ".join(bad), ", ".join(SET_ORDER)))
        return 2
    names = [s for s in SET_ORDER if s in names]
    if a.command == "status":
        due = status(cfg, a.check)
        return 1 if a.check and due else 0
    if a.if_due is not None:
        try:
            check_dest(cfg, write=False)
        except Refused:
            print("offline backup: drive not connected; nothing to do")
            return 0
        due = due_sets(cfg, names, a.if_due)
        if not due:
            auto_log(cfg, "nothing due (every set under %g days old, or held waiting for Kevin)" % a.if_due)
            print("offline backup: every set is under %g days old; nothing to do" % a.if_due)
            return 0
        names = due
    try:
        if a.dry_run:
            report = run_backup(cfg, names, True, a.allow_removals, not a.no_secrets)
        else:
            check_dest(cfg)
            with Lock(cfg):
                report = run_backup(cfg, names, False, a.allow_removals, not a.no_secrets)
    except Refused as e:
        print("REFUSED: %s" % e)
        if a.if_due is not None:
            auto_log(cfg, "refused: %s" % e)
        return 2
    print_summary(report)
    if a.if_due is not None:
        auto_log(cfg, "ran %s -> %s (exit %d)" % (",".join(names), report["result"], report["exit_code"]))
    return report["exit_code"]


def due_sets(cfg, names, days):
    """The sets an automatic run should back up. Due: no good backup within `days`. NOT due: a set whose last run
    was HELD by the removal guard within `days`: it waits for Kevin (`status` shows it), so a held guard never
    re-runs on every logon or plug-in. A failed run (Anki open, say) stays due and is retried next time."""
    st = load_state(cfg.meta / "state.json")
    due = []
    for n in names:
        s = st["sets"].get(n, {})

        def recent(key):
            return bool(s.get(key)) and (cfg.now - dt.datetime.fromisoformat(s[key])).total_seconds() <= days * 86400
        if recent("last_ok"):
            continue
        if s.get("result") == "held" and recent("last_run"):
            continue
        due.append(n)
    return due


def auto_log(cfg, msg):
    """One line per automatic run in .tmp/offline_backup/auto.log (the scheduled task has no console)."""
    try:
        cfg.local_dir.mkdir(parents=True, exist_ok=True)
        with open(cfg.local_dir / "auto.log", "a", encoding="utf-8", newline="\n") as f:
            f.write("%s %s\n" % (dt.datetime.now().isoformat(timespec="seconds"), msg))
    except OSError:
        pass


if __name__ == "__main__":
    sys.exit(main())

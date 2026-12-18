"""Where things live, in one place, for every OS (Blog Cloud Plan, 2026-11-30).

The tools used to name their folders inline: ~/Backup, ~/OneDrive/..., the Claude memory folder,
the repo's own absolute path. That works on the XPS and nowhere else. Every location is
here now, each one overridable by an environment variable, and each DEFAULT is exactly the path
the XPS uses today, so nothing changes on Windows unless a variable is set.

    ROOT        the repo (this file's parent's parent; never hard-coded)
    HOME        the user's home folder
    BACKUP      the photo albums, ~/Backup                         BLOG_BACKUP_DIR
    META        the editor suite's logs and state, BACKUP/_meta    BLOG_META_DIR
    ONEDRIVE    the OneDrive folder                                BLOG_ONEDRIVE_DIR
    ICLOUD      iCloud Drive (macOS; the move off OneDrive)        BLOG_ICLOUD_DIR
    CLOUD_DOCS  where the journals and the drafts bundles live:    BLOG_CLOUD_DOCS
                OneDrive/Documents on Windows; on a Mac iCloud Drive once it exists, else OneDrive/Documents
    PROJECTS    the folder that holds the repo and its siblings    BLOG_PROJECTS_DIR
    JOURNALS    the Travel Journals HTML, first that exists        BLOG_JOURNALS (os.pathsep-separated list)
                (iCloud Drive's copy on a Mac, OneDrive's master copy, then the Projects copy, then JOURNALS_COPY)
    JOURNALS_DIR   the journals folder (HTML + Word) the offline backup keeps: CLOUD_DOCS/Travel Journals
    JOURNALS_COPY  the drafts repo's copy of that HTML,            BLOG_JOURNALS_COPY
                Drafts/_state/journals/Travel Journals.html (kept current by tools/sync_shadow_reviewer.py;
                what a Claude cloud session reads)
    PHOTO_INDEX the drafts repo's index of every album photo       BLOG_PHOTO_INDEX
                (name, capture time, the site's place and city; no GPS), Drafts/_state/photo_index, read by
                fill_slots.photos() and article_sources.py when BACKUP is not on this machine (tools/photo_index.py)
    PICTURES    ~/Pictures                                         BLOG_PICTURES_DIR
    CLAUDE_MEMORY  Claude Code's memory folder for this repo       BLOG_CLAUDE_MEMORY
                (a Claude cloud session has none: it falls back to CLAUDE_RULES)
    CLAUDE_RULES   the drafts repo's copy of the writing and review notes,   BLOG_CLAUDE_RULES
                Drafts/_state/claude (kept current by tools/sync_shadow_reviewer.py; memory_file(name)
                picks whichever folder has the note)
    VIDEO_DIR   where album videos live once moved off the PC      BLOG_VIDEO_DIR
                (the external backup drive's copy of ~/Backup, same <Album>/<sub>/<file> layout;
                 tools/video_store.py reads it, tools/move_videos.py fills it; None = no drive;
                 on a Mac the first mounted /Volumes/<drive>/Projects/Photo Library)

On macOS OneDrive syncs to ~/Library/CloudStorage/OneDrive-<account>; that is used when it exists
and ~/OneDrive does not. The Mac plan moves the journals and drafts bundles to iCloud Drive (2026-12-11:
without OneDrive installed, JOURNALS used to fall through to the frozen 2026-10-08 Projects copy). Nothing here creates a folder or touches the network: importing it is free.
"""
import os
import re
import sys
import unicodedata
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()


def _env_path(name, default):
    v = os.environ.get(name)
    return Path(v).expanduser() if v else Path(default)


def _onedrive_default():
    plain = HOME / "OneDrive"
    if IS_WIN or plain.exists():
        return plain                        # the XPS: ~/OneDrive, as every tool had it
    cs = HOME / "Library" / "CloudStorage"
    if IS_MAC and cs.is_dir():
        try:      # macOS privacy settings can refuse a listing of CloudStorage (PermissionError): fall back, never crash
            hits = sorted(p for p in cs.iterdir() if p.name.startswith("OneDrive"))
        except OSError:
            hits = []
        if hits:
            return hits[0]
    return plain


BACKUP = _env_path("BLOG_BACKUP_DIR", HOME / "Backup")
META = _env_path("BLOG_META_DIR", BACKUP / "_meta")
ONEDRIVE = _env_path("BLOG_ONEDRIVE_DIR", _onedrive_default())
PROJECTS = _env_path("BLOG_PROJECTS_DIR", ROOT.parent)
PICTURES = _env_path("BLOG_PICTURES_DIR", HOME / "Pictures")
# Videos are not needed by the site, so they live on the external backup drive (Kevin, 2026-11-30: "videos should
# just be on the drive since we don't need them for the website"). The XPS's drive is D:, its robocopy backup of
# ~/Backup is D:\Projects\Photo Library. Set BLOG_VIDEO_DIR to point elsewhere, or to "" for no drive at all.
def _video_default():
    if IS_WIN:
        return Path(r"D:\Projects\Photo Library")
    if IS_MAC:      # the same drive, mounted under /Volumes (its name changes if it is reformatted)
        try:
            hits = sorted(p for p in Path("/Volumes").glob("*/Projects/Photo Library") if p.is_dir())
        except OSError:
            hits = []
        return hits[0] if hits else None
    return None


_vd = os.environ.get("BLOG_VIDEO_DIR")
VIDEO_DIR = (Path(_vd).expanduser() if _vd else None) if _vd is not None else _video_default()

ICLOUD = _env_path("BLOG_ICLOUD_DIR", HOME / "Library" / "Mobile Documents" / "com~apple~CloudDocs")
CLOUD_DOCS = _env_path("BLOG_CLOUD_DOCS", ICLOUD if (IS_MAC and ICLOUD.is_dir()) else ONEDRIVE / "Documents")

# The journals' master is OneDrive (Kevin keeps them there; the Projects copy is a frozen 2026-10-08 copy he said to leave,
# so it misses every trip added since, Tunisia first). The drafts repo's copy comes last: on the laptop it is never reached,
# in a Claude cloud session it is the only one there (2026-12-06, Shadow's source packs with the laptop off).
DRAFTS_STATE = ROOT / "Drafts" / "_state"
JOURNALS_COPY = _env_path("BLOG_JOURNALS_COPY", DRAFTS_STATE / "journals" / "Travel Journals.html")
_j = os.environ.get("BLOG_JOURNALS")
JOURNALS = ([Path(p).expanduser() for p in _j.split(os.pathsep) if p] if _j else
            ([ICLOUD / "Travel Journals" / "Travel Journals.html"] if IS_MAC else []) +
            [ONEDRIVE / "Documents" / "Travel Journals" / "Travel Journals.html",
             PROJECTS / "Travel Journals" / "Travel Journals.html",
             JOURNALS_COPY])
JOURNALS_DIR = CLOUD_DOCS / "Travel Journals"
PHOTO_INDEX = _env_path("BLOG_PHOTO_INDEX", DRAFTS_STATE / "photo_index")


def claude_project_slug(root=ROOT):
    """Claude Code names a project's folder under ~/.claude/projects after its path, every character that
    is not a letter or digit turned into '-': C:\\Users\\<you>\\Projects\\Travel Blog -> C--Users-<you>-Projects-Travel-Blog,
    /Users/<you>/Projects/Travel Blog -> -Users-<you>-Projects-Travel-Blog."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(root))


def win_slug(root=ROOT):
    """the slug as Claude Code writes it on Windows: the drive letter in lower case, whatever case the path carries"""
    s = claude_project_slug(root)
    return s[0].lower() + s[1:] if len(s) > 1 and s[1] == "-" else s


CLAUDE_RULES = _env_path("BLOG_CLAUDE_RULES", ROOT / "Drafts" / "_state" / "claude")


def _claude_memory_default():
    base = HOME / ".claude" / "projects"
    # this checkout's own folder, by the exact name Claude Code gives it (on Windows the lower-case drive letter)
    own = base / (win_slug() if IS_WIN else claude_project_slug()) / "memory"
    if own.is_dir():
        return own
    mine = base / claude_project_slug() / "memory"
    if mine.is_dir():
        return mine
    if base.is_dir():                       # a case or drive-letter mismatch: match the slug ignoring case
        want = claude_project_slug().lower()
        for p in base.iterdir():
            if p.name.lower() == want and (p / "memory").is_dir():
                return p / "memory"
    # another checkout on the same machine (a test clone, a scratch copy) reads the main checkout's notes:
    # the repo's usual home, ~/Projects/Travel Blog
    main = HOME / "Projects" / "Travel Blog"
    home_mem = base / (win_slug(main) if IS_WIN else claude_project_slug(main)) / "memory"
    if home_mem.is_dir():
        return home_mem
    # a Claude cloud session has no memory folder: the drafts repo's copy of the writing and review notes
    if CLAUDE_RULES.is_dir():
        return CLAUDE_RULES
    return own if IS_WIN else mine


CLAUDE_MEMORY = _env_path("BLOG_CLAUDE_MEMORY", _claude_memory_default())


def memory_file(name):
    """a memory note by file name: the memory folder's copy, else the drafts repo's copy (Drafts/_state/claude, what a
    Claude cloud session has), else the memory folder's path (missing; the caller says so)"""
    for d in (CLAUDE_MEMORY, CLAUDE_RULES):
        if (d / name).is_file():
            return d / name
    return CLAUDE_MEMORY / name


def nfc(s):
    """NFC form of a name. macOS hands back decomposed (NFD) names for files made by Finder or Photos ("Tu\u0308rkiye"),
    while the pages, git and Linux use the composed form ("T\u00fcrkiye"); compare names in this form."""
    return unicodedata.normalize("NFC", s) if isinstance(s, str) else s


if __name__ == "__main__":
    for k in ("ROOT", "HOME", "BACKUP", "META", "ONEDRIVE", "ICLOUD", "CLOUD_DOCS", "PROJECTS", "PICTURES", "CLAUDE_MEMORY",
              "CLAUDE_RULES", "VIDEO_DIR", "JOURNALS_DIR", "JOURNALS_COPY", "PHOTO_INDEX"):
        print("%-14s %s" % (k, globals()[k]))
    print("%-14s %s" % ("JOURNALS", os.pathsep.join(str(p) for p in JOURNALS)))


# ---- the site's photos on this disk (2026-12-15, the cloud tools audit) ------------------------------------------------
# A cloud session's site checkout leaves Images/ out (a sparse, blob-less clone), and the twin's leaves out all of it but
# the city maps. The tools that decide "is there a photo" from the disk (explore_more, card_thumbs, build_search_thumbs,
# gen_search_index, image_sitemap / gen_sitemap, publish_country) then see no photo anywhere, and in write mode they blank
# every card's image, the search thumbnails and the image sitemap of the LIVE pages. They call require_images() before
# writing: on the laptop and the editor box (Images/web/ complete on disk, or mounted) it costs one `git ls-files` and
# returns; elsewhere it stops the tool with the reason. BLOG_ALLOW_PARTIAL_IMAGES=1 overrides (a test on a scratch copy).
_IMAGES_STATE = None


def images_missing(root=None):
    """'' when the photos git tracks under Images/web/ are on this disk; otherwise why not, in one line"""
    global _IMAGES_STATE
    root = Path(root) if root else ROOT
    if root == ROOT and _IMAGES_STATE is not None:
        return _IMAGES_STATE
    # what git tracks under Images/web/ (the index lists it even where a sparse checkout leaves it off the disk). A tree git
    # does not track (a test's scratch site) has nothing to compare against and is never stopped.
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "Images/web"], capture_output=True, timeout=120)
        tracked = [f for f in r.stdout.decode("utf-8", "replace").split("\0") if f] if r.returncode == 0 else []
    except Exception:
        tracked = []
    gone = sum(1 for f in tracked if not (root / f).is_file())
    # a handful can be missing on a full copy (a photo deleted and not committed yet); a sparse checkout misses thousands
    if not tracked or gone <= max(20, len(tracked) // 50):
        why = ""
    elif not (root / "Images" / "web").is_dir():
        why = "Images/web/ is not in this checkout (a cloud session's site copy leaves the photos out)"
    else:
        why = "%d of the %d photos git tracks under Images/web/ are not on this disk (a partial checkout)" % (gone, len(tracked))
    if root == ROOT:
        _IMAGES_STATE = why
    return why


def require_images(tool, root=None):
    """stop `tool` before it writes anything when the photos are not on this disk (see images_missing)"""
    why = images_missing(root)
    if why and os.environ.get("BLOG_ALLOW_PARTIAL_IMAGES") != "1":
        raise SystemExit("%s: not run. %s, so every photo would look missing and the live pages' images would be blanked. "
                         "Run it on the laptop or the editor box, or check out the photos first "
                         "(git sparse-checkout add \"/Images/web/<Country>/\" for every country it touches, then "
                         "BLOG_ALLOW_PARTIAL_IMAGES=1)." % (tool, why))


def warn_images(tool, root=None):
    """for a dry run or a check: say that its 'missing photo' results mean nothing here"""
    why = images_missing(root)
    if why:
        sys.stderr.write("%s: NOTE: %s; every 'missing photo' below is only missing from this disk.\n" % (tool, why))

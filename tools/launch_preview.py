"""The Launch tab's site preview: the whole site as it will be after a launch, before anything is launched (Kevin,
2027-01-01: "website preview to look at website pre launch when launch articles").

A preview is built in a scratch copy of the site and served from there; the real site and the drafts are only read.

  1. copy      .tmp/launch_preview/<key>/site/ gets the site's pages, styles, scripts and tools as they are on disk
               now (uncommitted edits included), and a git index of its own that borrows this repo's history
               (`git clone --shared --no-checkout`, then `git reset` to this checkout's HEAD: the date tools read
               `git log`; the real repo is only read). Images/ is NOT copied: every photo the site has (what git tracks
               plus what is on this disk) gets an EMPTY stand-in file, so the launch tools' "is the photo there" tests
               answer as they would here, and the preview server sends the real photo instead (below). No .env, no
               Drafts/, no .git of the real repo in the copy.
  2. promote   each chosen draft is copied to its live address (Drafts/<folder>/<c>/<p> -> <c>/<p>) with its asset
               paths one level shallower (../../../ -> ../), the way every launch has moved pages.
  3. wire      the copy's own tools/retire_field_notes.py runs in the copy (its ROOT is the copy): destinations card
               and badge, home tile, FULL_GUIDES, the nav on every page, posts Guides + "N and counting", Explore More,
               cross-links, dates, sitemap, search. --keep-field-notes follows the country's Launch tab choice.
               A country launching its first field notes only (tools/publish_country.py needs its flag code and
               continent) is promoted but not wired: the preview says so.
  4. check     the real repo's `git status` (site and drafts) is taken before and after; a build that changed either
               says so loudly (it never should: nothing in the copy points back).

No git history at the site root (the cloud editor's box: box/pack_inputs.py ships the site without .git, and its history is
cloned only for a real launch): the copy gets a repository of its own with ONE commit of the copied pages, so the launch
tools run; the dates they write in the preview are then today's, which the manifest says (`history`: false) and the tab
shows. It used to stop at `git rev-parse HEAD` ("not a git repository"), so the cloud editor's preview never built (Kevin,
2027-01-02: "the site preview doesn't load anything").

Served at /launch-preview/<key>/<path> from the copy. A photo (an empty stand-in, or no file) comes from the real
Images/ folder when this disk has it; otherwise it is missing in the preview (a cloud checkout has no photos: the
editor box would serve its R2 web copies here; see the Launch tab's note).

    python tools/launch_preview.py slovenia                 # build the preview of every draft of a country
    python tools/launch_preview.py slovenia --json          # ... and print the manifest

Tests: python tools/test_launch_preview.py
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
import draft_paths as dp  # noqa: E402

BASE = ROOT / ".tmp" / "launch_preview"
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}-[0-9a-f]{10}$")
# never copied into the scratch site: the real repo's git, photos (stand-ins instead), drafts, scratch, the frozen old
# site, caches, editor settings, and anything secret
SKIP_DIRS = {".git", "Images", "Drafts", ".tmp", "archive", "node_modules", "__pycache__", ".claude", ".vscode", ".venv",
             "venv", "preview", ".pytest_cache", ".idea"}
SKIP_FILE = re.compile(r"^(\.env.*|.*\.(pyc|log|sqlite|db)|\.DS_Store|Thumbs\.db|credentials.*|.*\.pem|.*\.key)$", re.I)
# the pages a launch changes that a reader opens first, in the order the preview lists them
SITE_PAGES = [("index.html", "Home"), ("posts.html", "Posts"), ("destinations.html", "Destinations")]
_jobs, _lock = {}, threading.Lock()


def _git(root, *args, check=False, timeout=180):
    r = subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, env=_git_env())
    if check and r.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args[:2]), (r.stderr or r.stdout).strip()[:300]))
    return r


def _git_env():
    env = dict(os.environ)
    for k in list(env):
        if k.startswith("GIT_") and k not in ("GIT_CONFIG_NOSYSTEM",):
            env.pop(k)                                   # a GIT_DIR / GIT_INDEX_FILE from a hook must not aim at the real repo
    return env


def repo_status():
    """the real site's and drafts' `git status`: a build must leave both exactly as they were"""
    out = {}
    for name, root in (("site", ROOT), ("drafts", ROOT / "Drafts")):
        if (root / ".git").exists():
            r = _git(root, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules")
            out[name] = r.stdout if r.returncode == 0 else "?"
    return out


def key_of(country, rels):
    return "%s-%s" % (country, hashlib.sha1("\n".join(sorted(rels)).encode("utf-8")).hexdigest()[:10])


def site_dir(key):
    return BASE / key / "site"


def manifest(key):
    p = BASE / key / "build.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    except Exception:
        return None


# ----------------------------------------------------------------------------- build
def _copy_site(dst, log):
    n = 0
    for d, dirs, files in os.walk(ROOT):
        rel_d = Path(d).relative_to(ROOT)
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not (rel_d == Path(".") and x.startswith("."))
                   and not (Path(d) / x).is_symlink()]
        for f in files:
            # a .git FILE is a worktree's or submodule's link to the real repository (a git worktree checkout): copied,
            # every git command in the copy would act on the REAL repository
            if f == ".git" or SKIP_FILE.match(f):
                continue
            s = Path(d) / f
            if s.is_symlink():
                continue
            t = dst / rel_d / f
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, t)
            n += 1
    log.append("copied %d site files (no photos, drafts, .git or .env)" % n)


def _photo_standins(dst, log):
    """an empty file for every photo the site has, tracked or on this disk, so 'is the photo there' answers as here"""
    names = set(f for f in _git(ROOT, "ls-files", "-z", "--", "Images").stdout.split("\0") if f)
    img = ROOT / "Images"
    if img.is_dir():
        for d, dirs, files in os.walk(img):
            for f in files:
                names.add((Path(d) / f).relative_to(ROOT).as_posix())
    for r in names:
        t = dst / r
        t.parent.mkdir(parents=True, exist_ok=True)
        t.touch()
    log.append("%d photo stand-ins (empty files; the preview serves the real photo)" % len(names))


def _promote(dst, rels, log):
    out = []
    for rel in rels:
        live = dp.live_rel(rel) if rel.startswith("Drafts/") else rel
        if not rel.startswith("Drafts/"):
            continue                                     # already live: it is in the copy as it is
        src = ROOT / rel
        h = io.open(src, encoding="utf-8", newline="").read()
        h2 = h.replace("../../../", "../")              # one folder shallower: Drafts/<folder>/<c>/ -> <c>/
        t = dst / live
        t.parent.mkdir(parents=True, exist_ok=True)
        existed = t.is_file()
        io.open(t, "w", encoding="utf-8", newline="").write(h2)
        out.append(live)
        log.append("promoted %s -> %s%s" % (rel, live, " (replaces the live page)" if existed else ""))
    return out


# the launch tools open photos (Explore More picks its widest tier, share images are cut from card photos). In the copy
# each photo is an empty stand-in, so every tool the launch runs gets this sitecustomize on its PYTHONPATH: PIL opening a
# stand-in opens the real photo when this disk has it (read only; a tier the tool cuts is written into the copy), else a
# plain gray picture of a photo's shape, so a cloud checkout without photos still builds
SITECUSTOMIZE = """import os
try:
    from PIL import Image as _I
    _open = _I.open
    _COPY = os.environ.get("LAUNCH_PREVIEW_COPY", "")
    _REAL = os.environ.get("LAUNCH_PREVIEW_REAL", "")

    def _standin(fp, *a, **k):
        if _COPY and isinstance(fp, (str, os.PathLike)):
            p = os.path.abspath(os.fspath(fp))
            if p.startswith(_COPY + os.sep) and os.path.isfile(p) and os.path.getsize(p) == 0:
                real = os.path.join(_REAL, os.path.relpath(p, _COPY))
                if os.path.isfile(real) and os.path.getsize(real) > 0:
                    return _open(real, *a, **k)
                return _I.new("RGB", (1600, 1067), (221, 221, 214))
        return _open(fp, *a, **k)
    _I.open = _standin
except Exception:
    pass
"""


def _child_env(site_base, dst=None):
    env = _git_env()
    if dst is not None:
        hook = dst.parent / "pyhook"
        hook.mkdir(exist_ok=True)
        (hook / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
        env["PYTHONPATH"] = str(hook) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["LAUNCH_PREVIEW_COPY"] = str(dst.resolve())
        env["LAUNCH_PREVIEW_REAL"] = str(ROOT.resolve())
    for k in ("BLOG_STATE", "BLOG_STATE_DIR", "BLOG_STATE_DOTENV", "PHOTO_EDITOR_PORT"):
        env.pop(k, None)                                 # the copy keeps its state in itself, never the real Drafts/_state
    env.update({"BLOG_ALLOW_PARTIAL_IMAGES": "1",        # the stand-ins are on disk; this is for a sparse index
                "PUBLISH_NO_RATES": "1",                  # no network: the saved currency rates
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"})
    if site_base:
        env["PRELAUNCH_SITE"] = site_base                # fit_backgrounds measures the COPY's pages, not the live ones
    return env


def _wire(dst, country, keep, env, log):
    """the launch tool, run inside the copy"""
    tool = dst / "tools" / "retire_field_notes.py"
    args = [sys.executable, str(tool), country] + (["--keep-field-notes"] if keep else [])
    t0 = time.time()
    r = subprocess.run(args, cwd=str(dst), capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=env, timeout=900)
    lines = [x for x in (r.stdout or "").splitlines() if x.strip()]
    log.append("ran tools/retire_field_notes.py %s%s in the copy (%.0f s, exit %d)"
               % (country, " --keep-field-notes" if keep else "", time.time() - t0, r.returncode))
    log += ["  " + x for x in lines]
    if r.returncode != 0:
        err = [x for x in (r.stderr or "").splitlines() if x.strip()]
        log += ["  " + x for x in err[-6:]]
        return False, (err[-1] if err else "exit %d" % r.returncode)
    return True, ""


def _title(p):
    try:
        h = io.open(p, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""
    m = re.search(r"<h1[^>]*>(.*?)</h1>", h, re.S) or re.search(r"<title>(.*?)</title>", h, re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1))).strip() if m else ""


def _changed_pages(dst):
    """every page of the copy that differs from the live page (or is new)"""
    out = []
    for p in sorted(dst.rglob("*.html")):
        r = p.relative_to(dst).as_posix()
        if r.startswith(("tools/", "Drafts/", ".tmp/", "archive/")) or r == "editor.html":
            continue
        real = ROOT / r
        if not real.is_file():
            out.append((r, "new"))
        elif real.read_bytes() != p.read_bytes():
            out.append((r, "changed"))
    return out


def _has_history():
    """is the site root a git work tree with its history (the laptop, a cloud session's checkout)? The box's is not"""
    r = _git(ROOT, "rev-parse", "--show-toplevel")
    if r.returncode != 0 or not r.stdout.strip():
        return False
    try:
        if Path(r.stdout.strip()).resolve() != ROOT.resolve():
            return False                                 # a repository further up (never the site's own)
    except OSError:
        return False
    return _git(ROOT, "rev-parse", "--verify", "-q", "HEAD").returncode == 0


def _own_history(dst, log):
    """the copy's own repository: one commit of the pages just copied (before the photo stand-ins), so the date tools run"""
    if (dst / ".git").exists():
        raise RuntimeError("the copy already holds a .git; it must be a repository of its own")
    _git(dst, "init", "-q", check=True)
    top = _git(dst, "rev-parse", "--show-toplevel", "--absolute-git-dir").stdout.split()
    if len(top) != 2 or Path(top[0]).resolve() != dst.resolve() or Path(top[1]).resolve() != (dst / ".git").resolve():
        raise RuntimeError("the copy's repository is not its own (%s)" % " ".join(top))   # never the real site's
    _git(dst, "add", "-A", check=True)
    _git(dst, "-c", "user.name=launch preview", "-c", "user.email=preview@localhost", "-c", "commit.gpgsign=false",
         "commit", "-q", "--no-verify", "-m", "the site as it is now (no history here)", check=True)
    log.append("no git history at the site root (the cloud box ships the site without it): the copy has one commit of its own, "
               "so the dates the launch writes here are today's")


def _photos_here():
    """are the site's photos on this disk (the laptop), or left out (a cloud checkout)?"""
    try:
        import paths
        return not paths.images_missing(ROOT)
    except Exception:
        return (ROOT / "Images" / "web").is_dir()


def build(country, rels, keep=True, site_base=None, progress=None):
    """build the preview of launching `rels` (pages of `country`); returns the manifest"""
    step = progress or (lambda s: None)
    key = key_of(country, rels)
    home = BASE / key
    dst = home / "site"
    log, t0 = [], time.time()
    before = repo_status()
    if home.exists():
        shutil.rmtree(home)
    home.mkdir(parents=True)
    step("Copying the site")
    history = _has_history()
    if history:
        head = _git(ROOT, "rev-parse", "HEAD", check=True).stdout.strip()
        _git(home, "clone", "-q", "--shared", "--no-checkout", str(ROOT), "site", check=True)
        _git(dst, "remote", "remove", "origin")             # nothing in the copy can push anywhere
        _git(dst, "reset", "-q", head, check=True)          # index = this checkout's HEAD; the work tree comes next
    _copy_site(dst, log)
    if not history:
        _own_history(dst, log)
    _photo_standins(dst, log)
    step("Moving the drafts to their live addresses")
    launched = _promote(dst, rels, log)
    fn_live = (ROOT / country / "field-notes.html").is_file()
    guide_live = (ROOT / country / "index.html").is_file()
    wired, why = False, ""
    if fn_live or guide_live:
        step("Wiring them into the site (nav, cards, posts, Explore More)")
        wired, why = _wire(dst, country, keep or not fn_live, _child_env(site_base, dst), log)
    else:
        why = ("%s has no live page yet, so this is its first launch (tools/publish_country.py, which needs the flag code "
               "and continent): the pages are at their live addresses, but the nav, destinations card and home page are "
               "not wired in this preview" % country)
        log.append("not wired: " + why)
    after = repo_status()
    if after != before:
        log.append("WARNING: the real repo's git status changed during the build (it must not): %s"
                   % ", ".join(k for k in after if after.get(k) != before.get(k)))
    changed = _changed_pages(dst)
    ch = dict(changed)
    pages = []
    for r in launched:
        pages.append({"group": "Launching", "path": r, "title": _title(dst / r), "state": ch.get(r, "same")})
    cpage = "%s/index.html" % country
    if (dst / cpage).is_file() and cpage not in launched:
        pages.append({"group": "Site", "path": cpage, "title": "Country page", "state": ch.get(cpage, "same")})
    for r, label in SITE_PAGES:
        if (dst / r).is_file():
            pages.append({"group": "Site", "path": r, "title": label, "state": ch.get(r, "same")})
    fn = "%s/field-notes.html" % country
    if (dst / fn).is_file() and fn not in launched:
        pages.append({"group": "Site", "path": fn, "title": "Field notes", "state": ch.get(fn, "same")})
    shown = {p["path"] for p in pages}
    others = [r for r, _ in changed if r not in shown]
    man = {"key": key, "country": country, "rels": rels, "keep_field_notes": bool(keep), "built": datetime.now().isoformat(timespec="seconds"),
           "seconds": round(time.time() - t0, 1), "wired": wired, "not_wired": why, "pages": pages,
           "also_changed": others, "n_changed": len(changed), "log": log, "repo_unchanged": after == before,
           "photos_here": _photos_here(), "history": history,
           # what the launch tool asks a person to do: the same lines a real launch would print
           "actions": [x.strip() for x in log if re.search(r"ACTION NEEDED|WARN|LINK PROBLEM|SKIPPED", x)]}
    (home / "build.json").write_text(json.dumps(man, indent=1, ensure_ascii=False), encoding="utf-8")
    prune()
    return man


def prune(keep=4):
    """the newest few previews stay; a preview is a few dozen MB of copied pages"""
    try:
        homes = sorted((d for d in BASE.iterdir() if d.is_dir() and KEY_RE.match(d.name)), key=lambda d: d.stat().st_mtime, reverse=True)
    except OSError:
        return
    with _lock:
        busy = {j["key"] for j in _jobs.values() if j["state"] == "running"}
    for d in homes[keep:]:
        if d.name not in busy:
            shutil.rmtree(d, ignore_errors=True)


# ----------------------------------------------------------------------------- jobs (the tab polls one)
def start(country, rels, keep, site_base):
    key = key_of(country, rels)
    with _lock:
        for jid, j in _jobs.items():
            if j["key"] == key and j["state"] == "running":
                return jid                               # the same preview is being built: follow that one
        jid = uuid.uuid4().hex[:12]
        _jobs[jid] = {"key": key, "state": "running", "step": "Starting", "started": time.time(), "manifest": None, "error": None}

    def run():
        def step(s):
            _jobs[jid]["step"] = s
        try:
            _jobs[jid]["manifest"] = build(country, rels, keep, site_base, step)
            _jobs[jid]["state"] = "done"
        except Exception as e:                           # the tab shows it; the real repo was only read
            _jobs[jid].update(state="error", error=str(e).splitlines()[0][:400] if str(e) else type(e).__name__)
    threading.Thread(target=run, daemon=True).start()
    return jid


def job(jid):
    j = _jobs.get(jid)
    if not j:
        return None
    return {"state": j["state"], "step": j["step"], "seconds": round(time.time() - j["started"]), "key": j["key"],
            "manifest": j["manifest"], "error": j["error"]}


# ----------------------------------------------------------------------------- serving
DENY_SEG = re.compile(r"^(\.|tools$|drafts$|archive$|node_modules$|__pycache__$)", re.I)


def resolve(key, rel):
    """the file to send for /launch-preview/<key>/<rel>: the copy's, or for a photo the real one; None = 404"""
    if not KEY_RE.match(key or ""):
        return None
    rel = (rel or "").replace("\\", "/")
    if rel == "" or rel.endswith("/"):
        rel += "index.html"
    segs = [s for s in rel.split("/") if s not in ("", ".")]
    if not segs or any(s == ".." or ":" in s or DENY_SEG.match(s) for s in segs) or SKIP_FILE.match(segs[-1]):
        return None
    if segs[-1].lower().endswith((".py", ".json")) and segs[0] != "_content":
        return None
    rel = "/".join(segs)
    base = site_dir(key).resolve()
    p = (base / rel)
    try:
        rp = p.resolve()
    except OSError:
        return None
    if base not in rp.parents:
        return None
    if segs[0] == "Images":
        if rp.is_file() and rp.stat().st_size > 0:
            return rp                                    # a photo the launch cut in the copy (none today)
        real = (ROOT / rel)
        try:
            rr = real.resolve()
        except OSError:
            return None
        # the Images folder itself may be a link (the cloud box's R2 mount falls back to one): its target is the photos' home
        return rr if (ROOT / "Images").resolve() in rr.parents and rr.is_file() else None
    return rp if rp.is_file() else None


def valid_rels(country, asked):
    """the pages of a request that are this country's drafts, in one spelling. Matched against the draft list rather than
    prelaunch.safe_rel, which resolves links and so refuses every draft where Drafts/ is a link to the drafts repo (the
    cloud session layout)"""
    if not isinstance(asked, list):
        return []
    have = {p.relative_to(ROOT).as_posix() for p in dp.draft_pages(country)} if country else set()
    return sorted(dict.fromkeys(r for r in asked if isinstance(r, str) and r in have))


def register(bp):
    """prelaunch.py's blueprint carries the routes (the Launch tab's API lives on the photo server)"""
    from flask import abort, jsonify, request, send_file

    @bp.route("/api/launch/preview", methods=["GET", "POST", "OPTIONS"])
    def api_preview():
        if request.method == "OPTIONS":
            return "", 204
        import prelaunch as pl
        d = (request.get_json(force=True, silent=True) or {}) if request.method == "POST" else {"rels": request.args.getlist("rel"), "country": request.args.get("country")}
        if not isinstance(d, dict):
            return jsonify({"ok": False, "error": "Bad request."}), 400
        country = d.get("country")
        if not pl.known_country(country):
            return jsonify({"ok": False, "error": "Unknown country."}), 400
        rels = valid_rels(country, d.get("rels"))
        if not rels:
            return jsonify({"ok": False, "error": "Choose at least one page of %s." % country}), 400
        key = key_of(country, rels)
        if request.method == "GET" or d.get("cached"):
            return jsonify({"ok": True, "key": key, "manifest": manifest(key)})
        keep = d.get("keep_field_notes")
        keep = pl.field_notes_plan(country) != "retire" if keep is None else bool(keep)
        jid = start(country, rels, keep, request.host_url.rstrip("/") + "/launch-preview/%s/" % key)
        return jsonify({"ok": True, "job": jid, "key": key})

    @bp.route("/api/launch/preview/job/<jid>")
    def api_preview_job(jid):
        j = job(jid)
        if not j:
            abort(404)
        return jsonify(dict(j, ok=True))

    @bp.route("/launch-preview/<key>/", defaults={"rel": ""})
    @bp.route("/launch-preview/<key>/<path:rel>")
    def serve_preview(key, rel):
        p = resolve(key, rel)
        if not p:
            abort(404)
        resp = send_file(p, conditional=False)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Robots-Tag"] = "noindex"
        return resp


def main():
    argv = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not argv:
        print(__doc__)
        return 2
    country = argv[0]
    rels = valid_rels(country, [p.relative_to(ROOT).as_posix() for p in dp.draft_pages(country)] if len(argv) == 1 else argv[1:])
    man = build(country, rels, keep="--retire" not in sys.argv, progress=lambda s: print("..", s, file=sys.stderr))
    if "--json" in sys.argv:
        print(json.dumps(man, indent=1, ensure_ascii=False))
    else:
        print("\n".join(man["log"]))
        print("preview: .tmp/launch_preview/%s/site/  (%d pages differ from the live site; %s s)" % (man["key"], man["n_changed"], man["seconds"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())

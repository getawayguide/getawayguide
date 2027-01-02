"""git_history.py: fail loudly when a date tool has no git history to read.

The date tools (updated_line.py, gen_sitemap.py, sync_guides.py, article_dates.py, tools/seo/*) read
`git log` / `git ls-files`. With no repository at the root, or a shallow clone, those commands answer
with nothing, and every tool used to fall back quietly: today's date, an empty page list, a launch
order of "all new". The cloud editor's box ships the site without .git (box/pack_inputs.py), so a
launch there would have written wrong dates without a word (cloud editor plan A, 2026-12-05).

    import git_history
    git_history.require(ROOT, "gen_sitemap.py")     # raises NoGitHistory (a SystemExit) with the reason

NoGitHistory subclasses SystemExit on purpose: the tools wrap their git calls in `except Exception`
to survive one odd file, and this must not be swallowed there. Run as a script it exits 1 with the
message, which is what a caller's log shows.
"""
import os
import subprocess

_OK = {}


class NoGitHistory(SystemExit):
    pass


def _git(root, *args):
    try:
        r = subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
        return r.returncode, (r.stdout or "").strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def problem(root):
    """None when `root` is the top of a git work tree with full history, else why not."""
    root = str(root)
    code, top = _git(root, "rev-parse", "--show-toplevel")
    if code != 0 or not top:
        return "no git repository at %s" % root
    if os.path.normcase(os.path.realpath(top)) != os.path.normcase(os.path.realpath(root)):
        return "%s is not the top of a git work tree (the repository found is %s)" % (root, top)
    code, _ = _git(root, "rev-parse", "--verify", "-q", "HEAD")
    if code != 0:
        return "the git repository at %s has no commits" % root
    code, shallow = _git(root, "rev-parse", "--is-shallow-repository")
    if code == 0 and shallow == "true":
        return "the git repository at %s is a shallow clone, so its history is cut short" % root
    return None


def allow_dry_run(root):
    """A DRY RUN of a launch (it writes nothing) goes on without history: for the rest of this process require() answers
    for `root` without raising, and the dates it would have worked out are simply not there. -> the problem, or None when
    the history is there after all (then require() checks as always).

    Only publish_country.py --dry-run calls this (Kevin, 2027-01-02): the cloud editor's box has no history until a real
    launch clones it (get apps box/box_launch.py), and the editor's Publish dialog enables Publish only after a clean dry
    run, so the dry run stopping here meant no field-notes country could be published from the cloud editor. A real run
    never calls it: without history it stops as before."""
    why = problem(root)
    if why:
        _DRY[os.path.normcase(os.path.realpath(str(root)))] = why
    return why


_DRY = {}


def require(root, tool):
    """Raise NoGitHistory unless `root` has full git history. Checked once per root."""
    key = os.path.normcase(os.path.realpath(str(root)))
    if key in _DRY:
        return                                          # a dry run that writes nothing (allow_dry_run)
    if key not in _OK:
        why = problem(root)
        if why:
            raise NoGitHistory("ERROR: %s needs git history to date pages, and %s. Without it every date would "
                               "be wrong, so it stopped. Run it in a full or blobless clone." % (tool, why))
        _OK[key] = True

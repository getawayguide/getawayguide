#!/usr/bin/env python3
"""tools/work_sync.py on scratch repositories only (cloud editor v2, site saves, 2026-12-04).

    python tools/test_work_sync.py [--keep]

Three local bare repos stand in for GitHub: `public.git` (the public site, this checkout's origin in real life), `twin.git`
(getawayguide-work, branch work). The "laptop" is a clone with core.autocrlf on, uncommitted edits and another session's
staged files; the "cloud" is a clone of the twin committing as getawayguide <noreply@getawayguide.io>, as the Worker does.
The real repo, its working tree, Drafts/ and Images/ are never touched (the scratch folder is outside them).

  W1  a laptop commit reaches work (a plain fast-forward push)
  W2  a cloud commit reaches the laptop: main fast-forwards, the file on disk is work's (CRLF here), status clean
  W3  both sides, different files: one merge commit; both files on both sides
  W4  an uncommitted laptop edit of a file the cloud changed elsewhere: both changes on disk, the edit still uncommitted
  W5  the same lines changed on both sides (uncommitted here): a clash, NOTHING touched, three copies kept; --resolve work
  W6  another session's staged files: an unrelated one untouched; one the cloud changed elsewhere stays staged, rebased
  W7  the same lines committed on both sides: a clash, nothing touched; --resolve laptop settles it
  W8  a new cloud file where the laptop has an untracked file of that name: a clash
  W9  a cloud page edit's photo: committed once it is on disk (that file only), then pushed
  W10 the public repo is never written: its refs unchanged; a public remote, the origin and a main branch are refused
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "work_sync.py")
NOWIN = 0x08000000 if sys.platform == "win32" else 0
R = {"pass": 0, "fail": []}
CLOUD = ["-c", "user.name=getawayguide", "-c", "user.email=noreply@getawayguide.io"]
ME = ["-c", "user.name=laptop", "-c", "user.email=laptop@example.invalid"]


def ok(name, cond, extra=""):
    if cond:
        R["pass"] += 1
        print("  ok    " + name, flush=True)
    else:
        R["fail"].append(name)
        print("  FAIL  %s  %s" % (name, str(extra)[:600]), flush=True)


def git(cwd, *a, check=True, input=None):
    r = subprocess.run(["git", "-C", cwd, *a], capture_output=True, input=input, creationflags=NOWIN,
                       env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    if check and r.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(a), r.stderr.decode("utf-8", "replace")))
    return r.stdout.decode("utf-8", "replace").strip()


def ws(laptop, twin, *extra):
    r = subprocess.run([sys.executable, TOOL, "--once", "--json", "--repo", laptop, "--remote", twin, *extra], capture_output=True,
                       creationflags=NOWIN, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    out = r.stdout.decode("utf-8", "replace")
    res = None
    for line in out.splitlines():
        if line.startswith("{"):
            try:
                res = json.loads(line)
            except ValueError:
                pass
    return r.returncode, res or {}, out + r.stderr.decode("utf-8", "replace")


def tool(laptop, *a):
    r = subprocess.run([sys.executable, TOOL, "--repo", laptop, *a], capture_output=True, creationflags=NOWIN,
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    return r.returncode, r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")


def put(root, rel, text, crlf=False):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))


def read(root, rel):
    with open(os.path.join(root, rel), "rb") as f:
        return f.read().decode("utf-8")


def lines(n, tag="line"):
    return "".join("%s %d\n" % (tag, i) for i in range(1, n + 1))


def cloud_commit(cloud, twin, files, msg):
    git(cloud, "fetch", "-q", "origin", "work")
    git(cloud, "checkout", "-q", "-B", "work", "origin/work")
    for rel, text in files.items():
        if text is None:
            os.remove(os.path.join(cloud, rel))
        else:
            put(cloud, rel, text)
    git(cloud, "add", "-A")
    git(cloud, *CLOUD, "commit", "-q", "-m", msg)
    git(cloud, "push", "-q", "origin", "HEAD:work")
    return git(cloud, "rev-parse", "HEAD")


def edit_line(text, n, new):
    ls = text.split("\n")
    ls[n - 1] = new
    return "\n".join(ls)


def main(argv):
    tmp = tempfile.mkdtemp(prefix="worksync-test-")
    try:
        run(tmp)
    finally:
        if "--keep" not in argv:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print("kept", tmp)
    print("\n%d passed, %d failed%s" % (R["pass"], len(R["fail"]), (": " + ", ".join(R["fail"])) if R["fail"] else ""))
    return 1 if R["fail"] else 0


def run(tmp):
    seed = os.path.join(tmp, "seed")
    os.makedirs(seed)
    git(seed, "init", "-q", "-b", "main")
    git(seed, "config", "core.autocrlf", "false")
    files = {"index.html": "<!doctype html>\n" + lines(30, "home"), "armenia/yerevan.html": "<html>\n" + lines(40, "yerevan"),
             "tools/city_maps/yerevan.json": '{\n  "slug": "yerevan",\n  "pois": [\n    1,\n    2\n  ]\n}\n',
             "about.html": lines(10, "about"), "notes.txt": lines(20, "note"), "staged_only.txt": lines(5, "s"),
             "Images/web/Armenia/old-1x.webp": "img\n"}
    for rel, t in files.items():
        put(seed, rel, t)
    git(seed, "add", "-A")
    git(seed, *ME, "commit", "-q", "-m", "start")
    public, twin = os.path.join(tmp, "public.git"), os.path.join(tmp, "twin.git")
    git(tmp, "clone", "-q", "--bare", seed, public)
    git(tmp, "clone", "-q", "--bare", seed, twin)
    git(twin, "branch", "work", "main")
    laptop, cloud = os.path.join(tmp, "laptop"), os.path.join(tmp, "cloud")
    git(tmp, "clone", "-q", public, laptop)                  # origin = the public repo, as on the real laptop
    git(laptop, "config", "core.autocrlf", "true")
    for rel in files:                                        # the checkout's own form: CRLF on disk
        os.remove(os.path.join(laptop, rel))
    git(laptop, "checkout", "-q", "--", ".")
    git(tmp, "clone", "-q", "-c", "core.autocrlf=false", twin, cloud)
    pub_refs = git(public, "for-each-ref")
    ok("setup: the laptop's files are CRLF on disk", "\r\n" in read(laptop, "index.html"))

    # W1
    put(laptop, "about.html", lines(10, "about") + "laptop line\n", crlf=True)
    git(laptop, *ME, "commit", "-q", "-m", "laptop edit", "--", "about.html")
    rc, res, out = ws(laptop, twin)
    ok("W1 a laptop commit reaches work", rc == 0 and git(twin, "rev-parse", "work") == git(laptop, "rev-parse", "main"), out)

    # W2
    c = cloud_commit(cloud, twin, {"tools/city_maps/yerevan.json": '{\n  "slug": "yerevan",\n  "pois": [\n    1,\n    2,\n    3\n  ]\n}\n'}, "City map yerevan edited")
    rc, res, out = ws(laptop, twin)
    ok("W2 a cloud commit reaches the laptop (fast-forward)", rc == 0 and git(laptop, "rev-parse", "main") == c and res.get("how") == "fast-forward", out)
    j = read(laptop, "tools/city_maps/yerevan.json")
    ok("W2 the file on disk is work's, in this checkout's form, and clean", "3\r\n" in j and git(laptop, "status", "--porcelain", "--", "tools/city_maps/yerevan.json") == "", repr(j[:80]))

    # W3
    put(laptop, "notes.txt", lines(20, "note") + "laptop note\n", crlf=True)
    git(laptop, *ME, "commit", "-q", "-m", "laptop note", "--", "notes.txt")
    cloud_commit(cloud, twin, {"index.html": "<!doctype html>\n" + lines(30, "home") + "<p>card</p>\n"}, "Card photo for index")
    rc, res, out = ws(laptop, twin)
    m = git(laptop, "rev-parse", "main")
    ok("W3 both sides, different files: merged and pushed", rc == 0 and res.get("how") == "merge" and git(twin, "rev-parse", "work") == m
       and len(git(laptop, "log", "-1", "--format=%P", m).split()) == 2, out)
    ok("W3 both files on both sides", "card" in read(laptop, "index.html") and "laptop note" in git(twin, "show", "work:notes.txt")
       and git(laptop, "status", "--porcelain", "--", "index.html") == "")

    # W4
    y0 = "<html>\n" + lines(40, "yerevan")
    put(laptop, "armenia/yerevan.html", edit_line(y0, 3, "yerevan 2 EDITED ON THE LAPTOP"), crlf=True)
    cloud_commit(cloud, twin, {"armenia/yerevan.html": edit_line(y0, 30, "yerevan 29 map figure from the cloud")}, "Route map yerevan edited")
    rc, res, out = ws(laptop, twin)
    y = read(laptop, "armenia/yerevan.html")
    diff = git(laptop, "diff", "HEAD", "--", "armenia/yerevan.html")
    ok("W4 an uncommitted edit kept and the cloud's change merged in", rc == 0 and "EDITED ON THE LAPTOP" in y and "map figure from the cloud" in y, out)
    ok("W4 the edit is still uncommitted, and the only difference from main", "+yerevan 2 EDITED" in diff and "map figure" not in diff
       and "map figure from the cloud" in git(laptop, "show", "HEAD:armenia/yerevan.html"), diff[:400])
    ok("W4 CRLF kept on disk", "\r\n" in y)

    # W5
    before_head, before_bytes = git(laptop, "rev-parse", "HEAD"), open(os.path.join(laptop, "armenia/yerevan.html"), "rb").read()
    before_index = git(laptop, "ls-files", "-s")
    git(cloud, "fetch", "-q", "origin", "work")
    cy = git(cloud, "show", "origin/work:armenia/yerevan.html") + "\n"
    cloud_commit(cloud, twin, {"armenia/yerevan.html": edit_line(cy, 3, "yerevan 2 CHANGED IN THE CLOUD")}, "Launch fix on yerevan")
    rc, res, out = ws(laptop, twin)
    ok("W5 the same lines on both sides: a clash (exit 2)", rc == 2 and res.get("result") == "clash" and res.get("files") == ["armenia/yerevan.html"], out)
    ok("W5 nothing touched: main, the file's bytes, the index", git(laptop, "rev-parse", "HEAD") == before_head
       and open(os.path.join(laptop, "armenia/yerevan.html"), "rb").read() == before_bytes and git(laptop, "ls-files", "-s") == before_index)
    folder = os.path.join(laptop, res.get("folder") or "nope")
    ok("W5 three copies kept (base, laptop, work)", all(os.path.isfile(os.path.join(folder, s, "armenia", "yerevan.html")) for s in ("base", "laptop", "work"))
       and "CHANGED IN THE CLOUD" in read(folder, "work/armenia/yerevan.html"), folder)
    rc2, st = tool(laptop, "--status")
    ok("W5 --status says so", rc2 == 2 and "CLASH" in st and "armenia/yerevan.html" in st, st)
    rc3, res3, out3 = ws(laptop, twin)
    ok("W5 the next pass is the same clash, nothing new", rc3 == 2 and res3.get("same"), out3)
    tool(laptop, "--resolve", "armenia/yerevan.html", "--take", "work")
    rc, res, out = ws(laptop, twin)
    ok("W5 --resolve work: work's copy on disk, the laptop's edit kept in the clash folder", rc == 0 and "CHANGED IN THE CLOUD" in read(laptop, "armenia/yerevan.html")
       and "EDITED ON THE LAPTOP" in read(folder, "laptop/armenia/yerevan.html") and git(laptop, "status", "--porcelain", "--", "armenia/yerevan.html") == "", out)

    # W6: another session stages two files; the cloud changes one of them elsewhere
    put(laptop, "staged_only.txt", lines(5, "s") + "their staged line\n", crlf=True)
    n0 = read(laptop, "notes.txt").replace("\r\n", "\n")
    put(laptop, "notes.txt", edit_line(n0, 2, "note 1 STAGED BY ANOTHER SESSION"), crlf=True)
    git(laptop, "add", "--", "staged_only.txt", "notes.txt")
    staged_only = git(laptop, "ls-files", "-s", "--", "staged_only.txt")
    cloud_commit(cloud, twin, {"notes.txt": edit_line(git(cloud, "show", "origin/work:notes.txt") + "\n", 18, "note 17 from the cloud")}, "cloud note")
    rc, res, out = ws(laptop, twin)
    staged = git(laptop, "diff", "--cached", "--", "notes.txt")
    ok("W6 the unrelated staged file untouched", git(laptop, "ls-files", "-s", "--", "staged_only.txt") == staged_only, out)
    ok("W6 the staged file stays staged, its change on top of the cloud's", rc == 0 and "+note 1 STAGED BY ANOTHER SESSION" in staged
       and "note 17 from the cloud" not in staged and "note 17 from the cloud" in git(laptop, "show", "HEAD:notes.txt")
       and "note 17 from the cloud" in read(laptop, "notes.txt") and "STAGED BY ANOTHER" in read(laptop, "notes.txt"), staged[:500] + out)
    git(laptop, "reset", "-q", "--", "staged_only.txt", "notes.txt")        # the test's own staging, put back
    git(laptop, "checkout", "-q", "--", "staged_only.txt", "notes.txt")

    # W7: the same lines committed on both sides
    a0 = read(laptop, "about.html").replace("\r\n", "\n")
    put(laptop, "about.html", edit_line(a0, 1, "about LAPTOP COMMIT"), crlf=True)
    git(laptop, *ME, "commit", "-q", "-m", "laptop about", "--", "about.html")
    cloud_commit(cloud, twin, {"about.html": edit_line(git(cloud, "show", "origin/work:about.html") + "\n", 1, "about CLOUD COMMIT")}, "cloud about")
    h7 = git(laptop, "rev-parse", "HEAD")
    rc, res, out = ws(laptop, twin)
    ok("W7 committed on both sides: a clash, nothing touched", rc == 2 and res.get("kind") == "commits" and git(laptop, "rev-parse", "HEAD") == h7
       and "LAPTOP COMMIT" in read(laptop, "about.html"), out)
    tool(laptop, "--resolve", "about.html", "--take", "laptop")
    rc, res, out = ws(laptop, twin)
    ok("W7 --resolve laptop: merged with the laptop's copy, pushed", rc == 0 and "LAPTOP COMMIT" in git(twin, "show", "work:about.html")
       and git(twin, "rev-parse", "work") == git(laptop, "rev-parse", "main"), out)

    # W8: a new cloud file where the laptop has an untracked one of that name
    put(laptop, "armenia/gyumri.html", "laptop's own draft of gyumri\n", crlf=True)
    h8 = git(laptop, "rev-parse", "HEAD")
    cloud_commit(cloud, twin, {"armenia/gyumri.html": "<html>gyumri from the cloud</html>\n"}, "new page")
    rc, res, out = ws(laptop, twin)
    ok("W8 an untracked file of that name: a clash, kept as it is", rc == 2 and "armenia/gyumri.html" in (res.get("files") or [])
       and read(laptop, "armenia/gyumri.html").startswith("laptop's own") and git(laptop, "rev-parse", "HEAD") == h8, out)
    os.remove(os.path.join(laptop, "armenia/gyumri.html"))
    rc, res, out = ws(laptop, twin)
    ok("W8 once it is moved away, the page comes in", rc == 0 and "from the cloud" in read(laptop, "armenia/gyumri.html"), out)

    # W9: a cloud page edit that points at a new photo
    cloud_commit(cloud, twin, {"armenia/gyumri.html": '<html><img src="../Images/web/Armenia/new-1x.webp" srcset="../Images/web/Armenia/new-1x.webp 576w, ../Images/web/Armenia/old-1x.webp 1000w"></html>\n'},
                 "Photo tiers of armenia/gyumri.html")
    rc, res, out = ws(laptop, twin)
    ok("W9 the photo is not here yet: the page waits", rc == 0 and (res.get("photos_waiting") or {}).get("armenia/gyumri.html") == 1, out)
    put(laptop, "notes.txt", read(laptop, "notes.txt") + "an unrelated uncommitted edit\r\n")
    put(laptop, "Images/web/Armenia/new-1x.webp", "new image bytes\n")      # r2_web_pull.py brought it
    rc, res, out = ws(laptop, twin)
    last = git(laptop, "show", "--name-only", "--format=%s", "HEAD")
    ok("W9 the photo committed (that file only) and pushed", rc == 0 and res.get("photos_committed") == 1 and "Images/web/Armenia/new-1x.webp" in last
       and "notes.txt" not in last and git(twin, "rev-parse", "work") == git(laptop, "rev-parse", "main"), last + out)
    ok("W9 the unrelated edit still uncommitted", "an unrelated uncommitted edit" in read(laptop, "notes.txt")
       and "notes.txt" in git(laptop, "status", "--porcelain"))

    # W10
    ok("W10 the public repo was never written", git(public, "for-each-ref") == pub_refs)
    rc, _r, out = ws(laptop, public)
    ok("W10 the origin (the public repo) is refused as a remote", rc == 1 and "refused" in out, out)
    rc, _r, out = ws(laptop, "https://github.com/getawayguide/getawayguide.git")
    ok("W10 the public URL is refused", rc == 1 and "public site repo" in out, out)
    rc, _r, out = ws(laptop, twin, "--work", "main")
    ok("W10 a main branch is refused", rc == 1 and "refused" in out, out)
    ok("W10 still nothing in the public repo", git(public, "for-each-ref") == pub_refs)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

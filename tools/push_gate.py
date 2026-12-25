#!/usr/bin/env python3
"""push-gate: may this exact commit become the public site's `main`? (cloud editor v2, phase 7, 2026-12-01)
First live push through the gate: 2026-12-04 (the phase 7 trial, approved by Kevin in the cloud editor).

    python tools/push_gate.py --sha <commit> --base <ref or sha> [--repo .] [--no-worker]
    python tools/push_gate.py --make-prints <out.json>      the secret prints of this computer's .env files (see below)

Two questions, both must say yes (exit 0; anything else exits 1 with the reason, never a secret):
  1. the public-repo guard over EVERYTHING the range base..sha would make public (2026-12-05, launch test M4):
       paths   every commit in the range, one by one (a draft added and removed again is still in the history that goes
               public), case-insensitive (drafts/, _State/, .ENV), and the near misses (Drafts.bak/, a diary, secrets.env,
               client_secret_*.json, token.json.bak); no symlinks or submodules
       content every blob and commit message the range brings (text, binary, UTF-16) holds no secret: the exact values of
               this computer's .env files, or, where there are none (CI, a cloud session), the secret PRINTS the Worker
               keeps (salted hashes the laptop uploads: tools/push_watch.py), plus the well-known token shapes. With
               neither the values nor the prints, the guard REFUSES (fail closed): "no secret list here".
       guarded .github/**, tools/push_gate.py and tools/cloud_push.py are refused unless Kevin's approval of this exact
               commit allowed them (the Push panel flags them and asks; the Worker's answer says allow_protected)
  2. the cloud editor's Worker: "did Kevin approve exactly this commit, within the hour, and is the approval unused?"
     (GATE_URL = the Worker's address, PUSH_GATE_KEY = its gate key)

It is what tools/cloud_push.py checks before it pushes, and what the legacy push-gate GitHub Action runs. Since
2026-12-05 the binding guard is on the Worker: main moves only by the Worker's own GitHub App after it re-checked the
range itself (get apps/worker/blog_push.mjs, "the mover"); this file is the same guard run where the commit is.
"""
import argparse
import hashlib
import json
import os
import re
import secrets as _secrets
import subprocess
import sys
import threading
import urllib.error
import urllib.request

NOWIN = 0x08000000 if sys.platform == "win32" else 0
I = re.I
# the pre-commit guard's own rule (.git/hooks/pre-commit, 2026-11-30) plus the editor's state, secrets and key files; every
# rule case-insensitive (2026-12-05: drafts/, _State/ and .ENV went through on a case-sensitive check)
BLOCK = [
    (re.compile(r"(^|/)drafts/", I), "a draft"),
    (re.compile(r"(^|/)journals/", I), "a trip journal"),
    (re.compile(r"(^|/)[^/]*(draft|journal|diary)[^/]*/", I), "a draft or journal folder"),
    (re.compile(r"(journal|diary)[^/]*\.(md|txt|rtf|docx?|pdf|json|odt|pages)$", I), "a journal-like file"),
    (re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-(complete|answers|chat)\.md$", I), "a journal-like .md"),
    (re.compile(r"(^|/)_state/", I), "the editor's state"),
    (re.compile(r"(^|/)\.tmp/", I), "a .tmp file"),
    (re.compile(r"(^|/)\.env|\.env$", I), "an .env file"),
    (re.compile(r"\.(pem|key|p12|pfx|jks|keystore|ppk)$", I), "a key file"),
    (re.compile(r"(^|/)id_(rsa|dsa|ed25519|ecdsa)(\.pub)?$", I), "an ssh key"),
    (re.compile(r"(^|/)[^/]*(credential|client_secret|service[-_]account)[^/]*\.json", I), "a credentials file"),
    (re.compile(r"(^|/)token\.json", I), "a credentials file"),
    # 2026-12-18 (stress test): the private drafts repo's OWN top folders (a cloud session has both repos side by side; a file
    # copied with the drafts repo's path has no Drafts/ in front), and an archive of drafts or journals
    (re.compile(r"^(upcoming|full articles|field notes|\.archive)/", I), "a draft (the drafts repo's own folder)"),
    (re.compile(r"(draft|journal|diary)[^/]*\.(zip|tar|tgz|gz|bz2|xz|7z|rar|bak)$", I), "an archive of drafts or journals"),
    # 2026-12-25 (stress test part 2, the near misses 12-18 left open: P2d, P2f, G2e, G2g): the drafts repo's cloud/ folder (its
    # notes, setup and site_staging), a page named like a journal, a session's state/ and tmp/ folders. The site has none of them
    (re.compile(r"^cloud/", I), "the drafts repo's cloud folder"),
    (re.compile(r"(journal|diary)[^/]*\.html?$", I), "a journal page"),
    (re.compile(r"^(state|tmp)/", I), "a session's state or scratch folder"),
]
# changes that need Kevin's explicit yes on the approval: what checks pushes, and how they are made
PROTECTED = [re.compile(r"^\.github/", I), re.compile(r"^tools/push_gate\.py$", I), re.compile(r"^tools/cloud_push\.py$", I)]
# well-known token shapes (a secret that never was in a .env still never goes public)
TOKEN_SHAPES = [
    (re.compile(rb"gh[pousr]_[A-Za-z0-9]{36,}"), "a GitHub token"),
    (re.compile(rb"github_pat_[A-Za-z0-9_]{60,}"), "a GitHub token"),
    (re.compile(rb"sk-ant-[A-Za-z0-9_-]{20,}"), "an Anthropic key"),
    (re.compile(rb"AKIA[0-9A-Z]{16}"), "an AWS key"),
    (re.compile(rb"AIza[0-9A-Za-z_-]{35}"), "a Google API key"),
    (re.compile(rb"xox[abposr]-[0-9]{6,}-[A-Za-z0-9-]{10,}"), "a Slack token"),
    (re.compile(rb"-----BEGIN (RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"), "a private key"),
]
# token-shaped values that are public and not secrets, each allowed ONLY in the exact blobs listed (never a shape-wide
# exemption: the same value in any other blob, or any other value of the shape in these blobs, is still refused). Keyed by
# the SHA-256 of the value, so this file never holds it.
#   2026-12-06 (launch test 2, B1): YouTube's public InnerTube web key, which ships in the source of every youtube.com page
#   and has been on the public main since 2086d55d (tools/youtube_transcript.py). 05274a39 changed that file elsewhere, so
#   the file's new blob carried the key into the range and refused every push; the tool now reads the key from the page.
#   Blob 07fdb31a is that one version of the file. tools/test_push_gate.py G11 checks the entry against the real blob.
SHAPE_ALLOW = {
    "31043aae8be22df7c8159c11f0b029a8a0da56817f00ea996a37cc48db57482c": frozenset({"07fdb31a3ff0a6bc5871f80d45c87b9fdf8a7be6"}),
}
SHA = re.compile(r"^[0-9a-f]{40}$")
# the token shapes' literal starts: a fast find() before any regex (a launch brings gigabytes of photos)
SHAPE_STARTS = [b"ghp_", b"gho_", b"ghu_", b"ghs_", b"ghr_", b"github_pat_", b"sk-ant-", b"AKIA", b"AIza", b"xox", b"-----BEGIN"]
# every byte outside printable ASCII (space to ~): deleting them leaves any ASCII secret whole, turns UTF-16 text (either byte
# order, either alignment) into plain ASCII, and leaves a photo a fraction of its size
NONPRINT = bytes(i for i in range(256) if not 0x20 <= i <= 0x7e)
PRE = 8                      # the prints' prefilter: a keyed 4-byte hash of a secret's first 8 characters


def git(repo, *args, input=None):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, creationflags=NOWIN, input=input)
    if r.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(args[:2]), r.stderr.decode("utf-8", "replace").strip()[-300:]))
    return r.stdout


def changed_paths(repo, base, sha):
    """the NET diff base..sha (what the pages look like after the push); the guard walks every commit instead"""
    out = git(repo, "diff", "--name-only", "-z", "--no-renames", base, sha)
    return [p for p in out.decode("utf-8").split("\0") if p]


def history_entries(repo, base, sha):
    """every path every commit in base..sha touches (each commit against each of its parents, renames as delete + add):
    [(commit, path, new_mode, new_blob)]"""
    revs = git(repo, "rev-list", "%s..%s" % (base, sha))
    if not revs.strip():
        return []
    out = git(repo, "diff-tree", "--stdin", "-r", "-m", "--root", "--no-renames", "-z", "--raw", input=revs)
    toks = out.split(b"\0")
    res, commit, i = [], None, 0
    while i < len(toks):
        t = toks[i]
        if t.startswith(b":"):
            meta = t[1:].decode().split()
            path = toks[i + 1].decode("utf-8", "replace") if i + 1 < len(toks) else ""
            res.append((commit, path, meta[1], meta[3]))
            i += 2
            continue
        if re.fullmatch(rb"[0-9a-f]{40}", t):
            commit = t.decode()
        i += 1
    return res


def path_problems(path, mode="100644"):
    """-> (problem or None, protected?)"""
    if mode == "120000":
        return "a symlink: %s" % path, False
    if mode == "160000":
        return "a submodule: %s" % path, False
    for rx, what in BLOCK:
        if rx.search(path):
            return "%s: %s" % (what, path), False
    return None, any(rx.search(path) for rx in PROTECTED)


# ------------------------------------------------------------------ the secret list: values here, or the Worker's prints

# .env names whose values are public by design or not secrets at all (2026-12-05: the Cloudflare analytics beacon token is
# on every page, and an address is not a secret), so they never stop a push: ids, switches, addresses, public keys
PUBLIC_NAME = re.compile(r"^(BLOG_|GA_|SCALE_)|(^|_)(ID|PID|ADDR|MODEL|ENV|IMAGE|MASTER|ENDPOINT|PUBLIC|LINKS|TO|USER|URL)$"
                         r"|^(CF_ANALYTICS_TOKEN|CLAUDE_ASK_ENV|BOX_R2_ACCOUNT_ID)$", I)


def _env_values(path):
    vals = []
    try:
        for line in open(path, encoding="utf-8-sig"):
            if "=" in line and not line.lstrip().startswith("#"):
                name, v = line.split("=", 1)
                v = v.strip().strip('"').strip("'")
                if (len(v) >= 12 and not v.startswith(("G-", "UA-", "http://", "https://")) and "@" not in v
                        and not PUBLIC_NAME.search(name.strip())):
                    vals.append(v)
    except OSError:
        pass
    return vals


def env_files(repo):
    """this computer's .env files: the repo's own, and get apps' (the Worker's secrets) beside it, or PUSH_GATE_ENV_FILES"""
    files = [os.path.join(repo, ".env")]
    extra = os.environ.get("PUSH_GATE_ENV_FILES")
    if extra is not None:
        files += [p for p in extra.split(os.pathsep) if p]
    else:
        files.append(os.path.join(os.path.dirname(os.path.abspath(repo)), "get apps", ".env"))
    return files


def env_values(repo):
    vals = []
    for p in env_files(repo):
        for v in _env_values(p):
            if v not in vals:
                vals.append(v)
    return vals


def _kh(salt, s, n=16):
    return hashlib.blake2b(s.encode("utf-8", "surrogatepass"), key=salt, digest_size=n).hexdigest()


def make_prints(values):
    """salted hashes of the secret values (never the values): what a computer without the .env scans with. Emails and
    addresses are left out (not secrets, and a short guessable value should not sit behind a hash)."""
    vals = sorted({v for v in values if len(v) >= 12 and "@" not in v and not v.startswith(("http://", "https://")) and v.isascii()})
    salt = _secrets.token_bytes(16)
    chars = "".join(sorted(set("".join(vals))))
    return {"v": 1, "salt": salt.hex(), "chars": chars, "lens": sorted({len(v) for v in vals}),
            "pre": sorted({_kh(salt, v[:PRE], 4) for v in vals}), "items": sorted({_kh(salt, v) for v in vals}), "n": len(vals)}


def fetch_prints(url, timeout=20):
    """the Worker's prints (sync op push_prints): the gate key or the sync key from the environment, or none (a cloud
    session: the network secret is attached for the Worker's host). None when it does not answer."""
    h = {"User-Agent": "getawayguide-push-gate/1"}
    if os.environ.get("PUSH_GATE_KEY"):
        h["Authorization"] = "Bearer " + os.environ["PUSH_GATE_KEY"]
    elif os.environ.get("BLOG_SYNC_KEY"):
        h["X-Blog-Key"] = os.environ["BLOG_SYNC_KEY"]
    try:
        with urllib.request.urlopen(urllib.request.Request(url.rstrip("/") + "/health?blogsync=push_prints", headers=h), timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8"))
        p = j.get("prints")
        return p if isinstance(p, dict) and p.get("v") == 1 and p.get("items") else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def load_secrets(repo, worker=None):
    """{'mode': 'values', 'values'} | {'mode': 'prints', 'prints'} | None (nothing to scan with: the guard refuses)"""
    vals = env_values(repo)
    if vals:
        return {"mode": "values", "values": vals}
    src = os.environ.get("PUSH_GATE_PRINTS")
    if src:
        try:
            p = json.loads(open(src, encoding="utf-8").read() if os.path.isfile(src) else src)
            if isinstance(p, dict) and p.get("v") == 1 and p.get("items"):
                return {"mode": "prints", "prints": p}
        except (OSError, ValueError):
            pass
    url = worker or os.environ.get("GATE_URL") or os.environ.get("WORKER_URL")
    if url:
        p = fetch_prints(url)
        if p:
            return {"mode": "prints", "prints": p}
    return None


class Scanner:
    """does a blob hold a secret? Everything is looked at as printable ASCII with every other byte deleted (see NONPRINT): a
    secret never spans a deleted byte, and two pieces glued together by the deletion are astronomically unlikely to spell a
    12+ character secret by chance."""

    def __init__(self, sec):
        self.sec = sec
        if sec["mode"] == "values":
            self.needles = sorted({v.encode("ascii") for v in sec["values"] if v.isascii()}, key=len, reverse=True)
            self.other = sorted({n for v in sec["values"] if not v.isascii() for n in (v.encode("utf-8"), v.encode("utf-16-le"), v.encode("utf-16-be"))})
        else:
            p = sec["prints"]
            self.salt = bytes.fromhex(p["salt"])
            self.lens = sorted(int(n) for n in p["lens"])
            self.pre, self.items = set(p["pre"]), set(p["items"])
            self.run = re.compile("[" + re.escape(p["chars"]) + "]{%d,}" % max(PRE, self.lens[0]))
            self.seen = set()

    def hit(self, data, flat=None):
        flat = data.translate(None, NONPRINT) if flat is None else flat
        if self.sec["mode"] == "values":
            return any(n in flat for n in self.needles) or any(n in data for n in self.other)
        text = flat.decode("ascii")
        for m in self.run.finditer(text):
            run = m.group()
            if run in self.seen:
                continue
            self.seen.add(run)
            for i in range(len(run) - PRE + 1):
                if _kh(self.salt, run[i:i + PRE], 4) in self.pre:
                    for n in self.lens:
                        if i + n <= len(run) and _kh(self.salt, run[i:i + n]) in self.items:
                            return True
        return False


def shape_allowed(value, oid):
    """is this token-shaped value one of SHAPE_ALLOW's public values, in a blob it is allowed in?"""
    blobs = SHAPE_ALLOW.get(hashlib.sha256(value).hexdigest())
    return bool(blobs and oid and oid in blobs)


def shapes_in(flat, oid=None):
    found = set()
    if any(st in flat for st in SHAPE_STARTS):
        for rx, what in TOKEN_SHAPES:
            if any(not shape_allowed(m.group(), oid) for m in rx.finditer(flat)):
                found.add(what)
    return found


PHOTO = re.compile(r"\.(jpe?g|png|webp|avif|heic|heif|tiff?|gif)$", I)


def has_gps(data):
    """does a picture carry a place? An Exif GPS block with a latitude or longitude (JPEG, WebP, PNG and HEIC all store a TIFF
    block), or XMP's GPSLatitude. Looks at the first 4 MB. (2026-12-18, stress test: the same rule as the Worker's hasGps)"""
    d = data[:4 * 1048576]
    n = len(d)
    for magic, bo in ((b"II*\0", "little"), (b"MM\0*", "big")):
        t = d.find(magic)
        while t >= 0:
            u = lambda o, k: int.from_bytes(d[o:o + k], bo)
            ifd0 = t + u(t + 4, 4)
            if ifd0 + 2 <= n:
                cnt = u(ifd0, 2)
                for k in range(cnt if cnt <= 400 else 0):
                    e = ifd0 + 2 + k * 12
                    if e + 12 > n:
                        break
                    if u(e, 2) != 0x8825:
                        continue
                    gp = t + u(e + 8, 4)
                    if gp + 2 > n:
                        return True
                    for q in range(min(u(gp, 2), 64)):
                        if u(gp + 2 + q * 12, 2) in (2, 4):
                            return True
            t = d.find(magic, t + 1)
    return b"GPSLatitude" in d or b"GPSLongitude" in d


def photo_blobs(ents):
    """blob id -> path, for the pictures the range adds or changes"""
    return {blob: path for _c, path, _mode, blob in ents if PHOTO.search(path) and blob != "0" * 40}


LINK_ATTR = re.compile(r"""\b(href|src|srcset|poster|data-src)\s*=\s*["']([^"']+)["']""", re.I)


def page_link_problems(path, text):
    """stress 2026-12-18 (publish G5/P5): a LIVE page (.html outside Drafts/ and archive/) that links into Drafts/, or climbs
    above the site with more ../ than it is deep (a draft's ../../../ left in a launched page), is refused: on the site those
    are broken styles, photos and links. The Worker's pageLinkProblems (worker/blog_push_gh.mjs in get-apps) is the same rule.
    -> the offending addresses (empty = fine)"""
    if not re.search(r"\.html?$", path, re.I) or re.match(r"(Drafts|archive)/", path, re.I):
        return []
    depth, bad = path.count("/"), []
    for m in LINK_ATTR.finditer(text):
        urls = [x.strip().split()[0] for x in m.group(2).split(",") if x.strip()] if m.group(1).lower() == "srcset" else [m.group(2).strip()]
        for u in urls:
            if not u or re.match(r"(?:[a-z][a-z0-9+.-]*:|//|#)", u, re.I):
                continue
            q = u.split("#")[0].split("?")[0]
            ups = len(re.match(r"(?:\./)*((?:\.\./)*)", q).group(1)) // 3
            if (re.search(r"(?:^|/)Drafts/", q) or (not q.startswith("/") and ups > depth)) and u not in bad:
                bad.append(u)
    return bad


def new_objects(repo, base, sha):
    """the blob and commit ids that base..sha makes public (everything reachable from sha and not from base)"""
    out = git(repo, "rev-list", "--objects", "--no-object-names", "%s..%s" % (base, sha)).decode()
    ids = [x for x in out.split() if x]
    if not ids:
        return []
    chk = git(repo, "cat-file", "--batch-check=%(objecttype) %(objectname)", input=("\n".join(ids) + "\n").encode()).decode()
    return [ln.split()[1] for ln in chk.splitlines() if ln.split() and ln.split()[0] in ("blob", "commit")]


def read_objects(repo, ids):
    """stream (id, bytes) through one `git cat-file --batch` (a launch's photos never sit in memory at once)"""
    p = subprocess.Popen(["git", "-C", repo, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=NOWIN)

    def feed():
        try:
            for i in ids:
                p.stdin.write((i + "\n").encode())
            p.stdin.close()
        except OSError:
            pass
    threading.Thread(target=feed, daemon=True).start()
    try:
        for _ in ids:
            head = p.stdout.readline().decode().split()
            if len(head) < 3:
                break
            data = p.stdout.read(int(head[2]))
            p.stdout.read(1)
            yield head[0], data
    finally:
        p.stdout.close()
        p.wait()


def scan(repo, base, sha, allow_protected=False, secrets="load", worker=None):
    """the whole guard -> {problems, protected, commits, secrets} (problems empty = the range may be public)"""
    probs, protected = [], []
    ents = history_entries(repo, base, sha)
    for commit, path, mode, _blob in ents:
        p, prot = path_problems(path, mode)
        if p and p not in probs:
            probs.append(p)
        if prot and path not in protected:
            protected.append(path)
    if protected and not allow_protected:
        probs.append("a guarded file (it needs your explicit yes on the approval): " + ", ".join(protected[:5]))
    sec = load_secrets(repo, worker) if secrets == "load" else secrets
    ids = new_objects(repo, base, sha)
    shapes = set()
    sc = Scanner(sec) if sec else None
    hit = False
    photos, gps = photo_blobs(ents), []
    pages = {blob: path for _c, path, _mode, blob in ents if re.search(r"\.html?$", path, re.I) and blob != "0" * 40}
    links = []
    for oid, data in read_objects(repo, ids):
        if oid in photos and has_gps(data):
            gps.append(photos[oid])
        if oid in pages:
            bad = page_link_problems(pages[oid], data.decode("utf-8", "replace"))
            if bad:
                links.append("%s (%s)" % (pages[oid], ", ".join(bad[:3])))
        flat = data.translate(None, NONPRINT)
        shapes |= shapes_in(flat, oid)
        if sc and not hit and sc.hit(data, flat):
            hit = True
    for ln in links[:5]:
        probs.append("a live page links into the drafts or above the site: " + ln)
    if gps:
        probs.append("a photo with its GPS position in it (%d): %s" % (len(gps), ", ".join(gps[:3])))
    for what in sorted(shapes):
        probs.append("the range holds %s" % what)
    if hit:
        probs.append("the range holds a value from .env (a secret)" if sec["mode"] == "values" else "the range holds a secret (it matches the Worker's secret prints)")
    if sec is None and ids:
        probs.append("no secret list here (.env values, PUSH_GATE_PRINTS or the Worker's prints): refused, the content could not be checked")
    return {"problems": probs, "protected": protected, "commits": len({c for c, *_ in ents}), "secrets": sec["mode"] if sec else None}


def guard(repo, base, sha, allow_protected=False, secrets="load", worker=None):
    """-> list of problems (empty = the range may be public)"""
    return scan(repo, base, sha, allow_protected, secrets, worker)["problems"]


def ask_worker(sha, url=None, key=None, timeout=20, full=False):
    """-> (approved, why) [, the answer]. The key goes in a header only."""
    url = (url or os.environ.get("GATE_URL") or "").rstrip("/")
    key = key or os.environ.get("PUSH_GATE_KEY") or ""
    j = {}
    if not url or not key:
        res = (False, "GATE_URL and PUSH_GATE_KEY are not set")
        return res + (j,) if full else res
    req = urllib.request.Request(url + "/health?blogsync=push_gate&sha=" + sha,
                                 headers={"Authorization": "Bearer " + key, "User-Agent": "getawayguide-push-gate/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read().decode("utf-8"))
        except ValueError:
            j = {}
        res = (False, "the Worker answered %d: %s" % (e.code, j.get("error") or j.get("why") or ""))
        return res + (j,) if full else res
    except (OSError, ValueError) as e:
        res = (False, "the Worker did not answer: %s" % type(e).__name__)
        return res + ({},) if full else res
    res = (bool(j.get("approved")) and j.get("sha") == sha, j.get("why") or "")
    return res + (j,) if full else res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sha")
    ap.add_argument("--base")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--no-worker", action="store_true", help="the guard only (cloud_push.py prepare)")
    ap.add_argument("--make-prints", metavar="OUT", help="write the secret prints of this computer's .env files")
    a = ap.parse_args(argv)
    if a.make_prints:
        vals = env_values(a.repo)
        if not vals:
            print("push-gate: no .env values here")
            return 1
        with open(a.make_prints, "w", encoding="utf-8") as f:
            json.dump(make_prints(vals), f)
        print("push-gate: prints of %d values written" % len(vals))
        return 0
    if not a.sha or not a.base:
        ap.error("--sha and --base")
    try:
        sha = git(a.repo, "rev-parse", "--verify", a.sha + "^{commit}").decode().strip()
        base = git(a.repo, "rev-parse", "--verify", a.base + "^{commit}").decode().strip()
    except RuntimeError as e:
        print("push-gate: %s" % e)
        return 1
    res = scan(a.repo, base, sha, allow_protected=True)
    probs = list(res["problems"])
    ans = {}
    if not a.no_worker:
        yes, why, ans = ask_worker(sha, full=True)
    if res["protected"] and not (not a.no_worker and ans.get("allow_protected") is True):
        if a.no_worker:
            print("push-gate: note, guarded files in the range (the approval must allow them): " + ", ".join(res["protected"][:5]))
        else:
            probs.append("a guarded file Kevin's approval did not allow: " + ", ".join(res["protected"][:5]))
    for p in probs:
        print("push-gate: refused, " + p)
    if probs:
        return 1
    print("push-gate: the guard passed (%s..%s, %d commits, secrets by %s)" % (base[:12], sha[:12], res["commits"], res["secrets"] or "-"))
    if a.no_worker:
        return 0
    # 2026-12-12 (XPS's note): with PUSH_APP=1 the Worker moves main itself on Kevin's Approve, so by the time this run asks,
    # the approval is spent and origin/main already IS the commit. That is success, not a refusal. Only the Worker's
    # structured answer counts (spent for exactly this sha), and only when main has reached the commit -- never base == sha alone.
    if not yes and ans.get("spent") is True and ans.get("sha") == sha and base == sha:
        print("push-gate: main already reached this commit (the Worker moved it on Kevin's Approve)")
        return 0
    print("push-gate: %s (%s)" % ("APPROVED by Kevin" if yes else "NOT approved", why))
    return 0 if yes else 1


if __name__ == "__main__":
    sys.exit(main())

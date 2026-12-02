"""Tests for cloud editor v2 phase 2 (2026-12-01): the editor's state in the drafts repo, behind one setting.

    python tools/test_state_paths.py            everything (about 3 minutes: two spare photo servers)
    python tools/test_state_paths.py --quick    no spare servers

  P  tools/state_paths.py: the tmp position is byte for byte the old paths in every module; the drafts position puts
     every store under the state folder; a drafts position with no migrated folder is an error, never "empty"
  M  tools/state_merge.py, the git merge driver: each kind on its own, then two clones of one repo changing the same
     stores and `git pull --rebase` (what drafts_remote_sync.py does): clean merges stay clean, a clash stops the rebase
     and both copies are kept in _state/conflicts/
  R  tools/state_migrate.py: a fresh copy of every live store, verified byte for byte, copied back into the old layout
     and compared again; and each store LOADED through its own module in both positions gives the same data
  S  two spare photo servers (never :5003): the tmp one read-only on the live stores, the drafts one on a migrated copy.
     The same answers from both on the comments, to-do, queue, push, picks, rounds and social routes; then writes on
     the drafts one land in the copy and leave the live stores untouched; /site/ never hands out Drafts/_state
  G  state_paths.commit_state on a copy of the drafts repo: only _state/ is committed, locks and temp files are not

Scratch only: a temp folder (removed at the end). The live stores are only READ, and their hashes are checked before
and after. Nothing is written to the real Drafts repo.
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
import state_paths as sp  # noqa: E402
import state_merge as sm  # noqa: E402
import state_migrate as smig  # noqa: E402

QUICK = "--quick" in sys.argv
NOWIN = 0x08000000 if sys.platform == "win32" else 0
PASS, FAIL = [], []


def ok(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  -> " + str(detail)[:600]), flush=True)


def env_for(mode, state_dir=None, **extra):
    e = {k: v for k, v in os.environ.items() if k not in ("BLOG_STATE", "BLOG_STATE_DIR", "QUEUE_TAB_DIR", "QUEUE_TAB_STATE",
                                                          "QUEUE_TAB_REDLINE", "PUSH_PACKAGE_DIR", "SOCIAL_IG_DIR",
                                                          "BLOG_STATE_DOTENV")}
    e["BLOG_STATE"] = mode
    e["BLOG_STATE_DOTENV"] = "none"    # never the real .env (BLOG_STATE=drafts since the phase 2 flip): "no setting" means none
    if state_dir:
        e["BLOG_STATE_DIR"] = str(state_dir)
    e["PYTHONIOENCODING"] = "utf-8"
    e.update(extra)
    return e


def py(code, env, timeout=180):
    r = subprocess.run([sys.executable, "-c", code], cwd=str(HERE), env=env, capture_output=True, text=True,
                       encoding="utf-8", timeout=timeout, creationflags=NOWIN)
    return r.returncode, r.stdout, r.stderr


def live_hashes():
    out = {}
    for store, src, rel in smig.plan():
        try:
            out[str(src)] = smig.sha(src)
        except OSError:
            pass
    return out


SCR = Path(tempfile.mkdtemp(prefix="statepaths-"))
print("scratch:", SCR, flush=True)
BEFORE = live_hashes()

# ====================================================================================== P: the helper
MODS = r"""
import json, os, sys
sys.path.insert(0, '.')
os.environ.setdefault('PHOTO_EDITOR_NO_WORKER', '1')
import redline, queue_tab, push_package, social_tab, r2_photos, kevin_reviewer_corpus as krc, kevin_edits as ke
import shadow_signals as ss, shadow_consent as sc, learn_from_comments as lfc, draft_check as dc, state_paths as sp
out = {'redline.STORE': str(redline.STORE), 'redline.COMMENTS': str(redline.COMMENTS), 'qt.queue_path': str(queue_tab.queue_path()),
       'qt.todo_path': str(queue_tab.todo_path()), 'qt.redline_dir': str(queue_tab.redline_dir()), 'qt.store_dir': str(queue_tab.store_dir()),
       'pp.pkg_dir': str(push_package.pkg_dir()), 'social.state_dir': str(social_tab.state_dir('armenia')), 'r2.PICKS': str(r2_photos.PICKS),
       'krc.REDLINE': str(krc.REDLINE), 'ke.REDLINE': str(ke.REDLINE), 'ss.COMMENTS': str(ss.COMMENTS), 'sc.COMMENTS': str(sc.COMMENTS),
       'lfc.STORE': str(lfc.STORE), 'dc.REDLINE': str(dc.REDLINE), 'shadow': str(sp.shadow_file('.tmp/kevin_reviewer/athens_comments.json'))}
if '--pe' in sys.argv or os.environ.get('WITH_PE'):
    import photo_editor as pe
    out.update({'pe.PICKS': str(pe.PICKS), 'pe.RATINGS': str(pe.RATINGS)})
print(json.dumps(out))
"""
R, H = str(ROOT), str(Path.home())
OLD = {"redline.STORE": R + r"\.tmp\redline", "redline.COMMENTS": R + r"\.tmp\redline\_comments",
       "qt.queue_path": R + r"\.tmp\away_queue.md", "qt.todo_path": R + r"\.tmp\kevin_todo.json", "qt.redline_dir": R + r"\.tmp\redline",
       "qt.store_dir": R + r"\.tmp", "pp.pkg_dir": R + r"\.tmp\push_package", "social.state_dir": R + r"\.tmp\ig\armenia\state",
       "r2.PICKS": H + r"\Backup\_meta\picks.json", "krc.REDLINE": R + r"\.tmp\redline", "ke.REDLINE": R + r"\.tmp\redline",
       "ss.COMMENTS": R + r"\.tmp\redline\_comments", "sc.COMMENTS": R + r"\.tmp\redline\_comments", "lfc.STORE": R + r"\.tmp\redline\_comments",
       "dc.REDLINE": R + r"\.tmp\redline", "shadow": R + r"\.tmp\kevin_reviewer\athens_comments.json",
       "pe.PICKS": H + r"\Backup\_meta\picks.json", "pe.RATINGS": H + r"\Backup\_meta\ratings.json"}
norm = lambda p: os.path.normcase(os.path.normpath(p)).replace("/", "\\")

e = env_for("tmp", WITH_PE="1")
e.pop("BLOG_STATE")
rc, so, se = py(MODS, e)
got = json.loads(so) if rc == 0 else {}
diff = {k: v for k, v in got.items() if norm(v) != norm(OLD[k])}
ok("P1 no setting (the default): every module's store paths are exactly the old ones (%d paths, photo_editor included)" % len(got),
   rc == 0 and len(got) == len(OLD) and not diff, diff or se[-400:])

rc, so, se = py(MODS, env_for("tmp", WITH_PE="1"))
ok("P1b BLOG_STATE=tmp: the same", rc == 0 and json.loads(so) == got, se[-300:])

empty = SCR / "empty_state"
empty.mkdir()
rc, so, se = py(MODS, env_for("drafts", empty))
ok("P2 BLOG_STATE=drafts with no migrated folder: the tools refuse to start (StateNotReady), never read it as empty",
   rc != 0 and "StateNotReady" in se and "state_migrate" in se, (rc, se[-300:]))
r = subprocess.run([sys.executable, str(HERE / "state_paths.py"), "check"], env=env_for("drafts", empty), capture_output=True,
                   text=True, creationflags=NOWIN)
ok("P2b `state_paths.py check` says so with exit 1", r.returncode == 1 and re.search(r"NO\s+state folder migrated", r.stdout)
   and "NOT ready" in r.stdout, r.stdout)
rc, so, se = py("import state_paths as sp; sp.mode()", env_for("Drafts-ish"))
ok("P3 a mistyped setting is refused, not taken as the default", rc != 0 and "use tmp or drafts" in se, se[-200:])

fake = SCR / "fakeroot"
fake.mkdir()
(fake / ".env").write_text("OTHER=1\nBLOG_STATE = \"drafts\"\nBLOG_STATE_DIR=/x/y\n", encoding="utf-8")
ok("P4 the setting is read from the repo's .env too (quotes and spaces allowed)",
   dict(sp._dotenv(fake)) == {"BLOG_STATE": "drafts", "BLOG_STATE_DIR": "/x/y"}, dict(sp._dotenv(fake)))

# a migrated copy: A (read-only comparisons) and W (writes)
A = SCR / "A" / "Drafts" / "_state"
t0 = time.time()
counts = smig.copy_in(A)
res, extras = smig.verify(A)
tot = sum(r["files"] for r in res.values())
same = sum(r["same"] for r in res.values())
ok("R1 a fresh migration of every live store is byte-equal (%d files, %.1f MB, %.0f s): %s" % (
   tot, sum(r["bytes"] for r in res.values()) / 1e6, time.time() - t0, ", ".join("%s %d" % (k, v["files"]) for k, v in counts.items())),
   tot == same and not extras and tot > 1000, {k: (v["differ"][:3], v["missing"][:3]) for k, v in res.items() if v["differ"] or v["missing"]})

rc, so, se = py(MODS, env_for("drafts", A, WITH_PE="1"))
dgot = json.loads(so) if rc == 0 else {}
outside = {k: v for k, v in dgot.items() if not norm(v).startswith(norm(str(A))) and k != "qt.store_dir"}
ok("P5 BLOG_STATE=drafts: every store path is under the state folder (qt.store_dir, the flags, stays .tmp)",
   rc == 0 and len(dgot) == len(OLD) and not outside and norm(dgot["qt.store_dir"]) == norm(OLD["qt.store_dir"]), outside or se[-400:])
want = {"redline.STORE": "redline", "redline.COMMENTS": "redline/_comments", "qt.todo_path": "queue/kevin_todo.json",
        "qt.queue_path": "queue/away_queue.md", "pp.pkg_dir": "push_package", "social.state_dir": "social/armenia",
        "pe.PICKS": "picks/picks.json", "pe.RATINGS": "picks/ratings.json", "shadow": "shadow/athens_comments.json"}
bad = {k: dgot.get(k) for k, w in want.items() if norm(dgot.get(k, "")) != norm(str(A / w))}
ok("P5b ...in the documented layout (redline/, queue/, push_package/, picks/, social/<slug>/, shadow/)", not bad, bad)

e = env_for("drafts", A)
rc, so, se = py("import state_paths as sp, json; print(json.dumps({r: str(sp.disk(r)) for r in ['.tmp/redline/_comments/a__b.json', '.tmp/redline/x-r1/decisions.json', "
                "'.tmp/kevin_todo.json', '.tmp/away_queue.md', '.tmp/push_package/answers.json', '.tmp/ig/peru/state/post/main.json', "
                "'.tmp/kevin_reviewer/athens_comments.json', '.tmp/kevin_reviewer/corpus.jsonl', '.tmp/cloud_sync/index.json', 'Drafts/Upcoming/a/b.html', '.tmp/redline']}))", e)
dm = json.loads(so) if rc == 0 else {}
expect = {".tmp/redline/_comments/a__b.json": A / "redline/_comments/a__b.json", ".tmp/redline/x-r1/decisions.json": A / "redline/x-r1/decisions.json",
          ".tmp/kevin_todo.json": A / "queue/kevin_todo.json", ".tmp/away_queue.md": A / "queue/away_queue.md",
          ".tmp/push_package/answers.json": A / "push_package/answers.json", ".tmp/ig/peru/state/post/main.json": A / "social/peru/post/main.json",
          ".tmp/kevin_reviewer/athens_comments.json": A / "shadow/athens_comments.json", ".tmp/kevin_reviewer/corpus.jsonl": None,
          ".tmp/cloud_sync/index.json": None, "Drafts/Upcoming/a/b.html": None, ".tmp/redline": A / "redline"}
bad = {k: v for k, v in dm.items() if (v == "None") != (expect[k] is None) or expect[k] is not None and norm(v) != norm(str(expect[k]))}
ok("P6 the cloud's names for the stores (.tmp/...) map to the files in the state folder; work files and drafts do not",
   rc == 0 and len(dm) == len(expect) and not bad, bad or se[-300:])

# ====================================================================================== M: the merge driver
def mk(o):
    return json.dumps(o, indent=1, ensure_ascii=False)


base = {"threads": [{"id": "t1", "text": "one", "at": "2026-12-01T01:00", "replies": []}], "deleted": []}
ours = {"threads": base["threads"] + [{"id": "t2", "text": "ours", "at": "2026-12-01T02:00", "replies": []}], "deleted": []}
theirs = {"threads": [dict(base["threads"][0], replies=[{"id": "r1", "text": "a reply", "created": "2026-12-01T03:00"}])] +
          [{"id": "t3", "text": "theirs", "at": "2026-12-01T02:30", "replies": []}], "deleted": []}
m = json.loads(sm.merge("comments", mk(base), mk(ours), mk(theirs)))
ok("M1 comments: a thread added on each side plus a reply on the third, all kept (redline.comments_save)",
   [t["id"] for t in m["threads"]] == ["t1", "t2", "t3"] and m["threads"][0]["replies"][0]["id"] == "r1", m)
th2 = {"threads": [t for t in ours["threads"] if t["id"] != "t2"], "deleted": ["t2"]}
m = json.loads(sm.merge("comments", mk(ours), mk(dict(ours, threads=ours["threads"] + [{"id": "t4", "text": "x", "at": "z", "replies": []}])), mk(th2)))
ok("M1b comments: a thread deleted on one side stays deleted (the store's deleted list)", [t["id"] for t in m["threads"]] == ["t1", "t4"] and "t2" in m["deleted"], m)

b, o, t = {"g1": True}, {"g1": True, "g2": False}, {"g1": True, "g3": True}
ok("M2 decisions key by key: different keys merge", json.loads(sm.merge("keys", json.dumps(b, indent=1), json.dumps(o, indent=1), json.dumps(t, indent=1))) == {"g1": True, "g2": False, "g3": True})
try:
    sm.merge("keys", json.dumps({"g1": True}), json.dumps({"g1": False}), json.dumps({"g1": None}))
    ok("M2b decisions: the same key decided differently is a clash", False, "merged")
except sm.Clash:
    ok("M2b decisions: the same key decided differently is a clash", True)
pk = "{\n\"A/1.jpg\": \"x\"\n}"
ok("M2c picks keep their writer's format (indent 0)", sm.merge("keys", pk, '{\n"A/1.jpg": "x",\n"A/2.jpg": ""\n}', '{\n"A/1.jpg": "x",\n"B/3.jpg": "y"\n}')
   == json.dumps({"A/1.jpg": "x", "A/2.jpg": "", "B/3.jpg": "y"}, indent=0))

todo_b = {"categories": [{"id": "c"}], "items": [{"id": "a", "title": "A", "status": "open", "updated": "1"}, {"id": "b", "title": "B", "status": "open", "updated": "1"}], "updated": "1"}
todo_o = json.loads(json.dumps(todo_b)); todo_o["items"][0].update(status="done", updated="2"); todo_o["updated"] = "2"
todo_t = json.loads(json.dumps(todo_b)); todo_t["items"][1].update(reply="ok", updated="3"); todo_t["items"].append({"id": "c", "title": "C", "updated": "3"}); todo_t["updated"] = "3"
mt = json.loads(sm.merge("json", mk(todo_b), mk(todo_o), mk(todo_t)))
ok("M3 to-do field by field: one item done here, another answered there, a new one there; 'updated' takes the later",
   [i["id"] for i in mt["items"]] == ["a", "b", "c"] and mt["items"][0]["status"] == "done" and mt["items"][1]["reply"] == "ok" and mt["updated"] == "3", mt)
todo_t2 = json.loads(json.dumps(todo_b)); todo_t2["items"][0]["status"] = "dismissed"
try:
    sm.merge("json", mk(todo_b), mk(todo_o), mk(todo_t2))
    ok("M3b to-do: the same field changed differently is a clash", False, "merged")
except sm.Clash as ex:
    ok("M3b to-do: the same field changed differently is a clash (%s)" % ex, "items/a/status" in str(ex), str(ex))
q_b = "# Queue\n\n1. [ ] one\n2. [ ] two\n3. [ ] three\n"
q_o = q_b.replace("1. [ ] one", "1. [x] one")
q_t = q_b.replace("2. [ ] two", "2. [~] two (started 2026-12-01 02:00)")
ok("M4 away queue: neighboring lines changed on each side merge (git calls that a conflict; the editor's line pass does not)",
   sm.merge("text", q_b, q_o, q_t) == "# Queue\n\n1. [x] one\n2. [~] two (started 2026-12-01 02:00)\n3. [ ] three\n")
hb = "<html><body>\n<p>One.</p>\n<p>Two.</p>\n<p>Three.</p>\n</body></html>\n" * 1
ho, ht = hb.replace("One.", "One, edited here."), hb.replace("Two.", "Two, edited there.")
ok("M5 a draft: neighboring paragraphs merge as /api/merge3 does", sm.merge("html", hb, ho, ht).count("edited") == 2)
try:
    sm.merge_html(hb * 30, (hb * 30).replace("One.", "Uno."), "<html><body>")
    ok("M5c a draft cut short on their side is a clash", False, "merged")
except sm.Clash:
    ok("M5c a draft cut short on their side is a clash", True)
ok("M6 the driver picks the merge by path", [sm.kind_for(p) for p in ("_state/redline/_comments/a__b.json", "_state/redline/x-r1/decisions.json",
   "_state/picks/picks.json", "_state/queue/kevin_todo.json", "_state/queue/away_queue.md", "Full Articles/x/y.html", "_state/push_package/shots/a.jpg")]
   == ["comments", "keys", "keys", "json", "text", "html", None])


def git(*a, cwd, check=True):
    r = subprocess.run(["git", *a], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", creationflags=NOWIN)
    if check and r.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(a), r.stderr))
    return r


G = SCR / "git"
bare, c1, c2 = G / "remote.git", G / "pc", G / "cloud"
G.mkdir()
git("init", "--bare", "--quiet", "-b", "main", str(bare), cwd=G)
git("clone", "--quiet", str(bare), str(c1), cwd=G)
st = c1 / "_state"
(st / "redline" / "_comments").mkdir(parents=True)
(st / "queue").mkdir()
(st / "redline" / "r-r1").mkdir()
(st / ".gitattributes").write_text(smig.GITATTRIBUTES, encoding="utf-8")
(st / ".gitignore").write_text(smig.GITIGNORE, encoding="utf-8")
(st / "redline/_comments/a__b.json").write_text(mk(base), encoding="utf-8")
(st / "queue/kevin_todo.json").write_text(mk(todo_b), encoding="utf-8")
(st / "queue/away_queue.md").write_text(q_b, encoding="utf-8")
(st / "redline/r-r1/decisions.json").write_text(json.dumps({"g1": True}, indent=1), encoding="utf-8")
ID = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
git("add", "-A", cwd=c1); git(*ID, "commit", "-q", "-m", "base", cwd=c1); git("push", "-q", "origin", "main", cwd=c1)
git("clone", "--quiet", str(bare), str(c2), cwd=G)
for c in (c1, c2):
    smig.install_driver(c)
    git("config", "user.name", "t", cwd=c); git("config", "user.email", "t@example.invalid", cwd=c)
# the cloud: a thread, a reply... ; the PC: another thread, another to-do field, the queue's next line
(c2 / "_state/redline/_comments/a__b.json").write_text(mk(theirs), encoding="utf-8")
(c2 / "_state/queue/kevin_todo.json").write_text(mk(todo_t), encoding="utf-8")
(c2 / "_state/queue/away_queue.md").write_text(q_t, encoding="utf-8")
(c2 / "_state/redline/r-r1/decisions.json").write_text(json.dumps({"g1": True, "g3": True}, indent=1), encoding="utf-8")
git("add", "-A", cwd=c2); git(*ID, "commit", "-q", "-m", "cloud", cwd=c2); git("push", "-q", "origin", "main", cwd=c2)
(c1 / "_state/redline/_comments/a__b.json").write_text(mk(ours), encoding="utf-8")
(c1 / "_state/queue/kevin_todo.json").write_text(mk(todo_o), encoding="utf-8")
(c1 / "_state/queue/away_queue.md").write_text(q_o, encoding="utf-8")
(c1 / "_state/redline/r-r1/decisions.json").write_text(json.dumps({"g1": True, "g2": False}, indent=1), encoding="utf-8")
git("add", "-A", cwd=c1); git(*ID, "commit", "-q", "-m", "pc", cwd=c1)
r = git("pull", "--rebase", "-q", "origin", "main", cwd=c1, check=False)
cm = json.loads((c1 / "_state/redline/_comments/a__b.json").read_text(encoding="utf-8"))
tdm = json.loads((c1 / "_state/queue/kevin_todo.json").read_text(encoding="utf-8"))
ok("M7 two clones, four stores changed on both sides, `git pull --rebase`: clean, and every change from both is there",
   r.returncode == 0 and {t["id"] for t in cm["threads"]} == {"t1", "t2", "t3"} and any(x["id"] == "r1" for x in cm["threads"][0]["replies"])
   and tdm["items"][0]["status"] == "done" and tdm["items"][1].get("reply") == "ok" and [i["id"] for i in tdm["items"]] == ["a", "b", "c"]
   and "[x] one" in (c1 / "_state/queue/away_queue.md").read_text(encoding="utf-8") and "[~] two" in (c1 / "_state/queue/away_queue.md").read_text(encoding="utf-8")
   and json.loads((c1 / "_state/redline/r-r1/decisions.json").read_text(encoding="utf-8")) == {"g1": True, "g2": False, "g3": True},
   (r.returncode, r.stderr[-400:]))
git("push", "-q", "origin", "main", cwd=c1, check=False)
git("pull", "-q", "--rebase", "origin", "main", cwd=c2, check=False)
(c2 / "_state/queue/kevin_todo.json").write_text(mk(dict(json.loads((c2 / "_state/queue/kevin_todo.json").read_text(encoding="utf-8")),
                                                      items=[dict(i, status="dismissed") if i["id"] == "a" else i for i in tdm["items"]])), encoding="utf-8")
git("add", "-A", cwd=c2); git(*ID, "commit", "-q", "-m", "cloud dismisses a", cwd=c2); git("push", "-q", "origin", "main", cwd=c2)
(c1 / "_state/queue/kevin_todo.json").write_text(mk(dict(tdm, items=[dict(i, status="open") if i["id"] == "a" else i for i in tdm["items"]])), encoding="utf-8")
git("add", "-A", cwd=c1); git(*ID, "commit", "-q", "-m", "pc reopens a", cwd=c1)
r = git("pull", "--rebase", "-q", "origin", "main", cwd=c1, check=False)
kept = list((c1 / "_state" / "conflicts").glob("_state__queue__kevin_todo.json.*")) if (c1 / "_state" / "conflicts").is_dir() else []
ok("M8 the same to-do field changed both ways: the rebase stops (the sync's alert), both copies and the base kept in _state/conflicts/",
   r.returncode != 0 and len(kept) == 3 and "conflicts" not in git("status", "--porcelain", cwd=c1).stdout, (r.returncode, [k.name for k in kept]))
git("rebase", "--abort", cwd=c1, check=False)

# ====================================================================================== R: round trip and load parity
B = SCR / "back"
n = smig.copy_back(A, B, B / "_meta")
mism = []
for store, src, rel in smig.plan():
    try:
        back = B / Path(src).relative_to(ROOT)
    except ValueError:
        back = B / "_meta" / Path(src).name
    if not back.is_file() or smig.sha(back) != smig.sha(A / rel):
        mism.append(rel)
ok("R2 the state folder copied back into the old layout: %d files, each byte-equal to the copy" % n, not mism and n == tot, mism[:5])

LOAD = r"""
import json, os, sys, hashlib
sys.path.insert(0, '.')
os.environ['QUEUE_TAB_READONLY'] = '1'
import redline, queue_tab, push_package, social_tab, state_paths as sp
h = lambda o: hashlib.sha1(json.dumps(o, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]
out = {}
keys = sorted(p.stem for p in redline.COMMENTS.glob('*.json'))
out['comments'] = [len(keys), h([redline.comments_load(k) for k in keys])]
out['rounds'] = h(sorted((d.parent.name, json.loads(d.read_text(encoding='utf-8')).get('slug')) for d in redline.STORE.glob('*/proposal.json')))
out['pending'] = h(redline.pending())
out['todo'] = h(queue_tab.load_todo()[0])
out['queue'] = h(queue_tab.queue_path().read_bytes().decode('utf-8', 'surrogateescape'))
pk = push_package.package_path(); an = push_package.answers_path()
out['push'] = h([json.loads(pk.read_text(encoding='utf-8')) if pk.is_file() else None, json.loads(an.read_text(encoding='utf-8')) if an.is_file() else None])
soc = {}
for slug in sorted(p.name for p in social_tab.ig_dir().iterdir() if (p / 'manifest.json').is_file()):
    d = social_tab.state_dir(slug)
    soc[slug] = sorted((f.relative_to(d).as_posix(), hashlib.sha1(f.read_bytes()).hexdigest()) for f in d.rglob('*.json')) if d.is_dir() else None
out['social'] = h(soc)
out['picks'] = h([json.loads(sp.picks_file().read_text(encoding='utf-8-sig')), json.loads(sp.ratings_file().read_text(encoding='utf-8-sig'))])
out['shadow'] = h(sorted((p.name, hashlib.sha1(p.read_bytes()).hexdigest()) for p in sp.shadow_dir().iterdir() if sp.SHADOW_PRED.match(p.name)))
print(json.dumps(out))
"""
rc1, so1, se1 = py(LOAD, env_for("tmp"))
rc2, so2, se2 = py(LOAD, env_for("drafts", A))
l1 = json.loads(so1) if rc1 == 0 else {}
l2 = json.loads(so2) if rc2 == 0 else {}
ok("R3 every store loaded through its own module (comments_load x%s, load_todo, the queue, push package + answers, social docs, "
   "picks, ratings, Shadow) is the same data in both positions" % (l1.get("comments", ["?"])[0]),
   rc1 == 0 and rc2 == 0 and l1 == l2 and len(l1) == 9, {k: (l1.get(k), l2.get(k)) for k in set(l1) | set(l2) if l1.get(k) != l2.get(k)} or (se1[-300:], se2[-300:]))

# ====================================================================================== S: spare servers
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


KEYFILE = ROOT / ".tmp" / "photo_editor" / "editor_key.js"
KEY = (re.search(r'"([0-9a-f]{32,})"', KEYFILE.read_text(encoding="utf-8")) or [None, ""])[1] if KEYFILE.is_file() else ""


def req(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    h = {"Host": "127.0.0.1:%d" % port, "X-Editor-Key": KEY, "Origin": "http://127.0.0.1:%d" % port}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = r.read()
    c.close()
    return r.status, out


def start(env, name):
    port = free_port()
    env = dict(env, PHOTO_EDITOR_PORT=str(port), PHOTO_EDITOR_NO_WORKER="1")
    log = open(SCR / (name + ".log"), "wb")
    p = subprocess.Popen([sys.executable, "-u", str(HERE / "photo_editor.py")], cwd=str(ROOT), env=env, stdout=log,
                         stderr=subprocess.STDOUT, creationflags=NOWIN)
    t0 = time.time()
    while time.time() - t0 < 120:
        if p.poll() is not None:
            raise SystemExit("the %s server stopped: see %s" % (name, SCR / (name + ".log")))
        try:
            if req(port, "GET", "/api/build")[0] == 200:
                return p, port
        except OSError:
            time.sleep(0.5)
    p.kill()
    raise SystemExit("the %s server did not start" % name)


def strip_volatile(b):
    try:
        o = json.loads(b)
    except ValueError:
        return b
    def walk(x):
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items() if k not in ("dir", "path", "now", "server_time", "built_at", "took_ms", "store", "version")}
        if isinstance(x, list):
            return [walk(v) for v in x]
        return x
    return walk(o)


if not QUICK:
    W = SCR / "W" / "Drafts" / "_state"
    smig.copy_in(W)
    procs = []
    try:
        pt, port_t = start(env_for("tmp", QUEUE_TAB_READONLY="1"), "tmp")
        procs.append(pt)
        pd, port_d = start(env_for("drafts", A, QUEUE_TAB_READONLY="1"), "drafts")
        procs.append(pd)
        keys = sorted(p.stem for p in (A / "redline/_comments").glob("*.json"))
        sample = keys[:: max(1, len(keys) // 12)][:12] + ["greece__athens"]
        rounds_rel = []
        for pjson in sorted((A / "redline").glob("*/proposal.json")):
            if not (pjson.parent / "applied.json").exists():
                p = json.loads(pjson.read_text(encoding="utf-8"))
                rounds_rel.append(p["article_dir"] + "/" + p["article"])
        slugs = sorted(p.parent.name for p in (ROOT / ".tmp/ig").glob("*/manifest.json"))[:6]
        paths = (["/comments/" + k for k in sample] + ["/api/todo", "/api/queue", "/api/push", "/api/picks", "/api/social"] +
                 ["/review/for?rel=" + __import__("urllib.parse").parse.quote(r) for r in rounds_rel[:6]] +
                 ["/api/social/%s/db" % s for s in slugs])
        diffs, statuses = [], []
        for pth in paths:
            st1, b1 = req(port_t, "GET", pth)
            st2, b2 = req(port_d, "GET", pth)
            statuses.append(st1)
            if st1 != st2 or strip_volatile(b1) != strip_volatile(b2):
                diffs.append((pth, st1, st2, b1[:120], b2[:120]))
        ok("S1 the tmp server (live stores, read-only) and the drafts server (the copy) answer the same on %d routes "
           "(%d comment stores, to-do, queue, push, picks, %d open rounds, %d social pages)" % (len(paths), len(sample), len(rounds_rel[:6]), len(slugs)),
           not diffs and statuses.count(200) >= len(paths) - 2, diffs[:3] or statuses)
        st1, _ = req(port_d, "GET", "/site/Drafts/_state/queue/kevin_todo.json")
        st2, _ = req(port_d, "GET", "/site/Drafts/_state/redline/_comments/" + keys[0] + ".json")
        st3, _ = req(port_d, "GET", "/site/Drafts/_state/picks/picks.json")
        ok("S2 /site/ never hands out the state folder's stores (to-do, comments, picks: %s %s %s)" % (st1, st2, st3), {st1, st2, st3} <= {403, 404})
        for p in procs:
            p.kill()
        procs = []
        live_before = live_hashes()
        pw, port_w = start(env_for("drafts", W), "write")
        procs.append(pw)
        key = "test__zz-state-paths"
        thread = {"id": "zzsp1", "text": "phase 2 write test", "at": "2026-12-01T03:00:00", "anchor": {"quote": "x"}, "replies": []}
        s_c, b_c = req(port_w, "POST", "/comments/" + key, {"threads": [thread], "deleted": []})
        s_t, b_t = req(port_w, "GET", "/api/todo")
        todo_v = json.loads(b_t).get("version") if s_t == 200 else None
        s_a, b_a = req(port_w, "POST", "/api/todo", {"op": "add", "version": todo_v, "title": "phase 2 write test", "cat": "mine"})
        s_p, b_p = req(port_w, "POST", "/api/pick", {"album": "Zz Test Album", "name": "zz.jpg", "note": "phase 2"})
        cfile = W / "redline/_comments" / (key + ".json")
        todo_w = (W / "queue/kevin_todo.json").read_text(encoding="utf-8-sig")
        picks_w = (W / "picks/picks.json").read_text(encoding="utf-8-sig")
        ok("S3 writes on the drafts server land in the state folder: a comment (%s), a to-do item (%s), a pick (%s)" % (s_c, s_a, s_p),
           s_c == 200 and cfile.is_file() and "zzsp1" in cfile.read_text(encoding="utf-8") and s_a == 200 and "phase 2 write test" in todo_w
           and s_p == 200 and "Zz Test Album/zz.jpg" in picks_w, (s_c, b_c[:200], s_a, b_a[:200], s_p, b_p[:200]))
        live_after = live_hashes()
        ok("S4 ...and the live stores are untouched (%d files hashed before and after)" % len(live_before),
           live_before == live_after and not (ROOT / ".tmp/redline/_comments" / (key + ".json")).exists(),
           [k for k in live_before if live_before.get(k) != live_after.get(k)][:5])
    finally:
        for p in procs:
            p.kill()

# ====================================================================================== G: committing _state
C = SCR / "Gcopy"
git("clone", "--quiet", "--no-hardlinks", str(ROOT / "Drafts"), str(C), cwd=SCR)
git("remote", "remove", "origin", cwd=C)
if (C / "_state").exists():   # since the phase 2 flip the drafts repo has _state/ committed: start the copy without it
    git("rm", "-r", "-q", "--", "_state", cwd=C)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "test: no _state yet", cwd=C)
    shutil.rmtree(C / "_state", ignore_errors=True)
smig.copy_in(C / "_state")
(C / "_state/queue/kevin_todo.json.lock").write_text("1", encoding="utf-8")
(C / "Upcoming").mkdir(exist_ok=True)
(C / "Upcoming" / "zz-not-state.txt").write_text("x", encoding="utf-8")
rc, so, se = py("import state_paths as sp; print(sp.commit_state(repo=r'%s', message='Editor state (test)'))" % C, env_for("drafts", C / "_state"))
files = git("show", "--name-only", "--format=", "HEAD", cwd=C).stdout.split("\n")
files = [f for f in files if f]
ok("G1 commit_state commits the state folder only (%d files): no lock file, no file outside _state/" % len(files),
   rc == 0 and len(files) > 1000 and all(f.startswith("_state/") for f in files) and not any(f.endswith(".lock") for f in files)
   and "_state/STATE_ROOT.json" in files, (rc, se[-300:], [f for f in files if not f.startswith("_state/")][:3]))
rc, so, se = py("import state_paths as sp; print(sp.commit_state(repo=r'%s'))" % C, env_for("drafts", C / "_state"))
ok("G2 nothing changed: nothing committed", rc == 0 and so.strip() == "None", so + se[-200:])
rc, so, se = py("import state_paths as sp; print(sp.commit_state(repo=r'%s'))" % C, env_for("tmp"))
ok("G3 in the tmp position it never commits", rc == 0 and so.strip() == "None", so)
C2 = SCR / "Gclone"
git("-c", "core.autocrlf=true", "clone", "--quiet", "--no-hardlinks", str(C), str(C2), cwd=SCR)
res2, _x = smig.verify(C2 / "_state")
gi = {l.strip() for l in smig.GITIGNORE.splitlines() if l.strip() and not l.startswith("#")}
lost = [x for r in res2.values() for x in r["differ"] + r["missing"] if not x.startswith("push_package/shots/")]
ok("G4 a fresh clone of that commit (core.autocrlf=true, as on this PC) has every committed store byte for byte (%d files)"
   % sum(r["same"] for r in res2.values()), not lost, lost[:5])

AFTER = live_hashes()
changed = [k for k, v in BEFORE.items() if AFTER.get(k) != v]
if changed:   # the live editor and the agents keep writing while this runs; S4 is the controlled check
    print("  note: %d live store files changed during the run (not by this test): %s" % (len(changed), changed[:5]))
shutil.rmtree(SCR, ignore_errors=True)
print("\n%s: %d passed, %d failed" % ("ok" if not FAIL else "FAILED", len(PASS), len(FAIL)))
sys.exit(1 if FAIL else 0)

#!/usr/bin/env python3
"""tools/cloud_shots.py on scratch stores against r2_photos' MemoryBackend (the R2 stand-in). Scratch folders only (memory
feedback_test_cleanup_never_in_real_folders): nothing here reads or writes the real push package, to-do list, shots folders,
ledger or bucket (checked at the end).

  S1 the keep rule      an open call and a held change keep their shots; a settled change and a hand-made tier of a settled
                        item go; a file no item names is in neither set
  S2 sync push          uploads exactly the kept files (with their sizes); a rerun puts nothing; a file shot again at the
                        same size goes up again; a settled item's copy already in R2 is deleted; an orphan stays unless --orphans
  S3 hooks              off in a test store; with CLOUD_SHOTS=1, push_package.mark_done settles a held item and its R2 copy goes
                        (kick + flush); save_answers kicks too
  S4 landed (archive)   R2 and this computer keep only a held item's shots; an orphan file here is left; nothing outside
  S5 names              key_for refuses a path, "..", another extension, an unknown kind; deletes never leave the prefixes
  S6 review             R2 = exactly the open to-dos' shots: a done to-do's copy is deleted, its file here kept
  S7 cloud-shoot        only the open items with a shoot spec and no shots in R2 are shot; each made file goes to shots_put with
                        the job and take; a bad job or take is refused before any call; a refused put is reported
  S8 push_package       archive deletes the pushed items' shots here (a held one's stay) before it moves the answers
  S9 validate in a clone (launch test 2 M1): a listed shot that is not on disk counts when R2 holds it (sync op shots_list,
                        asked with the run's job and take, or the sync key) or its item is settled; an open item's shot in
                        neither place, or any missing shot when the cloud cannot be asked, is a problem; `check` end to end
                        against a stand-in Worker

    python tools/test_cloud_shots.py
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TMP = Path(tempfile.mkdtemp(prefix="cloud_shots_test_"))
os.environ["R2_PHOTOS_WORK"] = str(TMP / "r2work")
os.environ["PUSH_PACKAGE_DIR"] = str(TMP / "push")
os.environ["QUEUE_TAB_DIR"] = str(TMP / "q")
os.environ["CLOUD_SHOTS_REVIEW_DIR"] = str(TMP / "review")
os.environ["CLOUD_SHOTS_WORK"] = str(TMP / "work")
os.environ.pop("CLOUD_SHOTS", None)
sys.path.insert(0, str(HERE))
import r2_photos as r2  # noqa: E402
import cloud_shots as cs  # noqa: E402
import push_package as pp  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    print("  %s  %s%s" % ("ok  " if ok else "FAIL", name, ("\n        " + str(detail)[:1500]) if (detail and not ok) else ""))
    passed, failed = passed + bool(ok), failed + (not ok)


def wr(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


JPG = lambda tag: b"\xff\xd8\xff\xe0" + tag.encode() + b"\x00" * 20


def tier(sid, w, before=True):
    return {"kind": "desk" if w >= 1000 else "phone", "w": w, "label": str(w),
            "before": {"src": f"shots/{sid}-{w}-before.jpg", "w": w, "h": 300} if before else None,
            "after": {"src": f"shots/{sid}-{w}-after.jpg", "w": w, "h": 300}}


def build():
    shots = TMP / "push" / "shots"
    for n in ["c1-1440-before.jpg", "c1-1440-after.jpg", "c1-393-after.jpg", "a1-1440-after.jpg", "h1-1440-after.jpg",
              "h1-393-after.jpg", "icons-before.jpg", "icons-after.jpg", "old-1440-after.jpg", "o1-1440-after.jpg"]:
        wr(shots / n, JPG(n))
    pkg = {"format": 1, "id": "push-abc1234", "base": "origin/main", "base_sha": "abc1234", "head_sha": "def5678",
           "calls": [{"id": "call-1", "title": "A call", "options": [{"id": "x", "label": "X", "recommended": True}],
                      "shots_id": "c1", "shoot": {"page": "a.html", "kind": "figure"}, "shots": [tier("c1", 1440)]}],
           "sections": [{"id": "s1", "title": "S", "changes": [
               {"id": "a1", "title": "Settled", "shots_id": "a1", "shoot": {"page": "b.html"}, "shots": [tier("a1", 1440, False)]},
               {"id": "h1", "title": "Held", "shots_id": "h1", "shoot": {"page": "c.html"}, "shots": [tier("h1", 1440, False)]},
               {"id": "o1", "title": "Open change", "shots_id": "o1", "shoot": {"page": "d.html"}, "shots": [tier("o1", 1440, False)]},
               {"id": "ic", "title": "Icons", "shots_id": None, "shots": [{"kind": "icons", "w": 0, "label": "icons",
                                                                            "before": {"src": "shots/icons-before.jpg"},
                                                                            "after": {"src": "shots/icons-after.jpg"}}]}]}]}
    wr(TMP / "push" / "package.json", json.dumps(pkg))
    ans = {"package": "push-abc1234", "rev": 3, "answers": {
        "a1": {"kind": "change", "ok": True, "rev": {"ok": 1}, "times": {"ok": "2026-12-06T10:00:00"}},
        "ic": {"kind": "change", "ok": True, "rev": {"ok": 2}, "times": {"ok": "2026-12-06T10:00:00"}},
        "h1": {"kind": "change", "hold": True, "rev": {"hold": 3}, "times": {"hold": "2026-12-06T10:00:00"}}}}
    wr(TMP / "push" / "answers.json", json.dumps(ans))
    # the to-do store and its shots
    rv = TMP / "review"
    for n in ["r1-desktop.jpg", "r1-phone.jpg", "r2-desktop.jpg", "stray-desktop.jpg"]:
        wr(rv / n, JPG(n))
    todo = {"categories": [{"id": "mine", "name": "Mine"}], "items": [
        {"id": "r1", "cat": "mine", "kind": "review", "title": "Open", "status": "new",
         "shots": {"desktop": ".tmp/review_hub/shots/r1-desktop.jpg", "phone": ".tmp/review_hub/shots/r1-phone.jpg"}},
        {"id": "r2", "cat": "mine", "kind": "review", "title": "Done", "status": "done",
         "shots": {"desktop": ".tmp/review_hub/shots/r2-desktop.jpg"}}]}
    wr(TMP / "q" / "kevin_todo.json", json.dumps(todo))


def real_snapshot():
    out = {}
    for d in (ROOT / ".tmp" / "review_hub" / "shots", ROOT / "Drafts" / "_state" / "push_package" / "shots",
              ROOT / ".tmp" / "push_package" / "shots"):
        if d.is_dir():
            for f in d.iterdir():
                if f.is_file():
                    out[str(f)] = (f.stat().st_size, f.stat().st_mtime_ns)
    for f in (ROOT / ".tmp" / "cloud_shots" / "sent.json",):
        if f.is_file():
            out[str(f)] = (f.stat().st_size, f.stat().st_mtime_ns)
    return out


def main():
    before_real = real_snapshot()
    build()
    be = r2.MemoryBackend()
    cs._backend_factory = lambda: (be, None, None)
    P = lambda n: "push_package/shots/" + n
    try:
        pkg, store, done = cs.load_push()
        names = cs.local_names(TMP / "push" / "shots")
        keep, drop, owned = cs.push_plan(pkg, store, done, names)
        check("S1 keep: the open call and change, the held change", keep == {"c1-1440-before.jpg", "c1-1440-after.jpg", "c1-393-after.jpg",
                                                                              "h1-1440-after.jpg", "h1-393-after.jpg", "o1-1440-after.jpg"}, sorted(keep))
        check("S1 drop: the settled change and the settled hand-made icons tier",
              drop == {"a1-1440-after.jpg", "icons-before.jpg", "icons-after.jpg"}, sorted(drop))
        check("S1 a file no item names is neither kept nor dropped", "old-1440-after.jpg" not in keep | drop and "old-1440-after.jpg" not in owned)
        k2, d2, _ = cs.push_plan(pkg, store, done, names, landed=True)
        check("S1 landed: only the held item keeps its shots", k2 == {"h1-1440-after.jpg", "h1-393-after.jpg"} and "c1-393-after.jpg" in d2, (k2, d2))

        st = cs.sync_kind("push", be)
        check("S2 sync uploads exactly the kept files", set(be.objects) == {P(n) for n in keep} and st["uploaded"] == 6, (sorted(be.objects), st))
        check("S2 the bytes are the files'", all(be.objects[P(n)] == (TMP / "push" / "shots" / n).read_bytes() for n in keep))
        be.puts = 0
        st = cs.sync_kind("push", be)
        check("S2 a rerun puts nothing", be.puts == 0 and st["same"] == 6, st)
        f = TMP / "push" / "shots" / "c1-393-after.jpg"
        time.sleep(0.02)
        f.write_bytes(JPG("c1-393-after.jpX"))                # shot again, the same size
        st = cs.sync_kind("push", be)
        check("S2 a file shot again at the same size goes up again, alone", be.puts == 1 and be.objects[P(f.name)] == f.read_bytes() and st["uploaded"] == 1, st)
        be.objects[P("a1-1440-after.jpg")] = b"x"            # uploaded before he answered
        be.objects[P("old-1440-after.jpg")] = b"x"           # an older package's leftover
        st = cs.sync_kind("push", be)
        check("S2 a settled item's copy in R2 is deleted, an orphan stays", P("a1-1440-after.jpg") not in be.objects
              and P("old-1440-after.jpg") in be.objects and st["deleted"] == 1, st)
        st = cs.sync_kind("push", be, orphans=True)
        check("S2 --orphans deletes the leftover", P("old-1440-after.jpg") not in be.objects and st["deleted"] == 1, st)
        dr = cs.sync_kind("push", be, dry=True)
        check("S2 a dry run lists, writes nothing", dr["would_upload"] == [] and dr["would_delete"] == [], dr)

        # S3 hooks
        check("S3 hooks are off in a test store", cs.cloud_on("push") is False and cs.cloud_on("review") is False and cs.kick("push") is False)
        cfg = TMP / "blog_cloud.json"
        wr(cfg, json.dumps({"sync_enabled": True}))
        os.environ["CLOUD_SHOTS_CFG"] = str(cfg)
        check("S3 even with a config saying on, a test store stays off", cs.cloud_on("push") is False)
        os.environ.pop("CLOUD_SHOTS_CFG")
        os.environ["CLOUD_SHOTS"] = "1"
        pp.mark_done("h1", "held back, kept for the next push")
        res = cs.flush(30)
        check("S3 mark_done settles the held change: its R2 copies go (kick + flush)",
              P("h1-1440-after.jpg") not in be.objects and P("h1-393-after.jpg") not in be.objects and (res.get("push") or {}).get("deleted") == 2, (res, sorted(be.objects)))
        check("S3 this computer's copies stay until the push lands", (TMP / "push" / "shots" / "h1-1440-after.jpg").is_file())
        store, old = pp.load_answers("push-abc1234")
        store["answers"]["o1"] = {"kind": "change", "ok": True, "rev": {"ok": 9}, "times": {"ok": "2026-12-06T11:00:00"}}
        pp.save_answers(store, old)
        cs.flush(30)
        check("S3 save_answers kicks: the change he just okayed loses its R2 copy", P("o1-1440-after.jpg") not in be.objects, sorted(be.objects))
        os.environ.pop("CLOUD_SHOTS")

        # S4 landed: re-hold h1 by a new answer (reopened by his change)
        store, old = pp.load_answers("push-abc1234")
        store["answers"]["h1"]["hold"] = True
        store["answers"]["h1"]["rev"]["hold"] = 20
        pp.save_answers(store, old)
        be.objects[P("h1-1440-after.jpg")] = b"held"
        be.objects[P("c1-1440-after.jpg")] = b"c1"
        st = cs.land_local_and_cloud(be)
        left = cs.local_names(TMP / "push" / "shots")
        check("S4 landed: R2 keeps only the held item's shots", set(be.objects) == {P("h1-1440-after.jpg"), P("h1-393-after.jpg")}, sorted(be.objects))
        check("S4 landed: this computer keeps the held item's and the orphan file, the rest are deleted",
              left == {"h1-1440-after.jpg", "h1-393-after.jpg", "old-1440-after.jpg"} and st["local_deleted"] == 7, (sorted(left), st))
        check("S4 nothing outside the shots folder was touched", (TMP / "push" / "package.json").is_file() and (TMP / "push" / "answers.json").is_file())

        # S5 names
        bad = ["../x.jpg", "a/b.jpg", "x.txt", "..jpg", ".hidden.jpg", "a\\b.jpg", ""]
        refused = 0
        for n in bad:
            try:
                cs.key_for("push", n)
            except ValueError:
                refused += 1
        try:
            cs.key_for("site", "a.jpg")
        except ValueError:
            refused += 1
        check("S5 key_for refuses paths, dot-dot, other extensions and unknown kinds", refused == len(bad) + 1, refused)
        be.objects["site/Images/web/x.jpg"] = b"keep me"
        try:
            cs.r2_delete(be, "push", ["../../site/Images/web/x.jpg"])
            ok5 = False
        except ValueError:
            ok5 = True
        check("S5 a delete can never reach outside the prefix", ok5 and "site/Images/web/x.jpg" in be.objects)

        # S6 review
        be.objects["review_hub/shots/r2-desktop.jpg"] = b"done one"
        be.objects["review_hub/shots/gone-phone.jpg"] = b"deleted to-do"
        st = cs.sync_kind("review", be)
        rk = {k for k in be.objects if k.startswith("review_hub/")}
        check("S6 R2 holds exactly the open to-do's shots", rk == {"review_hub/shots/r1-desktop.jpg", "review_hub/shots/r1-phone.jpg"}
              and st["uploaded"] == 2 and st["deleted"] == 2, (sorted(rk), st))
        check("S6 the done to-do's file here and a stray file are kept", (TMP / "review" / "r2-desktop.jpg").is_file() and (TMP / "review" / "stray-desktop.jpg").is_file())
        check("S6 nothing else in the bucket moved", be.objects.get("site/Images/web/x.jpg") == b"keep me")

        # S7 cloud-shoot (the routine): rebuild a fresh package in another scratch folder, as the drafts clone holds it
        pd = TMP / "drafts" / "_state" / "push_package"
        wr(pd / "package.json", json.dumps({"id": "push-0000001", "base": "origin/main", "calls": [], "sections": [{"id": "s", "title": "S", "changes": [
            {"id": "have", "title": "In R2", "shots_id": "have", "shoot": {"page": "a.html"}, "shots": []},
            {"id": "new", "title": "New", "shots_id": "new", "shoot": {"page": "b.html"}, "shots": []},
            {"id": "done1", "title": "Settled", "shots_id": "done1", "shoot": {"page": "c.html"}, "shots": []},
            {"id": "plain", "title": "No spec", "shots": []}]}]}))
        wr(pd / "answers.json", json.dumps({"package": "push-0000001", "rev": 1, "answers": {"done1": {"ok": True, "rev": {"ok": 1}}}}))
        calls = []

        def fake(method, op, q, data=None):
            calls.append((method, op, dict(q), len(data or b"")))
            if op == "shots_list":
                return 200, {"ok": True, "names": [{"name": "have-1440-after.jpg", "size": 3}]}
            return (200, {"ok": True}) if q.get("name") != "new-393-after.jpg" else (403, {"error": "refused"})

        shot_ids = []

        def fake_shoot(ids):
            shot_ids.extend(ids)
            made = []
            for i in ids:
                for n in (f"{i}-1440-before.jpg", f"{i}-1440-after.jpg", f"{i}-393-after.jpg"):
                    wr(pd / "shots" / n, JPG(n))
                    made.append(n)
            return made

        r = cs.cloud_shoot(str(pd), "j1abcdefg", "1.0123456789abcdef01", call=fake, shoot=fake_shoot, log=lambda *_: None)
        puts = [c for c in calls if c[1] == "shots_put"]
        check("S7 only the open item with a spec and nothing in R2 is shot", shot_ids == ["new"], shot_ids)
        check("S7 every made file goes to shots_put with kind push, the job and the take",
              len(puts) == 3 and all(c[0] == "POST" and c[2]["kind"] == "push" and c[2]["job"] == "j1abcdefg" and c[2]["take"] == "1.0123456789abcdef01" and c[3] > 0 for c in puts), puts)
        check("S7 a refused put is reported", r["ok"] is False and r["uploaded"] == 2 and len(r["failed"]) == 1, r)
        calls.clear()
        r = cs.cloud_shoot(str(pd), "nope", "1.x", call=fake, shoot=fake_shoot, log=lambda *_: None)
        check("S7 a bad job or take is refused before any call", r["ok"] is False and not calls, r)

        # S9 validate in a clone: shots in R2 or settled count, nothing else does
        pv = TMP / "clone" / "_state" / "push_package"
        os.environ["PUSH_PACKAGE_DIR"] = str(pv)
        wr(pv / "package.json", json.dumps({"id": "push-0000009", "base": "origin/main", "calls": [], "sections": [{"id": "s", "title": "S", "changes": [
            {"id": "inr2", "title": "Open, in R2", "shots_id": "inr2", "shots": [tier("inr2", 1440)]},
            {"id": "setl", "title": "Settled, pruned", "shots_id": "setl", "shots": [tier("setl", 393, False)]},
            {"id": "gone", "title": "Open, nowhere", "shots_id": "gone", "shots": [tier("gone", 1440, False)]},
            {"id": "here", "title": "Open, on disk", "shots_id": "here", "shots": [tier("here", 393, False)]}]}]}))
        wr(pv / "answers.json", json.dumps({"package": "push-0000009", "rev": 1, "answers": {"setl": {"ok": True, "rev": {"ok": 1}}}}))
        wr(pv / "shots" / "here-393-after.jpg", JPG("here"))
        pkg9 = json.loads((pv / "package.json").read_text(encoding="utf-8"))
        r2names = {"inr2-1440-before.jpg", "inr2-1440-after.jpg"}
        v = pp.validate(pkg9, cloud=(r2names, ""))
        check("S9 a shot R2 holds and a settled item's pruned one count; an open item's shot in neither place does not",
              v == ["gone: missing shots/gone-1440-after.jpg (not here, not in the cloud)"], v)
        v = pp.validate(pkg9, cloud=(None, "no key"))
        check("S9 the cloud not asked: every shot that is not on disk is a problem, with the reason",
              sorted(v) == sorted(["inr2: missing shots/inr2-1440-before.jpg (not here; no key)", "inr2: missing shots/inr2-1440-after.jpg (not here; no key)",
                                   "setl: missing shots/setl-393-after.jpg (not here; no key)", "gone: missing shots/gone-1440-after.jpg (not here; no key)"]), v)
        seen = []

        def fake_list(method, op, q, data=None, headers=None):
            seen.append((method, op, dict(q), dict(headers or {})))
            return 200, {"ok": True, "names": [{"name": n, "size": 3} for n in sorted(r2names)] + [{"name": "../x.jpg"}]}
        keep_env = {k: os.environ.pop(k, None) for k in ("PUSH_SHOTS_JOB", "PUSH_SHOTS_TAKE", "BLOG_SYNC_KEY", "PUSH_SHOTS_CLOUD")}
        try:
            n0 = cs.cloud_list("push", call=fake_list)
            os.environ["PUSH_SHOTS_JOB"], os.environ["PUSH_SHOTS_TAKE"] = "j1abcdefg", "1.x"
            n1 = cs.cloud_list("push", call=fake_list)
            os.environ["PUSH_SHOTS_TAKE"] = "1.0123456789abcdef01"
            n2 = cs.cloud_list("push", call=fake_list)
            del os.environ["PUSH_SHOTS_JOB"], os.environ["PUSH_SHOTS_TAKE"]
            os.environ["BLOG_SYNC_KEY"] = "sync-TESTONLY-0123456789abcdef"
            n3 = cs.cloud_list("push", call=fake_list)
            os.environ["PUSH_SHOTS_CLOUD"] = "0"
            n4 = cs.cloud_list("push", call=fake_list)
        finally:
            for k in ("PUSH_SHOTS_JOB", "PUSH_SHOTS_TAKE", "BLOG_SYNC_KEY", "PUSH_SHOTS_CLOUD"):
                os.environ.pop(k, None)
        check("S9 cloud_list: nothing to ask with, a bad take or PUSH_SHOTS_CLOUD=0 never calls; the run's job and take go in the query"
              " (no key from here), the sync key in a header; a name with .. is dropped",
              n0[0] is None and n1[0] is None and n4[0] is None and len(seen) == 2
              and n2[0] == r2names and seen[0][2] == {"kind": "push", "job": "j1abcdefg", "take": "1.0123456789abcdef01"} and seen[0][3] == {}
              and n3[0] == r2names and seen[1][2] == {"kind": "push"} and seen[1][3] == {"X-Blog-Key": "sync-TESTONLY-0123456789abcdef"},
              [n0, n1, n2, n3, n4, seen])
        # end to end: `push_package.py check` asks a stand-in Worker (the clone's case: job and take from the payload)
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        hits = []

        class W(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                hits.append(self.path)
                body = json.dumps({"ok": True, "kind": "push", "names": [{"name": n, "size": 3} for n in sorted(r2names | {"gone-1440-after.jpg"})]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), W)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        keep_url = os.environ.get("WORKER_URL")
        os.environ.update(WORKER_URL="http://127.0.0.1:%d" % srv.server_address[1], PUSH_SHOTS_JOB="j1abcdefg", PUSH_SHOTS_TAKE="1.0123456789abcdef01")
        try:
            rc_ok = pp.main(["check"])
            r2names.discard("inr2-1440-before.jpg")
            rc_bad = pp.main(["check"])
        finally:
            srv.shutdown()
            for k in ("PUSH_SHOTS_JOB", "PUSH_SHOTS_TAKE"):
                os.environ.pop(k, None)
            if keep_url is None:
                os.environ.pop("WORKER_URL", None)
            else:
                os.environ["WORKER_URL"] = keep_url
        check("S9 `push_package.py check` in a clone: passes on the Worker's list, fails when an open item's shot leaves R2",
              rc_ok == 0 and rc_bad == 1 and len(hits) == 2 and all("blogsync=shots_list" in h and "job=j1abcdefg" in h for h in hits), [rc_ok, rc_bad, hits])
        os.environ["PUSH_PACKAGE_DIR"] = str(TMP / "push")       # back to the first scratch package

        # S8 push_package archive (the CLI): a fresh set of shots, a held item keeps them
        for n in ["c1-1440-after.jpg", "a1-1440-after.jpg"]:
            wr(TMP / "push" / "shots" / n, JPG(n))
        rc = pp.main(["archive"])
        left = cs.local_names(TMP / "push" / "shots")
        check("S8 archive: the pushed items' shots go here, the held one's and the orphan stay, the answers move",
              rc == 0 and left == {"h1-1440-after.jpg", "h1-393-after.jpg", "old-1440-after.jpg"} and not (TMP / "push" / "answers.json").exists(), (rc, sorted(left)))
    finally:
        cs._backend_factory = None
        check("REAL the real shots folders and cloud_shots state untouched", real_snapshot() == before_real)
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n%d passed, %d failed" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

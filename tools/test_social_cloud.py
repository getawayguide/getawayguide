#!/usr/bin/env python3
"""The Social tab once the cloud editor is its master (2026-12-06, get apps .tmp/cloud_editor_v2/launch_social_checks/PLAN.md B).

Scratch store only (SOCIAL_IG_DIR, SOCIAL_OUT_DIR, a scratch blog_cloud.json): the real .tmp/ig, previews, Drafts/_state and
get apps' blog_cloud.json are never read or written (checked at the end).

  R1  the switch: no file, an unreadable file, "social_cloud": false -> the tab writes as before; true -> read-only, and a
      change of the file is seen at the next call (no restart); SOCIAL_CLOUD=0/1 overrides; the box (BOX_ROOT) is never
      read-only (it IS the cloud)
  R2  read-only: every write route (db set/delete/batch, render, seed, import, library add, email) answers 409 with the
      plain reason and code "cloud", and nothing on disk changes
  R3  read-only reads: GET /api/social says why, the db answers the documents (the catalog built in memory: a first read
      writes no file and migrates nothing), its version poll answers 304, the Post view says read-only
  R4  the page: read-only injects SOCIAL_READONLY and the shim refuses a write before it is sent
  R5  in the box (BOX_ROOT) the page names the API relative to itself (../..), never 127.0.0.1: it is served under the
      Worker's /blogapi/ed
  R6  the editor's Social tab (social.js, headless Chromium at 1440 / 820 / 393): read-only shows the note and disables
      Render, Add photos and Email; writable shows no note (screenshots in .tmp/previews/social-cloud-*.png)

    python tools/test_social_cloud.py [--no-browser]
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TMP = Path(tempfile.mkdtemp(prefix="social_cloud_test_"))
os.environ["SOCIAL_IG_DIR"] = str(TMP / "ig")
os.environ["SOCIAL_OUT_DIR"] = str(TMP / "previews")
os.environ["SOCIAL_BACKUP_DIR"] = str(TMP / "Backup")
CFG = TMP / "blog_cloud.json"
os.environ["SOCIAL_CLOUD_CFG"] = str(CFG)
for k in ("SOCIAL_CLOUD", "BOX_ROOT", "GMAIL_SMTP_USER", "GMAIL_APP_PASSWORD", "IG_EMAIL_TO"):
    os.environ.pop(k, None)
os.environ["SOCIAL_ENV_FILE"] = str(TMP / "no.env")                  # never the real .env's Gmail keys
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8")
from PIL import Image  # noqa: E402
import social_tab as st  # noqa: E402

passed = failed = 0
SLUG = "armenia"


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print("  ok    " + name, flush=True)
    else:
        failed += 1
        print("  FAIL  " + name + ("  :: " + str(detail)[:600] if detail else ""), flush=True)


def real_mtimes():
    out = {}
    for pat in (".tmp/ig/*/manifest.json", "Drafts/_state/social/**/*.json", ".tmp/previews/social-pilot/*/*.png"):
        for f in ROOT.glob(pat):
            out[str(f)] = f.stat().st_mtime_ns
    ga = ROOT.parent / "get apps" / "blog_cloud.json"
    if ga.is_file():
        out[str(ga)] = ga.stat().st_mtime_ns
    return out


def make_store():
    base = TMP / "ig" / SLUG
    (base / "web").mkdir(parents=True)
    (TMP / "Backup" / "Armenia 2025").mkdir(parents=True)
    photos = []
    for i, color in enumerate(((180, 90, 40), (40, 120, 170))):
        pid = "p%d" % i
        Image.new("RGB", (320, 400), color).save(base / "web" / (pid + ".jpg"), quality=85)
        Image.new("RGB", (640, 800), color).save(TMP / "Backup" / "Armenia 2025" / ("IMG_%d.jpg" % i), quality=85)
        photos.append({"id": pid, "original": "~/Backup/Armenia 2025/IMG_%d.jpg" % i, "article": "armenia/yerevan.html", "article_title": "Yerevan",
                       "section": "", "caption": "", "alt": "", "time": None, "gps": None, "w": 640, "h": 800, "web": str(base / "web" / (pid + ".jpg"))})
    (base / "manifest.json").write_text(json.dumps({"country": "Armenia", "photos": photos, "pages": ["armenia/yerevan.html"]}, indent=1), encoding="utf-8")
    sd = base / "state"
    (sd / "post").mkdir(parents=True)
    (sd / "photos").mkdir(parents=True)
    (sd / "post" / "main.json").write_text(json.dumps({"nfinal": 10, "aspect": "4:5"}, indent=1), encoding="utf-8")
    (sd / "photos" / "p0.json").write_text(json.dumps({"id": "p0", "state": "final", "slot": 1, "order": 0}, indent=1), encoding="utf-8")
    # an old-style shortlist photo: a writable first read would migrate it (state.bak + a rewrite); a read-only one must not
    (sd / "photos" / "p1.json").write_text(json.dumps({"id": "p1", "state": "shortlist", "order": 1}, indent=1), encoding="utf-8")


def snapshot():
    return {str(f.relative_to(TMP)): (f.stat().st_size, f.stat().st_mtime_ns) for f in TMP.rglob("*") if f.is_file() and f.name != "blog_cloud.json"}


def main(argv):
    before = real_mtimes()
    make_store()
    app = st.make_app()
    c = app.test_client()
    setcfg = lambda obj: CFG.write_text(obj if isinstance(obj, str) else json.dumps(obj), encoding="utf-8")

    # R1 the switch
    r1 = [st.cloud_master()]
    setcfg("{not json")
    r1.append(st.cloud_master())
    setcfg({"social_cloud": False, "carry_state": True})
    r1.append(st.cloud_master())
    check("R1a no file, an unreadable file, social_cloud false: writable", r1 == [False, False, False], r1)
    time.sleep(0.02)
    setcfg({"social_cloud": True})
    os.utime(CFG, ns=(time.time_ns(), time.time_ns()))
    check("R1b social_cloud true: read-only, seen at the next call (no restart)", st.cloud_master() is True)
    os.environ["SOCIAL_CLOUD"] = "0"
    a = st.cloud_master()
    os.environ["SOCIAL_CLOUD"] = "1"
    b = st.cloud_master()
    os.environ.pop("SOCIAL_CLOUD")
    os.environ["BOX_ROOT"] = str(TMP)
    box = st.cloud_master()
    os.environ.pop("BOX_ROOT")
    check("R1c SOCIAL_CLOUD overrides the file; the box (BOX_ROOT) is never read-only", a is False and b is True and box is False, (a, b, box))
    saved = os.environ.pop("SOCIAL_CLOUD_CFG")
    real = st.cloud_master()
    os.environ["SOCIAL_CLOUD_CFG"] = saved
    check("R1d a test store (SOCIAL_IG_DIR) without SOCIAL_CLOUD_CFG never reads get apps' real blog_cloud.json", real is False)

    # R2 read-only writes
    snap = snapshot()
    writes = [("/api/social/%s/db" % SLUG, {"op": "set", "path": "post/main", "data": {"nfinal": 12}}),
              ("/api/social/%s/db" % SLUG, {"op": "delete", "path": "photos/p0"}),
              ("/api/social/%s/db" % SLUG, {"op": "batch", "ops": [{"op": "set", "path": "captions/c1", "data": {"text": "x"}}]}),
              ("/api/social/%s/render" % SLUG, {"kind": "free"}), ("/api/social/%s/seed" % SLUG, {}),
              ("/api/social/%s/import" % SLUG, {"dir": str(TMP)}), ("/api/social/%s/add" % SLUG, {"album": "Armenia 2025", "names": ["IMG_0.jpg"]}),
              ("/api/social/%s/email" % SLUG, {})]
    res = []
    for path, body in writes:
        r = c.post(path, json=body)
        j = r.get_json() or {}
        res.append((path.rsplit("/", 1)[-1], r.status_code, j.get("code"), "read-only" in (j.get("error") or "")))
    check("R2a every write route answers 409, code cloud, the plain reason", all(x[1] == 409 and x[2] == "cloud" and x[3] for x in res), res)
    check("R2b ... and nothing in the store changed", snapshot() == snap, sorted(set(snapshot()) ^ set(snap)))

    # R3 read-only reads
    j = c.get("/api/social").get_json()
    check("R3a GET /api/social lists the country and says why it is read-only", j["ok"] and j["countries"][0]["slug"] == SLUG and "cloud editor" in j["readonly"], j)
    r = c.get("/api/social/%s/db" % SLUG)
    d = r.get_json()
    check("R3b the db answers the documents with a catalog built in memory: no catalog file, no migration, no state.bak",
          r.status_code == 200 and d["docs"]["catalog/main"]["items"] and d["docs"]["photos/p1"]["state"] == "shortlist" and d.get("readonly")
          and snapshot() == snap and not list((TMP / "ig" / SLUG).glob("state.bak-*")), (r.status_code, sorted(d.get("docs", {}))))
    r304 = c.get("/api/social/%s/db?version=%s" % (SLUG, d["version"]))
    check("R3c the page's poll answers 304 while nothing changed", r304.status_code == 304, r304.status_code)
    pj = c.get("/api/social/%s/post" % SLUG).get_json()
    check("R3d the Post view says read-only", pj["ok"] and "read-only" in pj["readonly"], pj.get("readonly"))

    # R4 the page
    html = c.get("/social/%s/page?embed=1" % SLUG).get_data(as_text=True)
    check("R4 the page carries SOCIAL_READONLY and the shim refuses a write before sending it",
          "window.SOCIAL_READONLY=\"The Social tab lives in the cloud editor" in html and "if (window.SOCIAL_READONLY) throw" in html, html[:300])

    # writable again (the switch off): the same writes go through
    setcfg({"social_cloud": False})
    os.utime(CFG, ns=(time.time_ns() + 10 ** 9, time.time_ns() + 10 ** 9))
    r = c.post("/api/social/%s/db" % SLUG, json={"op": "set", "path": "captions/c1", "data": {"text": "Ararat"}})
    html2 = c.get("/social/%s/page?embed=1" % SLUG).get_data(as_text=True)
    check("R2c switched off: a save goes through again, the page is not read-only",
          r.status_code == 200 and (TMP / "ig" / SLUG / "state" / "captions" / "c1.json").is_file() and "window.SOCIAL_READONLY=false" in html2, r.status_code)

    # R5 in the box
    os.environ["BOX_ROOT"] = str(TMP)
    try:
        hb = c.get("/social/%s/page?embed=1" % SLUG).get_data(as_text=True)
    finally:
        os.environ.pop("BOX_ROOT")
    check("R5 in the box the page names its API relative to itself, never 127.0.0.1",
          'window.SOCIAL_API="../..";' in hb and 'SOCIAL_BLOB="../../api/social/armenia/blob/"' in hb and 'href="../../site/fonts.css"' in hb
          and "127.0.0.1" not in hb.split("<script>", 3)[1][:400], hb[:400])

    if "--no-browser" not in argv:
        browser_checks(setcfg)

    after = real_mtimes()
    moved = [f for f, m in after.items() if before.get(f) != m]
    check("REAL the real Social store, renders and get apps' blog_cloud.json untouched (%d files)" % len(before), not moved, moved[:5])
    shutil.rmtree(TMP, ignore_errors=True)
    print("\n%s: %d passed, %d failed" % ("ok" if not failed else "FAILED", passed, failed))
    return 1 if failed else 0


def browser_checks(setcfg):
    from playwright.sync_api import sync_playwright
    from werkzeug.serving import make_server
    import logging
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = make_server("127.0.0.1", port, st.make_app(), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    shots = ROOT / ".tmp" / "previews"
    shots.mkdir(parents=True, exist_ok=True)
    editor = (ROOT / "editor.html").as_uri()
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            for ro in (True, False):
                setcfg({"social_cloud": ro})
                os.utime(CFG, ns=(time.time_ns() + (3 if ro else 5) * 10 ** 9,) * 2)
                for w, h, name in ((1440, 900, "desktop"), (820, 1180, "tablet"), (393, 852, "mobile")):
                    ctx = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
                    ctx.add_init_script("window.SOCIAL_API = 'http://127.0.0.1:%d';" % port)
                    pg = ctx.new_page()
                    pg.goto(editor + "#social")
                    pg.wait_for_selector("#social-root .so-wrap .so-top", timeout=30000)
                    pg.wait_for_timeout(1200)
                    if ro:
                        pg.screenshot(path=str(shots / ("social-cloud-readonly-%s.png" % name)))
                    note = pg.locator("#social-root .so-ro")
                    lib = pg.locator(".so-btn[data-act='library']")
                    rn = pg.locator(".so-btn[data-act='rendernow']")
                    state = {"note": note.count(), "note_visible": note.count() and note.first.is_visible(),
                             "lib_disabled": lib.count() and lib.first.is_disabled(), "render_disabled": (rn.count() == 0) or rn.first.is_disabled(),
                             "overflow": pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")}
                    if ro:
                        check("R6 read-only at %d px: the note shows, Add photos and Render are disabled, no sideways scroll" % w,
                              state["note"] == 1 and state["note_visible"] and state["lib_disabled"] and state["render_disabled"] and state["overflow"] <= 0, state)
                    elif name == "desktop":
                        check("R6 writable: no note, Add photos enabled", state["note"] == 0 and not state["lib_disabled"], state)
                    ctx.close()
            b.close()
    finally:
        srv.shutdown()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

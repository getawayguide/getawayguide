"""Tests for the phone's photo jobs (phase F3): fill_slots.py `swap` / `crop` (+ zoom on `apply`) and tools/photo_jobs.py.

    python tools/test_photo_jobs.py [--base <the old fill_slots.py>]

Everything runs in a throwaway blog under the temp folder: its own tools/ (this folder's fill_slots.py and photo_jobs.py,
the repo's paths.py, draft_paths.py, r2_photos.py, r2_site_tiers.py, photo_geo.py, read only), its own Backup album, a
stand-in photo server on a spare port for /api/pick_root and /api/import (FILL_SLOTS_API), and stand-ins for
draft_images.py / fit_image_tiers.py that only log their argv. The real Travel Blog, ~/Backup and :5003 are never
touched (feedback: test cleanup never in real folders). --base runs `apply` of the old fill_slots.py on the same page and
checks the new one writes the same bytes (zoom absent).
"""
import hashlib
import http.server
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_TOOLS = HERE          # the repo's tools/ (was a C:\Users path, which test_xplat's static check flags)
PASS, FAIL = [], []
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def ok(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  ok    " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(extra)[:600]))


STUB = '''import sys, json, os
from pathlib import Path
log = Path(__file__).resolve().parent.parent / ".tmp" / "pipeline.log"
log.parent.mkdir(parents=True, exist_ok=True)
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps([Path(__file__).name] + sys.argv[1:]) + "\\n")
print("stub %s ok" % Path(__file__).name)
sys.exit(int(os.environ.get("STUB_FAIL_" + Path(__file__).stem.upper(), "0")))
'''

PAGE = """<!doctype html>
<html><head><title>Test</title><style id="bg-fit">.hero{background:url(../../../Images/web/Testland/hero-mob.webp)}</style></head>
<body>
<header><img src="../../../Images/web/flags/tl.png" alt=""></header>
<div class="article-body">
<h2>Old Town</h2>
<p>We walked down to the harbor before breakfast.</p>
<div class="img-landscape"><div class="photo-ph">[PHOTO]</div></div>
<p>The bakery on the corner opens at six.</p>
<div class="img-pair"><span style="display:block;position:relative;overflow:hidden;width:100%;aspect-ratio:2/3;border-radius:2px;"><span class="photo-ph">[PHOTO]</span></span><span style="display:block;position:relative;overflow:hidden;width:100%;aspect-ratio:2/3;border-radius:2px;"><span class="photo-ph">[PHOTO]</span></span></div>
<h2>The Castle</h2>
<p>The castle wall at sunset.</p>
<div class="img-landscape"><picture><source type="image/webp" media="(min-width:769px)" srcset="../../../Images/web/Testland/Town/IMG_0100-1x.webp 576w" sizes="576px"><img src="../../../Images/web/Testland/Town/IMG_0100-mob-2x.jpg" alt="The castle wall" style="position:absolute;top:0;left:0;width:100%;height:100%;object-fit:cover;object-position:50% 50%;" loading="lazy" width="393" height="262"></picture></div>
<p>A plain photo, shown whole.</p>
<img src="../../../Images/web/Testland/Town/IMG_0200-mob-2x.jpg" alt="Whole" style="display:block;max-width:100%;height:auto;border-radius:2px;margin:1rem auto">
<p>First twin.</p>
<span style="display:block;position:relative;overflow:hidden;width:100%;aspect-ratio:2/3;"><img src="../../../Images/web/Testland/Town/TWIN-mob-2x.jpg" alt="twin" style="position:absolute;top:0;left:0;width:100%;height:100%;object-fit:cover;object-position:50% 50%;"></span>
<p>Second twin.</p>
<span style="display:block;position:relative;overflow:hidden;width:100%;aspect-ratio:2/3;"><img src="../../../Images/web/Testland/Town/TWIN-mob-2x.jpg" alt="twin" style="position:absolute;top:0;left:0;width:100%;height:100%;object-fit:cover;object-position:50% 50%;"></span>
</div>
</body></html>
"""
REL = "Drafts/Upcoming/testland/town.html"
OTHER = "Drafts/Upcoming/testland/other.html"


def jpeg(path, color, when="2025:06:23 09:44:45", icc=True):
    from PIL import Image, ImageCms
    im = Image.new("RGB", (60, 40), color)
    ex = Image.Exif()
    ex[0x8769] = {36867: when}
    kw = {"exif": ex.tobytes(), "quality": 90}
    if icc:
        kw["icc_profile"] = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "JPEG", **kw)


class FakeSuite(http.server.BaseHTTPRequestHandler):
    root = backup = None
    calls = []

    def log_message(self, *a):
        pass

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self.calls.append(("GET", self.path))
        if self.path.startswith("/api/pick_root"):
            return self._send({"root": str(self.backup)})
        self._send({"ok": False})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self.calls.append(("POST", self.path, body))
        if self.path == "/api/import":
            from PIL import Image
            src = Path(self.backup) / body["path"]
            with Image.open(src) as im:
                icc = im.info.get("icc_profile")
                rel = "Images/%s/%s/%s.jpg" % (body["country"], body["city"] or "Misc", src.stem)
                out = Path(self.root) / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                im.convert("RGB").save(out, "JPEG", quality=95, icc_profile=icc)
            return self._send({"ok": True, "src": rel})
        self._send({"ok": False})


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def make_blog(tmp, fill_slots_src):
    root = Path(tmp) / "blog"
    t = root / "tools"
    t.mkdir(parents=True)
    # the old fill_slots.py names the live photo server outright: its fixture copy is pointed at the stand-in too, and a
    # copy that would still reach :5003 is refused before anything runs (2026-11-30: the first A1 run reached it; the live
    # server refused the import, nothing was written)
    fs_text = Path(fill_slots_src).read_text(encoding="utf-8")
    fs_text = fs_text.replace('API = "http://127.0.0.1:5003"\n', 'API = os.environ["FILL_SLOTS_API"]\n')
    assert 'API = os.environ.get("FILL_SLOTS_API")' in fs_text or 'API = os.environ["FILL_SLOTS_API"]' in fs_text, "fixture fill_slots.py would reach the live :5003"
    (t / "fill_slots.py").write_text(fs_text, encoding="utf-8", newline="\n")
    shutil.copyfile(HERE / "photo_jobs.py", t / "photo_jobs.py")
    for n in ("paths.py", "draft_paths.py", "r2_photos.py", "r2_site_tiers.py", "photo_geo.py", "state_paths.py"):   # state_paths: phase 2 (r2_photos, fill_slots import it)
        shutil.copyfile(REPO_TOOLS / n, t / n)
    for n in ("draft_images.py", "fit_image_tiers.py"):
        (t / n).write_text(STUB, encoding="utf-8")
    page = root / REL
    page.parent.mkdir(parents=True)
    page.write_bytes(PAGE.encode("utf-8"))
    (root / OTHER).write_bytes(b'<html><body><div class="article-body"><img src="../../../Images/Testland/Misc/IMG_0003.jpg" alt=""></div></body></html>')
    alb = root / "Backup" / "Testland (2025)"
    jpeg(alb / "IMG_0001.jpg", (200, 30, 30))
    jpeg(alb / "IMG_0002.jpg", (30, 200, 30), "2025:06:24 10:00:00")
    jpeg(alb / "IMG_0003.jpg", (30, 30, 200), "2025:06:25 11:00:00")
    (root / "Backup" / "_meta").mkdir()
    jpeg(root / "Images" / "Testland" / "Misc" / "IMG_0003.jpg", (30, 30, 200), "2025:06:25 11:00:00")
    return root


def key_for(root, name):
    sys.path.insert(0, str(REPO_TOOLS))
    import r2_photos as r2
    p = root / "Backup" / "Testland (2025)" / name
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    return "%s/%s-%s" % (r2.album_slug("Testland (2025)"), r2.stem_slug(p.stem), sha[:12])


def run_job(root, env, job, name="job.json"):
    jf = root / ".tmp" / name
    jf.parent.mkdir(parents=True, exist_ok=True)
    jf.write_text(json.dumps(job), encoding="utf-8")
    r = subprocess.run([sys.executable, str(root / "tools" / "photo_jobs.py"), str(jf)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, cwd=str(root), timeout=120)
    lines = [l for l in r.stdout.splitlines() if l.strip()]
    return r.returncode, lines, r.stderr


def pipeline_log(root):
    p = root / ".tmp" / "pipeline.log"
    out = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []
    if p.is_file():
        p.unlink()
    return out


def main():
    base = sys.argv[sys.argv.index("--base") + 1] if "--base" in sys.argv else None
    tmp = tempfile.mkdtemp(prefix="photojobs-")
    httpd = None
    try:
        root = make_blog(tmp, HERE / "fill_slots.py")
        FakeSuite.root, FakeSuite.backup = root, root / "Backup"
        port = free_port()
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), FakeSuite)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        env = dict(os.environ, FILL_SLOTS_API="http://127.0.0.1:%d" % port, BLOG_BACKUP_DIR=str(root / "Backup"),
                   BLOG_META_DIR=str(root / "Backup" / "_meta"), R2_PHOTOS_BACKUP=str(root / "Backup"),
                   R2_PHOTOS_WORK=str(root / ".tmp" / "r2"), R2_ACCESS_KEY_ID="", R2_SECRET_ACCESS_KEY="", PYTHONIOENCODING="utf-8")
        page = root / REL
        orig_sha = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (root / "Backup" / "Testland (2025)").iterdir()}
        k1 = key_for(root, "IMG_0001.jpg")

        # ---- place
        before = PAGE.encode()
        job = {"kind": "photo_place", "rel": REL, "params": {"photo": k1, "x": 30, "y": 60, "zoom": 1.5, "alt": "Harbor at dawn"},
               "seen": {"slot": {"before": "Old Town We walked down to the harbor before breakfast.", "heading": "Old Town"}}}
        code, lines, err = run_job(root, env, job)
        s = page.read_text(encoding="utf-8")
        ok("P1 place: the slot under the words he saw gets the photo (archived through /api/import), its framing and zoom in the editor's form",
           code == 0 and '<div class="img-landscape"><img src="../../../Images/Testland/Misc/IMG_0001.jpg" alt="Harbor at dawn" style="position:absolute;top:0;left:0;'
           'width:100%;height:100%;object-fit:cover;object-position:30% 60%;transform:scale(1.500);transform-origin:30% 60%;"></div>' in s
           and s.count("[PHOTO]") == 2, (code, lines, err[-400:], s[s.find("Old Town"):][:400]))
        pl = pipeline_log(root)
        ok("P2 ... then the tier pipeline on that draft: draft_images.py, then fit_image_tiers.py", [x[0] for x in pl] == ["draft_images.py", "fit_image_tiers.py"]
           and all(x[1] == REL for x in pl), pl)
        ok("P3 ... the last line says what was done, and that the tiers wait for R2 here (no key in this blog)",
           lines and lines[-1].startswith("Placed IMG_0001.jpg in the slot") and any(l.startswith("R2: no key") for l in lines), lines)
        ok("P4 the album's originals are never changed", {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (root / "Backup" / "Testland (2025)").iterdir()} == orig_sha)
        from PIL import Image
        with Image.open(root / "Images" / "Testland" / "Misc" / "IMG_0001.jpg") as im:
            ok("P5 the archive copy keeps the ICC profile (the stand-in imports as /api/import does)", bool(im.info.get("icc_profile")))
        s1 = page.read_bytes()
        code, lines, _ = run_job(root, env, job)
        ok("P6 the same job again: that slot is not empty any more, refused (exit 3), nothing written", code == 3 and page.read_bytes() == s1
           and "not on the page any more" in lines[-1], (code, lines))
        k2 = key_for(root, "IMG_0002.jpg")
        jb = dict(job, params=dict(job["params"], photo=k2), seen={"slot": {"before": "The bakery on the corner opens at six."}})
        code, lines, _ = run_job(root, env, jb)
        ok("P7 two slots read the same before them only when one is the other's twin: the pair's FIRST slot is the one after the paragraph",
           code == 0 and page.read_text(encoding="utf-8").count("[PHOTO]") == 1 and "IMG_0002.jpg" in page.read_text(encoding="utf-8").split("img-pair")[1].split("[PHOTO]")[0], (code, lines))
        pipeline_log(root)
        jw = dict(job, params=dict(job["params"], photo=k2[:-12] + "0" * 12), seen={"slot": {"before": "x"}})
        s2 = page.read_bytes()
        code, lines, _ = run_job(root, env, jw)
        ok("P8 a photo whose sha is not the one the phone saw (edited or replaced since): refused, nothing written",
           code == 3 and page.read_bytes() == s2 and "not in its album" in lines[-1], (code, lines))
        k3 = key_for(root, "IMG_0003.jpg")
        jc = dict(job, params=dict(job["params"], photo=k3), seen={"slot": {"before": "The bakery on the corner opens at six."}})
        code, lines, _ = run_job(root, env, jc)
        ok("P9 a photo already on another page of the country: refused with where it is", code == 3 and "other.html" in lines[-1] and page.read_bytes() == s2, (code, lines))
        jc["params"]["reuse"] = True
        code, lines, _ = run_job(root, env, jc)
        ok("P9b ... unless he says reuse", code == 0 and page.read_text(encoding="utf-8").count("[PHOTO]") == 0, (code, lines))
        pipeline_log(root)

        # ---- swap
        page.write_bytes(PAGE.encode())
        target = {"src": "../../../Images/web/Testland/Town/IMG_0100-mob-2x.jpg", "before": "The Castle The castle wall at sunset."}
        js = {"kind": "photo_swap", "rel": REL, "params": {"photo": k2, "x": 40, "y": 50, "zoom": 1}, "seen": {"target": target}}
        code, lines, _ = run_job(root, env, js)
        s = page.read_text(encoding="utf-8")
        ok("S1 swap in a framed photo: the frame stays, its <picture> goes, a bare <img> of the new photo with the frame's fill and the framing",
           code == 0 and '<div class="img-landscape"><img src="../../../Images/Testland/Misc/IMG_0002.jpg" alt="The castle wall" style="position:absolute;top:0;left:0;'
           'width:100%;height:100%;object-fit:cover;object-position:40% 50%;"></div>' in s and "IMG_0100" not in s, (code, lines, s[s.find("Castle"):][:500]))
        rest_a, rest_b = PAGE.split('<div class="img-landscape"><picture>')[0], s.split('<div class="img-landscape"><img src="../../../Images/Testland/Misc/IMG_0002.jpg"')[0]
        ok("S2 ... nothing else on the page changes; the old photo's tiers are left on disk (originals are never deleted)",
           rest_a == rest_b and PAGE.split("</picture></div>")[1] == s.split('object-position:40% 50%;"></div>')[1], "diff")
        ok("S3 ... the old alt kept when the phone sends none; the full pipeline ran", [x[0] for x in pipeline_log(root)] == ["draft_images.py", "fit_image_tiers.py"])
        page.write_bytes(PAGE.encode())
        jt = dict(js, seen={"target": {"src": "../../../Images/web/Testland/Town/TWIN-mob-2x.jpg", "before": "Second twin."}}, params=dict(js["params"], alt="Twin two"))
        code, lines, _ = run_job(root, env, jt)
        s = page.read_text(encoding="utf-8")
        ok("S4 the same photo twice on a page: the words before it tell which (the second one is swapped, the first stays)",
           code == 0 and s.count("TWIN-mob-2x.jpg") == 1 and s.index("TWIN-mob-2x.jpg") < s.index("Second twin.") and 'alt="Twin two"' in s, (code, lines))
        page.write_bytes(PAGE.encode())
        jt2 = dict(jt, seen={"target": {"src": "../../../Images/web/Testland/Town/TWIN-mob-2x.jpg", "before": "nothing like it"}})
        code, lines, _ = run_job(root, env, jt2)
        ok("S5 ... and when they do not, refused, nothing written (never by number alone)", code == 3 and page.read_bytes() == PAGE.encode(), (code, lines))
        jb2 = dict(js, seen={"target": {"src": "../../../Images/web/Testland/Town/IMG_0200-mob-2x.jpg", "before": "A plain photo, shown whole."}})
        code, lines, _ = run_job(root, env, jb2)
        s = page.read_text(encoding="utf-8")
        ok("S6 a block photo shown whole: swapped keeping its own look (no frame, no crop forced on it)",
           code == 0 and '<img src="../../../Images/Testland/Misc/IMG_0002.jpg" alt="Whole" style="display:block;max-width:100%;height:auto;border-radius:2px;margin:1rem auto;">' in s, (code, lines))
        pipeline_log(root)

        # ---- crop
        page.write_bytes(PAGE.encode())
        jr = {"kind": "photo_crop", "rel": REL, "params": {"x": 25, "y": 70, "zoom": 2}, "seen": {"target": target}}
        code, lines, _ = run_job(root, env, jr)
        s = page.read_text(encoding="utf-8")
        new_tag = ('<img src="../../../Images/web/Testland/Town/IMG_0100-mob-2x.jpg" alt="The castle wall" style="position:absolute;top:0;left:0;width:100%;'
                   'height:100%;object-fit:cover;object-position:25% 70%;transform:scale(2.000);transform-origin:25% 70%;" loading="lazy" width="393" height="262">')
        ok("C1 crop: only that <img>'s style changes (object-position + transform:scale about the focal point), its <picture> and attributes stay",
           code == 0 and new_tag in s and s.replace(new_tag, "X") == PAGE.replace(PAGE[PAGE.index('<img src="../../../Images/web/Testland/Town/IMG_0100'):].split(">", 1)[0] + ">", "X"), (code, lines))
        ok("C2 ... and only fit_image_tiers.py runs (a zoom changes the drawn width; no new photo to cut)", [x[0] for x in pipeline_log(root)] == ["fit_image_tiers.py"])
        jr1 = dict(jr, params={"x": 25, "y": 70, "zoom": 1})
        code, lines, _ = run_job(root, env, jr1)
        s = page.read_text(encoding="utf-8")
        ok("C3 crop back to no zoom: the transform goes", code == 0 and "transform" not in s.split("IMG_0100-mob-2x.jpg")[1].split(">")[0] and "object-position:25% 70%;" in s, lines)
        pipeline_log(root)
        s3 = page.read_bytes()
        code, lines, _ = run_job(root, env, jr1)
        ok("C4 the same framing again (a Retry): nothing written, the tiers still checked", code == 0 and page.read_bytes() == s3 and [x[0] for x in pipeline_log(root)] == ["fit_image_tiers.py"], lines)
        jr2 = dict(jr, seen={"target": {"src": "../../../Images/web/Testland/Town/IMG_0200-mob-2x.jpg"}})
        code, lines, _ = run_job(root, env, jr2)
        ok("C5 a photo with no frame (shown whole): refused, nothing to crop", code == 3 and "not in a frame" in lines[-1] and page.read_bytes() == s3, lines)
        jr3 = dict(jr, params={"x": 25, "y": 70, "zoom": 4})
        code, lines, _ = run_job(root, env, jr3)
        ok("C6 a zoom over 3 or a draft outside Drafts/: refused", code == 3 and run_job(root, env, dict(jr, rel="../x.html"))[0] == 3, lines)

        # ---- line endings, pipeline failure
        crlf = PAGE.replace("\n", "\r\n").encode()
        page.write_bytes(crlf)
        code, lines, _ = run_job(root, env, jr)
        b = page.read_bytes()
        ok("E1 a CRLF draft keeps every CRLF", code == 0 and b.count(b"\r\n") == crlf.count(b"\r\n") and b.count(b"\n") == crlf.count(b"\n"), lines)
        pipeline_log(root)
        env2 = dict(env, STUB_FAIL_FIT_IMAGE_TIERS="1")
        page.write_bytes(PAGE.encode())
        code, lines, _ = run_job(root, env2, jr)
        ok("E2 a tier step that fails: the job says so (exit 3, 'needs a look' on the phone), with the tool's words", code == 3 and "fit_image_tiers.py failed" in lines[-1] and "Redo the photo tiers" in lines[-1], lines)
        pipeline_log(root)
        ok("E3 no call ever went anywhere but the stand-in suite", all(c[1].startswith(("/api/pick_root", "/api/import")) for c in FakeSuite.calls))

        # ---- apply unchanged for its old callers
        if base:
            outs = []
            for src in (base, HERE / "fill_slots.py"):
                t2 = tempfile.mkdtemp(prefix="photojobs-apply-", dir=tmp)
                r2root = make_blog(t2, src)
                FakeSuite.root, FakeSuite.backup = r2root, r2root / "Backup"
                plan = {"slots": 3, "photos": [{"slot": 0, "photo": "Testland (2025)/IMG_0001.jpg", "alt": "a", "pos": "40% 50%"},
                                               {"slot": 2, "photo": "Testland (2025)/IMG_0002.jpg", "alt": "b"}]}
                (r2root / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
                e3 = dict(env, BLOG_BACKUP_DIR=str(r2root / "Backup"), BLOG_META_DIR=str(r2root / "Backup" / "_meta"))
                r = subprocess.run([sys.executable, str(r2root / "tools" / "fill_slots.py"), "apply", REL, str(r2root / "plan.json"), "--no-pipeline"],
                                   capture_output=True, text=True, env=e3, cwd=str(r2root), timeout=120)
                outs.append(((r2root / REL).read_bytes(), r.returncode, r.stdout[-300:] + r.stderr[-300:]))
            ok("A1 `apply` as before (no zoom): the new fill_slots.py writes the very bytes the old one did", outs[0][0] == outs[1][0] and outs[0][1] == outs[1][1] == 0, outs[0][2] + outs[1][2])
    finally:
        if httpd:
            httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
    print("%s: %d passed, %d failed" % ("FAILED" if FAIL else "ok", len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()

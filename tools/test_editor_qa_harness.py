#!/usr/bin/env python3
"""The editor-qa harness (tools/editor_qa/qa_common.py) never defaults to the laptop's live photo server (third laptop-off
launch test, M4, 2026-12-06: it defaulted to http://127.0.0.1:5003, so every QA run went through Kevin's live server).

  H1 default      with no QA_API / PHOTO_EDITOR_PORT / QA_SPARE the harness starts the stand-in (tools/editor_stub_server.py)
                  and the editor page comes from it
  H2 sealed       a page boot() made: its calls to :5003 (editor.html's built-in photo server) are answered by the chosen
                  server, never the live one; :5004 and the other laptop ports are refused as if off; a page from
                  guarded_page() the same; report_errors() prints the guard's line; no response came from a laptop server
  H3 refused      QA_API=http://127.0.0.1:5003 stops with a sentence unless QA_ALLOW_LIVE=1; PHOTO_EDITOR_PORT=5003 means
                  the stand-in, not the live server

Nothing here starts, stops or calls a laptop server (the guard proves it), and nothing on disk is written.

    python tools/test_editor_qa_harness.py
"""
import asyncio
import io
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
QA_DIR = HERE / "editor_qa"
for k in ("QA_API", "QA_PAGE", "QA_SPARE", "QA_ALLOW_LIVE", "QA_DEVICE", "PHOTO_EDITOR_PORT"):
    os.environ.pop(k, None)
sys.path.insert(0, str(QA_DIR))
import qa_common as qc  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    print("  %s  %s%s" % ("ok  " if ok else "FAIL", name, ("\n        " + str(detail)[:800]) if (detail and not ok) else ""), flush=True)
    passed, failed = passed + bool(ok), failed + (not ok)


def child(env, code):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("QA_", "PHOTO_EDITOR_PORT"))}
    e.update(env, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); %s" % (str(QA_DIR), code)], env=e,
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    return r.returncode, r.stdout + r.stderr


async def browser_checks():
    ctx = qc.Ctx()
    async with qc.async_playwright() as p:
        b, pg = await qc.boot(p, ctx)
        title = await pg.title()
        moved = await pg.evaluate("() => fetch('http://127.0.0.1:5003/api/proof_rules').then(r => r.status, e => 'refused')")
        covers = await pg.evaluate("() => fetch('http://127.0.0.1:5004/api/x').then(r => 'answered', e => 'refused')")
        pg2 = await qc.guarded_page(b)
        moved2 = await pg2.evaluate("() => fetch('http://127.0.0.1:5003/browser').then(r => r.status, e => 'refused')")
        keeper = await pg2.evaluate("() => fetch('http://127.0.0.1:5009/').then(r => 'answered', e => 'refused')")
        await b.close()
    return ctx, title, moved, covers, moved2, keeper


def main():
    print("H1 default")
    check("the stand-in is the default server", qc.STUB is not None and qc.API == qc.STUB.base and not qc.LAPTOP_RE.match(qc.API), qc.API)
    check("the editor page comes from it", qc.PAGE == qc.API + "/site/editor.html", qc.PAGE)
    print("H2 sealed")
    ctx, title, moved, covers, moved2, keeper = asyncio.run(browser_checks())
    check("boot() opened the editor", "Editor" in title, title)
    check("its calls to :5003 are answered by the stand-in", moved == 200 and moved2 == 200, (moved, moved2))
    check(":5004 and :5009 are refused as if off", covers == "refused" and keeper == "refused", (covers, keeper))
    name, ok, info = qc.GUARD.check()
    check("no response came from a laptop server, both contexts watched", ok and qc.GUARD.contexts == 2 and len(qc.GUARD.refused) >= 2,
          (info, qc.GUARD.contexts, qc.GUARD.refused[:4]))
    buf = io.StringIO()
    with redirect_stdout(buf):
        qc.report_errors(ctx, "harness")
    check("report_errors prints the guard's line", "guard: no request reached the laptop's servers" in buf.getvalue(), buf.getvalue())
    print("H3 refused")
    code, out = child({"QA_API": "http://127.0.0.1:5003"}, "import qa_common")
    check("QA_API on :5003 stops with a sentence", code != 0 and "one of the laptop's servers" in out, out[-400:])
    code, out = child({"PHOTO_EDITOR_PORT": "5003"}, "import qa_common as q; print('API', q.API, q.STUB is not None)")
    check("PHOTO_EDITOR_PORT=5003 means the stand-in", code == 0 and ":5003" not in out.splitlines()[-1] and out.strip().endswith("True"), out[-300:])
    code, out = child({"QA_API": "http://127.0.0.1:5003", "QA_ALLOW_LIVE": "1"}, "import qa_common as q; print('API', q.API, q.GUARD.allow)")
    check("QA_ALLOW_LIVE=1 lets a person choose it on purpose (and the guard then lets it through)",
          code == 0 and out.strip().splitlines()[-1] == "API http://127.0.0.1:5003 http://127.0.0.1:5003", out[-300:])
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

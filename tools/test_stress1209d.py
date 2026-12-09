"""Stress D 2026-12-09 (get apps .tmp/cloud_editor_v2/stress_1209_D/REPORT.md): the fixes in social.js and queue.js, run as they
ship. Each check cuts the function out of the file and runs it in Node with stand-ins (no browser, no server), so undoing a fix
turns it red.

  M2  Social: a render the restarted box no longer knows (404 on its job) says so, instead of vanishing without a word; a blip
      (503) is asked again and the render is not dropped
  M3  Social: "The photo tools are starting ... Trying again." while the box still starts (503) is read again by itself
  M4  Queue: a to-do write refused because the phone wrote first (409) draws the server's list at once, before the retry

    python tools/test_stress1209d.py
"""
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

JS = r"""
const fs = require('fs');
const root = process.argv[1];
const social = fs.readFileSync(root + '/social.js', 'utf8'), queue = fs.readFileSync(root + '/queue.js', 'utf8');
const cut = (src, a, b) => { const i = src.indexOf(a), j = src.indexOf(b, i + 1); if (i < 0 || j < 0) throw new Error('marker: ' + (i < 0 ? a : b)); return src.slice(i, j); };
const out = {};
const tick = () => new Promise(r => setImmediate(r));
(async () => {
  // ---- M2: pollJob
  const pj = cut(social, '  function pollJob() {', '  // the Post view');
  const mk = answers => {
    const st = { toasts: [], renders: 0, loadR: 0, timers: [] };
    const S = { job: { id: 'j1', status: 'running', kind: 'free' } };
    let n = 0;
    const api = async () => { const a = answers[Math.min(n++, answers.length - 1)]; if (a instanceof Error) throw a; return a; };
    const f = new Function('S', 'api', 'toast', 'render', 'loadRenders', 'loadPost', 'load', 'setTimeout', 'clearTimeout',
      pj + '\nreturn pollJob;')(S, api, (m, bad) => st.toasts.push([m, !!bad]), () => st.renders++, () => st.loadR++, () => {}, () => {},
      (fn) => { st.timers.push(fn); return st.timers.length; }, () => {});
    return { S, st, f, calls: () => n };
  };
  const err = s => Object.assign(new Error('Error ' + s), { status: s });
  {
    const t = mk([err(404)]);
    t.f();
    for (let i = 0; i < 5 && t.st.timers.length; i++) { const fn = t.st.timers.shift(); await fn(); await tick(); }
    out.m2_lost = { job: t.S.job, toasts: t.st.toasts, loadR: t.st.loadR };
  }
  {
    const t = mk([err(503), err(503), { job: { id: 'j1', status: 'done', kind: 'free' } }]);
    t.f();
    for (let i = 0; i < 10 && t.st.timers.length; i++) { const fn = t.st.timers.shift(); await fn(); await tick(); }
    out.m2_blip = { job: t.S.job, toasts: t.st.toasts, calls: t.calls() };
  }
  // ---- M3: the retry while the box still starts
  {
    const blk = cut(social, '    // stress D 2026-12-09 M3', "    if (S.state === 'error' && !S.countries.length) { r.innerHTML");
    const run = errStatus => {
      const timers = [], loads = [];
      const S = { state: 'error', countries: [], errStatus };
      new Function('S', 'setTimeout', 'clearTimeout', '$', 'load', blk)(S, (fn, ms) => { timers.push(ms); fn(); return 1; }, () => {}, () => ({ hidden: false }), q => loads.push(q));
      return { timers, loads };
    };
    out.m3_starting = run(503); out.m3_other = run(500);
  }
  // ---- M4: the queue's 409 draws the server's list before the retry
  {
    const at = queue.indexOf('        const conf = confirmedTodo();'), i0 = queue.lastIndexOf('    const run = async () => {', at);
    if (at < 0 || i0 < 0) throw new Error('marker: the to-do write');
    const body = queue.slice(i0, queue.indexOf('    const p = Q.tchain.then', at));
    const log = [];
    const Q = { tpend: [], todo: { v: 'page' }, wseq: 0 };
    let n = 0, release;
    const api = async () => {
      n++;
      if (n === 1) { const e = Object.assign(new Error('stale'), { status: 409, body: { version: 'v2', items: [{ id: 'a', status: 'done' }] } }); throw e; }
      log.push('retry-sent'); await new Promise(r => { release = r; }); return { ok: true };
    };
    const run = new Function('Q', 'api', 'confirmedTodo', 'build', 'dropPending', 'mergeDelta', 'setConfirmed', 'layPending', 'badge', 'render', 'toast', 'load', 'pend', 'setTimeout',
      body + '\nreturn run;')(Q, api, () => ({ version: 'v1' }), () => ({ op: 'toggle', id: 'a', done: true }), () => {}, () => ({ v: 'after' }),
      t => { log.push('confirmed:' + (t.items ? t.items[0].status : '?')); }, () => {}, () => {}, () => log.push('render'), () => {}, () => {}, null, () => {});
    const p = run();
    for (let i = 0; i < 20 && !release; i++) await tick();
    out.m4 = log.slice();
    if (release) release();
    await p;
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.log(JSON.stringify({ error: String(e && e.stack || e) })); });
"""

checks = []


def ok(name, cond, extra=""):
    checks.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(extra)[:500]))


def main():
    r = subprocess.run(["node", "-e", JS, str(ROOT)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    try:
        o = json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception:
        ok("the Node run answered", False, (r.stdout + r.stderr)[-800:])
        return 1
    if "error" in o:
        ok("the Node run finished", False, o["error"])
        return 1
    m2 = o["m2_lost"]
    ok("M2 a render the restarted box does not know (404) is dropped WITH a toast that says it was lost, and the renders are read again",
       m2["job"] is None and any("render was lost" in t[0] and t[1] for t in m2["toasts"]) and m2["loadR"] >= 1, m2)
    b = o["m2_blip"]
    ok("M2b a blip (503) is asked again: the render ends done, with no 'lost' toast",
       b["job"] and b["job"]["status"] == "done" and not any("lost" in t[0].lower() for t in b["toasts"]) and b["calls"] == 3, b)
    ok("M3 while the box still starts (503) the Social error page reads the store again by itself (12 s); another error does not",
       o["m3_starting"]["timers"] == [12000] and o["m3_starting"]["loads"] == [True] and o["m3_other"]["timers"] == [], (o["m3_starting"], o["m3_other"]))
    m4 = o["m4"]
    ok("M4 a to-do write the phone beat (409) draws the server's list (done) at once, before the retry goes out",
       "render" in m4 and "confirmed:done" in m4 and m4.index("render") < m4.index("retry-sent") if "retry-sent" in m4 else False, m4)
    # ---- M5: a map whose label moves were saved but whose place in the page is gone says it was saved
    sys.path.insert(0, str(ROOT / "tools"))
    import map_editor as me                              # noqa: E402  (its Flask app through the test client; nothing written)
    saved = {}
    me._write_cfg = lambda path, cfg: saved.update(path=str(path))
    me._wrong_kind = lambda slug, cfg, kind: None
    me.has_base = lambda slug: True
    me.city_page_for = lambda slug, page=None: "armenia/field-notes.html"
    def boom(*a, **k):
        raise SystemExit("embed aborted: pre-anchor not found in armenia/field-notes.html  <p>old text")
    me.city_render = boom
    j = me.app.test_client().post("/api/city/zz-test", json={"config": {"kind": "city"}, "page": None}).get_json()
    ok("M5 a map whose page lost its place: the answer says the label moves are saved (saved: true) and why it is not on the page",
       j and j.get("ok") is False and j.get("saved") is True and j["log"].startswith("The label moves are saved") and "field-notes.html" in j["log"]
       and saved.get("path", "").endswith("zz-test.json"), j)
    src = (ROOT / "tools" / "map_editor.py").read_text(encoding="utf-8")
    ok("M5b the map editor shows that answer as it is, not as 'embed error'", "(d.saved ? d.log : ('embed error: '+d.log))" in src)
    n = sum(1 for c in checks if c[1])
    print(f"\n{n}/{len(checks)} checks passed")
    return 0 if n == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())

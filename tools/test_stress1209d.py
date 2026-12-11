"""Stress D 2026-12-09 (get apps .tmp/cloud_editor_v2/stress_1209_D/REPORT.md) and the sign-in run A of the same day: the fixes
in social.js, queue.js, review.js, launch.js, editor.html and the map editor, run as they ship. Each check cuts the function out
of the file (found by its first line or a line of its code, never a comment's wording) and runs it in Node with stand-ins (no
browser, no server), so undoing a fix turns it red.

  M2  Social: a render the restarted box no longer knows (404 on its job) says so, instead of vanishing without a word; a blip
      (503) is asked again and the render is not dropped; M2c after 40 blips in a row it gives up ALOUD (a toast, the renders
      read again), it does not ask forever
  M3  Social: "The photo tools are starting ... Trying again." while the box still starts (503) is read again by itself
  M4  Queue: a to-do write refused because the phone wrote first (409) draws the server's list at once, before the retry
  M5  the map editor: a map whose page lost its place says the label moves are saved (saved: true), and shows it as it is

  Stress 2026-12-10 B (get apps .tmp/cloud_editor_v2/stress_1210/B/REPORT.md, m1): the 1be523a0 sign-out words and the
  decision retry, each of which could be undone with every suite green:
  W1  the Articles panel's list         W2  opening an article from it      W3  a server file read with no sha (no "Reload")
  W4  a server folder lookup (401)      W5  the toolbar's image button      W6  a photo dropped on the page
  W7  the Launch tab's first load       W8  the map frame's Save            W9  Queue's and Social's error page
  D1  a review decision that failed is kept and sent again by a 30 s timer; D2 a 5xx is an outage (kept), a 4xx is final;
  D3  a save that went through sends the kept decisions; D4 a decision changed from the popover goes through sendDecisions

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
const rd = f => fs.readFileSync(root + '/' + f, 'utf8').replace(/\r\n/g, '\n');
const social = rd('social.js'), queue = rd('queue.js'), editor = rd('editor.html'), launch = rd('launch.js'), review = rd('review.js');
const mapPage = fs.readFileSync(0, 'utf8').replace(/\r\n/g, '\n');          // tools/map_editor.py's PAGE, from the Python side
const cut = (src, a, b) => { const i = src.indexOf(a), j = src.indexOf(b, i + 1); if (i < 0 || j < 0) throw new Error('marker: ' + (i < 0 ? a : b)); return src.slice(i, j); };
// a function from its first line to the closing brace at the same indent
const fnAt = (src, head) => {
  const i = src.indexOf(head); if (i < 0) throw new Error('marker: ' + head);
  const ind = head.match(/^ */)[0], j = src.indexOf('\n' + ind + '}\n', i);
  if (j < 0) throw new Error('no end for: ' + head);
  return src.slice(i, j + ind.length + 2);
};
// the function's free names: given ones from `given`, real globals as they are, anything else a spy that counts its calls
function load(src, name, given) {
  const calls = {};
  const spy = k => (...a) => { (calls[k] = calls[k] || []).push(a); return Promise.resolve(); };
  const made = {};
  const scope = new Proxy(given, {
    has: (t, k) => typeof k === 'string' && (k in t || !(k in globalThis)),
    get: (t, k) => (k === Symbol.unscopables ? undefined : k in t ? t[k] : (made[k] = made[k] || spy(k))),
    set: (t, k, v) => { t[k] = v; return true; },
  });
  const fn = new Function('scope', 'with (scope) {\n' + src + '\nreturn ' + name + ';\n}')(scope);
  return { fn, calls };
}
const out = {};
const tick = () => new Promise(r => setImmediate(r));
const ticks = async n => { for (let i = 0; i < n; i++) await tick(); };
const noTimer = () => 0;
const elStub = () => ({ style: {}, value: '', hidden: false, innerHTML: '', focus() {}, classList: { add() {}, remove() {}, toggle() {} } });
const jsonRes = (status, body) => ({ status, ok: status >= 200 && status < 300, headers: { get: k => (/content-type/i.test(k) ? 'application/json' : null) }, json: async () => body });
const run = async (name, f) => { try { out[name] = await f(); } catch (e) { out[name] = { error: String(e && e.stack || e).slice(0, 400) }; } };
(async () => {
  // ---- M2: pollJob (to the next function's first line)
  const pj = cut(social, '  function pollJob() {', '  async function loadPost() {');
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
  await run('m2_lost', async () => {
    const t = mk([err(404)]);
    t.f();
    for (let i = 0; i < 5 && t.st.timers.length; i++) { const fn = t.st.timers.shift(); await fn(); await tick(); }
    return { job: t.S.job, toasts: t.st.toasts, loadR: t.st.loadR };
  });
  await run('m2_blip', async () => {
    const t = mk([err(503), err(503), { job: { id: 'j1', status: 'done', kind: 'free' } }]);
    t.f();
    for (let i = 0; i < 10 && t.st.timers.length; i++) { const fn = t.st.timers.shift(); await fn(); await tick(); }
    return { job: t.S.job, toasts: t.st.toasts, calls: t.calls() };
  });
  // M2c (stress 2026-12-10 B m7): 40 blips in a row and it gives up aloud; without the cap it asked for ever, saying nothing
  await run('m2_cap', async () => {
    const t = mk(Array.from({ length: 60 }, () => err(503)));
    t.f();
    for (let i = 0; i < 60 && t.st.timers.length; i++) { const fn = t.st.timers.shift(); await fn(); await tick(); }
    return { job: t.S.job, toasts: t.st.toasts, loadR: t.st.loadR, calls: t.calls(), pending: t.st.timers.length };
  });
  // ---- M3 (stress 2026-12-10 B m7: render() itself, found by its first line, not a comment): the retry while the box starts
  const socialRender = fnAt(social, '  function render() {');
  const runSocial = (S, signedOut) => {
    const timers = [], loads = [], r = elStub();
    S.root = r;
    const { fn } = load(socialRender, 'render', { S, root: () => r, window: { __signedOutActive: !!signedOut }, esc: s => String(s),
      setTimeout: (f, ms) => { timers.push(ms); f(); return 1; }, clearTimeout: () => {}, $: () => ({ hidden: false }), load: q => loads.push(q) });
    fn();
    return { timers, loads, html: r.innerHTML };
  };
  await run('m3_starting', async () => runSocial({ state: 'error', countries: [], errStatus: 503, error: 'The photo tools are starting' }));
  await run('m3_other', async () => runSocial({ state: 'error', countries: [], errStatus: 500, error: 'boom' }));
  // ---- M4: the queue's 409 draws the server's list before the retry
  await run('m4', async () => {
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
    const runW = new Function('Q', 'api', 'confirmedTodo', 'build', 'dropPending', 'mergeDelta', 'setConfirmed', 'layPending', 'badge', 'render', 'toast', 'load', 'pend', 'setTimeout',
      body + '\nreturn run;')(Q, api, () => ({ version: 'v1' }), () => ({ op: 'toggle', id: 'a', done: true }), () => {}, () => ({ v: 'after' }),
      t => { log.push('confirmed:' + (t.items ? t.items[0].status : '?')); }, () => {}, () => {}, () => log.push('render'), () => {}, () => {}, null, () => {});
    const p = runW();
    for (let i = 0; i < 20 && !release; i++) await tick();
    const seen = log.slice();
    if (release) release();
    await p;
    return seen;
  });

  // ---- W1-W9 (stress 2026-12-10 B m1): signed out, each place says so instead of blaming the photo server
  const failFetch = async () => { throw new TypeError('Failed to fetch'); };
  for (const so of [true, false]) {
    const k = so ? 'out' : 'in';
    await run('w1_' + k, async () => {
      const AP = { rows: [], justOpened: {} };
      const { fn } = load(fnAt(editor, '  async function openArticles() {'), 'openArticles', { AP, API: 'http://x', fetch: failFetch,
        window: { __signedOutActive: so }, document: { getElementById: () => elStub() }, apEl: () => elStub(), apRender: () => {}, setTimeout: noTimer });
      await fn();
      return AP.error;
    });
    await run('w2_' + k, async () => {
      const alerts = [];
      const fh = { getDirectoryHandle: failFetch, getFileHandle: failFetch };
      const { fn } = load(fnAt(editor, '  async function apOpen(rel) {'), 'apOpen', { AP: { rows: [], justOpened: {} }, apEnsureRoot: async () => true,
        folderHandle: fh, alert: m => alerts.push(m), window: { __signedOutActive: so }, saveBeforeSwitch: async () => true, setTimeout: noTimer });
      await fn('Drafts/Upcoming/a/b.html');
      return alerts;
    });
    await run('w5_' + k, async () => {
      const alerts = [];
      const { fn } = load(fnAt(editor, '  async function insertImage() {'), 'insertImage', { API: 'http://x', fetch: failFetch, alert: m => alerts.push(m),
        window: { __signedOutActive: so, showOpenFilePicker: async () => [{ getFile: async () => ({ name: 'a.jpg' }) }] } });
      await fn();
      return alerts;
    });
    await run('w6_' + k, async () => {
      const alerts = [];
      const { fn } = load(fnAt(editor, '  async function uploadDroppedFile(file, drop) {'), 'uploadDroppedFile', { API: 'http://x', fetch: failFetch,
        alert: m => alerts.push(m), window: { __signedOutActive: so } });
      await fn({ name: 'a.jpg' }, { el: null });
      return alerts;
    });
    await run('w7_' + k, async () => {
      const r = elStub();
      const { fn } = load(fnAt(launch, '  async function show() {'), 'show', { root: () => r, L: { defs: null, showSeq: 0, countries: [] },
        api: async () => { throw Object.assign(new Error('HTTP 401'), { status: 401 }); }, window: { __signedOutActive: so }, setTimeout: noTimer,
        document: { getElementById: () => null } });
      await fn();
      return r.innerHTML;
    });
    await run('w8_' + k, async () => {
      const src = cut(mapPage, 'const failed=(why)=>{', 'const settled=');
      const st = { textContent: 'saving' }, btn = { disabled: true }, w = { parent: { __signedOutActive: so } };
      const failed = new Function('mine', 'statusEl', 'saveBtn', 'window', src + '\nreturn failed;')(() => true, st, btn, w);
      failed('could not save (server?): press Save again');
      const a = st.textContent;
      failed('not saved: the config is not valid');
      return [a, st.textContent, btn.disabled];
    });
    await run('w9_' + k, async () => {
      const res = {};
      for (const state of ['down', 'error']) {
        const r = elStub();
        const { fn } = load(fnAt(queue, '  function render() {'), 'render', { Q: { state, queue: null, root: r, error: 'HTTP 401' }, root: () => r,
          window: { __signedOutActive: so }, esc: s => String(s), setTimeout: noTimer, clearTimeout: () => {}, $: () => null, Date });
        fn();
        res['queue_' + state] = r.innerHTML;
        res['social_' + state] = runSocial({ state, countries: [], errStatus: 401, error: 'HTTP 401' }, so).html;
      }
      return res;
    });
  }
  // W3: a server read that answers without the file's sha (Access's sign-in page) says to sign in, never "Reload the page"
  await run('w3', async () => {
    let told = 0;
    const { fn } = load(fnAt(editor, '  function serverFileHandle(rel) {'), 'serverFileHandle', {
      window: { __SUITE_API: 'http://x', __signedOut() { told++; } }, fetch: async () => ({ status: 200, ok: true, headers: { get: () => null } }) });
    try { await fn('Drafts/Upcoming/a/b.html').getFile(); return { threw: false }; } catch (e) { return { msg: e.message, told }; }
  });
  // W4: a folder lookup refused (401, or any failure while signed out) is a sign-out, not "the photo server is not answering"
  await run('w4', async () => {
    const res = {};
    for (const [name, status, so] of [['r401', 401, false], ['r503_out', 503, true], ['r503_in', 503, false]]) {
      const { fn } = load(fnAt(editor, '  function serverDirHandle(rel) {'), 'serverDirHandle', {
        window: { __SUITE_API: 'http://x', __signedOutActive: so }, fetch: async () => ({ status, ok: false, json: async () => ({}) }) });
      try { await fn('').getFileHandle('a.html'); res[name] = 'no error'; } catch (e) { res[name] = e.message; }
    }
    return res;
  });

  // ---- D1-D4 (stress 2026-12-10 B m1): the decision retry of 1be523a0 (A-m6)
  const decBlock = cut(review, '  const decFails = {};', '  function syncFromDom() {');
  const decLoad = answers => {
    const timers = [], toasts = [], posts = [];
    let n = 0;
    const fetch = async (u, o) => { posts.push([u, o && o.body]); const a = answers[Math.min(n++, answers.length - 1)]; if (a instanceof Error) throw a; return a; };
    const { fn } = load(decBlock, '{ sendDecisions, retryDecisions, decFails }', { API: 'http://x', window: {}, fetch, toast: (m) => toasts.push(m),
      setTimeout: (f, ms) => { timers.push([f, ms]); return timers.length; }, clearTimeout: () => {}, state: { st: {}, last: {} }, renderAll: () => {} });
    return Object.assign(fn, { timers, toasts, posts });
  };
  await run('d1', async () => {
    const t = decLoad([new TypeError('Failed to fetch'), jsonRes(200, { ok: true })]);
    await t.sendDecisions('r1', { c1: false });
    const kept = JSON.parse(JSON.stringify(t.decFails));
    const ms = t.timers.map(x => x[1]);
    const thirty = t.timers.find(x => x[1] === 30000);
    if (thirty) { thirty[0](); await ticks(5); }
    return { kept, ms, posts: t.posts.map(p => [p[0], p[1]]), left: JSON.parse(JSON.stringify(t.decFails)) };
  });
  await run('d2', async () => {
    const a = decLoad([jsonRes(500, { error: 'boom' })]);
    const r500 = await a.sendDecisions('r1', { c1: false });
    const b = decLoad([jsonRes(400, { error: 'that round is gone' })]);
    const r400 = await b.sendDecisions('r1', { c1: false });
    return { r500, kept500: JSON.parse(JSON.stringify(a.decFails)), r400, kept400: JSON.parse(JSON.stringify(b.decFails)), toast400: b.toasts };
  });
  await run('d3', async () => {
    const res = {};
    for (const [name, df] of [['kept', { r1: { c1: false } }], ['none', {}]]) {
      let retried = 0;
      const { fn } = load(fnAt(review, '  async function onSaved() {'), 'onSaved', { decFails: df, retryDecisions: () => { retried++; },
        recaptureAnchors: () => {}, snapshotDisk: async () => {}, $: () => null, state: { rel: '', slug: null, st: {} }, fetch: failFetch });
      await fn();
      res[name] = retried;
    }
    return res;
  });
  await run('d4', async () => {
    const sent = [], fetched = [];
    const e = { innerHTML: 'one FIND two', querySelectorAll: () => [], normalize() {} };
    const { fn } = load(fnAt(review, '  function redecide(x, accept) {'), 'redecide', { ed: () => e, locate: () => 'FIND', H: () => null, window: {},
      plain: s => s, sendDecisions: (...a) => { sent.push(a); return Promise.resolve(true); },
      fetch: (...a) => { fetched.push(a[0]); return Promise.resolve({ json: async () => ({}) }); } });
    fn({ round: 'r1', id: 'c1', n: 1, find: 'FIND', replace: 'REPL', accepted: true }, false);
    await ticks(3);
    return { sent, fetched, html: e.innerHTML };
  });
  console.log(JSON.stringify(out));
})().catch(e => { console.log(JSON.stringify({ error: String(e && e.stack || e) })); });
"""

checks = []


def ok(name, cond, extra=""):
    checks.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(extra)[:500]))


def has(v, *words):
    s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
    return all(w in s for w in words)


def main():
    sys.path.insert(0, str(ROOT / "tools"))
    import map_editor as me                              # noqa: E402  (its Flask app through the test client; nothing written)
    r = subprocess.run(["node", "-e", JS, str(ROOT)], input=me.PAGE, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    try:
        o = json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception:
        ok("the Node run answered", False, (r.stdout + r.stderr)[-800:])
        return 1
    if "error" in o:
        ok("the Node run finished", False, o["error"])
        return 1
    bad = lambda v: isinstance(v, dict) and "error" in v and len(v) == 1   # noqa: E731  (a part whose code was not found)
    m2 = o["m2_lost"]
    ok("M2 a render the restarted box does not know (404) is dropped WITH a toast that says it was lost, and the renders are read again",
       not bad(m2) and m2["job"] is None and any("render was lost" in t[0] and t[1] for t in m2["toasts"]) and m2["loadR"] >= 1, m2)
    b = o["m2_blip"]
    ok("M2b a blip (503) is asked again: the render ends done, with no 'lost' toast",
       not bad(b) and b["job"] and b["job"]["status"] == "done" and not any("lost" in t[0].lower() for t in b["toasts"]) and b["calls"] == 3, b)
    c = o["m2_cap"]
    ok("M2c 40 blips in a row: it gives up aloud (a toast that says it lost track, the renders read again), asking no more",
       not bad(c) and c["job"] is None and c["calls"] == 40 and c["pending"] == 0 and any("Lost track of the render" in t[0] and t[1] for t in c["toasts"])
       and c["loadR"] >= 1, c)
    s3, s3o = o["m3_starting"], o["m3_other"]
    ok("M3 while the box still starts (503) the Social error page reads the store again by itself (12 s); another error does not",
       not bad(s3) and not bad(s3o) and s3["timers"] == [12000] and s3["loads"] == [True] and s3o["timers"] == [], (s3, s3o))
    m4 = o["m4"]
    ok("M4 a to-do write the phone beat (409) draws the server's list (done) at once, before the retry goes out",
       not bad(m4) and "retry-sent" in m4 and "render" in m4 and "confirmed:done" in m4 and m4.index("render") < m4.index("retry-sent"), m4)

    exp = "sign-in has expired"
    ok("W1 the Articles panel signed out says the sign-in expired; signed in, the photo server",
       has(o["w1_out"], exp) and not has(o["w1_out"], "photo server") and has(o["w1_in"], "photo server is not answering"), (o["w1_out"], o["w1_in"]))
    ok("W2 opening an article signed out says the sign-in expired and the open one is unchanged; signed in, the error itself",
       has(o["w2_out"], exp, "unchanged") and has(o["w2_in"], "Failed to fetch") and not has(o["w2_in"], exp), (o["w2_out"], o["w2_in"]))
    w3 = o["w3"]
    ok("W3 a server read with no sha (a sign-in page) calls the banner and says to sign in with the button, never 'Reload the page'",
       not bad(w3) and w3.get("told") == 1 and has(w3.get("msg", ""), exp, "Sign in again") and "Reload" not in w3.get("msg", ""), w3)
    w4 = o["w4"]
    ok("W4 a folder lookup refused (401, or failing while signed out) is a sign-out; failing signed in is the photo server",
       not bad(w4) and w4["r401"] == "the sign-in has expired" and w4["r503_out"] == "the sign-in has expired" and "photo server is not answering (503)" in w4["r503_in"], w4)
    ok("W5 the toolbar's image button signed out says the sign-in expired; signed in, the photo server",
       has(o["w5_out"], exp) and has(o["w5_in"], "photo server isn't answering") and not has(o["w5_in"], exp), (o["w5_out"], o["w5_in"]))
    ok("W6 a photo dropped on the page signed out says the sign-in expired; signed in, the photo server",
       has(o["w6_out"], exp) and has(o["w6_in"], "photo server isn't answering") and not has(o["w6_in"], exp), (o["w6_out"], o["w6_in"]))
    ok("W7 the Launch tab's first load signed out says the sign-in expired, not the photo server; signed in, the photo server",
       has(o["w7_out"], "Your " + exp) and not has(o["w7_out"], "photo server") and has(o["w7_in"], "photo server"), (o["w7_out"], o["w7_in"]))
    w8o, w8i = o["w8_out"], o["w8_in"]
    ok("W8 the map frame's Save refused while signed out (a '(server?)' failure) says the sign-in expired; other reasons and a signed-in failure keep their words",
       not bad(w8o) and not bad(w8i) and exp in w8o[0] and w8o[1] == "not saved: the config is not valid" and w8o[2] is False
       and w8i[0] == "could not save (server?): press Save again", (w8o, w8i))
    w9o, w9i = o["w9_out"], o["w9_in"]
    ok("W9 Queue's and Social's error pages signed out (down or 401) say the sign-in expired; signed in, the photo server or the error",
       not bad(w9o) and not bad(w9i) and all(has(w9o[k], "Your " + exp) and "HTTP 401" not in w9o[k] and "photo server" not in w9o[k] for k in w9o)
       and has(w9i["queue_down"], "photo server") and has(w9i["social_down"], "photo server")
       and has(w9i["queue_error"], "HTTP 401") and has(w9i["social_error"], "HTTP 401") and not any(exp in v for v in w9i.values()), (w9o, w9i))

    d1 = o["d1"]
    ok("D1 a review decision that failed (no answer) is kept, a 30 s timer sends it again, and once in it is off the list",
       not bad(d1) and d1["kept"] == {"r1": {"c1": False}} and 30000 in d1["ms"] and len(d1["posts"]) == 2
       and d1["posts"][1][0].endswith("/review/r1/decisions") and json.loads(d1["posts"][1][1]) == {"c1": False} and d1["left"] == {}, d1)
    d2 = o["d2"]
    ok("D2 a 5xx answer is an outage (the decision is kept for the retry); a 4xx is the server's final no (not kept, said)",
       not bad(d2) and d2["r500"] is False and d2["kept500"] == {"r1": {"c1": False}} and d2["r400"] is False and d2["kept400"] == {}
       and any("not saved" in t for t in d2["toast400"]), d2)
    d3 = o["d3"]
    ok("D3 a save that went through sends the kept decisions again (and only when some are kept)", not bad(d3) and d3 == {"kept": 1, "none": 0}, d3)
    d4 = o["d4"]
    ok("D4 a decision changed from the popover goes through sendDecisions (kept and retried if it fails), not a bare fetch",
       not bad(d4) and d4["sent"] == [["r1", {"c1": False}]] and d4["fetched"] == [] and d4["html"] == "one FIND two", d4)

    # ---- M5: a map whose label moves were saved but whose place in the page is gone says it was saved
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

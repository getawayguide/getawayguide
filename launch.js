/* The Launch tab: the prelaunch checklist (Kevin, 2026-09-30).

   "a prelaunch checklist tab ... should list out all the checks claude does before launch ... it
   will show all the claude checks and the checks that I should do ... There should also be buttons
   taking me to the right tool to clean these up." Then: "how about I choose country and there is
   an overall country sub tab and identical sub tab for each article".

   So: choose a country. Claude's checks run once over every page of it (they launch together,
   which is what the cross-link and not-launching checks need), and each article's sub-tab shows the
   findings on that page; the Overview adds the country-wide checks and a table of every page.
   Kevin's checks are ticked per article, each showing what the page says today.
   The checks live in tools/prelaunch.py on the photo server. */
(function () {
  'use strict';
  // the photo server. A test page sets window.LAUNCH_API before this script loads, so a spare server on another port
  // can be driven without touching the live one (stress test 2026-11-15)
  const API = window.LAUNCH_API || 'http://127.0.0.1:5003';
  const $ = (s, r) => (r || document).querySelector(s);
  const esc = x => String(x == null ? '' : x).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const store = {
    get(k) { try { return localStorage.getItem('launch:' + k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem('launch:' + k, v); } catch (e) {} }
  };
  const L = { defs: null, countries: [], country: null, tab: 'overview', results: {}, finished: null, job: null,
              current: null, rerun: null, kevin: { hints: {}, ticks: {} }, open: {}, sel: {}, busy: {},
              plan: 'keep', retire: null,
              loadSeq: 0, showSeq: 0, loading: { runs: false, hints: false }, starting: false, ranRels: null, detail: null,
              started: 0, pendingRerun: null, tickChain: {}, touched: {} };

  // ------------------------------------------------------------------ look
  const css = document.createElement('style');
  css.textContent = `
  #app-launch{--ln-bg:#F7F7F3;--ln-card:#fff;--ln-ink:#1C2821;--ln-mute:#6b7670;--ln-faint:#98a29c;--ln-line:#E7E6DF;
    --ln-green:#2D6B50;--ln-green-bg:#E8F1EC;--ln-amber:#9A6F12;--ln-amber-bg:#F7EFD9;--ln-red:#B0442F;--ln-red-bg:#F8E7E2;
    position:fixed;inset:0;z-index:80;display:grid;grid-template-rows:56px 1fr;grid-template-columns:minmax(0,1fr);background:var(--ln-bg);
    font-family:'Hanken Grotesk',sans-serif;color:var(--ln-ink)}
  #app-launch[hidden]{display:none!important}
  #app-launch>header{height:56px;padding:0 20px;background:#1C2821;color:#fff;display:flex;align-items:center;gap:18px;box-sizing:border-box;overflow:hidden}
  #app-launch>header .suite-mark{margin:0 6px 0 0}
  #launch-root{overflow-y:auto;overflow-x:hidden;min-height:0}
  .ln-wrap{max-width:1320px;margin:0 auto;padding:22px 28px 60px}
  .ln-top{display:flex;align-items:flex-end;gap:20px;flex-wrap:wrap}
  .ln-eyebrow{display:block;font-size:.6rem;font-weight:600;letter-spacing:.16em;text-transform:uppercase;color:var(--ln-mute);margin-bottom:4px}
  /* the country picker is the Covers tool's flagged dropdown (2026-10-14); the native select stays for its value */
  .ln-country{position:absolute;opacity:0;pointer-events:none;width:1px;height:1px}
  .ln-fsel{position:relative;width:280px;margin-top:2px}
  .ln-fsel-btn{width:100%;display:flex;align-items:center;gap:9px;height:34px;padding:0 10px;border:1px solid rgba(28,40,33,.16);border-radius:6px;background:#fff;
    color:var(--ln-ink);font-family:'Hanken Grotesk',sans-serif;font-size:13px;font-weight:400;letter-spacing:0;text-transform:none;cursor:pointer;text-align:left}
  .ln-fsel-btn:hover{border-color:rgba(28,40,33,.32)}
  .ln-fsel.open .ln-fsel-btn{border-color:var(--ln-green);box-shadow:0 0 0 3px rgba(45,107,80,.14)}
  .ln-fsel-t{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .ln-fsel-chev{width:6px;height:6px;border-right:1.5px solid #1C2821;border-bottom:1.5px solid #1C2821;transform:rotate(45deg) translateY(-2px);flex:none}
  .ln-fsel-list{position:absolute;left:0;right:0;top:calc(100% + 4px);z-index:60;background:#fff;border:1px solid rgba(28,40,33,.14);border-radius:8px;
    box-shadow:0 12px 32px rgba(28,40,33,.16);padding:5px;max-height:60vh;overflow:auto}
  .ln-fsel-g{font-family:'Hanken Grotesk',sans-serif;font-size:.56rem;font-weight:600;letter-spacing:.14em;text-transform:uppercase;color:#8a948e;padding:7px 9px 3px}
  .ln-fsel-o{display:flex;align-items:center;gap:9px;padding:7px 9px;border-radius:5px;font-family:'Hanken Grotesk',sans-serif;font-size:13px;color:#1C2821;cursor:pointer}
  .ln-fsel-o:hover{background:#F3F6F4}
  .ln-fsel-o.on{background:rgba(45,107,80,.09);color:var(--ln-green);font-weight:600}
  .ln-cfl{width:18px;height:13px;border-radius:2px;object-fit:cover;flex:none;display:inline-block}
  .ln-cfl.none{background:#E8E7E1}
  .ln-country-x{font-family:'Newsreader',Georgia,serif;font-size:1.9rem;font-weight:400;color:var(--ln-ink);background:transparent;border:0;
    padding:0 26px 0 0;margin:0;cursor:pointer;appearance:none;-webkit-appearance:none;line-height:1.15;
    background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='%231C2821' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E");
    background-repeat:no-repeat;background-position:right 2px center}
  .ln-country:focus-visible{outline:2px solid var(--ln-green);outline-offset:4px;border-radius:4px}
  .ln-spacer{flex:1}
  .ln-when{font-size:.72rem;color:var(--ln-mute);font-variant-numeric:tabular-nums}
  .ln-btn{font:600 .62rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.1em;text-transform:uppercase;cursor:pointer;border-radius:999px;
    padding:.62rem 1rem;border:1px solid var(--ln-line);background:var(--ln-card);color:var(--ln-ink);white-space:nowrap}
  .ln-btn:hover{border-color:var(--ln-green);color:var(--ln-green)}
  .ln-btn:focus-visible{outline:2px solid var(--ln-green);outline-offset:2px}
  .ln-btn.primary{background:var(--ln-green);border-color:var(--ln-green);color:#fff}
  .ln-btn.primary:hover{background:#24573F;color:#fff}
  .ln-btn[disabled]{opacity:.55;cursor:default}
  .ln-btn.sm{padding:.45rem .7rem;font-size:.56rem}
  /* the editor sidebar's tabs (editor.html .side-tabs): icon + label on a white bar, the open one a soft green tab with a rule */
  .ln-tabs{position:relative;margin:18px 0 22px;padding:8px 8px 0;background:#fff;border:1px solid var(--ln-line);border-bottom-color:rgba(28,40,33,.14);
    border-radius:12px 12px 0 0}
  /* one row that scrolls sideways; the bar itself shows no scroll bar, the arrows move it */
  .ln-tabstrip{display:flex;gap:2px;overflow-x:auto;overflow-y:hidden;scrollbar-width:none;overscroll-behavior-x:contain}
  .ln-tabstrip::-webkit-scrollbar{display:none}
  .ln-tabarrow{position:absolute;top:8px;bottom:0;width:44px;display:flex;align-items:center;border:0;padding:0;cursor:pointer;color:#4f5c54;z-index:2}
  .ln-tabarrow[hidden]{display:none}
  .ln-tabarrow.l{left:0;justify-content:flex-start;padding-left:8px;border-radius:12px 0 0 0;background:linear-gradient(to right,#fff 55%,rgba(255,255,255,0))}
  .ln-tabarrow.r{right:0;justify-content:flex-end;padding-right:8px;border-radius:0 12px 0 0;background:linear-gradient(to left,#fff 55%,rgba(255,255,255,0))}
  .ln-tabarrow span{width:26px;height:26px;border-radius:50%;display:grid;place-items:center;background:#fff;border:1px solid var(--ln-line);box-shadow:0 1px 4px rgba(28,40,33,.12)}
  .ln-tabarrow:hover span{color:var(--ln-green);border-color:var(--ln-green)}
  .ln-tabarrow:focus-visible span{outline:2px solid var(--ln-green);outline-offset:2px}
  .ln-tabarrow svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round}
  .ln-tab{display:inline-flex;align-items:center;gap:6px;flex:none;font:500 12.5px/1 'Hanken Grotesk',sans-serif;color:#4f5c54;cursor:pointer;
    background:none;border:0;border-bottom:2px solid transparent;border-radius:8px 8px 0 0;padding:9px 12px 10px;white-space:nowrap;
    transition:background .15s,color .15s}
  .ln-tab .ti{width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round;flex:none}
  .ln-tab:hover{background:#F4F6F4;color:var(--ln-ink)}
  .ln-tab.on{background:#EEF3EF;color:var(--ln-green);border-bottom-color:var(--ln-green)}
  .ln-tab:focus-visible{outline:2px solid var(--ln-green);outline-offset:-2px}
  .ln-tab .n{font:600 9.5px/1 'Hanken Grotesk',sans-serif;border-radius:999px;padding:2px 5px;font-variant-numeric:tabular-nums}
  .ln-tab .n.fail{background:var(--ln-red-bg);color:var(--ln-red)} .ln-tab .n.warn{background:var(--ln-amber-bg);color:var(--ln-amber)}
  .ln-tab .n.pass{background:var(--ln-green-bg);color:var(--ln-green)}
  .ln-tab .sep{width:1px;height:18px;background:var(--ln-line);margin:8px 4px 0;flex:none}
  .ln-head{display:flex;align-items:baseline;gap:14px;flex-wrap:wrap;margin:0 0 18px}
  .ln-head h1{font-family:'Newsreader',Georgia,serif;font-weight:400;font-size:1.35rem;margin:0;text-wrap:balance}
  .ln-pill{font:600 .56rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.12em;text-transform:uppercase;padding:.32rem .55rem;border-radius:999px;background:#EFEFE9;color:var(--ln-mute)}
  .ln-pill.live{background:var(--ln-green-bg);color:var(--ln-green)}
  .ln-pill.retire{background:var(--ln-amber-bg);color:var(--ln-amber)}
  .ln-plan .ln-k{border-top:0}
  .ln-plan-body{padding:0 14px 14px 48px;font-size:.78rem;line-height:1.55;color:var(--ln-ink)}
  .ln-plan-body ol{margin:.4rem 0 .6rem;padding-left:1.1rem}
  .ln-plan-body li{margin:.2rem 0}
  .ln-plan-body .ln-note{margin-top:.5rem}
  .ln-tab .n.retire{background:var(--ln-amber-bg);color:var(--ln-amber);font-weight:500}
  .ln-cols{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:28px;align-items:start}   /* Claude's half, yours */
  @media (max-width:980px){.ln-cols{grid-template-columns:1fr}}
  .ln-col>h2{display:flex;align-items:baseline;gap:10px;font:600 .66rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.16em;text-transform:uppercase;margin:0 0 10px;color:var(--ln-ink)}
  .ln-col>h2 span{font-weight:500;letter-spacing:.02em;text-transform:none;font-size:.74rem;color:var(--ln-mute)}
  .ln-group{font:600 .58rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.14em;text-transform:uppercase;color:var(--ln-faint);margin:18px 0 6px}
  .ln-card{background:var(--ln-card);border:1px solid var(--ln-line);border-radius:12px;overflow:hidden}
  .ln-row{display:grid;grid-template-columns:22px minmax(0,1fr) auto;gap:12px;padding:12px 14px;border-top:1px solid var(--ln-line)}
  .ln-row:first-child{border-top:0}
  .ln-ic{width:20px;height:20px;border-radius:50%;display:grid;place-items:center;font:700 .66rem/1 'Hanken Grotesk',sans-serif;margin-top:1px}
  .st-pass .ln-ic{background:var(--ln-green-bg);color:var(--ln-green)} .st-pass .ln-ic::before{content:'\\2713'}
  .st-warn .ln-ic{background:var(--ln-amber-bg);color:var(--ln-amber)} .st-warn .ln-ic::before{content:'!'}
  .st-fail .ln-ic{background:var(--ln-red-bg);color:var(--ln-red)} .st-fail .ln-ic::before{content:'\\2715'}
  .st-error .ln-ic{background:var(--ln-red-bg);color:var(--ln-red)} .st-error .ln-ic::before{content:'?'}
  .st-skip .ln-ic,.st-none .ln-ic{background:#EFEFE9;color:var(--ln-faint)} .st-skip .ln-ic::before{content:'\\2013'}
  .st-run .ln-ic{border:2px solid var(--ln-line);border-top-color:var(--ln-green);animation:ln-spin .8s linear infinite}
  @keyframes ln-spin{to{transform:rotate(360deg)}}
  @media (prefers-reduced-motion:reduce){.st-run .ln-ic{animation:none}}
  .ln-t{font-weight:600;font-size:.84rem;line-height:1.35}
  .ln-s{font-size:.78rem;color:var(--ln-mute);line-height:1.45;margin-top:2px}
  .st-fail .ln-s{color:var(--ln-red)} .st-warn .ln-s{color:var(--ln-amber)}
  .ln-why{font-size:.72rem;color:var(--ln-faint);line-height:1.45;margin-top:4px}
  .ln-tools{display:inline;margin-left:.4em}.ln-tools summary{display:inline;cursor:pointer;text-decoration:underline dotted;text-underline-offset:2px;list-style:none}
  .ln-tools summary::-webkit-details-marker{display:none}.ln-tools[open]{display:block;margin:2px 0 0;font-family:ui-monospace,Menlo,monospace;font-size:.68rem}
  .ln-tools[open] summary{font-family:'Hanken Grotesk',sans-serif;margin-right:.4em}
  .ln-acts{display:flex;gap:6px;align-items:flex-start;flex-wrap:wrap;justify-content:flex-end;max-width:260px}
  .ln-more{font:600 .6rem/1 'Hanken Grotesk',sans-serif;color:var(--ln-mute);background:none;border:0;cursor:pointer;padding:.5rem .3rem}
  .ln-more:hover{color:var(--ln-green)}
  .ln-items{grid-column:2 / 4;margin-top:4px;border-top:1px dashed var(--ln-line);padding-top:8px;display:flex;flex-direction:column;gap:6px}
  .ln-item{display:flex;gap:8px;align-items:baseline;font-size:.76rem;line-height:1.45;flex-wrap:wrap}
  .ln-item .pg{font-weight:600;font-size:.7rem;color:var(--ln-ink);background:#EFEFE9;border-radius:4px;padding:.1rem .35rem;white-space:nowrap}
  .ln-item code{font:.7rem/1.4 ui-monospace,Menlo,Consolas,monospace;color:var(--ln-mute);background:#F4F4EF;border-radius:4px;padding:.1rem .3rem;word-break:break-word}
  .ln-item .later{font-size:.7rem;color:var(--ln-faint)}
  .ln-item input{accent-color:var(--ln-green);margin:0;transform:translateY(2px)}
  .ln-item .go{font:600 .58rem/1 'Hanken Grotesk',sans-serif;color:var(--ln-green);background:none;border:0;cursor:pointer;padding:0;margin-left:auto;letter-spacing:.06em;text-transform:uppercase}
  .ln-note{font-size:.72rem;color:var(--ln-mute);margin-top:4px}
  .ln-k{display:grid;grid-template-columns:22px minmax(0,1fr) auto;gap:12px;padding:12px 14px;border-top:1px solid var(--ln-line);align-items:start}
  .ln-k:first-child{border-top:0}
  .ln-k input{width:18px;height:18px;margin:1px 0 0;accent-color:var(--ln-green);cursor:pointer}
  .ln-k input[data-auto],.ln-grid input[data-auto]{cursor:help}
  .ln-grid input{width:16px;height:16px;accent-color:var(--ln-green);cursor:pointer}
  .ln-grid{width:100%;border-collapse:collapse;font-size:.76rem}
  .ln-grid th{font:600 .54rem/1.2 'Hanken Grotesk',sans-serif;letter-spacing:.1em;text-transform:uppercase;color:var(--ln-faint);text-align:center;padding:10px 6px;border-bottom:1px solid var(--ln-line);vertical-align:bottom}
  .ln-grid th:first-child{text-align:left;padding-left:14px}
  .ln-grid td{padding:8px 6px;border-top:1px solid var(--ln-line);text-align:center}
  .ln-grid td:first-child{text-align:left;padding-left:14px;font-weight:600}
  .ln-grid tr:first-child td{border-top:0}
  .ln-grid .na{color:var(--ln-faint)}
  .ln-k.done .ln-t{color:var(--ln-mute);text-decoration:line-through;text-decoration-color:rgba(28,40,33,.3)}
  .ln-h{font-size:.76rem;line-height:1.45;margin-top:3px;color:var(--ln-ink);word-break:break-word}
  .ln-h.ok::before{content:'\\2713  ';color:var(--ln-green);font-weight:700}
  .ln-h.no{color:var(--ln-amber)}
  .ln-h img{display:block;width:120px;aspect-ratio:2/3;object-fit:cover;border-radius:4px;margin-top:6px;background:#EFEFE9}
  .ln-at{font-size:.66rem;color:var(--ln-faint);margin-top:3px}
  .ln-table{width:100%;border-collapse:collapse;font-size:.8rem}
  .ln-table th{font:600 .56rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.14em;text-transform:uppercase;color:var(--ln-faint);text-align:left;padding:10px 14px;border-bottom:1px solid var(--ln-line)}
  .ln-table td{padding:10px 14px;border-top:1px solid var(--ln-line);vertical-align:middle}
  .ln-table tr:first-child td{border-top:0}
  .ln-table tbody tr{cursor:pointer} .ln-table tbody tr:hover td{background:#FAFAF7}
  .ln-table .nm{font-weight:600} .ln-table .k{font-size:.72rem;color:var(--ln-mute)}
  .ln-counts{display:flex;gap:6px;font-variant-numeric:tabular-nums}
  .ln-counts span{font:600 .64rem/1 'Hanken Grotesk',sans-serif;border-radius:999px;padding:.25rem .45rem}
  .ln-counts .f{background:var(--ln-red-bg);color:var(--ln-red)} .ln-counts .w{background:var(--ln-amber-bg);color:var(--ln-amber)} .ln-counts .p{background:var(--ln-green-bg);color:var(--ln-green)}
  .ln-bar{height:6px;border-radius:999px;background:#EFEFE9;overflow:hidden;width:110px;display:inline-block;vertical-align:middle;margin-right:8px}
  .ln-bar i{display:block;height:100%;background:var(--ln-green)}
  .ln-ov{margin-bottom:28px;overflow-x:auto}
  .ln-counts{flex-wrap:wrap} .ln-counts span{white-space:nowrap}
  .ln-table td:last-child{white-space:nowrap}
  @media (max-width:700px){.ln-table .c-st{display:none}.ln-table th,.ln-table td{padding:10px}.ln-bar{width:40px;margin-right:6px}
    .ln-grid input,.ln-k input{width:24px;height:24px}.ln-item input{width:22px;height:22px;transform:translateY(5px)}}
  .ln-col h2.ln-h2-gap{margin-top:22px}
  .ln-btn[disabled]{cursor:default}
  .ln-empty{padding:60px 20px;text-align:center;color:var(--ln-mute);font-size:.9rem;line-height:1.6}
  .ln-toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);background:var(--ln-ink);color:#fff;font-size:.8rem;padding:.7rem 1rem;border-radius:10px;
    z-index:200;max-width:min(560px,90vw);box-shadow:0 8px 30px rgba(0,0,0,.18);white-space:pre-line}
  @media (max-width:700px){.ln-wrap{padding:16px 16px 40px}.ln-row,.ln-k{grid-template-columns:22px minmax(0,1fr)}.ln-acts{grid-column:2;justify-content:flex-start;max-width:none}.ln-items{grid-column:1 / 3}.ln-k{grid-template-columns:26px minmax(0,1fr)}}
  `;
  document.head.appendChild(css);

  // ------------------------------------------------------------------ data
  const root = () => $('#launch-root');
  const country = () => L.countries.find(c => c.country === L.country);
  const pages = () => (country() || { articles: [] }).articles;
  const rels = () => pages().map(a => a.rel);
  const art = rel => pages().find(a => a.rel === rel);
  function shortTitle(a) {
    if (!a) return '';
    if (a.kind === 'country') return 'Country page';
    if (a.kind === 'itinerary') return 'Itinerary';
    if (a.kind === 'top10') return 'Top 10';
    if (a.kind === 'field-notes') return 'Field notes';
    let t = a.title.split(/\s*[—–:]\s*|\s+-\s+/)[0].replace(/^(The Ultimate Guide to|The)\s+/i, '');
    if (!/\s(&|and)\s/.test(t) && t.split(',').length === 2) t = t.split(',')[0];
    return t;
  }
  const short = rel => art(rel) ? shortTitle(art(rel)) : rel.split('/').pop().replace(/\.html$/, '');
  async function api(path, body) {
    const r = await fetch(API + path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : { cache: 'no-store' });
    if (!r.ok && r.status !== 400) { const e = new Error('HTTP ' + r.status); e.status = r.status; throw e; }
    return r.json();
  }
  // a launch transaction's state (worker/blog_launch.mjs), polled until it is on work or put back
  async function followTxn(job) {
    const t0 = Date.now();
    while (Date.now() - t0 < 25 * 60 * 1000) {
      await new Promise(res => setTimeout(res, 2500));
      let j; try { j = await api('/api/launch/txn/' + encodeURIComponent(job)); } catch (e) { continue; }
      if (j && j.done) return { ok: !!j.landed, pages: [], log: j.landed ? 'Done on work: it goes live with your next push.' : 'Nothing changed: ' + (j.error || 'the launch was put back') + '.' };
    }
    return { ok: false, log: 'Still running in the cloud; its state shows in the jobs list.' };
  }
  function toast(msg, ms) {
    let t = $('.ln-toast'); if (!t) { t = document.createElement('div'); t.className = 'ln-toast'; t.setAttribute('role', 'status'); document.body.appendChild(t); }
    t.textContent = msg; t.hidden = false; clearTimeout(t._h); t._h = setTimeout(() => { t.hidden = true; }, ms || 4000);
  }

  // a check as one page sees it: that page's findings only
  const retiring = () => { const f = pages().find(a => a.kind === 'field-notes'); return f && L.plan === 'retire' ? f.rel : null; };
  function viewOf(id, rel) {
    const r = L.results[id];
    if (!r) return null;
    if (rel && L.ranRels && !L.ranRels.includes(rel) && !L.job) return null;   // not in that run: not checked
    const gone = retiring();
    if (!rel && gone && (r.items || []).some(i => i.page === gone)) {
      const its = r.items.filter(i => i.page !== gone);
      if (!its.length) return { status: 'pass', summary: 'Nothing on the pages that stay.', items: [], note: r.note };
      return Object.assign({}, r, { items: its });
    }
    if (!rel || ['skip', 'error'].includes(r.status)) return r;
    const items = (r.items || []).filter(i => i.page === rel);
    if (!items.length) return { status: 'pass', items: [], note: r.note,
      summary: (id === 'mentions' && r.per_page && r.per_page[rel]) || r.pass_text || ((L.defs.pass_text || {})[id]) || 'Clear on this page.' };
    if (items.every(i => i.ok)) return { status: 'pass', summary: [...new Set(items.map(i => i.detail))].join(' · '), items: [] };
    let status = r.status === 'pass' ? 'warn' : r.status;
    if (items.some(i => i.sev)) status = items.some(i => i.sev === 'high') ? 'fail' : 'warn';
    const bad = items.filter(i => !i.ok);
    const n = bad.length, uniq = [...new Set(bad.map(i => i.detail))];
    const summary = id === 'maps-search' ? `${n} map link${n === 1 ? '' : 's'} still open${n === 1 ? 's' : ''} a Google search.`
      : id === 'voice' ? items.map(i => i.detail).join(' · ')
      : `${n} here: ${uniq.slice(0, 3).join('; ')}${uniq.length > 3 ? '…' : ''}`;
    return Object.assign({}, r, { status, items, summary });
  }
  function tally(rel) {
    const t = { fail: 0, warn: 0, pass: 0, error: 0, none: 0 };
    for (const d of (L.defs ? L.defs.claude : [])) {
      if (rel && d.scope === 'country') continue;
      const v = viewOf(d.id, rel);
      if (!v) { t.none++; continue; }                 // not run for this page (a partial run ran only some)
      if (t[v.status] !== undefined) t[v.status]++;
    }
    return t;
  }
  const onlyFieldNotes = () => pages().length > 0 && pages().every(a => a.kind === 'field-notes');
  // a country whose only page is a field-notes draft launches with tools/publish_country.py: the editor's Publish dialog
  // (editor.html publishDialog: a dry run, then for real; in the cloud one launch transaction). Kevin, 2027-01-02, in the
  // cloud editor: this tab showed only "Check the page", so there was no way to launch Nicaragua's field notes from it.
  // -> the country slug, or ''
  const publishSlug = () => {
    if (!onlyFieldNotes() || typeof window.publishDialog !== 'function') return '';
    const fn = pages().find(a => a.kind === 'field-notes');
    const slug = fn && !fn.live && window.publishSlug ? window.publishSlug(fn.rel) : '';
    return slug && slug === L.country ? slug : '';
  };
  // what the header says: checking (with the step, the page and the time), loading, or the last run
  function whenText() {
    if (L.job || L.starting) {
      const sec = L.started ? Math.max(0, Math.round((Date.now() - L.started) / 1000)) : 0;
      const t = sec ? ` · ${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}` : '';
      return `Checking${L.current ? ': ' + defTitle(L.current) : '…'}${L.detail ? ' (' + L.detail + ')' : ''}${t}`;
    }
    if (L.loading.runs) return 'Loading…';
    if (L.loadFailed && !L.finished) return 'Could not load the last run';
    return L.finished ? 'Last run ' + new Date(L.finished).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : 'Not run yet';
  }
  const updateWhen = () => { const w = $('.ln-when', root()); if (w) w.textContent = whenText(); };
  // the element that had focus, so a redraw can put it back (every redraw used to drop focus to the page)
  function focusKey(el) {
    if (!el || !el.getAttribute) return null;
    for (const a of ['data-tick', 'data-tab', 'data-open', 'data-fix', 'data-sel', 'data-go', 'id']) {
      if (el.hasAttribute(a)) return { a, v: el.getAttribute(a), k: el.getAttribute('data-key') || el.getAttribute('data-rel') || '', tag: el.tagName };
    }
    return null;
  }
  function refocus(r, f) {
    if (!f) return;
    const esc_ = x => window.CSS && CSS.escape ? CSS.escape(x) : x.replace(/"/g, '\\"');
    let sel = `${f.tag.toLowerCase()}[${f.a}="${esc_(f.v)}"]`;
    if (f.k && f.a === 'data-tick') sel += `[data-key="${esc_(f.k)}"]`;
    else if (f.k && (f.a === 'data-go' || f.a === 'data-fix')) sel += `[data-rel="${esc_(f.k)}"]`;
    const el = r.querySelector(sel);
    if (el) try { el.focus({ preventScroll: true }); } catch (e) {}
  }
  const kevinDefs = scope => (L.defs ? L.defs.kevin : []).filter(k => k.scope === scope);
  // which of your checks a page has: no thumbnail on a country page or field notes, no maps check without a map
  function kevinFor(rel) {
    const a = art(rel), h = L.kevin.hints[rel] || {};
    return kevinDefs('article').filter(k => !(k.id === 'k-thumbs' && a && ['country', 'field-notes'].includes(a.kind)));
  }
  // the review check ticks itself: done exactly when the review store says it is clear
  const isDone = (rel, k) => k.auto ? !!((L.kevin.hints[rel] || {})[k.id] || {}).ok : !!(L.kevin.ticks[rel] || {})[k.id];
  // every one of your checks ticked on these pages (a retiring field notes page owes nothing)
  const allMine = rels_ => rels_.every(r => { const a = art(r); if (a && a.kind === 'field-notes' && L.plan === 'retire') return true;
                                            const d = kevinDone(r); return d.done === d.of; });
  function kevinDone(rel) {
    const defs = kevinFor(rel);
    return { done: defs.filter(k => isDone(rel, k)).length, of: defs.length };
  }

  // ------------------------------------------------------------------ render
  function render() {
    const r = root();
    if (!r) return;
    const keep = r.scrollTop;
    const focus = r.contains(document.activeElement) ? focusKey(document.activeElement) : null;
    const c = country();
    if (!c) { r.innerHTML = '<div class="ln-empty">Nothing to launch: no drafts found.</div>'; return; }
    const running = !!L.job || L.starting;
    const when = esc(whenText()), np = pages().length;
    const tabs = [['overview', 'Overview', tally(null)]].concat(pages().map(a => [a.rel, shortTitle(a), tally(a.rel), a]));
    r.innerHTML = `<div class="ln-wrap">
      <div class="ln-top">
        <div><span class="ln-eyebrow">Prelaunch checklist · ${pageCount()}</span>
          <select class="ln-country" id="ln-country" aria-label="Country">${countryOptions()}</select></div>
        <span class="ln-spacer"></span>
        <span class="ln-when" aria-live="polite">${when}</span>
        <button class="ln-btn" id="ln-preview" type="button"${pages().some(a => !a.live) ? '' : ' disabled'} title="The whole site as this launch leaves it, at desktop, tablet and phone width. Nothing goes live.">Preview site</button>
        <button class="ln-btn primary" id="ln-run"${running ? ' disabled' : ''} title="Claude’s checks always run over every page of the country: they launch together">${running ? 'Running…' : `Check ${np === 1 ? 'the page' : 'all ' + np + ' pages'}`}</button>
        ${publishSlug() ? `<button class="ln-btn" id="ln-publish" type="button" data-publish="${esc(publishSlug())}" title="Move these field notes live and wire ${esc(c.label)} into the site (tools/publish_country.py): a dry run first, then for real">Publish…</button>` : ''}
      </div>
      <div class="ln-tabs"><button class="ln-tabarrow l" type="button" aria-label="Earlier tabs" hidden><span><svg viewBox="0 0 24 24"><path d="m15 6-6 6 6 6"/></svg></span></button>
      <nav class="ln-tabstrip" role="tablist" aria-label="Pages">${tabs.map(([k, label, t, a], i) => {
        const attrs = `data-tab="${esc(k)}" role="tab" aria-selected="${L.tab === k}" aria-controls="ln-body" tabindex="${L.tab === k ? 0 : -1}"`;
        if (a && a.kind === 'field-notes' && L.plan === 'retire' && !onlyFieldNotes())
          return `<button class="ln-tab${L.tab === k ? ' on' : ''}" ${attrs}>${icon('field-notes')}${esc(label)}<span class="n retire">retires</span></button>`;
        const bad = t.fail + t.error;
        // no green check while a check has not run yet (mid-run, or a run that was lost; stress test 2026-10-09)
        const n = bad ? `<span class="n fail">${bad}</span>` : t.warn ? `<span class="n warn">${t.warn}</span>`
          : !t.none && (L.finished || Object.keys(L.results).length) && !L.loading.hints && allMine(a ? [a.rel] : pages().map(p => p.rel)) ? '<span class="n pass">✓</span>' : '';
        return `<button class="ln-tab${L.tab === k ? ' on' : ''}" ${attrs}>${icon(a ? a.kind : 'overview')}${esc(label)}${n}</button>` + (i === 0 ? '<span class="sep" aria-hidden="true"></span>' : '');
      }).join('')}</nav>
      <button class="ln-tabarrow r" type="button" aria-label="More tabs" hidden><span><svg viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg></span></button></div>
      <div id="ln-body" role="tabpanel">${L.tab === 'overview' ? overview() : articleView(L.tab)}</div>
    </div>`;
    r.scrollTop = keep;
    tabArrows(r);
    flagSelect($('#ln-country', r));
    wire();
    refocus(r, focus);
  }
  // the country menu in three groups: what is ready to launch, field-notes drafts, what has launched
  function countryGroup(x) {
    const draft = x.articles.some(a => !a.live), fn = x.articles.every(a => a.kind === 'field-notes');
    return !draft ? 'Launched' : fn ? 'Field notes drafts' : 'Ready to launch';
  }
  // the country's flag: by its folder slug (the Covers tool keys the same list by album name)
  const FLAG = { albania: 'al', argentina: 'ar', armenia: 'am', australia: 'au', bosnia: 'ba', brazil: 'br', colombia: 'co', egypt: 'eg',
    'el-salvador': 'sv', georgia: 'ge', greece: 'gr', guatemala: 'gt', india: 'in', israel: 'il', italy: 'it', japan: 'jp', jordan: 'jo',
    kosovo: 'xk', mexico: 'mx', 'new-zealand': 'nz', nicaragua: 'ni', 'north-macedonia': 'mk', peru: 'pe', philippines: 'ph',
    serbia: 'rs', tanzania: 'tz', vietnam: 'vn', croatia: 'hr', montenegro: 'me', spain: 'es', portugal: 'pt', france: 'fr', thailand: 'th',
    morocco: 'ma', cuba: 'cu', chile: 'cl', indonesia: 'id', germany: 'de', netherlands: 'nl', belgium: 'be', uk: 'gb', turkiye: 'tr', turkey: 'tr',
    estonia: 'ee', finland: 'fi', hungary: 'hu', latvia: 'lv', slovenia: 'si', sweden: 'se', switzerland: 'ch', tunisia: 'tn', paraguay: 'py', bali: 'id',
    patagonia: 'cl', amsterdam: 'nl', ibiza: 'es', normandy: 'fr', paris: 'fr', copenhagen: 'dk', cologne: 'de', munich: 'de' };
  function flagImg(slug) {
    const k = String(slug || '').toLowerCase().replace(/[_\s]+/g, '-').replace(/-(guide|ig|in-depth-guide|field-notes|\d{4})$/g, '');
    const code = FLAG[k] || FLAG[k.split('-')[0]];
    return code ? `<img class="ln-cfl" src="${API}/site/Images/web/flags/${code}.png" alt="" width="18" height="13">` : '<span class="ln-cfl none"></span>';
  }
  // the Covers tool's flagged dropdown: a native <select> keeps the value and the change event
  // one dropdown at a time: every redraw builds a new one, so the document listeners belong to the module and
  // point at the current box (15 tab switches added 32 listeners and the open list closed on every redraw;
  // stress test 2026-10-15)
  const FSEL = { box: null, list: null, open: null, btn: null };
  function flagSelect(sel) {
    if (!sel || sel.__flagged) return;
    sel.__flagged = true;
    const wasOpen = !!(FSEL.list && !FSEL.list.hidden);
    const box = document.createElement('div');
    box.className = 'ln-fsel';
    box.innerHTML = '<button type="button" class="ln-fsel-btn" aria-haspopup="listbox" aria-label="Country"></button><div class="ln-fsel-list" role="listbox" hidden></div>';
    sel.after(box);
    const btn = box.firstChild, list = box.lastChild;
    const label = o => o ? o.textContent.replace(/\s+/g, ' ').trim() : '';
    const paint = () => { const o = sel.selectedOptions[0]; btn.innerHTML = flagImg(o && o.value) + `<span class="ln-fsel-t">${esc(label(o) || '—')}</span><i class="ln-fsel-chev"></i>`; };
    const open = on => {
      list.hidden = !on; box.classList.toggle('open', on);
      if (!on) return;
      list.innerHTML = [...sel.children].map(g => g.tagName === 'OPTGROUP'
        ? `<div class="ln-fsel-g">${esc(g.label)}</div>` + [...g.children].map(o => `<div class="ln-fsel-o${o.selected ? ' on' : ''}" role="option" data-v="${esc(o.value)}">${flagImg(o.value)}<span>${esc(label(o))}</span></div>`).join('')
        : `<div class="ln-fsel-o${g.selected ? ' on' : ''}" role="option" data-v="${esc(g.value)}">${flagImg(g.value)}<span>${esc(label(g))}</span></div>`).join('');
      const on_ = list.querySelector('.on'); if (on_) on_.scrollIntoView({ block: 'nearest' });
    };
    btn.onclick = e => { e.stopPropagation(); open(list.hidden); };
    list.onclick = e => { const o = e.target.closest('.ln-fsel-o'); if (!o) return; sel.value = o.dataset.v; open(false); paint(); sel.dispatchEvent(new Event('change', { bubbles: true })); };
    // keyboard: arrows move through the rows, Enter picks, Escape closes
    btn.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        if (list.hidden) open(true);
        const rows = [...list.querySelectorAll('.ln-fsel-o')], i = rows.findIndex(r => r.classList.contains('on'));
        const j = Math.max(0, Math.min(rows.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)));
        rows.forEach((r, k) => r.classList.toggle('on', k === j)); if (rows[j]) rows[j].scrollIntoView({ block: 'nearest' });
      } else if (e.key === 'Enter' && !list.hidden) {
        e.preventDefault(); const on_ = list.querySelector('.ln-fsel-o.on'); if (on_) on_.click();
      }
    });
    Object.assign(FSEL, { box, list, open, btn });
    if (!flagSelect.wired) {
      flagSelect.wired = true;
      document.addEventListener('click', e => { if (FSEL.box && !FSEL.box.contains(e.target)) FSEL.open(false); });
      document.addEventListener('keydown', e => { if (e.key === 'Escape' && FSEL.list && !FSEL.list.hidden) { FSEL.open(false); FSEL.btn.focus(); } });
    }
    sel.tabIndex = -1;                                     // the hidden native select is not a tab stop
    paint();
    if (wasOpen) open(true);                               // a redraw while you were choosing keeps the list open
  }
  function countryOptions() {
    return ['Ready to launch', 'Field notes drafts', 'Launched'].map(g => {
      const xs = L.countries.filter(x => countryGroup(x) === g);
      return xs.length ? `<optgroup label="${g}">${xs.map(x => `<option value="${esc(x.country)}"${x.country === L.country ? ' selected' : ''}>${esc(x.label)}</option>`).join('')}</optgroup>` : '';
    }).join('');
  }
  // the tab row: keep its place across redraws, keep the open tab in view, show an arrow only on a
  // side that has tabs past it
  function tabArrows(r) {
    const strip = $('.ln-tabstrip', r), left = $('.ln-tabarrow.l', r), right = $('.ln-tabarrow.r', r);
    if (!strip) return;
    strip.scrollLeft = L.tabScroll || 0;
    const on = $('.ln-tab.on', strip);
    if (on && L.tabShown !== L.tab) {                 // a newly opened tab is brought into view, once
      const a = on.offsetLeft - strip.offsetLeft, b = a + on.offsetWidth;
      if (a < strip.scrollLeft + 40) strip.scrollLeft = Math.max(0, a - 48);
      else if (b > strip.scrollLeft + strip.clientWidth - 40) strip.scrollLeft = b - strip.clientWidth + 48;
      L.tabShown = L.tab;
    }
    const update = () => {
      left.hidden = strip.scrollLeft <= 1;
      right.hidden = strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 1;
    };
    strip.onscroll = () => { L.tabScroll = strip.scrollLeft; update(); };
    const smooth = !(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
    left.onclick = () => strip.scrollBy({ left: -Math.max(160, strip.clientWidth * .7), behavior: smooth ? 'smooth' : 'auto' });
    right.onclick = () => strip.scrollBy({ left: Math.max(160, strip.clientWidth * .7), behavior: smooth ? 'smooth' : 'auto' });
    L.tabScroll = strip.scrollLeft;
    update();
    tabArrows.update = update;
  }
  window.addEventListener('resize', () => { if (tabArrows.update) tabArrows.update(); });

  function pageCount() {
    const d = pages().filter(a => !a.live).length, l = pages().length - d;
    return [d && `${d} draft${d === 1 ? '' : 's'}`, l && `${l} live`].filter(Boolean).join(', ');
  }
  // the select is as wide as the chosen country, so its arrow sits beside the name
  function fitSelect(sel) {
    const c = fitSelect.c || (fitSelect.c = document.createElement('canvas').getContext('2d'));
    const cs = getComputedStyle(sel);
    c.font = cs.fontWeight + ' ' + cs.fontSize + ' ' + cs.fontFamily;
    sel.style.width = Math.ceil(c.measureText(sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : '').width) + 34 + 'px';
  }
  // one icon per kind of page, drawn like the editor sidebar's (15px, 1.9 stroke)
  const ICONS = {
    overview: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    'field-notes': '<path d="M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z"/><path d="M5 17a3 3 0 0 1 3-3h11"/><path d="M9 8h6"/>',
    country: '<path d="M5 21V4"/><path d="M5 4h11l-2 4 2 4H5"/>',
    itinerary: '<circle cx="6" cy="18" r="2"/><circle cx="18" cy="6" r="2"/><path d="M8 18h7a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h7"/>',
    top10: '<path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z"/>',
    guide: '<path d="M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/>'
  };
  const icon = k => `<svg class="ti" viewBox="0 0 24 24" aria-hidden="true">${ICONS[k] || ICONS.guide}</svg>`;
  const defTitle = id => ((L.defs.claude.find(d => d.id === id) || {}).title || id);

  // a check's "why" in plain words; the tool names behind it sit under a quiet Tools line (Kevin's picks, 2026-12-17, L3)
  function whyHtml(why) {
    const [plain, tools] = String(why || '').split(/\s+Tools: /);
    return `<div class="ln-why">${esc(plain)}${tools ? `<details class="ln-tools"><summary>Tools</summary>${esc(tools)}</details>` : ''}</div>`;
  }
  function checkRows(rel, scopeFilter) {
    const groups = [];
    for (const d of L.defs.claude) {
      if (scopeFilter && !scopeFilter(d)) continue;
      let g = groups.find(x => x.name === d.group);
      if (!g) groups.push(g = { name: d.group, rows: [] });
      g.rows.push(checkRow(d, rel));
    }
    return groups.map(g => `<div class="ln-group">${esc(g.name)}</div><div class="ln-card">${g.rows.join('')}</div>`).join('');
  }
  function checkRow(d, rel) {
    const running = L.job && (!L.rerun || L.rerun.includes(d.id));
    const v = viewOf(d.id, rel);
    const st = running && (!v || L.current === d.id || (L.rerun && L.rerun.includes(d.id))) ? 'run' : v ? v.status : 'none';
    const key = (rel || 'all') + '|' + d.id, open = L.open[key];
    const items = v && v.items ? v.items : [];
    const acts = [];
    if (v && v.tool && rel && items.length) acts.push(`<button class="ln-btn sm" data-go="${esc(v.tool.kind)}" data-rel="${esc(v.tool.rel || rel)}">${esc(v.tool.label)}</button>`);
    if (v && v.fix && items.length && items.some(i => i.apply !== false)) {      // nothing to apply yet: no button
      const busy = L.busy[d.id], wait = !busy && (L.job || L.starting);
      acts.push(`<button class="ln-btn sm primary" data-fix="${esc(d.id)}" data-rel="${esc(rel || '')}"${busy || wait ? ' disabled' : ''}${wait ? ' title="Wait for the run to finish"' : ''}>${busy ? 'Working…' : esc(v.fix.label)}</button>`);
    }
    if (items.length) acts.push(`<button class="ln-more" data-open="${esc(key)}" aria-expanded="${open ? 'true' : 'false'}">${open ? 'Hide' : 'Show ' + items.length}</button>`);
    const summary = st === 'run' ? 'Checking…' : v ? v.summary : L.loading.runs ? 'Loading…' : 'Not run yet.';
    return `<div class="ln-row st-${st}" data-id="${esc(d.id)}">
      <span class="ln-ic" aria-hidden="true"></span>
      <div><div class="ln-t" title="${esc(d.why.split(/\s+Tools: /)[0])}">${esc(d.title)}</div><div class="ln-s">${esc(summary)}</div>
        ${open || !v || (v.status !== 'pass' && st !== 'run') ? whyHtml(d.why) : ''}
        ${v && v.note && (open || !items.length) ? `<div class="ln-note">${esc(v.note)}</div>` : ''}</div>
      <div class="ln-acts">${acts.join('')}</div>
      ${open && items.length ? `<div class="ln-items">${items.slice(0, 120).map(i => itemRow(d.id, i, rel, v)).join('')}${items.length > 120 ? `<div class="ln-note">${items.length - 120} more.</div>` : ''}</div>` : ''}
    </div>`;
  }
  function itemRow(id, i, rel, v) {
    const pg = !rel && i.page ? `<span class="pg">${esc(short(i.page))}</span>` : '';
    if (id === 'mentions' && i.text && i.target) {
      // a row the tab can link today has a tick box; a link from a live page to a draft is added by the launch itself
      // (apply false), so it is listed without one. The relink rows that used to be drawn here are gone: that check
      // was retired on 2026-11-10, and an old last-run file still drew its offers with an Apply button (2026-11-15)
      const k = relinkKey(i), on = L.sel[k] !== false;
      return `<label class="ln-item">${i.apply ? `<input type="checkbox" data-sel="${esc(k)}"${on ? ' checked' : ''}>` : ''}${pg}
        <span>“${esc(i.text)}” \u2192 <b>${esc(short(i.target))}</b></span><code>${esc(i.value || '')}</code>${i.apply ? '' : '<span class="later">the launch adds this link</span>'}</label>`;
    }
    const go = !rel && v && v.tool && i.page && art(i.page) ? `<button class="go" data-go="${esc(v.tool.kind)}" data-rel="${esc(i.page)}">Open</button>` : '';
    return `<div class="ln-item">${pg}<span>${esc(i.detail || '')}</span>${i.value ? `<code>${esc(String(i.value).slice(0, 180))}</code>` : ''}${go}</div>`;
  }
  const relinkKey = i => i.page + '|' + i.at + '|' + i.target;

  function kevinRows(key, defs, hints) {
    const t = L.kevin.ticks[key] || {};
    return `<div class="ln-card">${defs.map(k => {
      const h = (hints || {})[k.id], done = k.auto ? (h && h.ok ? { auto: true } : null) : t[k.id];
      const hint = h ? `<div class="ln-h${h.ok === true ? ' ok' : h.ok === false ? ' no' : ''}">${esc(h.text)}${h.img ? `<img src="${API}/site/${h.img.split('/').map(encodeURIComponent).join('/')}" alt="" loading="lazy">` : ''}</div>` : '';
      return `<div class="ln-k${done ? ' done' : ''}">
        <input type="checkbox" data-tick="${esc(k.id)}" data-key="${esc(key)}"${done ? ' checked' : ''}${k.auto ? ' data-auto="1" aria-disabled="true" title="Ticks itself when the review is clear"' : ''} aria-label="${esc(k.title)}">
        <div><div class="ln-t">${esc(k.title)}</div>${hint}<div class="ln-why">${esc(k.why)}</div>${done ? `<div class="ln-at">${done.auto ? 'Ticked automatically' : 'Done ' + new Date(done.at).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })}</div>` : ''}</div>
        <div class="ln-acts">${k.tool ? `<button class="ln-btn sm" data-go="${esc(k.tool.kind)}" data-rel="${esc(key.startsWith('country:') ? '' : key)}">${esc(k.tool.label)}</button>` : ''}</div>
      </div>`;
    }).join('')}</div>`;
  }

  function fieldNotesView(rel) {
    const a = art(rel), solo = onlyFieldNotes(), keep = solo || L.plan !== 'retire', t = tally(rel);
    const pv = L.retire || {}, loading = L.retire === undefined, none = L.retire === false || (L.retire && !L.retire.live);
    const steps = (pv.steps || []).map(x => `<li>${esc(x)}</li>`).join('');
    const body = solo
      ? `<p>These field notes are the only page ${esc(country().label)} has, so they launch as field notes: <code>tools/publish_country.py</code> moves them live and wires them into the site.</p>${
          publishSlug() ? `<p><button class="ln-btn sm primary" type="button" data-publish="${esc(publishSlug())}">Publish ${esc(country().label)}…</button> <span class="ln-note">A dry run first; nothing changes until you publish.</span></p>` : ''}`
      : keep
      ? `<p>They stay up after the launch and keep pointing readers at the articles. Uncheck this when a launch should take them down: the whole country goes live as an In-Depth Guide and these come down with it.</p>`
      : loading ? `<p>This launch takes them down.</p><p class="ln-note">Working out what retiring changes across the site…</p>`
      : none || !steps ? `<p class="ln-note">Nothing to retire: these field notes are not live, so they simply stay in Drafts when the country launches.</p>`
      : `<p>This launch takes them down:</p><ol>${steps}</ol>
         <div class="ln-note">The launch runs <code>tools/retire_field_notes.py ${esc(pv.country || '')}</code> after it publishes the country page${pv.country_page_live ? '' : ` (<code>${esc(pv.country_page || '')}</code> is not live yet: it goes live in the same launch)`}. Nothing changes until then.</div>`;
    const kd = kevinDone(rel);
    const mine = keep ? `<h2 class="ln-h2-gap">Your checks <span>${L.loading.hints ? 'loading…' : kd.done + ' of ' + kd.of + ' done'}</span></h2>${kevinRows(rel, kevinFor(rel), L.kevin.hints[rel])}` : '';
    return `<div class="ln-head"><h1>${esc(a.title)}</h1><span class="ln-pill${a.live ? ' live' : ''}">${a.live ? 'Live' : 'Draft'}</span>${keep ? '' : '<span class="ln-pill retire">Retires at launch</span>'}
        <span class="ln-spacer"></span><button class="ln-btn sm" data-go="editor" data-rel="${esc(rel)}">Open in the editor</button></div>
      <div class="ln-cols">
        <section class="ln-col"><h2>Claude checks <span>${keep ? summaryLine(t) : 'they no longer block the launch'}</span></h2>${checkRows(rel, d => d.scope !== 'country')}</section>
        <section class="ln-col"><h2>At launch</h2>
          <div class="ln-card ln-plan">
            ${solo ? '' : `<label class="ln-k"><input type="checkbox" id="ln-keep-fn"${keep ? ' checked' : ''} aria-label="Keep the field notes live after the launch">
              <div><div class="ln-t">Keep the field notes live</div><div class="ln-why">Checked: they stay up beside the articles. Unchecked: they retire when this country launches.</div></div><div></div></label>`}
            <div class="ln-plan-body">${body}</div>
          </div>${mine}
        </section>
      </div>`;
  }

  function articleView(rel) {
    const a = art(rel);
    if (!a) { L.tab = 'overview'; return overview(); }
    if (a.kind === 'field-notes') return fieldNotesView(rel);
    const t = tally(rel), kd = kevinDone(rel);
    const defs = kevinFor(rel);
    return `<div class="ln-head"><h1>${esc(a.title)}</h1><span class="ln-pill${a.live ? ' live' : ''}">${a.live ? 'Live' : 'Draft'}</span>
        <span class="ln-spacer"></span><button class="ln-btn sm" data-go="editor" data-rel="${esc(rel)}">Open in the editor</button></div>
      <div class="ln-cols">
        <section class="ln-col"><h2>Claude checks <span>${summaryLine(t)}</span></h2>${checkRows(rel, d => d.scope !== 'country')}</section>
        <section class="ln-col"><h2>Your checks <span>${L.loading.hints ? 'loading…' : kd.done + ' of ' + kd.of + ' done'}</span></h2>${kevinRows(rel, defs, L.kevin.hints[rel])}</section>
      </div>`;
  }
  const summaryLine = t => L.loading.runs ? 'loading…' : (L.finished || Object.keys(L.results).length)
    ? `${t.pass} passed · ${t.warn} to look at · ${t.fail} to fix${t.error ? ` · ${t.error} couldn’t run` : ''}${t.none ? ` · ${t.none} not run yet` : ''}` : 'not run yet';

  function kevinGrid() {
    const defs = kevinDefs('article');
    const short = { 'k-review': 'Review', 'k-search': 'Search', 'k-thumbs': 'Thumbnails' };
    const rows = pages().filter(a => !(a.kind === 'field-notes' && L.plan === 'retire' && !onlyFieldNotes())).map(a => {
      const mine = kevinFor(a.rel).map(k => k.id);
      return `<tr><td>${esc(shortTitle(a))}</td>${defs.map(k => {
        if (!mine.includes(k.id)) return '<td class="na" title="Not on this page">–</td>';
        const on = isDone(a.rel, k);
        return `<td><input type="checkbox" data-tick="${esc(k.id)}" data-key="${esc(a.rel)}"${on ? ' checked' : ''}${k.auto ? ' data-auto="1" aria-disabled="true" title="Ticks itself when the review is clear"' : ''} aria-label="${esc(k.title + ': ' + shortTitle(a))}"></td>`;
      }).join('')}</tr>`;
    }).join('');
    return `<div class="ln-card"><table class="ln-grid"><thead><tr><th>Page</th>${defs.map(k => `<th>${esc(short[k.id] || k.title)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
  }

  function overview() {
    const c = country(), t = tally(null), ckey = 'country:' + c.country;
    const rows = pages().map(a => {
      const s = tally(a.rel), k = kevinDone(a.rel), run = L.finished || Object.keys(L.results).length;
      const gone = a.kind === 'field-notes' && L.plan === 'retire' && !onlyFieldNotes();
      const notRun = L.ranRels && !L.ranRels.includes(a.rel) && !L.job;
      return `<tr data-tab="${esc(a.rel)}" tabindex="0"><td><div class="nm">${esc(shortTitle(a))}</div><div class="k">${esc(a.rel.split('/').pop())}</div></td>
        <td class="c-st"><span class="ln-pill${a.live ? ' live' : ''}">${a.live ? 'Live' : 'Draft'}</span>${a.kind === 'field-notes' && L.plan === 'retire' ? ' <span class="ln-pill retire">Retires</span>' : ''}</td>
        <td>${gone ? '<span class="k">retires at launch</span>' : L.loading.runs ? '<span class="k">loading…</span>' : run && !notRun ? `<span class="ln-counts">${s.fail ? `<span class="f">${s.fail} to fix</span>` : ''}${s.error ? `<span class="f">${s.error} couldn’t run</span>` : ''}${s.warn ? `<span class="w">${s.warn} to look at</span>` : ''}${!s.fail && !s.warn && !s.error ? (s.none ? `<span class="k">${s.pass} of ${s.pass + s.none} checks run</span>` : '<span class="p">all clear</span>') : ''}</span>` : '<span class="k">not run</span>'}</td>
        <td>${gone ? '' : L.loading.hints ? '<span class="k">loading…</span>' : `<span class="ln-bar"><i style="width:${k.of ? Math.round(k.done / k.of * 100) : 0}%"></i></span><span class="k">${k.done} of ${k.of}</span>`}</td></tr>`;
    }).join('');
    return `<div class="ln-ov ln-card"><table class="ln-table"><thead><tr><th>Page</th><th class="c-st">Status</th><th>Claude</th><th>You</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="ln-cols">
        <section class="ln-col"><h2>Claude checks <span>${summaryLine(t)}, across ${pages().length} page${pages().length === 1 ? '' : 's'}</span></h2>${checkRows(null)}</section>
        <section class="ln-col"><h2>Your checks <span>every page</span></h2>${kevinGrid()}</section>
      </div>`;
  }

  // ------------------------------------------------------------------ actions
  function wire() {
    const r = root();
    $('#ln-country', r).onchange = e => { L.country = e.target.value; store.set('country', L.country); L.tab = store.get('tab:' + L.country) || 'overview'; nav('push'); loadCountry(); };
    $('#ln-run', r).onclick = () => run();
    $('#ln-preview', r).onclick = () => openPreviewSite();
    r.querySelectorAll('[data-publish]').forEach(b => b.onclick = () => window.publishDialog(b.dataset.publish));
    r.querySelectorAll('[data-tab]').forEach(b => {
      const go = () => { L.tab = b.dataset.tab; store.set('tab:' + L.country, L.tab); nav('push'); render(); root().scrollTop = 0; };
      b.onclick = go;
      b.onkeydown = e => {
        if (e.key === 'Enter' && b.tagName === 'TR') return go();
        if (b.getAttribute('role') !== 'tab' || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
        e.preventDefault();
        const all = [...r.querySelectorAll('[role=tab]')], i = all.indexOf(b);
        const next = e.key === 'Home' ? all[0] : e.key === 'End' ? all[all.length - 1] : all[(i + (e.key === 'ArrowRight' ? 1 : all.length - 1)) % all.length];
        L.tab = next.dataset.tab; store.set('tab:' + L.country, L.tab); nav('replace'); render();   // arrows don't flood history
        const t = [...root().querySelectorAll('[role=tab]')].find(x => x.dataset.tab === L.tab);   // focus follows the arrow
        if (t) t.focus();
      };
    });
    r.querySelectorAll('[data-open]').forEach(b => b.onclick = () => { L.open[b.dataset.open] = !L.open[b.dataset.open]; render(); });
    r.querySelectorAll('[data-go]').forEach(b => b.onclick = () => go(b.dataset.go, b.dataset.rel));
    r.querySelectorAll('[data-sel]').forEach(b => b.onchange = () => { L.sel[b.dataset.sel] = b.checked; });
    r.querySelectorAll('[data-tick]').forEach(b => {
      // the review check ticks itself: a click explains instead of changing it (a disabled box would draw grey)
      // (inside a click the box has already flipped, so the state before the click is !b.checked)
      if (b.dataset.auto) b.onclick = e => { e.preventDefault(); toast(!b.checked ? 'This one ticks itself: the review is clear.' : 'This one ticks itself once every comment is resolved and every change decided.'); };
      else b.onchange = () => tick(b.dataset.key, b.dataset.tick, b.checked);
    });
    r.querySelectorAll('[data-fix]').forEach(b => b.onclick = () => fix(b.dataset.fix, b.dataset.rel));
    const k = $('#ln-keep-fn', r);
    if (k) k.onchange = () => setPlan(k.checked ? 'keep' : 'retire');
  }

  // Back and Forward move between the countries and tabs you opened (Kevin, 2026-10-02: they used to leave
  // the editor). Each choice is a history entry on the same #launch address, carrying the country and
  // tab; the editor's own hash routing still moves between views.
  function nav(how) {
    const st = { launch: { country: L.country, tab: L.tab } }, cur = history.state && history.state.launch;
    if (how === 'push' && cur && cur.country === L.country && cur.tab === L.tab) return;
    try { history[how === 'push' && cur ? 'pushState' : 'replaceState'](Object.assign({}, history.state || {}, st), '', location.href); } catch (e) {}
  }
  window.addEventListener('popstate', e => {
    const s = e.state && e.state.launch;
    if (!s || !L.defs || !L.countries.some(c => c.country === s.country)) return;
    const changed = s.country !== L.country;
    L.country = s.country; L.tab = s.tab || 'overview';
    store.set('country', L.country); store.set('tab:' + L.country, L.tab);
    if (changed) loadCountry(); else { render(); const r = root(); if (r) r.scrollTop = 0; }
  });

  function tick(key, id, done) {
    const row = L.kevin.ticks[key] || (L.kevin.ticks[key] = {}), k = key + '|' + id;
    if (done) row[id] = row[id] || { at: new Date().toISOString() }; else delete row[id];
    L.touched[key] = true;
    render();
    L.tickChain[k] = (L.tickChain[k] || Promise.resolve()).then(() => api('/api/launch/tick', { key, id, done }))
      .then(r => { if (done && r && r.tick && row[id]) row[id] = r.tick; })
      .catch(() => toast('The photo server did not answer, so the tick was not saved.'));
  }

  async function setPlan(v) {
    try {
      const d = await api('/api/launch/plan', { country: L.country, field_notes: v });
      L.plan = d.field_notes;
    } catch (e) { toast('The photo server did not answer, so the choice was not saved.'); }
    render();
    // nothing to run again: the findings on a retiring field-notes page are filtered here (viewOf). This used to start a
    // run of the relink check, retired on 2026-11-10, on every toggle (stress test 2026-11-15)
  }

  async function openRel(rel) {
    let cur = '';
    try { cur = window.articleRelPath ? await window.articleRelPath() : ''; } catch (e) {}
    if (cur === rel) return true;
    if (window.showView) showView('editor');
    if (!window.__apOpen) return false;
    await window.__apOpen(rel);
    return true;
  }
  // every "take me there" button: the right app, the right article, the right panel
  async function go(kind, rel) {
    if (kind === 'maps') return showView('maps');
    if (rel) await openRel(rel);
    if (kind === 'covers') return showView('heroes');
    showView('editor');
    if (kind === 'review') sideTab('review');
    else if (kind === 'seo') sideTab('seo');
    else if (kind === 'thumbs') { sideTab('photos'); const p = document.getElementById('th-panel'); if (p && p.style.display === 'none' && window.thToggle) thToggle(); }
    else if (kind === 'preview' && window.openPreview) openPreview();
  }

  async function fix(id, rel) {
    const r = L.results[id];
    if (!r || !r.fix) return;
    const v = viewOf(id, rel || null);
    let body = { kind: r.fix.kind };
    if (r.fix.kind === 'relink') return toast('Retired: Google Maps pins and booking links stay as they are.');
    if (r.fix.kind === 'mentions') {
      const items = (v.items || []).filter(i => i.apply && L.sel[relinkKey(i)] !== false);
      if (!items.length) return toast('Nothing selected.');
      body.items = items;
    } else {
      const pagesToFix = (r.fix.pages || []).filter(p => !rel || p === rel);
      if (!pagesToFix.length) return toast('Nothing on this page to fix.');
      if (r.fix.kind === 'photos' && !confirm('Run the photo pipeline on ' + pagesToFix.map(short).join(', ') + '?\nIt compresses and tiers every photo in the page, and can take a few minutes.')) return;
      body.pages = pagesToFix;
    }
    L.busy[id] = true; render();
    let out;
    try { out = await api('/api/launch/fix', body); } catch (e) { out = { ok: false, log: 'The photo server did not answer.' }; }
    // the cloud editor (BLOG_LAUNCH, 2026-12-06): the archive and search fixes are a launch transaction; follow its job to the end
    if (out && out.job && out.launch) {
      toast('Running in the cloud: it lands on work as one commit, or nothing changes.', 6000);
      out = await followTxn(out.job);
    }
    L.busy[id] = false;
    toast((out.log || (out.ok ? 'Done.' : 'That did not work.')) + (out.ok && out.pages && out.pages.length ? '\nIf one of these is open in the editor, reopen it to see the change.' : ''), 7000);
    // re-run what the fix touches
    const again = { mentions: ['mentions', 'internal', 'unlaunched'], photos: ['photos', 'tiers', 'alt'], dates: ['dates'], share: ['cards'] }[r.fix.kind] || [id];
    run(again);
  }

  // ------------------------------------------------------------------ run
  async function run(only) {
    if (L.job || L.starting) return;                          // a double click started two full runs
    const want = L.country, body = { rels: rels() };
    if (only) body.only = only;
    L.starting = true; L.started = Date.now(); render();
    let r;
    try { r = await api('/api/launch/run', body); }
    catch (e) { L.starting = false; render(); return toast('The photo server is not running, so nothing can be checked.'); }
    L.starting = false;
    if (!r.ok) { render(); return toast(r.error || 'Could not start the checks.'); }
    if (L.country !== want) return;                            // switched away: coming back picks the run up
    if (!only) { L.results = {}; L.ranRels = rels(); }
    follow(r.job, only || null, Date.now());
  }

  // follow a run until it ends. Redraw only when a check finishes or the step changes (a redraw every
  // 700 ms dropped focus, selections and clicks); the elapsed time ticks on its own
  async function follow(job, only, started) {
    L.job = job; L.rerun = only; L.current = null; L.detail = null; L.started = started || Date.now();
    render();
    const want = L.country;
    let misses = 0, sig = '';
    while (L.job === job && L.country === want) {
      await new Promise(res => setTimeout(res, 700));
      if (L.job !== job || L.country !== want) return;
      let j;
      try { j = await api('/api/launch/job/' + job); misses = 0; }
      catch (e) {
        // the photo server restarted and forgot the run, or has not answered for a minute: say which,
        // instead of spinning (a 14 s silence used to be called a restart; stress test 2026-10-09)
        if (e.status === 404 || ++misses > 85) {
          if (L.job === job) { L.job = null; L.rerun = null; L.current = null; L.detail = null; render(); }
          toast(e.status === 404 ? 'The run was lost: the photo server restarted. Run the checks again.'
                                 : 'The photo server stopped answering, so the run can’t be followed. Open this tab again later to see the rest.', 8000);
          return;
        }
        updateWhen();
        continue;
      }
      if (L.job !== job || L.country !== want) return;
      Object.assign(L.results, j.results || {});
      L.current = j.current; L.detail = j.detail || null;
      if (j.state === 'done') {
        L.job = null; L.rerun = null; L.current = null; L.detail = null;
        L.finished = only ? (j.last_finished || L.finished || j.finished) : j.finished;   // a partial re-run is not a new "Last run"
        if (!only) L.ranRels = j.rels || L.ranRels;
        render();
        if (L.pendingRerun) { const p = L.pendingRerun; L.pendingRerun = null; run(p); }
        return;
      }
      const now = Object.keys(j.results || {}).join(',') + '|' + j.current + '|' + (j.detail || '');
      if (now !== sig) { sig = now; render(); } else updateWhen();
    }
  }

  async function loadCountry() {
    const seq = ++L.loadSeq, want = L.country, stale = () => L.loadSeq !== seq || L.country !== want;
    L.job = null; L.rerun = null; L.current = null; L.detail = null; L.starting = false; L.pendingRerun = null;
    L.results = {}; L.finished = null; L.ranRels = null; L.kevin = { hints: {}, ticks: {} }; L.touched = {}; L.open = {};
    L.plan = 'keep'; L.retire = null; L.loading = { runs: true, hints: true }; L.loadFailed = false;
    L.tabScroll = 0; L.tabShown = null;                  // a new country starts its tab row at the left
    if (L.tab !== 'overview' && !art(L.tab)) { L.tab = 'overview'; store.set('tab:' + want, 'overview'); }   // a tab that no longer exists
    render();
    const body = { rels: rels() };
    // the hints (review status, titles) take a few seconds: they arrive on their own, after the rest
    api('/api/launch/kevin', body).then(kev => {
      if (stale()) return;
      const t = kev.ticks || {};
      for (const k of Object.keys(L.touched)) t[k] = L.kevin.ticks[k] || {};     // a tick made while loading wins
      L.kevin = { hints: kev.hints || {}, ticks: t }; L.loading.hints = false; render();
    }).catch(() => { if (!stale()) { L.loading.hints = false; render(); } });
    try {
      const [last, plan, act] = await Promise.all([api('/api/launch/last', body), api('/api/launch/plan?country=' + encodeURIComponent(want)),
                                                   api('/api/launch/active', body).catch(() => ({}))]);
      if (stale()) return;                               // another country was chosen meanwhile: its answers win
      L.plan = plan.field_notes || 'keep';
      L.results = last.results || {}; L.finished = last.finished || null; L.ranRels = last.rels || null;
      L.loading.runs = false;
      if (pages().some(a => a.kind === 'field-notes') && !onlyFieldNotes()) {   // what retiring does: slow, so after the rest
        L.retire = undefined;
        api('/api/launch/plan?preview=1&country=' + encodeURIComponent(want))
          .then(d => { if (!stale()) { L.retire = d.retire || false; render(); } })
          .catch(() => { if (!stale()) { L.retire = false; render(); } });
      }
      // a FULL run is under way (the page was reloaded mid-run): the answers on disk are the run before it, and the
      // checks this run has not reached showed them with no spinner. They start empty and fill as the run goes
      if (act && act.job && !(act.only && act.only.length)) { L.results = {}; L.ranRels = rels(); }
      render();
      if (act && act.job) follow(act.job, act.only && act.only.length ? act.only : null, act.started ? Date.parse(act.started) : Date.now());
    } catch (e) {
      if (stale()) return;
      // one failed answer showed "Not run yet" over a complete run on disk, for good (stress test 2026-10-09):
      // once more after a moment, then say what happened
      if (!L.retried) { L.retried = true; setTimeout(() => { if (!stale()) loadCountry(); }, 3000); return; }
      L.retried = false; L.loading.runs = false; L.loadFailed = true; render(); toast('The photo server did not answer, so the last run could not be loaded.');
    }
  }

  async function show() {
    const r = root();
    if (!r) return;
    const seq = ++L.showSeq;
    if (!L.defs) {
      r.innerHTML = '<div class="ln-empty">Loading…</div>';
      try {
        const [d, a] = await Promise.all([api('/api/launch/checks'), api('/api/launch/articles')]);
        if (L.showSeq !== seq && L.defs) return;         // a later show() got there first
        L.defs = d; L.countries = a.countries || [];
      } catch (e) {
        // a first load that failed late used to replace a checklist another show() had already drawn
        // (stress test 2026-10-09), and the message blamed a .cmd the keeper has made unnecessary
        if (L.defs || L.showSeq !== seq) return;
        // stress 2026-12-09 A-m2: signed out, the banner's reason, not the photo server's
        if (window.__signedOutActive) r.innerHTML = '<div class="ln-empty"><b>Your sign-in has expired.</b><br>Sign in again with the button at the bottom; this tab loads by itself once you are back.</div>';
        else r.innerHTML = '<div class="ln-empty"><b>The photo server isn’t answering.</b><br>It restarts by itself; this tab tries again in a moment. If it stays down, open the editor again from the taskbar icon.</div>';
        setTimeout(() => { const la = document.getElementById('app-launch'); if (!L.defs && la && !la.hidden) show(); }, 6000);
        return;
      }
      // open on the country of the article in the editor, else the last one chosen
      let pick = store.get('country');
      try { const cur = window.articleRelPath && await window.articleRelPath(); const c = cur && L.countries.find(x => x.articles.some(a => a.rel === cur)); if (c) pick = c.country; } catch (e) {}
      L.country = (L.countries.find(x => x.country === pick) || L.countries.find(x => countryGroup(x) === 'Ready to launch') || L.countries[0] || {}).country || null;
      L.tab = store.get('tab:' + L.country) || 'overview';
      if (L.tab !== 'overview' && !art(L.tab)) L.tab = 'overview';
      nav('replace');                                      // this entry is where Back returns to
      await loadCountry();
      return;
    }
    // coming back: the hints (review status, titles) and the last run may have changed while you were away.
    // The answers are checked against the country shown NOW: a late one wiped another country's ticks
    // (stress test 2026-10-09). Not more than once in 15 s (1,000 view switches made 198 calls).
    if (!(history.state && history.state.launch)) nav('replace');
    render();
    if (Date.now() - (L.kevinAt || 0) < 15000) return;
    const want = L.country, lseq = L.loadSeq, stale = () => L.showSeq !== seq || L.loadSeq !== lseq || L.country !== want;
    const body = { rels: rels() };
    try {
      const [kev, last, act] = await Promise.all([api('/api/launch/kevin', body), api('/api/launch/last', body).catch(() => null), api('/api/launch/active', body).catch(() => null)]);
      if (stale()) return;
      L.kevinAt = Date.now();
      const t = kev.ticks || {};
      for (const k of Object.keys(L.touched)) t[k] = L.kevin.ticks[k] || {};
      L.kevin = { hints: kev.hints || {}, ticks: t };
      if (last && (last.finished || null) !== L.finished && !L.job) {      // a run finished (or was lost) while away
        L.results = last.results || {}; L.finished = last.finished || null; L.ranRels = last.rels || null;
      }
      if (act && act.job && L.job !== act.job && !(act.only && act.only.length)) { L.results = {}; L.ranRels = rels(); }
      render();
      if (act && act.job && L.job !== act.job) follow(act.job, act.only && act.only.length ? act.only : null, act.started ? Date.parse(act.started) : Date.now());
    } catch (e) {}
  }
  // ------------------------------------------------------------------ site preview
  // Kevin, 2027-01-01: "website preview to look at website pre launch when launch articles". The site as this launch
  // leaves it, built in a scratch copy on the photo server (tools/launch_preview.py: the drafts moved to their live
  // addresses, then the launch tool wired them in there) and browsed here in a frame at desktop, tablet or phone width.
  // Nothing is launched and nothing in the site or the drafts changes.
  const DEVICES = { desktop: { w: 1440, h: 900, label: 'Desktop' }, tablet: { w: 820, h: 1180, label: 'Tablet' }, phone: { w: 393, h: 852, label: 'Phone' } };
  const PV = { open: false, country: null, sel: null, man: null, job: null, step: '', secs: 0, error: null, page: null, device: store.get('pv:device') || 'desktop', at: '' };
  const pvCss = document.createElement('style');
  pvCss.textContent = `
  #ln-pv{grid-row:2;grid-column:1;min-height:0;display:grid;grid-template-columns:292px minmax(0,1fr);grid-template-rows:auto minmax(0,1fr);background:var(--ln-bg)}
  #ln-pv[hidden]{display:none}
  #app-launch.pv-open #launch-root{display:none}
  .pv-bar{grid-column:1 / 3;display:flex;align-items:center;gap:14px;padding:12px 20px;background:#fff;border-bottom:1px solid var(--ln-line);flex-wrap:wrap}
  .pv-bar h2{font-family:'Newsreader',Georgia,serif;font-weight:400;font-size:1.25rem;margin:0;white-space:nowrap}
  .pv-sub{font-size:.74rem;color:var(--ln-mute)}
  #ln-pv a.ln-btn{text-decoration:none;display:inline-block}
  .pv-act{margin:6px 18px 0;padding:0;list-style:none;font-size:11.5px;line-height:1.45;color:var(--ln-amber)}
  .pv-act li{margin:0 0 6px;padding-left:12px;position:relative;word-break:break-word}
  .pv-act li::before{content:'';position:absolute;left:0;top:.5em;width:5px;height:5px;border-radius:50%;background:var(--ln-amber)}
  .pv-seg{display:inline-flex;border:1px solid var(--ln-line);border-radius:999px;padding:2px;background:#F4F4EF}
  .pv-seg button{font:600 .6rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.1em;text-transform:uppercase;border:0;background:none;color:var(--ln-mute);
    padding:.5rem .8rem;border-radius:999px;cursor:pointer;display:inline-flex;align-items:center;gap:6px}
  .pv-seg button svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
  .pv-seg button.on{background:#fff;color:var(--ln-green);box-shadow:0 1px 3px rgba(28,40,33,.12)}
  .pv-seg button:focus-visible{outline:2px solid var(--ln-green);outline-offset:1px}
  .pv-side{overflow-y:auto;border-right:1px solid var(--ln-line);background:#fff;padding:14px 0 30px}
  .pv-side .ln-group{margin:16px 18px 6px}
  .pv-side .ln-group:first-child{margin-top:4px}
  .pv-pg{display:grid;grid-template-columns:16px minmax(0,1fr) auto;gap:9px;align-items:center;width:100%;text-align:left;border:0;background:none;cursor:pointer;
    padding:8px 18px;font:500 12.5px/1.3 'Hanken Grotesk',sans-serif;color:var(--ln-ink)}
  .pv-pg .ti{width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round;color:#6b7670}
  .pv-pg small{display:block;font-size:11px;color:var(--ln-faint);font-weight:400;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .pv-pg:hover{background:#F4F6F4}
  .pv-pg.on{background:#EEF3EF;color:var(--ln-green);box-shadow:inset 2px 0 0 var(--ln-green)}
  .pv-pg.on .ti{color:var(--ln-green)}
  .pv-pg:focus-visible{outline:2px solid var(--ln-green);outline-offset:-2px}
  .pv-tag{font:600 9.5px/1 'Hanken Grotesk',sans-serif;border-radius:999px;padding:3px 6px;background:var(--ln-green-bg);color:var(--ln-green)}
  .pv-tag.same{background:#EFEFE9;color:var(--ln-faint)}
  .pv-inc{padding:2px 18px 4px}
  .pv-inc label{display:flex;gap:8px;align-items:center;font-size:12.5px;padding:4px 0;cursor:pointer}
  .pv-inc input{accent-color:var(--ln-green);width:15px;height:15px;margin:0}
  .pv-inc .ln-btn{margin-top:8px}
  .pv-note{margin:14px 18px 0;font-size:11.5px;line-height:1.5;color:var(--ln-mute);border-top:1px solid var(--ln-line);padding-top:12px}
  .pv-note.warn{color:var(--ln-amber)}
  .pv-side details{margin:8px 18px 0;font-size:11.5px;color:var(--ln-mute)}
  .pv-side details summary{cursor:pointer;font-weight:600}
  .pv-side details li{margin:2px 0;word-break:break-word}
  .pv-side pre{white-space:pre-wrap;font:10.5px/1.45 ui-monospace,Menlo,monospace;color:var(--ln-mute);margin:6px 0 0;max-height:240px;overflow:auto}
  .pv-stage{position:relative;min-width:0;min-height:0;overflow:hidden;display:flex;flex-direction:column;align-items:center;padding:14px 18px 0;background:#ECEBE5}
  .pv-addr{display:flex;align-items:center;gap:8px;height:30px;padding:0 12px;border-radius:999px;background:#fff;border:1px solid var(--ln-line);
    font-size:12px;color:var(--ln-mute);margin-bottom:10px;max-width:100%;box-sizing:border-box;white-space:nowrap;overflow:hidden}
  .pv-addr b{color:var(--ln-ink);font-weight:500;overflow:hidden;text-overflow:ellipsis}
  .pv-addr .dot{width:7px;height:7px;border-radius:50%;background:var(--ln-amber);flex:none}
  .pv-frame{position:relative;flex:none;background:#fff;box-shadow:0 10px 40px rgba(28,40,33,.16);border-radius:10px 10px 0 0;overflow:hidden;transform-origin:top left}
  .pv-frame.phone,.pv-frame.tablet{border-radius:22px 22px 0 0;border:8px solid #1C2821;border-bottom:0}
  .pv-frame iframe{border:0;display:block;background:#fff}
  .pv-wait{margin:auto;text-align:center;color:var(--ln-mute);font-size:.9rem;line-height:1.6;max-width:460px;padding:40px 20px}
  .pv-wait .st-run{display:block}
  .pv-wait .ln-ic{width:26px;height:26px;margin:0 auto 12px}
  .pv-mob{display:none}
  @media (max-width:820px){
    #ln-pv{grid-template-columns:minmax(0,1fr);grid-template-rows:auto auto minmax(0,1fr)}
    .pv-bar{grid-column:1;padding:10px 12px;gap:8px}
    .pv-side{display:none}
    .pv-mob{display:flex;gap:8px;align-items:center;padding:8px 12px;background:#fff;border-bottom:1px solid var(--ln-line)}
    .pv-mob select{flex:1;min-width:0;height:34px;border:1px solid rgba(28,40,33,.16);border-radius:6px;background:#fff;font:13px 'Hanken Grotesk',sans-serif;color:var(--ln-ink);padding:0 8px}
    .pv-stage{padding:10px 10px 0}
    .pv-sub,.pv-bar .ln-eyebrow,.pv-bar .l{display:none}
    .pv-bar h2{font-size:1.05rem}
    .pv-seg button{padding:.5rem .6rem}
  }`;
  document.head.appendChild(pvCss);
  const DEV_ICON = { desktop: '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M8 20h8M12 16v4"/>',
    tablet: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M11 18h2"/>', phone: '<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/>' };
  const pvRoot = () => $('#ln-pv');
  const pvDrafts = () => pages().filter(a => !a.live);
  const pvRels = () => pvDrafts().map(a => a.rel).filter(r => PV.sel[r] !== false);
  const pvUrl = path => API + '/launch-preview/' + encodeURIComponent(PV.man.key) + '/' + path.split('/').map(encodeURIComponent).join('/');
  const pvKind = p => p.path.endsWith('/index.html') ? 'country' : p.path.endsWith('field-notes.html') ? 'field-notes'
    : /itinerary/.test(p.path) ? 'itinerary' : /top-10/.test(p.path) ? 'top10' : p.group === 'Site' ? 'overview' : 'guide';

  async function openPreviewSite() {
    const c = country();
    if (!c) return;
    const la = document.getElementById('app-launch');
    let el = pvRoot();
    if (!el) { el = document.createElement('div'); el.id = 'ln-pv'; el.setAttribute('role', 'region'); el.setAttribute('aria-label', 'Site preview'); la.appendChild(el); }
    if (PV.country !== c.country) { PV.country = c.country; PV.sel = {}; PV.man = null; PV.page = null; PV.error = null; }
    PV.open = true; el.hidden = false; la.classList.add('pv-open');
    if (!pvDrafts().length) { PV.error = 'Every page of ' + c.label + ' is live already: there is nothing to launch, so the preview would be the live site.'; return pvRender(); }
    pvRender();
    if (!PV.man && !PV.job) {
      // a preview built earlier for these same pages opens at once; Rebuild makes a fresh one
      try { const d = await api('/api/launch/preview', { country: c.country, rels: pvRels(), cached: true }); if (d.ok && d.manifest && PV.country === c.country) { PV.man = d.manifest; pvRender(); return; } } catch (e) {}
      pvBuild();
    }
  }
  function closePreviewSite() {
    PV.open = false;
    const el = pvRoot(); if (el) el.hidden = true;
    document.getElementById('app-launch').classList.remove('pv-open');
    const b = $('#ln-preview', root()); if (b) b.focus();
  }
  async function pvBuild() {
    if (PV.job) return;
    const want = PV.country, rels_ = pvRels();
    if (!rels_.length) return toast('Choose at least one page to launch.');
    PV.error = null; PV.step = 'Starting'; PV.secs = 0; PV.job = 'starting'; pvRender();
    let r;
    try { r = await api('/api/launch/preview', { country: want, rels: rels_, keep_field_notes: L.plan !== 'retire' }); }
    catch (e) { PV.job = null; PV.error = 'The photo server did not answer, so the preview could not be built.'; return pvRender(); }
    if (!r.ok) { PV.job = null; PV.error = r.error || 'The preview could not be built.'; return pvRender(); }
    PV.job = r.job;
    while (PV.job === r.job && PV.country === want) {
      await new Promise(res => setTimeout(res, 800));
      let j; try { j = await api('/api/launch/preview/job/' + r.job); } catch (e) { if (e.status === 404) { PV.job = null; PV.error = 'The photo server restarted and lost the build. Build it again.'; break; } continue; }
      PV.step = j.step; PV.secs = j.seconds;
      if (j.state === 'done') { PV.job = null; PV.man = j.manifest; if (PV.page && !PV.man.pages.some(p => p.path === PV.page)) PV.page = null; break; }
      if (j.state === 'error') { PV.job = null; PV.error = j.error || 'The build stopped.'; break; }
      pvWaitText();
    }
    if (PV.country === want) pvRender();
  }
  function pvWaitText() { const w = $('.pv-wait .pv-step', pvRoot()); if (w) w.textContent = `${PV.step}… ${PV.secs ? PV.secs + ' s' : ''}`; }
  function pvRender() {
    const el = pvRoot();
    if (!el || !PV.open) return;
    const c = country() || { label: PV.country }, m = PV.man;
    const pg = m && (m.pages.find(p => p.path === PV.page) || m.pages[0]);
    if (pg) PV.page = pg.path;
    const built = m ? new Date(m.built).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '';
    const seg = Object.keys(DEVICES).map(k => `<button type="button" data-dev="${k}" class="${PV.device === k ? 'on' : ''}" aria-pressed="${PV.device === k}"><svg viewBox="0 0 24 24" aria-hidden="true">${DEV_ICON[k]}</svg><span class="l">${DEVICES[k].label}</span></button>`).join('');
    const drafts = pvDrafts();
    const changedSel = m && (drafts.filter(a => PV.sel[a.rel] !== false).map(a => a.rel).sort().join('|') !== [...m.rels].sort().join('|'));
    const groups = m ? ['Launching', 'Site'].map(g => {
      const ps = m.pages.filter(p => p.group === g);
      return ps.length ? `<div class="ln-group">${g === 'Launching' ? 'Pages in this launch' : 'Around the site'}</div>` + ps.map(p =>
        `<button type="button" class="pv-pg${p.path === PV.page ? ' on' : ''}" data-pv="${esc(p.path)}">${icon(pvKind(p))}<span>${esc(g === 'Launching' ? shortTitle({ kind: pvKind(p) === 'overview' ? 'guide' : pvKind(p), title: p.title }) : p.title)}<small>/${esc(p.path)}</small></span>`
        + `<span class="pv-tag${p.state === 'same' ? ' same' : ''}">${p.state === 'new' ? 'New' : p.state === 'changed' ? 'Changed' : 'Same'}</span></button>`).join('') : '';
    }).join('') : '';
    const also = m && m.also_changed.length ? `<details><summary>${m.also_changed.length} more page${m.also_changed.length === 1 ? '' : 's'} change (the nav, Explore More)</summary><ul>${m.also_changed.slice(0, 120).map(r => `<li><a href="#" data-pv="${esc(r)}">${esc(r)}</a></li>`).join('')}</ul></details>` : '';
    const photos = !m ? '' : m.photos_here ? '<div class="pv-note">Photos come from this computer’s Images folder. A draft photo that is only in R2 shows as missing.</div>'
      : '<div class="pv-note warn">This computer has no photos (they are in R2), so the preview shows the pages without them: layout, text, cards, nav and links are real.</div>';
    const wired = m && !m.wired ? `<div class="pv-note warn">${esc(m.not_wired || 'The launch tool did not finish in the copy; see the log.')}</div>` : '';
    const repo = m && !m.repo_unchanged ? '<div class="pv-note warn">The real site or drafts changed while this was built (another program was saving). Nothing here wrote to them.</div>' : '';
    // the cloud box has no site history (launch_preview.py gives the copy one commit): the dates a launch writes are today's
    const hist = m && m.history === false ? '<div class="pv-note">The cloud copy of the site has no history, so the “Last updated” dates in this preview are today’s. A real launch dates the pages from their history.</div>' : '';
    const mob = m ? `<div class="pv-mob"><select aria-label="Page">${m.pages.map(p => `<option value="${esc(p.path)}"${p.path === PV.page ? ' selected' : ''}>${esc(p.group === 'Launching' ? shortTitle({ kind: pvKind(p) === 'overview' ? 'guide' : pvKind(p), title: p.title }) + ' (new)' : p.title)}</option>`).join('')}</select></div>` : '';
    el.innerHTML = `<div class="pv-bar">
        <div><span class="ln-eyebrow">Site preview · nothing is live</span><h2>${esc(c.label)} after the launch</h2></div>
        <span class="pv-sub">${m ? `Built ${esc(built)} from ${m.rels.length} draft${m.rels.length === 1 ? '' : 's'} · ${m.n_changed} pages differ from the live site` : ''}</span>
        <span class="ln-spacer"></span>
        <div class="pv-seg" role="group" aria-label="Screen width">${seg}</div>
        <button class="ln-btn sm" type="button" id="pv-rebuild"${PV.job ? ' disabled' : ''}>${PV.job ? 'Building…' : 'Rebuild'}</button>
        ${m ? `<a class="ln-btn sm" id="pv-newtab" href="${esc(pvUrl(PV.page || 'index.html'))}" target="_blank" rel="noopener">Open<span class="l"> in a new tab</span></a>` : ''}
        <button class="ln-btn sm" type="button" id="pv-close" aria-label="Close the preview">Close</button>
      </div>
      ${mob}
      <aside class="pv-side">
        ${drafts.length > 1 ? `<div class="ln-group">Launch these drafts</div><div class="pv-inc">${drafts.map(a => `<label><input type="checkbox" data-inc="${esc(a.rel)}"${PV.sel[a.rel] !== false ? ' checked' : ''}>${esc(shortTitle(a))}</label>`).join('')}
          ${changedSel ? '<button class="ln-btn sm primary" type="button" id="pv-apply">Build with these</button>' : ''}</div>` : ''}
        ${groups}${also ? `<div class="ln-group">Elsewhere</div>${also}` : ''}
        ${m && m.actions && m.actions.length ? `<div class="ln-group">The launch tool says</div><ul class="pv-act">${m.actions.map(x => `<li>${esc(x.replace(/^(og|folder|crosslink): /, ''))}</li>`).join('')}</ul>` : ''}
        ${wired}${photos}${hist}${repo}
        ${m ? `<details><summary>What the build did</summary><pre>${esc(m.log.join('\n'))}</pre></details>` : ''}
      </aside>
      <div class="pv-stage">${PV.error ? `<div class="pv-wait">${esc(PV.error)}<br><br><button class="ln-btn sm" type="button" id="pv-retry">Try again</button></div>`
        : !m || PV.job ? `<div class="pv-wait"><div class="st-run"><div class="ln-ic"></div></div><b>Building the site as this launch leaves it</b><br><span class="pv-step">${esc(PV.step || 'Starting')}…</span><br><span class="ln-note">A copy of the site on the photo server: the real site and your drafts are only read. About 20 seconds.</span></div>`
        : `<div class="pv-addr"><span class="dot" title="Preview: not live"></span>getawayguide.io/<b id="pv-path">${esc(PV.page)}</b></div><div class="pv-frame ${PV.device}"><iframe title="Preview of ${esc(PV.page)}" src="${esc(pvUrl(PV.page))}"></iframe></div>`}</div>`;
    pvFit();
    pvWire();
  }
  // the frame is drawn at the device's real width and scaled down to fit the stage
  function pvFit() {
    const el = pvRoot(), f = el && $('.pv-frame', el), st = el && $('.pv-stage', el);
    if (!f || !st) return;
    const d = DEVICES[PV.device], bw = PV.device === 'desktop' ? 0 : 16;
    const aw = st.clientWidth - 36, ah = st.clientHeight - 54;
    const s = Math.min(1, aw / (d.w + bw));
    const h = Math.max(200, Math.round(ah / s) - bw / 2);
    const ifr = $('iframe', f);
    ifr.style.width = d.w + 'px'; ifr.style.height = (PV.device === 'desktop' ? h : Math.min(h, d.h)) + 'px';
    f.style.transform = `scale(${s})`;
    f.style.marginBottom = `-${Math.round((f.offsetHeight) * (1 - s))}px`;
    f.style.marginRight = `-${Math.round((d.w + bw) * (1 - s))}px`;
  }
  function pvShow(path) {
    PV.page = path;
    const el = pvRoot(), ifr = el && $('.pv-frame iframe', el);
    if (!ifr) return pvRender();
    ifr.src = pvUrl(path);
    el.querySelectorAll('.pv-pg').forEach(b => b.classList.toggle('on', b.dataset.pv === path));
    const p = $('#pv-path', el); if (p) p.textContent = path;
    const nt = $('#pv-newtab', el); if (nt) nt.href = pvUrl(path);
  }
  function pvWire() {
    const el = pvRoot();
    $('#pv-close', el).onclick = closePreviewSite;
    const rb = $('#pv-rebuild', el); if (rb) rb.onclick = () => { PV.man = null; pvBuild(); };
    const rt = $('#pv-retry', el); if (rt) rt.onclick = () => { PV.error = null; PV.man = null; pvBuild(); };
    const ap = $('#pv-apply', el); if (ap) ap.onclick = () => { PV.man = null; pvBuild(); };
    el.querySelectorAll('[data-dev]').forEach(b => b.onclick = () => { PV.device = b.dataset.dev; store.set('pv:device', PV.device);
      el.querySelectorAll('[data-dev]').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b); });
      const f = $('.pv-frame', el); if (f) { f.className = 'pv-frame ' + PV.device; pvFit(); } });
    el.querySelectorAll('[data-pv]').forEach(b => b.onclick = e => { e.preventDefault(); pvShow(b.dataset.pv); });
    el.querySelectorAll('[data-inc]').forEach(b => b.onchange = () => { PV.sel[b.dataset.inc] = b.checked; pvRender(); });
    const ms = $('.pv-mob select', el); if (ms) ms.onchange = () => pvShow(ms.value);
    const ifr = $('.pv-frame iframe', el);
    // a link clicked inside the preview stays inside it: the address line follows (same origin, so it can be read)
    if (ifr) ifr.onload = () => {
      try {
        const u = ifr.contentWindow.location.pathname, pre = '/launch-preview/' + PV.man.key + '/';
        const i = u.indexOf(pre);
        if (i >= 0) { const path = decodeURIComponent(u.slice(i + pre.length)) || 'index.html'; PV.page = path; const p = $('#pv-path', el); if (p) p.textContent = path;
          el.querySelectorAll('.pv-pg').forEach(b => b.classList.toggle('on', b.dataset.pv === path)); const nt = $('#pv-newtab', el); if (nt) nt.href = pvUrl(path); }
      } catch (e) {}
    };
  }
  window.addEventListener('resize', () => { if (PV.open) pvFit(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && PV.open && !(FSEL.list && !FSEL.list.hidden)) { const la = document.getElementById('app-launch'); if (la && !la.hidden) closePreviewSite(); } });
  window.__launchPreview = PV;                           // test seam

  // published (editor.html's dialog): the country's page is live now and its draft gone, so the list is read again
  window.addEventListener('tb-published', () => {
    L.defs = null; L.countries = [];
    const la = document.getElementById('app-launch'); if (la && !la.hidden) show();
  });

  window.__launchShow = show;
  window.__launch = L;                                   // test seam
  // The editor can open straight onto this tab (#launch, or the view it remembers) while this deferred
  // script is still loading: it found no __launchShow to call and the tab stayed blank. Draw it now.
  { const la = document.getElementById('app-launch'); if (la && !la.hidden) show(); }
})();

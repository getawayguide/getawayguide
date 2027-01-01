/* The Journal tab (Kevin, 2027-01-01: "journal tab since they're already up").

   A read-only reading room for the trip journals: trips down the side (newest first, the round-the-world year in its
   legs), each day with its date, place and the photos taken that day; a search across every entry; a clean reading
   view in the editor's serif. The journals are PRIVATE: tools/journal_tab.py parses Drafts/_state/journals/Travel
   Journals.html in memory and serves it only through the photo server (same gate as every tab); nothing here writes,
   stores the text (no localStorage of entries), or links it anywhere public.

   Self-contained like queue.js: talks to /api/journal* with plain fetch. window.JOURNAL_API overrides the server (tests);
   window.__journalShow() is called by the editor's showView, window.__journalSearch(q) and window.__journalOpen(id)
   are seams (a "jump to journal day" from elsewhere), window.__journal is the test seam. */
(function () {
  'use strict';
  const API = () => window.JOURNAL_API || window.__SUITE_API || 'http://127.0.0.1:5003';
  const $ = (s, r) => (r || document).querySelector(s);
  const esc = x => String(x == null ? '' : x).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const fold = s => String(s || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const store = {
    get(k, d) { try { const v = localStorage.getItem('jn:' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem('jn:' + k, JSON.stringify(v)); } catch (e) {} }
  };
  const J = { root: null, idx: null, state: 'idle', error: '', trip: null, bodies: {}, q: '', hits: null, total: 0,
              open: new Set(store.get('open', [])), sel: null, reading: false, searchSeq: 0, marks: [] };

  // ------------------------------------------------------------------ look (the Queue tab's language)
  const css = document.createElement('style');
  css.textContent = `
  #app-journal{--jn-bg:#F7F7F3;--jn-card:#fff;--jn-ink:#1C2821;--jn-mute:#6b7670;--jn-faint:#98a29c;--jn-line:#E7E6DF;--jn-green:#2D6B50;--jn-green-bg:#E8F1EC;
    position:fixed;inset:0;z-index:80;display:grid;grid-template-rows:56px 1fr;grid-template-columns:minmax(0,1fr);background:var(--jn-bg);
    font-family:'Hanken Grotesk',sans-serif;color:var(--jn-ink);font-size:13px;line-height:1.45}
  #app-journal[hidden]{display:none!important}
  #app-journal>header{height:56px;padding:0 20px;background:#1C2821;color:#fff;display:flex;align-items:center;gap:18px;box-sizing:border-box;overflow:hidden}
  #app-journal>header .suite-mark{margin:0 6px 0 0}
  #journal-root{display:grid;grid-template-columns:320px minmax(0,1fr);min-height:0;overflow:hidden}
  .jn-side{background:#fff;border-right:1px solid var(--jn-line);display:flex;flex-direction:column;min-height:0}
  .jn-sbox{padding:14px 14px 10px;border-bottom:1px solid var(--jn-line)}
  .jn-sbox input{width:100%;box-sizing:border-box;font:13px 'Hanken Grotesk',sans-serif;padding:9px 12px;border:1px solid var(--jn-line);border-radius:999px;background:var(--jn-bg);color:var(--jn-ink)}
  .jn-sbox input:focus{outline:none;border-color:var(--jn-green);background:#fff}
  .jn-smeta{display:flex;justify-content:space-between;gap:8px;margin-top:8px;font-size:11.5px;color:var(--jn-mute);min-height:16px}
  .jn-smeta button{font:600 10.5px 'Hanken Grotesk',sans-serif;letter-spacing:.08em;text-transform:uppercase;border:0;background:none;color:var(--jn-green);cursor:pointer;padding:0}
  .jn-chip{display:inline-flex;align-items:center;gap:6px;font:12px 'Hanken Grotesk',sans-serif;border:1px solid var(--jn-line);border-radius:999px;padding:4px 10px;background:#fff;color:var(--jn-ink);cursor:pointer;margin-top:8px}
  .jn-chip:hover{border-color:var(--jn-green);color:var(--jn-green)}
  .jn-list{overflow-y:auto;flex:1;min-height:0;padding:4px 0 40px;-webkit-overflow-scrolling:touch}
  .jn-trip>summary{list-style:none;cursor:pointer;padding:12px 16px 10px;border-top:1px solid var(--jn-line);display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 10px}
  .jn-trip:first-child>summary{border-top:0}
  .jn-trip>summary::-webkit-details-marker{display:none}
  .jn-trip>summary:hover{background:var(--jn-bg)}
  .jn-trip .nm{font-family:'Newsreader',Georgia,serif;font-size:16px;line-height:1.25;color:var(--jn-ink)}
  .jn-trip .wh{grid-column:1;font-size:11.5px;color:var(--jn-mute)}
  .jn-trip .ct{grid-row:1/3;grid-column:2;align-self:center;font:600 11px 'Hanken Grotesk',sans-serif;background:#EFEFE9;border-radius:999px;padding:3px 8px;color:var(--jn-mute);font-variant-numeric:tabular-nums}
  .jn-trip.on>summary .nm{color:var(--jn-green)}
    .jn-sub.m{letter-spacing:.06em;text-transform:none;font-weight:400;font-size:11.5px;padding:8px 16px 2px 24px}
  .jn-sub{font:600 10.5px 'Hanken Grotesk',sans-serif;letter-spacing:.14em;text-transform:uppercase;color:var(--jn-faint);padding:12px 16px 4px 24px}
  .jn-day{display:grid;grid-template-columns:92px minmax(0,1fr) auto;gap:8px;align-items:baseline;padding:6px 14px 6px 24px;cursor:pointer;color:var(--jn-ink);text-decoration:none;border-left:2px solid transparent}
  .jn-day:hover{background:var(--jn-bg)}
  .jn-day.on{background:var(--jn-green-bg);border-left-color:var(--jn-green)}
  .jn-day .d{font-size:11.5px;color:var(--jn-mute);font-variant-numeric:tabular-nums;white-space:nowrap}
  .jn-day .p{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .jn-day .ph{font-size:11px;color:var(--jn-faint);font-variant-numeric:tabular-nums;white-space:nowrap;display:inline-flex;gap:3px;align-items:center}
  .jn-day .ph svg{width:12px;height:12px;fill:none;stroke:currentColor;stroke-width:1.8}
  .jn-hit{display:block;padding:10px 16px;border-top:1px solid var(--jn-line);cursor:pointer;color:inherit;text-decoration:none}
  .jn-hit:hover{background:var(--jn-bg)}
  .jn-hit .hd{display:flex;gap:8px;align-items:baseline;font-size:11.5px;color:var(--jn-mute)}
  .jn-hit .hd b{font-weight:600;color:var(--jn-ink);font-size:13px}
  .jn-hit .sn{margin-top:3px;font-family:'Newsreader',Georgia,serif;font-size:14px;line-height:1.45;color:#3c4741}
  .jn-hit mark,.jn-body mark{background:#F3E3A6;color:inherit;border-radius:2px;padding:0 1px}
  .jn-main{overflow-y:auto;min-height:0;-webkit-overflow-scrolling:touch}
  .jn-measure{max-width:720px;margin:0 auto;padding:34px 36px 120px}
  .jn-eyebrow{display:block;font-size:.6rem;font-weight:600;letter-spacing:.16em;text-transform:uppercase;color:var(--jn-mute);margin-bottom:6px}
  .jn-measure h1{font-family:'Newsreader',Georgia,serif;font-weight:400;font-size:2.1rem;line-height:1.12;margin:0}
  .jn-tw{margin:8px 0 8px;color:var(--jn-mute);font-size:13px}
  .jn-legh{font-family:'Newsreader',Georgia,serif;font-weight:400;font-size:1.35rem;margin:46px 0 0;padding-top:18px;border-top:1px solid var(--jn-line)}
  .jn-entry{padding:30px 0 6px;border-top:1px solid var(--jn-line);margin-top:28px;scroll-margin-top:16px}
  .jn-entry.flash{animation:jnflash 1.6s ease-out}
  @keyframes jnflash{0%{background:rgba(45,107,80,.10)}100%{background:transparent}}
  .jn-when{font:600 11px 'Hanken Grotesk',sans-serif;letter-spacing:.12em;text-transform:uppercase;color:var(--jn-mute);font-variant-numeric:tabular-nums}
  .jn-when b{color:var(--jn-green);font-weight:600}
  .jn-where{font-family:'Newsreader',Georgia,serif;font-weight:400;font-size:1.55rem;line-height:1.2;margin:4px 0 12px}
  .jn-body{font-family:'Newsreader',Georgia,serif;font-size:17.5px;line-height:1.68;color:#27332c}
  .jn-body p{margin:0 0 .85em}
  .jn-body ul{margin:.2em 0 .85em 1.15em;padding:0}
  .jn-body ul ul{margin:.15em 0 .3em 1.1em}
  .jn-body li{margin:.12em 0}
  .jn-body .note{font-family:'Hanken Grotesk',sans-serif;font-size:12px;color:var(--jn-faint)}
  .jn-photos{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0 0;font-size:12px;color:var(--jn-mute)}
  .jn-photos .lib{font:12px 'Hanken Grotesk',sans-serif;border:1px solid var(--jn-line);background:#fff;border-radius:999px;padding:4px 10px;cursor:pointer;color:var(--jn-ink);display:inline-flex;gap:6px;align-items:center}
  .jn-photos .lib:hover{border-color:var(--jn-green);color:var(--jn-green)}
  .jn-photos .lib svg{width:13px;height:13px;fill:none;stroke:currentColor;stroke-width:2}
  .jn-empty{padding:60px 20px;text-align:center;color:var(--jn-mute)}
  .jn-empty h2{font-family:'Newsreader',Georgia,serif;font-weight:400;font-size:1.6rem;color:var(--jn-ink);margin:0 0 6px}
  .jn-shelf{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px;margin-top:22px}
  .jn-card{text-align:left;background:#fff;border:1px solid var(--jn-line);border-radius:12px;padding:14px 16px;cursor:pointer;font:inherit;color:inherit}
  .jn-card:hover{border-color:var(--jn-green)}
  .jn-card .nm{font-family:'Newsreader',Georgia,serif;font-size:17px;line-height:1.25}
  .jn-card .wh{font-size:12px;color:var(--jn-mute);margin-top:4px}
  .jn-priv{display:inline-flex;gap:6px;align-items:center;font-size:11.5px;color:var(--jn-faint);margin-top:14px}
  .jn-back{display:none}
  @media (max-width:760px){
    #app-journal>header{padding:0 12px}
    #journal-root{grid-template-columns:minmax(0,1fr)}
    #journal-root.reading .jn-side{display:none}
    #journal-root:not(.reading) .jn-main{display:none}
    .jn-measure{padding:14px 18px 90px}
    .jn-measure h1{font-size:1.7rem}
    .jn-back{position:sticky;top:8px;z-index:3;box-shadow:0 1px 4px rgba(28,40,33,.12);display:inline-flex;align-items:center;gap:6px;font:600 11px 'Hanken Grotesk',sans-serif;letter-spacing:.1em;text-transform:uppercase;border:1px solid var(--jn-line);background:#fff;border-radius:999px;padding:7px 12px;color:var(--jn-ink);cursor:pointer;margin-bottom:14px}
    .jn-day{grid-template-columns:88px minmax(0,1fr) auto;padding:9px 14px 9px 20px}
    .jn-body{font-size:17px}
  }`;
  document.head.appendChild(css);

  const root = () => J.root || document.getElementById('journal-root');
  const api = path => fetch(API() + path, { cache: 'no-store' }).then(r => r.json().then(j => { if (!r.ok || !j.ok) throw new Error(j.error || ('HTTP ' + r.status)); return j; }));
  const LIB_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-5-5L5 21"/></svg>';
  const CAM = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 8h3l2-3h6l2 3h3v11H4Z"/><circle cx="12" cy="13" r="3.2"/></svg>';
  const tripOf = id => (J.idx && J.idx.trips.find(t => t.id === id)) || null;
  const entryOf = id => { for (const t of (J.idx ? J.idx.trips : [])) { const e = t.entries.find(x => x.id === id); if (e) return [t, e]; } return [null, null]; };
  const photoN = e => (e.photos || []).reduce((a, p) => a + p.n, 0);

  function load() {
    J.state = 'loading'; render();
    return api('/api/journal').then(j => { J.idx = j; J.state = 'ok'; render(); })
      .catch(e => { J.state = 'down'; J.error = String(e.message || e); render(); });
  }

  // ------------------------------------------------------------------ drawing
  function sideHtml() {
    const art = articleCountry();
    const chip = art ? `<button type="button" class="jn-chip" data-act="art" data-q="${esc(art)}" title="Search the journals for the open article's country">From the open article: <b>${esc(art)}</b></button>` : '';
    const meta = J.hits ? `<span>${J.total} day${J.total === 1 ? '' : 's'} match${J.total === 1 ? 'es' : ''}${J.total > J.hits.length ? ' (first ' + J.hits.length + ')' : ''}</span><button type="button" data-act="clear">Clear</button>`
      : (J.idx ? `<span>${J.idx.trips.length} trips · ${J.idx.trips.reduce((a, t) => a + t.days, 0)} days</span>` : '<span></span>');
    let list = '';
    if (J.hits) {
      list = J.hits.length ? J.hits.map(h => `<a class="jn-hit" href="#journal" data-go="${esc(h.id)}"><div class="hd"><b>${esc(h.place)}</b><span>${esc(h.label)}</span></div><div class="sn">${h.snippet}</div><div class="hd" style="margin-top:3px"><span>${esc(h.trip_title)}</span></div></a>`).join('')
        : '<div class="jn-empty" style="padding:30px 16px">Nothing matches.</div>';
    } else if (J.idx) {
      list = J.idx.trips.map(t => {
        const big = t.entries.length > 20;
        let leg = null, mon = null;
        const days = t.entries.map(e => {
          let head = '';
          if (e.leg && e.leg !== leg) { leg = e.leg; mon = null; const lg = t.legs.find(l => l.id === e.leg); if (lg) head += `<div class="jn-sub">${esc(lg.name)}</div>`; }
          if (big && e.month && e.month !== mon) { mon = e.month; head += `<div class="jn-sub m">${esc(e.month)}</div>`; }
          const n = photoN(e);
          return head + `<a class="jn-day${J.sel === e.id ? ' on' : ''}" href="#journal" data-go="${esc(e.id)}"><span class="d">${esc(shortDate(e))}</span><span class="p">${esc(e.place)}</span><span class="ph" title="${n ? n + ' photos taken that day' : 'no photos in the index for that day'}">${n ? CAM + n : ''}</span></a>`;
        }).join('');
        return `<details class="jn-trip${J.trip === t.id ? ' on' : ''}" data-trip="${esc(t.id)}"${J.open.has(t.id) ? ' open' : ''}><summary><span class="nm">${esc(t.title)}</span><span class="wh">${esc(t.when.split(' · ')[0] || t.when)}</span><span class="ct">${t.days}</span></summary>${days}</details>`;
      }).join('');
    }
    return `<div class="jn-sbox"><input type="search" id="jn-q" placeholder="Search every day…" autocomplete="off" spellcheck="false" value="${esc(J.q)}" aria-label="Search the journals"><div class="jn-smeta">${meta}</div>${chip}</div><div class="jn-list" id="jn-list">${list}</div>`;
  }
  function shortDate(e) {
    const m = /^(\w{3}) (\d{1,2}) (\w{3}) (\d{4})$/.exec(e.label || '');
    const base = m ? `${m[1]} ${m[2]} ${m[3]}` : (e.label || '').replace(/\s\d{4}$/, '');
    return e.day ? `Day ${e.day} · ${base.replace(/^\w{3} /, '')}` : base;
  }
  function mainHtml() {
    if (J.state === 'loading' && !J.idx) return '<div class="jn-empty">Opening the journals…</div>';
    if (J.state === 'down') return `<div class="jn-empty"><h2>The journals didn't open</h2><p>${esc(J.error)}</p><p>The photo server reads Drafts/_state/journals/Travel Journals.html. <button type="button" class="jn-chip" data-act="reload">Try again</button></p></div>`;
    if (!J.trip) {
      const t = J.idx ? J.idx.trips : [];
      return `<div class="jn-measure"><span class="jn-eyebrow">Journal</span><h1>Travel journals</h1><div class="jn-tw">${t.length} trips, ${t.reduce((a, x) => a + x.days, 0)} days, ${t[t.length - 1] ? t[t.length - 1].start.slice(0, 4) : ''}–${t[0] ? t[0].end.slice(0, 4) : ''}. Read only.</div>
        <div class="jn-shelf">${t.map(x => `<button type="button" class="jn-card" data-trip-open="${esc(x.id)}"><div class="nm">${esc(x.title)}</div><div class="wh">${esc(x.when)}</div></button>`).join('')}</div>
        <div class="jn-priv">Private: served only by the editor's own server, never published.</div></div>`;
    }
    const t = tripOf(J.trip);
    if (!t) return '<div class="jn-empty">That trip is gone from the journal file.</div>';
    const body = J.bodies[t.id];
    let last = null;
    const entries = t.entries.map(e => {
      let head = '';
      if (e.leg && e.leg !== last) { last = e.leg; const lg = t.legs.find(l => l.id === e.leg); if (lg) head = `<h2 class="jn-legh">${esc(lg.name)}</h2>`; }
      const photos = (e.photos || []).map(p => `<button type="button" class="lib" data-lib="${esc(p.album)}" data-place="${esc(p.place)}" title="Open ${esc(p.album)} in the Library${p.place ? ', filtered to ' + esc(p.place) : ''}">${LIB_ICON}${p.n} photo${p.n === 1 ? '' : 's'} · ${esc(p.album)}</button>`).join('');
      const when = (e.day ? `<b>Day ${e.day}</b> · ` : '') + esc(e.label);
      return head + `<article class="jn-entry" id="jn-${esc(e.id)}" data-id="${esc(e.id)}"><div class="jn-when">${when}</div><h3 class="jn-where">${esc(e.place)}</h3><div class="jn-body">${body ? (body[e.id] || '') : '<p style="color:#98a29c">…</p>'}</div>${photos ? `<div class="jn-photos">${photos}</div>` : ''}</article>`;
    }).join('');
    return `<div class="jn-measure"><button type="button" class="jn-back" data-act="back">‹ Trips</button><span class="jn-eyebrow">Journal</span><h1>${esc(t.title)}</h1><div class="jn-tw">${esc(t.when)}</div>${entries}</div>`;
  }
  function render() {
    const r = root(); if (!r) return;
    const listEl = $('#jn-list', r), keepScroll = listEl ? listEl.scrollTop : 0;
    const focused = document.activeElement && document.activeElement.id === 'jn-q';
    const caret = focused ? document.activeElement.selectionStart : null;
    if (!r.dataset.jnDrawn) { r.innerHTML = '<aside class="jn-side" id="jn-side"></aside><main class="jn-main" id="jn-main"></main>'; r.dataset.jnDrawn = '1'; }
    $('#jn-side', r).innerHTML = sideHtml();
    const m = $('#jn-main', r), mk = J.trip + '|' + !!J.bodies[J.trip] + '|' + J.state;
    if (m.dataset.key !== mk) { m.innerHTML = mainHtml(); m.dataset.key = mk; highlight(); }
    r.classList.toggle('reading', !!J.reading);
    const nl = $('#jn-list', r); if (nl) nl.scrollTop = keepScroll;
    if (focused) { const q = $('#jn-q', r); q.focus(); try { q.setSelectionRange(caret, caret); } catch (e) {} }
  }
  function highlight() {
    const m = $('#jn-main', root()); if (!m) return;
    const words = fold(J.q).split(/\s+/).filter(w => w.length > 1);
    if (!words.length) return;
    m.querySelectorAll('.jn-body').forEach(b => {
      const walker = document.createTreeWalker(b, NodeFilter.SHOW_TEXT);
      const nodes = []; while (walker.nextNode()) nodes.push(walker.currentNode);
      nodes.forEach(n => {
        const f = fold(n.nodeValue); if (f.length !== n.nodeValue.length) return;
        const spans = [];
        words.forEach(w => { let i = f.indexOf(w); while (i >= 0) { spans.push([i, i + w.length]); i = f.indexOf(w, i + w.length); } });
        if (!spans.length) return;
        spans.sort((a, c) => a[0] - c[0]);
        const frag = document.createDocumentFragment(); let at = 0;
        spans.forEach(([a, c]) => { if (a < at) return; frag.appendChild(document.createTextNode(n.nodeValue.slice(at, a))); const mk = document.createElement('mark'); mk.textContent = n.nodeValue.slice(a, c); frag.appendChild(mk); at = c; });
        frag.appendChild(document.createTextNode(n.nodeValue.slice(at)));
        n.parentNode.replaceChild(frag, n);
      });
    });
  }

  // ------------------------------------------------------------------ moving
  function openTrip(tid, entryId) {
    J.trip = tid; J.reading = true;
    if (!J.open.has(tid)) { J.open.add(tid); store.set('open', [...J.open]); }
    if (entryId) J.sel = entryId;
    render();
    const land = () => {
      const m = $('#jn-main', root()); if (!m) return;
      if (entryId) { const el = document.getElementById('jn-' + entryId); if (el) { el.scrollIntoView({ block: 'start' }); el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash'); } }
      else m.scrollTop = 0;
      const on = $('#jn-list .jn-day.on', root()); if (on && !J.hits) on.scrollIntoView({ block: 'nearest' });
    };
    if (J.bodies[tid]) { land(); return Promise.resolve(); }
    return api('/api/journal/trip/' + encodeURIComponent(tid)).then(j => {
      const b = {}; j.entries.forEach(e => { b[e.id] = e.html; }); J.bodies[tid] = b; render(); land();
    }).catch(e => { J.error = String(e.message || e); J.state = 'down'; render(); });
  }
  function openEntry(id) { const [t] = entryOf(id); if (t) return openTrip(t.id, id); }
  let searchT = 0;
  function runSearch(q) {
    J.q = q; clearTimeout(searchT);
    if (!q.trim()) { J.hits = null; J.total = 0; render(); if (J.trip) { const m = $('#jn-main', root()); m.dataset.key = ''; render(); } return Promise.resolve(); }
    const seq = ++J.searchSeq;
    return new Promise(res => {
      searchT = setTimeout(() => api('/api/journal/search?q=' + encodeURIComponent(q)).then(j => {
        if (seq !== J.searchSeq) return res();
        J.hits = j.hits; J.total = j.total; render();
        const m = $('#jn-main', root()); if (m) { m.dataset.key = ''; render(); }
        res();
      }).catch(() => res()), 160);
    });
  }
  function articleCountry() {
    const rel = window.__articleRel || '';
    const m = /(?:^|\/)(?:Upcoming|Full Articles|Field Notes)\/([a-z0-9-]+)\//.exec(rel) || /^([a-z0-9-]+)\/[^/]+\.html$/.exec(rel);
    if (!m) return '';
    const s = m[1] === 'turkiye' ? 'turkey' : m[1];
    return s.split('-').map(w => w[0].toUpperCase() + w.slice(1)).join(' ');
  }

  // ------------------------------------------------------------------ events
  function onClick(ev) {
    const go = ev.target.closest('[data-go]');
    if (go) { ev.preventDefault(); openEntry(go.dataset.go); return; }
    const to = ev.target.closest('[data-trip-open]');
    if (to) { openTrip(to.dataset.tripOpen); return; }
    const lib = ev.target.closest('[data-lib]');
    if (lib) {
      if (window.showView) window.showView('library');
      if (window.__libOpen) window.__libOpen(lib.dataset.lib, lib.dataset.place || '');
      return;
    }
    const a = ev.target.closest('[data-act]');
    if (!a) return;
    if (a.dataset.act === 'clear') { const q = $('#jn-q', root()); if (q) q.value = ''; runSearch(''); }
    else if (a.dataset.act === 'back') { J.reading = false; render(); }
    else if (a.dataset.act === 'reload') load();
    else if (a.dataset.act === 'art') { J.q = a.dataset.q; runSearch(a.dataset.q); }
  }
  function onToggle(ev) {
    const d = ev.target; if (!d.classList || !d.classList.contains('jn-trip')) return;
    const id = d.dataset.trip;
    if (d.open === J.open.has(id)) return;                          // a redraw drawing it as it was, not a click
    if (d.open) J.open.add(id); else J.open.delete(id);
    store.set('open', [...J.open]);
    if (d.open && J.trip !== id && window.innerWidth > 760) openTrip(id);
  }
  function mount() {
    const r = root(); if (!r || r.dataset.jnMounted) return;
    J.root = r; r.dataset.jnMounted = '1';
    r.addEventListener('click', onClick);
    r.addEventListener('toggle', onToggle, true);
    r.addEventListener('input', ev => { if (ev.target.id === 'jn-q') runSearch(ev.target.value); });
    r.addEventListener('keydown', ev => { if (ev.target.id === 'jn-q' && ev.key === 'Escape') { ev.target.value = ''; runSearch(''); } });
    document.addEventListener('keydown', ev => {                    // "/" searches, as in the journal export
      const app = document.getElementById('app-journal');
      if (ev.key !== '/' || !app || app.hidden || /^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement || {}).tagName || '')) return;
      ev.preventDefault(); const q = $('#jn-q', r); if (q) q.focus();
    });
    load();
  }
  function show() { if (!root()) return; if (!J.root) mount(); else if (J.state !== 'ok') load(); else render(); }
  window.__journalShow = show;
  window.__journalSearch = q => { show(); const p = runSearch(q); const i = $('#jn-q', root()); if (i) i.value = q; return p; };
  window.__journalOpen = id => { show(); return J.idx ? openEntry(id) : load().then(() => openEntry(id)); };
  window.__journal = J;
  { const a = document.getElementById('app-journal'); if (a && !a.hidden) mount(); }
})();

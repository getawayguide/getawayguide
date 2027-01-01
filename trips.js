/* The Trips tab (Kevin, 2027-01-01: "planned trip tab (3 trips a year + pin showing for planned trips and I can choose
   years to look at past trips) + wishlist + PTO counter with map like destinations page + Philippines planned artifact
   goes in here"; "my pto is 21 days a year and include US holidays on top for savings ... 4 weeks of WFA resets in May").

   A year picker (2017 … next year) drives everything: the map (the destinations page's amCharts world map, same
   projection and colors, with pins: planned, past, wishlist), the "3 trips a year" meter, that year's trips (each with
   its PTO / WFA / holiday days and the balance before and after), the PTO and WFA panels, the wishlist and the seeded
   entries that need his call. Everything is stored by tools/trips_tab.py in the PRIVATE drafts repo
   (Drafts/_state/trips/trips.json); this file holds no personal data.

   Self-contained like queue.js: window.TRIPS_API overrides the server (tests); window.__tripsShow() is the editor's hook;
   window.__trips is the test seam. The map needs cdn.amcharts.com, as destinations.html does; without it the lists work. */
(function () {
  'use strict';
  const API = () => window.TRIPS_API || window.__SUITE_API || 'http://127.0.0.1:5003';
  const $ = (s, r) => (r || document).querySelector(s);
  const esc = x => String(x == null ? '' : x).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const store = {
    get(k, d) { try { const v = localStorage.getItem('tr:' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem('tr:' + k, JSON.stringify(v)); } catch (e) {} }
  };
  const COLORS = { planned: '#D2792A', past: '#1C2821', wish: '#3A6EA5' };
  const ISO = ('AD AE AF AG AI AL AM AO AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BW BY BZ CA CD CF CG CH CI CK CL CM CN CO CR CU CV CW CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GT GU GW GY HK HN HR HT HU ID IE IL IM IN IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SI SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TG TH TJ TL TM TN TO TR TT TV TW TZ UA UG US UY UZ VA VC VE VG VI VN VU WS XK YE YT ZA ZM ZW').split(' ');
  let DN = null; try { DN = new Intl.DisplayNames(['en'], { type: 'region' }); } catch (e) {}
  const cname = c => { if (c === 'XK') return 'Kosovo'; try { return (DN && DN.of(c)) || c; } catch (e) { return c; } };
  const NAMES = ISO.map(c => [c, cname(c)]).sort((a, b) => a[1].localeCompare(b[1]));
  const byName = n => { const f = String(n || '').trim().toLowerCase(); if (!f) return null; const hit = NAMES.find(([c, nm]) => nm.toLowerCase() === f || c.toLowerCase() === f); return hit ? hit[0] : null; };
  const flag = c => `<img class="tr-flag" src="${esc((window.__SUITE_API || API()) + '/site/Images/web/flags/' + c.toLowerCase() + '.png')}" alt="" onerror="this.remove()">`;
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const WD = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const D = s => { const [y, m, d] = s.split('-').map(Number); return new Date(Date.UTC(y, m - 1, d)); };
  const fmt = (s, year) => { if (!s) return ''; const x = D(s); return `${WD[x.getUTCDay()]} ${MON[x.getUTCMonth()]} ${x.getUTCDate()}${year ? ', ' + x.getUTCFullYear() : ''}`; };
  const range = (a, b) => { if (!a) return 'no dates'; if (!b || a === b) return fmt(a, true); const sameY = a.slice(0, 4) === b.slice(0, 4); return fmt(a, !sameY) + ' – ' + fmt(b, true); };
  const num = v => (v == null ? '' : (Math.round(v * 100) / 100).toString());
  const T = { root: null, data: null, comp: null, version: null, state: 'idle', error: '', year: null, editing: null, days: new Set(),
              planning: null, map: null, mapState: 'idle', hidden: new Set(store.get('hidden', [])), busy: false, note: '' };

  // ------------------------------------------------------------------ look (the Queue tab's language)
  const css = document.createElement('style');
  css.textContent = `
  #app-trips{--tr-bg:#F7F7F3;--tr-card:#fff;--tr-ink:#1C2821;--tr-mute:#6b7670;--tr-faint:#98a29c;--tr-line:#E7E6DF;--tr-soft:#FBFBF8;--tr-green:#2D6B50;--tr-green-bg:#E8F1EC;
    --tr-amber:#D2792A;--tr-amber-bg:#FBEEDF;--tr-blue:#3A6EA5;--tr-blue-bg:#E6EEF6;--tr-red:#B0442F;
    position:fixed;inset:0;z-index:80;display:grid;grid-template-rows:56px 1fr;grid-template-columns:minmax(0,1fr);background:var(--tr-bg);
    font-family:'Hanken Grotesk',sans-serif;color:var(--tr-ink);font-size:13px;line-height:1.45}
  #app-trips[hidden]{display:none!important}
  #app-trips>header{height:56px;padding:0 20px;background:#1C2821;color:#fff;display:flex;align-items:center;gap:18px;box-sizing:border-box;overflow:hidden}
  #app-trips>header .suite-mark{margin:0 6px 0 0}
  #trips-root{overflow-y:auto;overflow-x:hidden;min-height:0;-webkit-overflow-scrolling:touch}
  .tr-wrap{max-width:1320px;margin:0 auto;padding:22px 28px 80px;box-sizing:border-box}
  .tr-top{display:flex;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:14px}
  .tr-eyebrow{display:block;font-size:.6rem;font-weight:600;letter-spacing:.16em;text-transform:uppercase;color:var(--tr-mute);margin-bottom:4px}
  .tr-top h1{font-family:'Newsreader',Georgia,serif;font-weight:400;font-size:1.9rem;margin:0;line-height:1.15}
  .tr-spacer{flex:1}
  .tr-years{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 16px}
  .tr-chip{font:13px 'Hanken Grotesk',sans-serif;border:1px solid var(--tr-line);background:#fff;color:var(--tr-ink);border-radius:999px;padding:5px 12px;cursor:pointer;font-variant-numeric:tabular-nums;display:inline-flex;gap:6px;align-items:center}
  .tr-chip:hover{border-color:var(--tr-green);color:var(--tr-green)}
  .tr-chip.on{background:var(--tr-ink);border-color:var(--tr-ink);color:#fff}
  .tr-chip .dot{width:6px;height:6px;border-radius:50%;background:var(--tr-amber)}
  .tr-chip.none{color:var(--tr-faint)}
  .tr-btn{font:600 12.5px 'Hanken Grotesk',sans-serif;cursor:pointer;border-radius:999px;padding:7px 14px;border:1px solid var(--tr-line);background:#fff;color:var(--tr-ink);white-space:nowrap;min-height:32px}
  .tr-btn:hover{border-color:var(--tr-green);color:var(--tr-green)}
  .tr-btn.primary{background:var(--tr-green);border-color:var(--tr-green);color:#fff}
  .tr-btn.primary:hover{background:#24573F;color:#fff}
  .tr-btn.sm{padding:4px 10px;min-height:26px;font-size:12px}
  .tr-btn.ghost{border-color:transparent;background:none;color:var(--tr-mute)}
  .tr-btn.ghost:hover{color:var(--tr-red)}
  .tr-goal{display:flex;align-items:center;gap:10px;background:#fff;border:1px solid var(--tr-line);border-radius:999px;padding:6px 14px 6px 10px}
  .tr-goal .pips{display:flex;gap:4px}
  .tr-goal .pip{width:14px;height:14px;border-radius:50%;border:1.5px solid var(--tr-line);box-sizing:border-box}
  .tr-goal .pip.past{background:var(--tr-ink);border-color:var(--tr-ink)} .tr-goal .pip.planned{background:var(--tr-amber);border-color:var(--tr-amber)}
  .tr-goal b{font-weight:600}
  .tr-sum{display:grid;grid-template-columns:1.3fr 1.5fr 1fr;gap:10px;margin:0 0 14px}
  .tr-s{font:13px 'Hanken Grotesk',sans-serif;text-align:left;cursor:pointer;display:grid;gap:2px;background:#fff;border:1px solid var(--tr-line);border-left:3px solid var(--c);border-radius:10px;padding:8px 12px;text-decoration:none;color:var(--tr-ink);font-variant-numeric:tabular-nums}
  .tr-s:hover{border-color:var(--c)}
  .tr-s.pto{--c:var(--tr-green)} .tr-s.wfa{--c:#8FB0D3} .tr-s.hol{--c:#E8B98A}
  .tr-s .h{font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--tr-mute)}
  .tr-s .h span,.tr-s .v span{font-weight:400;letter-spacing:0;text-transform:none;color:var(--tr-faint)}
  .tr-s b{font-weight:600}
  @media (max-width:760px){.tr-sum{grid-template-columns:minmax(0,1fr)}}
  .tr-mapcard{background:#fff;border:1px solid var(--tr-line);border-radius:12px;overflow:hidden;position:relative}
  #tr-map{height:440px;background:#f7f7f3;position:relative}
  /* planned trips' pins carry an always-open name tab (Kevin 01-01: "similar to like the speech bubble format we use on the
     destinations page. So it kind of always shows"): destinations.html's #map-tab look */
  .tr-bubs{position:absolute;inset:0;pointer-events:none;z-index:4;overflow:hidden}
  .tr-bub{position:absolute;transform:translate(-50%,calc(-100% - 15px));background:#1C2821;border-radius:6px;padding:7px 11px;box-shadow:0 2px 8px rgba(0,0,0,.28);white-space:nowrap;pointer-events:auto;cursor:pointer}
  .tr-bub .mt-row{display:flex;align-items:center;gap:8px}
  .tr-bub img{width:16px;height:12px;border-radius:1px;display:block;flex:0 0 auto}
  .tr-bub .mt-name{color:#fff;font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:13px;font-weight:400;line-height:1.3}
  .tr-bub .mt-sub{color:rgba(255,255,255,.62);font-family:Hanken Grotesk,Helvetica,Arial,sans-serif;font-size:9px;text-transform:uppercase;letter-spacing:.1em;margin-top:2px}
  .tr-bub::after{content:'';position:absolute;left:calc(50% + var(--ax, 0px));bottom:-6px;transform:translateX(-50%);border-left:6px solid transparent;border-right:6px solid transparent;border-top:6px solid #1C2821}
  .tr-bub.flip{transform:translate(-50%,15px)}
  .tr-bub.flip::after{bottom:auto;top:-6px;border-top:none;border-bottom:6px solid #1C2821}
  .tr-legend{display:flex;gap:14px;flex-wrap:wrap;align-items:center;padding:10px 14px;border-top:1px solid var(--tr-line);font-size:12px;color:var(--tr-mute)}
  .tr-legend button{font:12px 'Hanken Grotesk',sans-serif;border:0;background:none;cursor:pointer;color:var(--tr-ink);display:inline-flex;align-items:center;gap:6px;padding:2px 0}
  .tr-legend button.off{opacity:.4;text-decoration:line-through}
  .tr-legend i{display:inline-block;width:10px;height:10px;border-radius:50%;border:2px solid #fff;box-shadow:0 0 0 1px rgba(0,0,0,.12)}
  .tr-legend s{display:inline-block;width:12px;height:9px;border-radius:2px;text-decoration:none}
  .tr-mapmsg{position:absolute;inset:0;display:grid;place-items:center;color:var(--tr-mute);text-align:center;padding:20px}
  .tr-cols{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:26px;align-items:start;margin-top:22px}
  .tr-col>h2,.tr-panel>h2{display:flex;align-items:baseline;gap:10px;font:600 13px 'Hanken Grotesk',sans-serif;margin:0 0 10px;color:var(--tr-ink);flex-wrap:wrap}
  .tr-col>h2 span,.tr-panel>h2 span{font-weight:400;color:var(--tr-mute)}
  .tr-card{background:#fff;border:1px solid var(--tr-line);border-radius:12px;padding:14px 16px;position:relative}
  .tr-card+.tr-card{margin-top:12px}
  .tr-card.planned{border-left:3px solid var(--tr-amber)}
  .tr-card .nm{font-family:'Newsreader',Georgia,serif;font-size:1.3rem;line-height:1.2;margin:0 0 2px}
  .tr-card .wh{color:var(--tr-mute);font-variant-numeric:tabular-nums}
  .tr-tags{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 0}
  .tr-tag{font:600 11px 'Hanken Grotesk',sans-serif;border-radius:999px;padding:3px 8px;background:#EFEFE9;color:var(--tr-mute)}
  .tr-tag.planned{background:var(--tr-amber-bg);color:#9A5416} .tr-tag.inferred{background:var(--tr-blue-bg);color:var(--tr-blue)}
  .tr-cs{display:flex;flex-wrap:wrap;gap:4px 12px;margin-top:8px;color:var(--tr-ink)}
  .tr-cs span{display:inline-flex;align-items:center;gap:5px}
  .tr-flag{width:16px;height:12px;border-radius:1px;object-fit:cover}
  .tr-why{margin-top:6px;font-size:12px;color:var(--tr-faint)}
  .tr-nums{display:flex;gap:6px 16px;flex-wrap:wrap;margin-top:10px;font-variant-numeric:tabular-nums}
  .tr-nums b{font-weight:600}
  .tr-nums .k{display:inline-flex;align-items:center;gap:5px}
  .tr-nums .k::before{content:'';width:8px;height:8px;border-radius:2px;background:var(--c)}
  .tr-acts{display:flex;gap:6px;margin-top:10px;flex-wrap:wrap}
  .tr-link{display:flex;gap:12px;align-items:center;margin-top:12px;padding:10px 12px;border:1px solid var(--tr-line);border-radius:10px;background:var(--tr-soft);text-decoration:none;color:inherit}
  .tr-link:hover{border-color:var(--tr-green)}
  .tr-link .ic{width:34px;height:34px;border-radius:8px;background:var(--tr-amber-bg);display:grid;place-items:center;flex:none}
  .tr-link .ic svg{width:18px;height:18px;stroke:#9A5416;fill:none;stroke-width:2}
  .tr-link .lt{font-weight:600} .tr-link .ls{font-size:12px;color:var(--tr-mute)}
  .tr-strip{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:4px;margin-top:10px;max-width:440px}
  .tr-dc{border:1px solid var(--tr-line);border-radius:7px;padding:3px 0 4px;text-align:center;font:11px/1.2 'Hanken Grotesk',sans-serif;background:#fff;color:var(--tr-ink);cursor:pointer;font-variant-numeric:tabular-nums}
  .tr-dc b{display:block;font-size:13px;font-weight:600}
  .tr-dc.pto{background:var(--tr-green);border-color:var(--tr-green);color:#fff}
  .tr-dc.wfa{background:var(--tr-blue-bg);border-color:#BCD0E6;color:var(--tr-blue)}
  .tr-dc.work{background:#fff;color:var(--tr-mute);border-style:dashed}
  .tr-dc.off{background:transparent;color:var(--tr-mute);cursor:default;border-style:dotted}
  .tr-dc.weekend{background:transparent;color:var(--tr-faint);cursor:default;border-color:transparent}
  .tr-dc.holiday{background:var(--tr-amber-bg);border-color:#F0D2B2;color:#9A5416;cursor:default}
  .tr-hint{font-size:12px;color:var(--tr-faint);margin-top:6px}
  .tr-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 12px;margin-top:10px}
  .tr-form label{display:grid;gap:4px;font-size:12px;color:var(--tr-mute)}
  .tr-form label.wide{grid-column:1/-1}
  .tr-in{font:13px 'Hanken Grotesk',sans-serif;padding:7px 10px;border:1px solid var(--tr-line);border-radius:8px;background:#fff;color:var(--tr-ink);min-width:0;box-sizing:border-box;width:100%}
  .tr-in:focus{outline:none;border-color:var(--tr-green)}
  .tr-ccs{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
  .tr-cchip{display:inline-flex;gap:5px;align-items:center;border:1px solid var(--tr-line);border-radius:999px;padding:2px 4px 2px 8px;background:#fff;font-size:12px}
  .tr-cchip button{border:0;background:none;cursor:pointer;color:var(--tr-faint);font-size:14px;line-height:1;padding:0 3px}
  .tr-panel{background:#fff;border:1px solid var(--tr-line);border-radius:12px;padding:14px 16px}
  .tr-panel+.tr-panel{margin-top:14px}
  .tr-stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin:6px 0 10px}
  .tr-stat{background:var(--tr-soft);border:1px solid var(--tr-line);border-radius:10px;padding:8px 10px}
  .tr-stat .tr-n{font-family:'Newsreader',Georgia,serif;font-size:1.5rem;line-height:1.1;font-variant-numeric:tabular-nums}
  .tr-stat .tr-l{font-size:11.5px;color:var(--tr-mute)}
  .tr-stat.neg .tr-n{color:var(--tr-red)}
  .tr-bar{display:flex;height:10px;border-radius:999px;overflow:hidden;background:#EFEFE9;margin:4px 0 8px}
  .tr-bar span{display:block;height:100%}
  .tr-set{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px 12px;margin-top:10px;padding-top:10px;border-top:1px solid var(--tr-line)}
  .tr-set label{display:grid;gap:3px;font-size:12px;color:var(--tr-mute)}
  .tr-set label.row{display:flex;align-items:center;gap:8px;grid-column:1/-1;color:var(--tr-ink)}
  .tr-placeholder{color:var(--tr-amber);font-weight:600}
  .tr-assume{font-size:11.5px;color:var(--tr-faint);margin-top:8px;line-height:1.5}
  .tr-per{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 10px;padding:8px 0;border-top:1px solid var(--tr-line);font-variant-numeric:tabular-nums}
  .tr-per:first-of-type{border-top:0}
  .tr-per .s{font-size:12px;color:var(--tr-mute)}
  .tr-wish{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:8px;align-items:center;padding:8px 0;border-top:1px solid var(--tr-line)}
  .tr-wish:first-child{border-top:0}
  .tr-wish .wn{font-weight:600} .tr-wish .wt{font-size:12px;color:var(--tr-mute)}
  .tr-wish .wa{display:flex;gap:2px;align-items:center}
  .tr-wish .mv{border:0;background:none;cursor:pointer;color:var(--tr-faint);font-size:14px;padding:2px 5px;border-radius:6px}
  .tr-wish .mv:hover{color:var(--tr-ink);background:var(--tr-bg)}
  .tr-wish .mv[disabled]{opacity:.3;cursor:default}
  .tr-wplan{grid-column:1/-1;display:flex;gap:6px;flex-wrap:wrap;align-items:center;padding:4px 0 2px}
  .tr-wadd{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,1.4fr) 76px auto;gap:6px;margin-top:10px}
  .tr-unc{padding:10px 0;border-top:1px solid var(--tr-line)} .tr-unc:first-of-type{border-top:0}
  .tr-unc .ut{font-weight:600} .tr-unc .uw{font-size:12px;color:var(--tr-mute);margin:2px 0 6px}
  .tr-empty{padding:18px;text-align:center;color:var(--tr-mute);background:#fff;border:1px dashed var(--tr-line);border-radius:12px}
  .tr-note{position:fixed;left:50%;bottom:20px;transform:translateX(-50%);background:#1C2821;color:#fff;border-radius:999px;padding:8px 16px;font-size:13px;z-index:90;box-shadow:0 4px 14px rgba(0,0,0,.2)}
  .tr-note.err{background:var(--tr-red)}
  @media (max-width:980px){.tr-cols{grid-template-columns:minmax(0,1fr)}}
  @media (max-width:760px){
    #app-trips>header{padding:0 12px}
    .tr-wrap{padding:14px 14px 80px}
    #tr-map{height:260px}
    .tr-stats{grid-template-columns:repeat(2,minmax(0,1fr))}
    .tr-form,.tr-set{grid-template-columns:minmax(0,1fr)}
    .tr-wadd{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
    .tr-years{flex-wrap:nowrap;overflow-x:auto;padding-bottom:4px;-webkit-overflow-scrolling:touch}
    .tr-chip{flex:none}
  }`;
  document.head.appendChild(css);

  const root = () => T.root || document.getElementById('trips-root');
  function api(body) {
    const init = body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : { cache: 'no-store' };
    return fetch(API() + '/api/trips', init).then(r => r.json().then(j => {
      if (r.status === 409 && j.stale) { take(j); throw new Error(j.error); }
      if (!r.ok || !j.ok) throw new Error(j.error || ('HTTP ' + r.status));
      return j;
    }));
  }
  function take(j) { T.data = j.data; T.comp = j.computed; T.version = j.version; }
  function load() {
    T.state = 'loading'; render();
    return api().then(j => { take(j); T.state = 'ok'; if (T.year == null) T.year = defaultYear(); render(); })
      .catch(e => { T.state = 'down'; T.error = String(e.message || e); render(); });
  }
  function op(body, okMsg) {
    if (T.busy) return Promise.resolve();
    T.busy = true;
    return api(Object.assign({ version: T.version }, body)).then(j => { take(j); T.busy = false; if (okMsg) toast(okMsg); render(); return j; })
      .catch(e => { T.busy = false; toast(String(e.message || e), true); render(); });
  }
  function toast(msg, err) {
    let n = document.querySelector('.tr-note'); if (!n) { n = document.createElement('div'); n.className = 'tr-note'; document.body.appendChild(n); }
    n.textContent = msg; n.classList.toggle('err', !!err); n.hidden = false;
    clearTimeout(toast._t); toast._t = setTimeout(() => { n.hidden = true; }, 2600);
  }

  // ------------------------------------------------------------------ the year
  const thisYear = () => +(T.comp ? T.comp.today.slice(0, 4) : new Date().getFullYear());
  function defaultYear() {
    const y = thisYear();
    const planned = (T.data.trips || []).filter(t => t.status === 'planned' && t.start && t.start.slice(0, 4) >= String(y)).map(t => +t.start.slice(0, 4));
    return planned.length ? Math.min(...planned) : y;
  }
  function years() {
    const ys = new Set([2017]); const last = thisYear() + 1;
    for (let y = 2017; y <= last; y++) ys.add(y);
    (T.data.trips || []).forEach(t => { if (t.start) ys.add(+t.start.slice(0, 4)); if (t.end) ys.add(+t.end.slice(0, 4)); });
    (T.data.wishlist || []).forEach(w => { if (w.year) ys.add(+w.year); });
    return [...ys].sort((a, b) => a - b);
  }
  const inYear = (t, y) => y === 'all' || (t.start && t.end && t.start.slice(0, 4) <= String(y) && t.end.slice(0, 4) >= String(y));
  const tripsOf = y => (T.data.trips || []).filter(t => inYear(t, y)).sort((a, b) => (a.start || '').localeCompare(b.start || ''));

  // ------------------------------------------------------------------ drawing
  function topHtml() {
    const y = T.year, Y = T.comp.years[String(y)] || { trips: 0, past_trips: 0, planned_trips: 0 };
    const goal = (T.data.settings.goal || 3);
    const started = (T.data.trips || []).filter(t => t.start && t.start.slice(0, 4) === String(y));
    const past = started.filter(t => t.status !== 'planned').length, planned = started.length - past;
    const pips = Array.from({ length: Math.max(goal, started.length) }, (_, i) => `<span class="pip ${i < past ? 'past' : (i < past + planned ? 'planned' : '')}"></span>`).join('');
    const goalTxt = y === 'all' ? `${(T.data.trips || []).length} trips since 2017` : `<b>${started.length}</b> of ${goal} trips${planned ? ` · ${planned} planned` : ''} in ${y}`;
    const chips = ['all'].concat(years()).map(v => {
      const n = v === 'all' ? 1 : tripsOf(v).length;
      const hasPlan = v !== 'all' && (T.data.trips || []).some(t => t.status === 'planned' && inYear(t, v));
      return `<button type="button" class="tr-chip${String(T.year) === String(v) ? ' on' : ''}${n ? '' : ' none'}" data-year="${v}">${v === 'all' ? 'All' : v}${hasPlan ? '<span class="dot" title="has a planned trip"></span>' : ''}</button>`;
    }).join('');
    return `<div class="tr-top"><div><span class="tr-eyebrow">Trips</span><h1>${y === 'all' ? 'Every trip' : 'Trips in ' + y}</h1></div><div class="tr-spacer"></div>
      ${y === 'all' ? '' : `<div class="tr-goal" title="Goal: ${goal} trips a year (a trip counts in the year it starts)"><div class="pips">${pips}</div><span>${goalTxt}</span></div>`}
      <button type="button" class="tr-btn primary" data-act="new">+ Planned trip</button></div>
      <div class="tr-years" role="tablist" aria-label="Year">${chips}</div>${sumHtml()}`;
  }
  function sumHtml() {                                  // PTO and WFA side by side, for the year picked (details below)
    const y = T.year === 'all' ? thisYear() : T.year, Y = T.comp.years[String(y)] || {}, p = T.data.settings.pto;
    const per = (T.comp.wfa_periods || []).filter(x => x.start.slice(0, 4) <= String(y) && x.end.slice(0, 4) >= String(y));
    const w = per.length ? per[0] : null, w2 = per[1];
    const endBal = Y.balance_end;
    const wTxt = x => x && x.left != null ? `<b>${num(x.left)}</b> of ${num(x.allowance)} left <span>to ${esc(fmt(x.end))}</span>` : 'set the yearly days';
    return `<div class="tr-sum">
      <button type="button" data-jump="tr-pto" class="tr-s pto"><span class="h">PTO ${y}</span><span class="v"><b>${Y.pto_used || 0}</b> used · <b>${Y.pto_planned || 0}</b> planned · ${endBal != null ? `<b${endBal < 0 ? ' style="color:var(--tr-red)"' : ''}>${num(endBal)}</b> left on Dec 31` : (p.annual == null ? 'set your days' : 'set a balance')}</span></button>
      <button type="button" data-jump="tr-wfa" class="tr-s wfa"><span class="h">WFA <span>resets ${esc(MON[(+T.data.settings.wfa.reset_month || 5) - 1])} ${+T.data.settings.wfa.reset_day || 1}</span></span><span class="v">${wTxt(w)}${w2 ? ` · then ${wTxt(w2)}` : ''}</span></button>
      <button type="button" data-jump="tr-pto" class="tr-s hol"><span class="h">Saved by US holidays</span><span class="v"><b>${Y.holidays_saved || 0}</b> trip day${(Y.holidays_saved || 0) === 1 ? '' : 's'} in ${y}</span></button></div>`;
  }
  function mapHtml() {
    const lg = [['planned', 'Planned', COLORS.planned], ['past', 'Past trips', COLORS.past], ['wish', 'Wishlist', COLORS.wish]]
      .map(([k, l, c]) => `<button type="button" data-layer="${k}" class="${T.hidden.has(k) ? 'off' : ''}"><i style="background:${c}"></i>${l}</button>`).join('');
    return `<div class="tr-mapcard"><div id="tr-map"></div>${T.mapState === 'failed' ? '<div class="tr-mapmsg">The map needs cdn.amcharts.com (the same map the destinations page uses). The lists below work without it.</div>' : ''}
      <div class="tr-legend">${lg}<span class="tr-spacer"></span><span><s style="background:#2D6B50"></s> written up</span><span><s style="background:#c8ddd5"></s> visited</span></div></div>`;
  }
  function tripCard(t) {
    const c = T.comp.trips[t.id] || { counts: {}, days: [] };
    const k = c.counts || {};
    const planned = t.status === 'planned';
    const cs = (t.countries || []).map(cc => `<span>${flag(cc)}${esc(cname(cc))}</span>`).join('');
    const bal = c.balance_before != null ? ` · <span title="PTO balance the morning the trip starts, and after it">balance ${num(c.balance_before)} → <b>${num(c.balance_after)}</b></span>` : '';
    const nums = c.days.length && t.leave === false ? `<div class="tr-nums"><span class="tr-hint" style="margin:0">Not counted as PTO or WFA${t.inferred ? ' (a trip from before this tab)' : ''}. Edit it to count its weekdays.</span>${k.holiday ? '' : ''}</div>` : c.days.length ? `<div class="tr-nums"><span class="k" style="--c:var(--tr-green)"><b>${k.pto || 0}</b> PTO</span><span class="k" style="--c:#BCD0E6"><b>${k.wfa || 0}</b> WFA</span>${k.work ? `<span class="k" style="--c:#ddd"><b>${k.work}</b> working</span>` : ''}<span class="k" style="--c:#F0D2B2"><b>${k.holiday || 0}</b> saved by US holidays</span><span class="k" style="--c:#EFEFE9">${k.weekend || 0} weekend days</span>${bal}</div>` : '';
    const link = t.link ? `<a class="tr-link" href="${esc(t.link.url)}" target="_blank" rel="noopener noreferrer"><span class="ic"><svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="17" rx="2"/><path d="M3 9h18M8 2v4M16 2v4"/></svg></span><span><span class="lt">${esc(t.link.label || 'Trip plan')} ↗</span><br><span class="ls">${esc(t.link.note || 'Opens in a new tab')}</span></span></a>` : '';
    const strip = T.days.has(t.id) ? `<div class="tr-strip">${c.days.map((dd, i) => {
      const x = D(dd.date), lab = dd.kind === 'holiday' ? dd.holiday : (dd.kind === 'weekend' ? 'weekend' : dd.kind.toUpperCase() + ': click to change');
      return `<button type="button" class="tr-dc ${dd.kind}" data-day="${dd.date}" data-trip="${esc(t.id)}" title="${esc(fmt(dd.date, true) + ' · ' + lab)}"${i === 0 ? ` style="grid-column-start:${(x.getUTCDay() + 6) % 7 + 1}"` : ''}${dd.kind === 'weekend' || dd.kind === 'holiday' || dd.kind === 'off' ? ' disabled' : ''}>${WD[x.getUTCDay()][0]}<b>${x.getUTCDate()}</b>${dd.kind === 'pto' ? 'PTO' : dd.kind === 'wfa' ? 'WFA' : dd.kind === 'work' ? 'work' : dd.kind === 'holiday' ? 'hol' : ''}</button>`; }).join('')}</div>
      <div class="tr-hint">Click a weekday to switch it PTO → WFA → working → PTO. Weekends and US holidays cost nothing.</div>` : '';
    const form = T.editing === t.id ? formHtml(t) : '';
    return `<div class="tr-card${planned ? ' planned' : ''}" id="tr-card-${esc(t.id)}" data-id="${esc(t.id)}"><div class="nm">${esc(t.title)}</div><div class="wh">${esc(range(t.start, t.end))}${c.days.length ? ' · ' + c.days.length + ' days' : ''}</div>
      <div class="tr-tags">${planned ? '<span class="tr-tag planned">Planned</span>' : '<span class="tr-tag">Past</span>'}${t.inferred ? '<span class="tr-tag inferred" title="Added from your journals and photo albums; edit or delete it">Inferred</span>' : ''}</div>
      ${cs ? `<div class="tr-cs">${cs}</div>` : ''}${t.inferred && t.why ? `<div class="tr-why">From ${esc(t.why)}</div>` : ''}${t.note ? `<div class="tr-why" style="color:var(--tr-mute)">${esc(t.note)}</div>` : ''}
      ${nums}${link}${strip}
      ${form || `<div class="tr-acts"><button type="button" class="tr-btn sm" data-act="days">${T.days.has(t.id) ? 'Hide days' : 'Days'}</button><button type="button" class="tr-btn sm" data-act="edit">Edit</button><button type="button" class="tr-btn sm ghost" data-act="del">Delete</button></div>`}</div>`;
  }
  function formHtml(t) {
    const isNew = !t.id;
    const cs = (T.form && T.form.countries) || t.countries || [];
    return `<form class="tr-form" data-form="${isNew ? 'new' : esc(t.id)}">
      <label class="wide">Title<input class="tr-in" name="title" value="${esc(t.title || '')}" required></label>
      <label>Starts<input class="tr-in" type="date" name="start" value="${esc(t.start || '')}"></label>
      <label>Ends<input class="tr-in" type="date" name="end" value="${esc(t.end || '')}"></label>
      <label>Status<select class="tr-in" name="status"><option value="planned"${t.status !== 'past' ? ' selected' : ''}>Planned</option><option value="past"${t.status === 'past' ? ' selected' : ''}>Past</option></select></label>
      <label>Add a country<input class="tr-in" name="cadd" list="tr-countries" placeholder="Type a country, Enter"></label>
      <div class="wide tr-ccs" style="grid-column:1/-1">${cs.map(c => `<span class="tr-cchip">${flag(c)}${esc(cname(c))}<button type="button" data-cdel="${c}" aria-label="Remove ${esc(cname(c))}">×</button></span>`).join('') || '<span class="tr-hint" style="margin:0">No countries yet</span>'}</div>
      <label class="wide" style="display:flex;gap:8px;align-items:center;color:var(--tr-ink)"><input type="checkbox" name="leave"${t.leave === false ? '' : ' checked'}> Takes time off work (its weekdays count as PTO, or WFA where you mark them)</label>
      <label class="wide">Note<input class="tr-in" name="note" value="${esc(t.note || '')}"></label>
      <label>Link (https://)<input class="tr-in" name="url" value="${esc(t.link ? t.link.url : '')}" placeholder="a trip plan, a booking"></label>
      <label>Link label<input class="tr-in" name="label" value="${esc(t.link ? t.link.label : '')}"></label>
      <div class="tr-acts" style="grid-column:1/-1"><button type="submit" class="tr-btn primary sm">${isNew ? 'Add trip' : 'Save'}</button><button type="button" class="tr-btn sm" data-act="cancel">Cancel</button></div></form>`;
  }
  function ptoHtml() {
    const s = T.data.settings, p = s.pto, y = T.year === 'all' ? thisYear() : T.year;
    const Y = T.comp.years[String(y)] || {};
    const annual = p.annual, bal = T.comp.balance;
    const endBal = Y.balance_end;
    const used = Y.pto_used || 0, planned = Y.pto_planned || 0;
    const tot = Math.max(1, (annual || 0), used + planned + Math.max(0, endBal || 0));
    const bar = `<div class="tr-bar" title="used · planned · left at the end of ${y}"><span style="width:${used / tot * 100}%;background:var(--tr-ink)"></span><span style="width:${planned / tot * 100}%;background:var(--tr-green)"></span><span style="width:${Math.max(0, endBal || 0) / tot * 100}%;background:#c8ddd5"></span></div>`;
    const holNames = (Y.holiday_names || []).join(', ');
    return `<div class="tr-panel" id="tr-pto"><h2>PTO <span>${y}</span></h2>
      <div class="tr-stats"><div class="tr-stat"><div class="tr-n">${annual == null ? '<span class="tr-placeholder">15?</span>' : num(annual)}</div><div class="tr-l">${annual == null ? 'a year: set your number' : 'a year, accrued ' + (p.accrual === 'yearly' ? 'each Jan 1' : p.accrual === 'daily' ? 'daily' : 'monthly')}</div></div>
      <div class="tr-stat"><div class="tr-n">${used}</div><div class="tr-l">used</div></div><div class="tr-stat"><div class="tr-n">${planned}</div><div class="tr-l">planned</div></div>
      <div class="tr-stat${endBal != null && endBal < 0 ? ' neg' : ''}"><div class="tr-n">${endBal != null ? num(endBal) : '–'}</div><div class="tr-l">${endBal != null ? 'left on Dec 31' : 'left: set a balance'}</div></div></div>
      ${bar}
      <div class="tr-nums"><span class="k" style="--c:#F0D2B2"><b>${Y.holidays_saved || 0}</b> trip day${(Y.holidays_saved || 0) === 1 ? '' : 's'} saved by US holidays${holNames ? ' (' + esc(holNames) + ')' : ''}</span>${bal && bal.today != null ? `<span title="${bal.today_estimated ? 'Worked back from the balance you entered: its accruals taken off, the PTO booked in between added back' : ''}">Balance today${bal.today_estimated ? ' (estimated)' : ''}: <b>${num(bal.today)}</b></span>` : ''}</div>
      <form class="tr-set" data-form="pto">
        <label>Days a year<input class="tr-in" name="annual" type="number" min="0" step="0.5" value="${annual == null ? '' : annual}" placeholder="15 (set your number)"></label>
        <label>Accrual<select class="tr-in" name="accrual"><option value="daily"${p.accrual === 'daily' ? ' selected' : ''}>Daily (a 365th each day)</option><option value="monthly"${p.accrual !== 'yearly' && p.accrual !== 'daily' ? ' selected' : ''}>Monthly (a twelfth on the 1st)</option><option value="yearly"${p.accrual === 'yearly' ? ' selected' : ''}>All on Jan 1</option></select></label>
        <label>Balance on<input class="tr-in" name="sdate" type="date" value="${esc(p.snapshot ? p.snapshot.date : '')}"></label>
        <label>Days available that morning<input class="tr-in" name="sbal" type="number" step="0.25" value="${p.snapshot ? p.snapshot.balance : ''}"></label>
        <label class="row"><input type="checkbox" name="hol"${p.holidays_free !== false ? ' checked' : ''}> US federal holidays are days off on top (a trip day on one costs no PTO)</label>
        <div style="grid-column:1/-1"><button type="submit" class="tr-btn sm">Save PTO settings</button></div></form>
      <div class="tr-assume">Assumed: the balance grows ${p.accrual === 'daily' ? 'by a 365th of the yearly days every day' : p.accrual === 'yearly' ? 'by the yearly days each Jan 1' : 'by a twelfth of the yearly days on the 1st of each month'} after the balance date. No cap on carry-over, and PTO is counted on weekdays only.</div></div>`;
  }
  function wfaHtml() {
    const s = T.data.settings.wfa, y = T.year === 'all' ? thisYear() : T.year;
    const per = (T.comp.wfa_periods || []).filter(p => p.start.slice(0, 4) <= String(y) && p.end.slice(0, 4) >= String(y));
    const rows = per.map(p => `<div class="tr-per"><span>${esc(fmt(p.start, true))} – ${esc(fmt(p.end, true))}<br><span class="s">resets ${esc(fmt(p.resets, true))}${p.prior ? ' · ' + num(p.prior) + ' used outside these trips' : ''}</span></span>
      <span style="text-align:right"><b>${num(p.used)}</b> used · <b>${num(p.planned)}</b> planned<br><span class="s">${p.left == null ? 'set the yearly days' : '<b style="color:' + (p.left < 0 ? 'var(--tr-red)' : 'var(--tr-ink)') + '">' + num(p.left) + '</b> of ' + num(p.allowance) + ' left'}</span></span></div>`).join('');
    const months = MON.map((m, i) => `<option value="${i + 1}"${+s.reset_month === i + 1 ? ' selected' : ''}>${m}</option>`).join('');
    const py = per.length ? per[per.length - 1].start.slice(0, 4) : String(y);
    return `<div class="tr-panel" id="tr-wfa"><h2>Work from anywhere <span>${s.days == null ? 'set your days' : num(s.days) + ' workdays a year'}</span></h2>${rows}
      <form class="tr-set" data-form="wfa">
        <label>Workdays a year<input class="tr-in" name="days" type="number" min="0" value="${s.days == null ? '' : s.days}" placeholder="20 = 4 weeks"></label>
        <label>Resets on<span style="display:flex;gap:6px"><select class="tr-in" name="rm">${months}</select><input class="tr-in" name="rd" type="number" min="1" max="28" value="${s.reset_day || 1}" style="width:64px"></span></label>
        <label class="row" style="display:grid;grid-template-columns:auto 80px;align-items:center">Used outside these trips since ${esc(fmt((per[per.length - 1] || {}).start || (y + '-05-01'), true))}<input class="tr-in" name="prior" data-py="${py}" type="number" min="0" value="${(s.prior || {})[py] || ''}"></label>
        <div style="grid-column:1/-1"><button type="submit" class="tr-btn sm">Save WFA settings</button></div></form>
      <div class="tr-assume">A trip's weekday is PTO unless you mark it WFA or working (Days on the trip).</div></div>`;
  }
  function wishHtml() {
    const w = T.data.wishlist || [];
    const rows = w.map((x, i) => `<div class="tr-wish" data-wid="${esc(x.id)}"><span>${flag(x.country)}</span><span><span class="wn">${esc(cname(x.country))}</span>${x.year ? ` <span class="wt">· ${x.year}</span>` : ''}${x.note ? `<br><span class="wt">${esc(x.note)}</span>` : ''}</span>
      <span class="wa"><button type="button" class="mv" data-wmove="-1" ${i === 0 ? 'disabled' : ''} aria-label="Move up">↑</button><button type="button" class="mv" data-wmove="1" ${i === w.length - 1 ? 'disabled' : ''} aria-label="Move down">↓</button>
      <button type="button" class="tr-btn sm" data-act="plan">Plan it</button><button type="button" class="mv" data-act="wdel" aria-label="Remove">×</button></span>
      ${T.planning === x.id ? `<form class="tr-wplan" data-form="plan"><input class="tr-in" type="date" name="start" style="width:auto" required> to <input class="tr-in" type="date" name="end" style="width:auto" required><input class="tr-in" name="title" placeholder="Title" value="${esc(x.note || cname(x.country))}" style="width:auto;flex:1"><button class="tr-btn primary sm" type="submit">Make it a planned trip</button></form>` : ''}</div>`).join('');
    return `<div class="tr-panel" id="tr-wish"><h2>Wishlist <span>${w.length} place${w.length === 1 ? '' : 's'}</span></h2>${rows || '<div class="tr-hint">Nothing yet. Add a country below.</div>'}
      <form class="tr-wadd" data-form="wish"><input class="tr-in" name="country" list="tr-countries" placeholder="Country" required><input class="tr-in" name="note" placeholder="Note (optional)"><input class="tr-in" name="year" type="number" min="2000" max="2100" placeholder="Year"><button class="tr-btn sm" type="submit">Add</button></form></div>`;
  }
  function unclearHtml() {
    const u = T.data.unclear || [];
    if (!u.length) return '';
    return `<div class="tr-panel" id="tr-unclear"><h2>Needs your call <span>left off the map</span></h2>${u.map(x => `<div class="tr-unc" data-uid="${esc(x.id)}"><div class="ut">${esc(x.title)}</div><div class="uw">${esc(x.why)}</div>
      <div class="tr-acts" style="margin-top:0">${(x.options || []).map((o, i) => `<button type="button" class="tr-btn sm" data-uopt="${i}">Add: ${esc(o.label)}</button>`).join('')}<button type="button" class="tr-btn sm ghost" data-uopt="">Leave out</button></div></div>`).join('')}</div>`;
  }
  function render() {
    const r = root(); if (!r) return;
    if (T.state !== 'ok' || !T.data) {
      r.innerHTML = T.state === 'down' ? `<div class="tr-wrap"><div class="tr-empty"><b>The trips didn't open.</b><br>${esc(T.error)}<br><br><button type="button" class="tr-btn" data-act="reload">Try again</button></div></div>` : '<div class="tr-wrap"><div class="tr-empty">Opening your trips…</div></div>';
      return;
    }
    const y = T.year;
    const list = tripsOf(y);
    const newForm = T.editing === 'new' ? `<div class="tr-card planned">${formHtml({ status: 'planned', title: '', countries: [] })}</div>` : '';
    const scroll = r.scrollTop;
    const focus = document.activeElement && r.contains(document.activeElement) && document.activeElement.name ? [document.activeElement.closest('form') && document.activeElement.closest('form').dataset.form, document.activeElement.name] : null;
    const mapEl = T.map && $('#tr-map', r);
    r.innerHTML = `<div class="tr-wrap">${topHtml()}<div id="tr-mapslot"></div>
      <div class="tr-cols"><div class="tr-col"><h2>${y === 'all' ? 'Every trip' : 'Trips in ' + y} <span>${list.length}</span></h2>${newForm}${list.map(tripCard).join('') || (newForm ? '' : `<div class="tr-empty">No trips in ${y} yet.</div>`)}</div>
      <div class="tr-col">${ptoHtml()}${wfaHtml()}${wishHtml()}${unclearHtml()}</div></div></div>
      <datalist id="tr-countries">${NAMES.map(([c, n]) => `<option value="${esc(n)}"></option>`).join('')}</datalist>`;
    const slot = $('#tr-mapslot', r);
    if (mapEl && T.mapCard) { slot.replaceWith(T.mapCard); T.mapCard.querySelector('.tr-legend').outerHTML = (() => { const t = document.createElement('div'); t.innerHTML = mapHtml(); return t.querySelector('.tr-legend').outerHTML; })(); }
    else { slot.outerHTML = mapHtml(); T.mapCard = $('.tr-mapcard', r); }
    r.scrollTop = scroll;
    { const st = $('.tr-years', r), on = st && $('.tr-chip.on', st);          // a phone shows part of the strip: keep the year in it
      if (on && st.scrollWidth > st.clientWidth) st.scrollLeft = Math.max(0, on.offsetLeft - st.offsetLeft - st.clientWidth / 2 + on.offsetWidth / 2); }
    if (focus) { const f = r.querySelector(`form[data-form="${focus[0]}"] [name="${focus[1]}"]`); if (f) f.focus(); }
    drawMap();
  }

  // ------------------------------------------------------------------ the map (destinations.html's amCharts setup)
  function loadScript(src) { return new Promise((res, rej) => { const s = document.createElement('script'); s.src = src; s.onload = res; s.onerror = rej; document.head.appendChild(s); }); }
  function ensureMap() {
    if (T.mapState !== 'idle') return T.mapReady || Promise.resolve();
    T.mapState = 'loading';
    const base = window.TRIPS_AMCHARTS || 'https://cdn.amcharts.com/lib/4/';     // TRIPS_AMCHARTS: a page that ships its own copy
    // TRIPS_MAP_LOADER: a page that loads amCharts its own way (the play artifact) hands over a promise that sets am4core, am4maps
    // and am4geodata_worldLow
    T.mapReady = (window.am4maps ? Promise.resolve() : typeof window.TRIPS_MAP_LOADER === 'function' ? window.TRIPS_MAP_LOADER()
      : loadScript(base + 'core.js').then(() => loadScript(base + 'maps.js')).then(() => loadScript(base + 'geodata/worldLow.js')))
      .then(() => { if (!window.am4maps) throw new Error('no map library'); T.mapState = 'ready'; buildMap(); })
      .catch(() => { T.mapState = 'failed'; render(); });
    return T.mapReady;
  }
  function polySeries(chart, fill, include) {
    const s = chart.series.push(new am4maps.MapPolygonSeries());
    s.useGeodata = true; if (include) s.include = include; else s.exclude = ['AQ'];
    const t = s.mapPolygons.template;
    t.fill = am4core.color(fill); t.stroke = am4core.color('#ffffff'); t.strokeWidth = 0.4; t.focusable = false; t.tooltipText = '{name}';
    s.tooltip.background.fill = am4core.color('#1C2821'); s.tooltip.background.strokeWidth = 0; s.tooltip.getFillFromObject = false; s.tooltip.label.fill = am4core.color('#fff');
    return s;
  }
  function buildMap() {
    const el = $('#tr-map', root()); if (!el || !window.am4maps) return;
    const chart = am4core.create(el, am4maps.MapChart);
    const geo = JSON.parse(JSON.stringify(am4geodata_worldLow));        // Russia's antimeridian fix, as on destinations.html
    geo.features.forEach(f => { if (f.id !== 'RU') return; const g = f.geometry; (g.type === 'MultiPolygon' ? g.coordinates : [g.coordinates]).forEach(p => p.forEach(ring => ring.forEach(pt => { if (pt[0] < -90) pt[0] += 360; }))); });
    chart.geodata = geo;
    chart.projection = new am4maps.projections.Miller();
    chart.panBehavior = 'move'; chart.deltaLongitude = -10; chart.homeGeoPoint = { latitude: 20, longitude: 15 }; chart.homeZoomLevel = 1;
    chart.logo.disabled = true; chart.background.fillOpacity = 0; chart.mouseWheelBehavior = 'none'; chart.zoomDuration = 250;
    const all = polySeries(chart, '#e4e4e0');
    T.mapVisited = polySeries(chart, '#c8ddd5', ['ZZ']);
    T.mapWritten = polySeries(chart, '#2D6B50', ['ZZ']);
    const pins = chart.series.push(new am4maps.MapImageSeries());
    const tpl = pins.mapImages.template;
    tpl.propertyFields.latitude = 'lat'; tpl.propertyFields.longitude = 'lng'; tpl.tooltipHTML = '{tip}'; tpl.nonScaling = true; tpl.cursorOverStyle = am4core.MouseCursorStyle.pointer;
    const circ = tpl.createChild(am4core.Circle);
    circ.radius = 7; circ.strokeWidth = 2.5; circ.stroke = am4core.color('#fff'); circ.propertyFields.fill = 'color';
    circ.filters.push(new am4core.DropShadowFilter());
    pins.tooltip.background.fill = am4core.color('#1C2821'); pins.tooltip.background.strokeWidth = 0; pins.tooltip.getFillFromObject = false; pins.tooltip.label.fill = am4core.color('#fff');
    tpl.events.on('hit', ev => { const id = ev.target.dataItem && ev.target.dataItem.dataContext && ev.target.dataItem.dataContext.trip; if (id) { const c = document.getElementById('tr-card-' + id); if (c) c.scrollIntoView({ behavior: 'smooth', block: 'center' }); } });
    chart.zoomControl = new am4maps.ZoomControl(); chart.zoomControl.align = 'right'; chart.zoomControl.valign = 'bottom'; chart.zoomControl.slider.height = 60;
    T.map = { chart, all, pins };
    all.events.on('inited', () => drawMap());
    chart.events.on('mappositionchanged', placeBubs); chart.events.on('sizechanged', placeBubs);
  }
  function center(cc) {
    const p = T.map && T.map.all.getPolygonById(cc);
    return p && p.visualLatitude != null ? { lat: p.visualLatitude, lng: p.visualLongitude } : null;
  }
  function drawMap() {
    if (!T.data) return;
    if (T.mapState === 'idle') { ensureMap(); return; }
    if (!T.map) return;
    const visited = T.comp.visited || [], written = (T.comp.written || []);
    const key = visited.join() + '|' + written.join();
    if (T.map.key !== key) { T.mapVisited.include = visited.length ? visited : ['ZZ']; T.mapWritten.include = written.length ? written : ['ZZ']; T.map.key = key; }
    const y = T.year, out = [], seen = {};
    const add = (kind, cc, pt, tip, trip) => {
      if (T.hidden.has(kind) || !pt) return;
      const k = kind + cc; if (seen[k]) { seen[k].tip += '<br>' + tip; return; }
      const off = kind === 'wish' ? 1.6 : kind === 'planned' ? -1.2 : 0;   // the same country in two layers: side by side
      const o = { lat: pt.lat, lng: pt.lng + off, color: am4core.color(COLORS[kind]), tip, trip, kind };
      seen[k] = o; out.push(o);
    };
    tripsOf(y).forEach(t => {
      const kind = t.status === 'planned' ? 'planned' : 'past';
      const tip = `<b>${esc(t.title)}</b><br><span style="opacity:.7">${esc(range(t.start, t.end))}</span>`;
      if (kind === 'planned' && (t.places || []).length) add(kind, (t.countries || [''])[0], { lat: t.places[0].lat, lng: t.places[0].lng }, tip, t.id);
      else (t.countries || []).forEach(cc => add(kind, cc, center(cc), tip, t.id));
    });
    T.bubs = [];
    if (!T.hidden.has('planned')) tripsOf(y).filter(t => t.status === 'planned').forEach(t => {
      const cc = (t.countries || [])[0] || '';
      const pt = (t.places || []).length ? { lat: t.places[0].lat, lng: t.places[0].lng } : center(cc);
      if (pt) T.bubs.push({ lat: pt.lat, lng: pt.lng - 1.2, cc, name: (t.countries || []).map(cname).join(', ') || t.title, sub: range(t.start, t.end), trip: t.id });
    });
    (T.data.wishlist || []).forEach(w => add('wish', w.country, center(w.country), `<b>${esc(cname(w.country))}</b> · wishlist${w.year ? ' ' + w.year : ''}${w.note ? '<br>' + esc(w.note) : ''}`, null));
    T.map.pins.data = out;
    T.pinCount = out.length;
    drawBubs();
  }
  function bubLayer() {
    const el = $('#tr-map', root()); if (!el) return null;
    let L = el.querySelector('.tr-bubs');
    if (!L) {
      L = document.createElement('div'); L.className = 'tr-bubs'; el.appendChild(L);
      L.addEventListener('click', ev => { const b = ev.target.closest('.tr-bub'); const c = b && document.getElementById('tr-card-' + b.dataset.trip); if (c) c.scrollIntoView({ behavior: 'smooth', block: 'center' }); });
    }
    return L;
  }
  function drawBubs() {
    const L = bubLayer(); if (!L) return;
    const key = JSON.stringify(T.bubs || []);
    if (L.dataset.key !== key) {
      L.dataset.key = key;
      L.innerHTML = (T.bubs || []).map((b, i) => `<div class="tr-bub" data-bub="${i}" data-trip="${esc(b.trip)}"><div class="mt-row">${b.cc ? flag(b.cc) : ''}<div><div class="mt-name">${esc(b.name)}</div><div class="mt-sub">${esc(b.sub)}</div></div></div></div>`).join('');
    }
    placeBubs();
  }
  function placeBubs() {
    const L = T.map && bubLayer(); if (!L) return;
    L.querySelectorAll('.tr-bub').forEach(n => {
      const b = (T.bubs || [])[+n.dataset.bub]; if (!b) return;
      const p = T.map.chart.geoPointToSVG({ latitude: b.lat, longitude: b.lng });
      if (!p || !isFinite(p.x)) { n.hidden = true; return; }
      const w = n.offsetWidth, cx = Math.min(Math.max(p.x, w / 2 + 6), Math.max(w / 2 + 6, L.clientWidth - w / 2 - 6));   // inside the map
      n.style.left = cx + 'px'; n.style.top = p.y + 'px';
      n.style.setProperty('--ax', Math.max(-w / 2 + 10, Math.min(w / 2 - 10, p.x - cx)) + 'px');                          // the pointer stays on the pin
      n.classList.toggle('flip', p.y - n.offsetHeight - 22 < 0);             // too close to the top: the tab hangs below the pin
      n.hidden = p.x < -60 || p.x > L.clientWidth + 60 || p.y < -60 || p.y > L.clientHeight + 60;
    });
  }

  // ------------------------------------------------------------------ events
  function formData(f) { const o = {}; new FormData(f).forEach((v, k) => { o[k] = v; }); return o; }
  function onClick(ev) {
    const r = root();
    const yb = ev.target.closest('[data-year]');
    if (yb) { T.year = yb.dataset.year === 'all' ? 'all' : +yb.dataset.year; store.set('year', T.year); render(); return; }
    const jb = ev.target.closest('[data-jump]');
    if (jb) { const el = document.getElementById(jb.dataset.jump); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' }); return; }
    const ly = ev.target.closest('[data-layer]');
    if (ly) { const k = ly.dataset.layer; if (T.hidden.has(k)) T.hidden.delete(k); else T.hidden.add(k); store.set('hidden', [...T.hidden]); render(); return; }
    const dc = ev.target.closest('.tr-dc');
    if (dc && !dc.disabled) {
      const cyc = { pto: 'wfa', wfa: 'work', work: 'pto' };
      const cur = ['pto', 'wfa', 'work'].find(k => dc.classList.contains(k)) || 'pto';
      op({ op: 'set_days', id: dc.dataset.trip, from: dc.dataset.day, to: dc.dataset.day, mark: cyc[cur] });
      return;
    }
    const cdel = ev.target.closest('[data-cdel]');
    if (cdel) { T.form.countries = T.form.countries.filter(c => c !== cdel.dataset.cdel); render(); return; }
    const wm = ev.target.closest('[data-wmove]');
    if (wm) { const row = wm.closest('[data-wid]'); const i = T.data.wishlist.findIndex(w => w.id === row.dataset.wid); op({ op: 'move_wish', id: row.dataset.wid, to: i + (+wm.dataset.wmove) }); return; }
    const uo = ev.target.closest('[data-uopt]');
    if (uo) { const row = uo.closest('[data-uid]'); op({ op: 'resolve', id: row.dataset.uid, option: uo.dataset.uopt === '' ? null : +uo.dataset.uopt }, uo.dataset.uopt === '' ? 'Left out' : 'Added'); return; }
    const a = ev.target.closest('[data-act]');
    if (!a) return;
    const card = a.closest('[data-id]'), id = card && card.dataset.id;
    const act = a.dataset.act;
    if (act === 'reload') load();
    else if (act === 'new') { T.editing = 'new'; T.form = { countries: [] }; if (T.year === 'all' || T.year < thisYear()) T.year = thisYear(); render(); const f = r.querySelector('form[data-form="new"] [name="title"]'); if (f) f.focus(); }
    else if (act === 'edit') { const t = T.data.trips.find(x => x.id === id); T.editing = id; T.form = { countries: (t.countries || []).slice() }; render(); }
    else if (act === 'cancel') { T.editing = null; T.form = null; render(); }
    else if (act === 'days') { if (T.days.has(id)) T.days.delete(id); else T.days.add(id); render(); }
    else if (act === 'del') { const t = T.data.trips.find(x => x.id === id); if (confirm('Delete "' + t.title + '"?' + (t.inferred ? ' (It was inferred from your journals and albums; it won\'t come back.)' : ''))) op({ op: 'delete_trip', id }, 'Deleted'); }
    else if (act === 'plan') { const row = a.closest('[data-wid]'); T.planning = T.planning === row.dataset.wid ? null : row.dataset.wid; render(); }
    else if (act === 'wdel') { const row = a.closest('[data-wid]'); op({ op: 'delete_wish', id: row.dataset.wid }); }
  }
  function onSubmit(ev) {
    const f = ev.target.closest('form'); if (!f) return;
    ev.preventDefault();
    const v = formData(f), kind = f.dataset.form;
    if (kind === 'pto') {
      const snap = v.sdate && v.sbal !== '' ? { date: v.sdate, balance: +v.sbal } : null;
      op({ op: 'settings', settings: { pto: { annual: v.annual === '' ? null : +v.annual, accrual: v.accrual, holidays_free: !!v.hol, snapshot: snap } } }, 'PTO settings saved');
    } else if (kind === 'wfa') {
      const prior = Object.assign({}, T.data.settings.wfa.prior || {}); const py = f.querySelector('[name="prior"]').dataset.py;
      if (v.prior === '' || +v.prior === 0) delete prior[py]; else prior[py] = +v.prior;
      op({ op: 'settings', settings: { wfa: { days: v.days === '' ? null : +v.days, reset_month: +v.rm, reset_day: +v.rd || 1, prior } } }, 'WFA settings saved');
    } else if (kind === 'wish') {
      const c = byName(v.country); if (!c) { toast('Pick a country from the list', true); return; }
      op({ op: 'add_wish', wish: { country: c, note: v.note, year: v.year ? +v.year : null } }, 'Added to the wishlist');
    } else if (kind === 'plan') {
      op({ op: 'wish_to_trip', id: T.planning, start: v.start, end: v.end, title: v.title }, 'Now a planned trip').then(j => { if (j) { T.planning = null; T.year = +v.start.slice(0, 4); render(); } });
    } else {
      const extra = byName(v.cadd); if (extra && !T.form.countries.includes(extra)) T.form.countries.push(extra);
      const trip = { title: v.title, start: v.start || null, end: v.end || v.start || null, status: v.status, countries: T.form.countries, note: v.note, leave: !!v.leave,
                     link: v.url ? { url: v.url, label: v.label || 'Trip plan', note: (T.data.trips.find(x => x.id === kind) || {}).link ? T.data.trips.find(x => x.id === kind).link.note : '' } : null };
      const body = kind === 'new' ? { op: 'add_trip', trip } : { op: 'update_trip', id: kind, trip };
      op(body, kind === 'new' ? 'Trip added' : 'Saved').then(j => { if (j) { T.editing = null; T.form = null; if (trip.start) T.year = +trip.start.slice(0, 4); render(); } });
    }
  }
  function onKey(ev) {
    if (ev.key === 'Enter' && ev.target.name === 'cadd') {
      ev.preventDefault();
      const c = byName(ev.target.value); if (!c) { toast('Pick a country from the list', true); return; }
      if (!T.form.countries.includes(c)) T.form.countries.push(c);
      ev.target.value = ''; render(); const f = root().querySelector('[name="cadd"]'); if (f) f.focus();
    }
  }
  function mount() {
    const r = root(); if (!r || r.dataset.trMounted) return;
    T.root = r; r.dataset.trMounted = '1';
    const y = store.get('year', null); if (y != null) T.year = y;
    r.addEventListener('click', onClick); r.addEventListener('submit', onSubmit); r.addEventListener('keydown', onKey);
    load();
  }
  function show() { if (!root()) return; if (!T.root) mount(); else load(); }
  window.__tripsShow = show;
  window.__trips = T;
  { const a = document.getElementById('app-trips'); if (a && !a.hidden) mount(); }
})();

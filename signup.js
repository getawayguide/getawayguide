/* The email sign-up (Kit, formerly ConvertKit). OFF until a Kit form exists.

   ============================== THE ONE SETTING ==============================
   Paste the Kit form's action URL between the quotes, e.g.
       var KIT_FORM_ACTION = 'https://app.kit.com/forms/1234567/subscriptions';
   (the number alone, '1234567', works too). While it is empty, nothing is drawn on any page.
   TRIP_KIT: true once the Armenia trip kit PDF is the form's incentive in Kit, so the block offers it;
   false and the block offers the newsletter alone (no promise of a download that never arrives).
   ============================================================================== */
var KIT_FORM_ACTION = '';
var TRIP_KIT = false;

/* How it works. Pages carry an empty slot, <div class="gg-su" data-su="guide|home"></div>, written by
   tools/newsletter_signup.py (the guides: after the "Last updated" line, before Explore More; the home page: after
   the bio). An empty div has no size, so with the setting empty the pages look exactly as before. With it set, this
   script fills each slot with the block and its CSS. European visitors (consent.js's time-zone check) get an
   unticked, required opt-in box and a line on what they are signing up for. The editor draws the block from this
   same file (ggSignup.markup) as one read-only block, so a slot is never edited by hand. */
(function () {
  function actionUrl(v) {
    v = String(v || '').trim();
    if (/^\d+$/.test(v)) return 'https://app.kit.com/forms/' + v + '/subscriptions';
    return /^https:\/\/[^\s"'<>]+$/.test(v) ? v : '';
  }
  var ACTION = actionUrl(KIT_FORM_ACTION);
  var me = document.currentScript || document.querySelector('script[src*="signup.js"]');
  var BASE = me ? (me.getAttribute('src') || '').replace(/signup\.js(\?.*)?$/, '') : '';

  function europe() {
    if (window.ggConsent && typeof window.ggConsent.europe === 'function') return window.ggConsent.europe();
    try {                     // the same check as consent.js, for a page that does not load it
      var tz = Intl.DateTimeFormat().resolvedOptions().timeZone || '';
      return tz.indexOf('Europe/') === 0 || /^Atlantic\/(Canary|Madeira|Azores|Reykjavik|Faroe)$/.test(tz);
    } catch (e) { return false; }
  }

  var CSS = [
    '.gg-signup{--su-accent:var(--accent,#2D6B50);--su-ink:var(--ink,#1C2821);--su-muted:rgba(28,40,33,.78);--su-faint:rgba(28,40,33,.62);',
    "font-family:var(--body,'Hanken Grotesk',-apple-system,sans-serif);color:var(--su-ink);box-sizing:border-box}",
    '.gg-signup *,.gg-signup *::before,.gg-signup *::after{box-sizing:border-box}',
    '.gg-signup .su-kick{font-size:11px;letter-spacing:.16em;text-transform:uppercase;color:var(--su-accent);font-weight:600;margin:0 0 10px}',
    ".gg-signup .su-h{font-family:var(--display,'Newsreader',Georgia,serif);font-weight:300;letter-spacing:-.012em;line-height:1.1;color:var(--su-ink);margin:0}",
    '.gg-signup .su-h em{font-style:italic;color:var(--su-accent)}',
    '.gg-signup .su-p{font-size:16px;line-height:1.7;color:var(--su-muted);margin:12px 0 0}',
    '.gg-signup .su-cover{display:block;width:100%;height:auto;aspect-ratio:816/1056;box-shadow:0 10px 28px rgba(28,40,33,.22);transform:rotate(-3deg);background:#1C2821}',
    '.gg-signup picture{display:block}',
    '.gg-signup form{margin:0}',
    '.gg-signup .su-row{display:flex;margin-top:22px;border:1px solid rgba(28,40,33,.28);background:#fff}',
    ".gg-signup .su-row input{flex:1;min-width:0;border:0;outline:0;background:transparent;padding:0 16px;height:50px;font:400 16px/1 var(--body,'Hanken Grotesk',sans-serif);color:var(--su-ink);margin:0;border-radius:0}",
    '.gg-signup .su-row input::placeholder{color:rgba(28,40,33,.5)}',
    '.gg-signup .su-row:focus-within{border-color:var(--su-accent);box-shadow:0 0 0 3px rgba(45,107,80,.18)}',
    ".gg-signup .su-row button{flex:0 0 auto;border:0;border-radius:0;cursor:pointer;height:50px;padding:0 22px;margin:0;background:var(--su-accent);color:#fff;font:600 12px/1 var(--body,'Hanken Grotesk',sans-serif);letter-spacing:.14em;text-transform:uppercase;transition:background .2s}",
    '.gg-signup .su-row button:hover{background:#1e4d38}',
    '.gg-signup .su-row button[disabled]{opacity:.6;cursor:default}',
    '.gg-signup .su-row button:focus-visible{outline:2px solid var(--su-ink);outline-offset:2px}',
    '.gg-signup .su-ok{display:flex;gap:10px;align-items:flex-start;margin:12px 0 0;font-size:14px;line-height:1.5;color:var(--su-ink);cursor:pointer}',
    '.gg-signup .su-ok input{flex:0 0 auto;width:18px;height:18px;margin:1px 0 0;accent-color:var(--su-accent)}',
    '.gg-signup .su-note{font-size:13px;line-height:1.55;color:var(--su-faint);margin:10px 0 0}',
    '.gg-signup .su-note a{color:inherit;text-decoration:underline;text-underline-offset:2px}',
    '.gg-signup .su-msg{font-size:14px;line-height:1.5;color:var(--su-accent);margin:10px 0 0}',
    '.gg-signup .su-msg.err{color:#a1442f}',
    '.gg-signup .su-msg:empty{display:none}',
    '.gg-signup .su-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}',
    /* A: end of a guide, in the 729px column. Same tint as the field-notes guide cards. */
    '.gg-signup--guide{display:grid;grid-template-columns:132px minmax(0,1fr);gap:0 36px;align-items:center;margin:48px 0 0;padding:34px 36px 32px 40px;background:rgba(45,107,80,.07)}',
    '.gg-signup--guide .su-h{font-size:30px}',
    '.gg-signup--guide .su-art{grid-row:span 2;align-self:center}',
    '.gg-signup--guide .su-form{grid-column:2}',
    '.gg-signup--guide.su-solo{grid-template-columns:minmax(0,1fr)}',
    '.gg-signup--guide.su-solo .su-form{grid-column:1}',
    '.artbody>.gg-su{max-width:729px;margin-left:auto;margin-right:auto}',
    /* B: home page band, on the site's 96px gutter */
    '.gg-signup--home{display:block;padding:88px 96px;background:#F5F5F2}',
    '.gg-signup--home .su-in{max-width:1060px;margin:0 auto;display:grid;grid-template-columns:200px minmax(0,1fr) minmax(0,420px);gap:56px;align-items:center}',
    '.gg-signup--home.su-solo .su-in{grid-template-columns:minmax(0,1fr) minmax(0,420px)}',
    '.gg-signup--home .su-h{font-size:40px}',
    '.gg-signup--home .su-row{margin-top:0}',
    '@media (max-width:1100px){',
    '.gg-signup--home .su-in{grid-template-columns:170px minmax(0,1fr);gap:28px 48px}',
    '.gg-signup--home.su-solo .su-in{grid-template-columns:minmax(0,1fr)}',
    '.gg-signup--home .su-form{grid-column:1/-1}',
    '}',
    '@media (max-width:768px){',
    '.gg-signup--guide{grid-template-columns:84px minmax(0,1fr);gap:4px 20px;padding:26px 20px 24px;margin-top:36px;align-items:start}',
    '.gg-signup--guide .su-art{margin-top:4px;grid-row:auto;align-self:start}',
    '.gg-signup--guide .su-h{font-size:24px}',
    '.gg-signup--guide .su-form{grid-column:1/-1;margin-top:18px}',
    '.gg-signup--home{padding:48px 24px}',
    '.gg-signup--home .su-in{grid-template-columns:96px minmax(0,1fr);gap:0 20px;align-items:start}',
    '.gg-signup--home .su-h{font-size:28px}',
    '.gg-signup--home .su-form{grid-column:1/-1;margin-top:22px}',
    '.gg-signup .su-p{font-size:15px}',
    '.gg-signup .su-cover{transform:rotate(-2deg)}',
    '.gg-signup .su-row{flex-direction:column;border:0;background:transparent;gap:10px}',
    '.gg-signup .su-row input{flex:0 0 auto;width:100%;border:1px solid rgba(28,40,33,.28);background:#fff}',
    '.gg-signup .su-row:focus-within{box-shadow:none}',
    '.gg-signup .su-row input:focus{border-color:var(--su-accent);box-shadow:0 0 0 3px rgba(45,107,80,.18)}',
    '.gg-signup .su-row button{width:100%}',
    '}'
  ].join('\n');

  // the cover's files are cut at 1.85x / 2.8x / 3.7x the width it is drawn (.tmp/email/build_cover_tiers.py)
  function cover(base, kind) {
    var f = function (w, ext) { return base + 'Images/web/email/armenia-trip-kit-cover-' + w + '.' + ext + ' ' + w + 'w'; };
    var set = function (ws, ext) { return ws.map(function (w) { return f(w, ext); }).join(', '); };
    var tiers = kind === 'home'
      ? [['(min-width:1101px)', [370, 560, 740], '200px'], ['(min-width:769px)', [320, 488, 560], '170px'], ['', [160, 244, 320], '96px']]
      : [['(min-width:769px)', [244, 370, 488], '132px'], ['', [160, 244, 320], '84px']];
    var out = '<picture class="su-art">';
    tiers.forEach(function (t) {
      var media = t[0] ? ' media="' + t[0] + '"' : '';
      out += '<source type="image/webp"' + media + ' srcset="' + set(t[1], 'webp') + '" sizes="' + t[2] + '">';
      if (t[0]) out += '<source' + media + ' srcset="' + set(t[1], 'jpg') + '" sizes="' + t[2] + '">';
    });
    var last = tiers[tiers.length - 1];
    out += '<img class="su-cover" src="' + base + 'Images/web/email/armenia-trip-kit-cover-244.jpg" srcset="' + set(last[1], 'jpg') +
      '" sizes="' + last[2] + '" width="816" height="1056" loading="lazy" decoding="async" alt="Cover of the free Armenia trip kit"></picture>';
    return out;
  }

  var n = 0;
  /* the block's markup. opts: base (the site root, relative to the page), eu (the opt-in box), kit (offer the trip
     kit), action (the form's action; the preview in the editor passes none). */
  function markup(kind, opts) {
    opts = opts || {};
    var base = opts.base != null ? opts.base : BASE, eu = !!opts.eu, kit = opts.kit != null ? !!opts.kit : TRIP_KIT;
    var home = kind === 'home', id = 'su-' + kind + '-' + (++n);
    var kick = kit ? 'Free download' : 'Newsletter';
    var head = kit ? (home ? 'Get my <em>Armenia</em> trip kit, free' : 'Take my <em>Armenia</em> trip kit with you')
                   : (home ? 'New guides, <em>by email</em>' : 'Get the next <em>guide</em> by email');
    var pitch = kit ? "Sign up and I'll send you my Armenia trip kit: the route, a day-by-day plan and my Yerevan and Gyumri maps in one printable PDF."
                    : 'One short email whenever I publish a new guide, so you hear about it first. Nothing else.';
    var what = kit ? 'the Armenia trip kit, then one short email when a new guide goes up' : 'one short email when a new guide goes up';
    var note = eu
      ? "You're signing up for the getawayguide newsletter: " + what + '. Kit stores your email address for me. Unsubscribe anytime (<a href="' + base + 'privacy.html#newsletter">privacy</a>).'
      : (kit ? 'Free, 10 pages. After that, one short email when a new guide goes up.' : 'One email per new guide.') +
        ' Unsubscribe anytime (<a href="' + base + 'privacy.html#newsletter">privacy</a>).';
    var body = '<div class="su-body"><div class="su-kick">' + kick + '</div>' +
      '<div class="su-h" id="' + id + '-h" role="heading" aria-level="2">' + head + '</div>' +
      '<div class="su-p">' + pitch + '</div></div>';
    var form = '<form class="su-form" action="' + (opts.action || '#') + '" method="post" data-gg-signup>' +
      '<div class="su-row"><label class="su-sr" for="' + id + '-e">Email address</label>' +
      '<input id="' + id + '-e" type="email" name="email_address" placeholder="Your email address" autocomplete="email" required>' +
      '<button type="submit">' + (kit ? 'Send me the kit' : 'Sign up') + '</button></div>' +
      (eu ? '<label class="su-ok"><input type="checkbox" required> Yes, email me ' + (kit ? 'the trip kit and ' : '') + 'new getawayguide guides.</label>' : '') +
      '<div class="su-note">' + note + '</div>' +
      '<div class="su-msg" role="status" aria-live="polite"></div></form>';
    var art = kit ? cover(base, kind) : '';
    var cls = 'gg-signup gg-signup--' + (home ? 'home' : 'guide') + (kit ? '' : ' su-solo');
    if (home) return '<section class="' + cls + '" aria-labelledby="' + id + '-h"><div class="su-in">' + art + body + form + '</div></section>';
    return '<aside class="' + cls + '" aria-labelledby="' + id + '-h">' + art + body + form + '</aside>';
  }

  function css(doc) {
    doc = doc || document;
    if (doc.getElementById('gg-signup-css')) return;
    var s = doc.createElement('style');
    s.id = 'gg-signup-css';
    s.textContent = CSS;
    (doc.head || doc.documentElement).appendChild(s);
  }

  // Kit answers its own embed's JSON post; if that is refused (an old endpoint, a browser rule) the form posts the
  // normal way and the visitor lands on Kit's own thank-you page.
  function wire(f) {
    f.addEventListener('submit', function (e) {
      if (!window.fetch || !window.FormData) return;
      e.preventDefault();
      var btn = f.querySelector('button[type=submit]'), msg = f.querySelector('.su-msg'), label = btn.textContent;
      btn.disabled = true; btn.textContent = 'Sending…'; msg.className = 'su-msg'; msg.textContent = '';
      var data = new FormData(f);
      fetch(f.action, { method: 'POST', body: data, headers: { Accept: 'application/json' } })
        .then(function (r) { return r.json().catch(function () { return { status: r.ok ? 'success' : 'failed' }; }); })
        .then(function (d) {
          if (d && d.status === 'success') {
            f.reset();
            msg.textContent = 'Almost there: check your inbox and confirm your email address.';
          } else {
            msg.className = 'su-msg err';
            msg.textContent = (d && d.errors && d.errors.messages && d.errors.messages[0]) || "That didn't go through. Please check the address and try again.";
          }
        })
        .catch(function () { f.submit(); })
        .then(function () { btn.disabled = false; btn.textContent = label; });
    });
  }

  function mount() {
    if (!ACTION) return 0;
    var slots = document.querySelectorAll('.gg-su[data-su]'), k = 0;
    for (var i = 0; i < slots.length; i++) {
      var slot = slots[i];
      if (slot.closest('[contenteditable]') || slot.querySelector('.gg-signup')) continue;   // the editor draws its own
      if (!k) css();
      slot.innerHTML = markup(slot.getAttribute('data-su') === 'home' ? 'home' : 'guide', { action: ACTION, eu: europe() });
      wire(slot.querySelector('form'));
      k++;
    }
    return k;
  }

  window.ggSignup = { on: !!ACTION, action: ACTION, kit: TRIP_KIT, markup: markup, css: css, mount: mount };
  if (!ACTION) return;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount); else mount();
})();

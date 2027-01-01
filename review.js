/* review.js - Track Changes and Comments inside the article editor, Word style.

   Loaded by editor.html. When an article opens, this asks the photo server whether a pending
   proposal exists for it and marks every change in the editor's own DOM:

     <del class="rl">  red strikethrough, a deletion       (green double rule when it moves)
     <ins class="rl">  blue underline, an insertion
     <sup class="rl-n"> the change number, matching its card in the margin

   The marks are contenteditable=false islands, so the surrounding text stays editable while a
   change is pending. Accept removes the mark and leaves the new text; Reject removes the mark
   and leaves the original; both are ordinary undoable edits, and both post the decision at once.
   As in Word, the review moves to the next change after each one.

   The review lives in the editor's ONE left sidebar, swapping in for the to-do list the way the
   photo library does. It is a margin in Word's sense: change cards and comment cards in one
   stream, in document order, each card level with the text it belongs to and joined to it by a
   connector line (the classic balloon line), following the document as it scrolls. A change
   card carries Word's Track Changes card: who, when, what was deleted or inserted, and a tick
   to accept or a cross to reject, either of which previews its result in the text while hovered.
   Comments follow Word's modern comments: select text, + Comment (Ctrl+Alt+M), draft, Post
   (Enter or Ctrl+Enter; Shift+Enter is a new line), one draft at a time; the anchored text is highlighted; click either side to
   emphasise the other; reply, resolve (hidden from the margin, still in List), reopen, edit your
   own, delete. Comments are stored per article on the server, never in the article.

   Nothing about a review ever reaches the saved article: on Save, prepareForSave() unwraps
   whatever is still pending as its original text and strips comment anchors. Accepted changes
   are already plain text by then. After the write, onSaved() asks the server to commit the half
   the editor cannot do itself: the destination side of accepted moves, which live in other files. */
(function () {
  'use strict';
  const API = window.__SUITE_API || 'http://127.0.0.1:5003';
  const AUTHOR = 'Kevin';
  const REVIEWER = 'Claude';
  const $ = id => document.getElementById(id);
  const ed = () => $('editor');
  // an id inside a selector, escaped: a thread id with a quote or a bracket in it threw a selector error and the
  // margin stopped drawing (Fable's stress test 2026-11-23, O10). CSS.escape leaves letters, digits, - and _ as they
  // are, so every id that worked before makes the same selector.
  const cssq = s => (window.CSS && CSS.escape) ? CSS.escape(String(s)) : String(s).replace(/["\\\]]/g, '\\$&');
  // The title and subtitle in the hero banner take comments too (2026-10-04). A thread anchored
  // there carries anchor.where = 'title' | 'lead'; its highlight lives in the banner, which is
  // never serialised into the page, so nothing of it can reach the saved article.
  const mhZone = z => document.querySelector('#ed-masthead [data-mh="' + z + '"]');
  const zoneOf = n => { const e = n && (n.nodeType === 3 ? n.parentElement : n); const m = e && e.closest ? e.closest('#ed-masthead [data-mh]') : null; return m ? m.dataset.mh : null; };
  const rootOf = n => { const z = zoneOf(n); return (z && mhZone(z)) || ed(); };
  const cmQ = sel => ed().querySelector(sel) || document.querySelector('#ed-masthead ' + sel);
  const cmQA = sel => [...ed().querySelectorAll(sel), ...document.querySelectorAll('#ed-masthead ' + sel)];
  // General comments (2026-10-04): no text highlighted. anchor.where = 'general', pinned to a section heading
  // (anchor.section = its id, anchor.sectionText = its text) or, with neither, to the whole article.
  const isGeneral = a => !!(a && a.where === 'general');
  const HEADS = 'h2, h3, h4, .fn-sub-hd';
  function generalEl(a) {
    if (!a) return null;
    const e = ed();
    if (a.section) { const h = e.querySelector('#' + CSS.escape(a.section)); if (h) return h; }
    if (a.sectionText) { const h = [...e.querySelectorAll(HEADS)].find(x => x.textContent.replace(/\s+/g, ' ').trim() === a.sectionText); if (h) return h; }
    return e.firstElementChild && !e.firstElementChild.classList.contains('ed-toc') ? e.firstElementChild : (e.querySelector(':scope > :not(.ed-toc)') || e);
  }
  function sectionAt(node) {                   // the heading the caret sits under (the heading itself if it is on one)
    const e = ed(); let el = node && (node.nodeType === 3 ? node.parentElement : node);
    if (!el || !e.contains(el)) return null;
    while (el.parentElement && el.parentElement !== e) el = el.parentElement;   // the top-level block
    for (let n = el; n; n = n.previousElementSibling) if (n.matches && n.matches(HEADS)) return n;
    return null;
  }
  let _caret = null;

  const state = { rel: null, slug: null, key: null, changes: [], st: {}, last: {}, comments: { threads: [] }, lint: [], decided: [],
                  active: null, filter: 'all', view: 'contextual', draft: null, hidden: [], hover: null };

  // ------------------------------------------------------------------ pane
  function buildPane() {
    if ($('review-pane')) return;
    const side = document.querySelector('.sidebar');
    const pane = document.createElement('div');
    pane.id = 'review-pane';
    pane.innerHTML = `
      <div class="rv-head">
        <div class="rv-chips"><button id="rv-f-all" aria-pressed="true" title="Changes and comments together">All</button>
          <button id="rv-f-changes" title="Only tracked changes">Changes <span id="rv-n-ch">0</span></button>
          <button id="rv-f-comments" title="Only comments">Comments <span id="rv-n-cm">0</span></button></div>
        <button id="rv-refresh" class="rv-ico" hidden title="Pick up comments or changes added since the article was opened">&#8635;</button>
        <button id="rv-close" class="rv-ico" hidden title="Close the review and go back to the to-do list">&times;</button>
      </div>
      <div id="rv-banner" style="display:none"></div>
      <div class="rv-tools">
        <select id="rv-filter" class="rv-filter" aria-label="Show" title="Show changes and comments, only changes, or only comments"><option value="all">All</option><option value="changes">Changes</option><option value="comments">Comments</option></select>
        <button id="rv-new" class="rv-btn primary" title="Comment on the selected text (Ctrl+Alt+M)">+ Comment</button>
        <!-- the views and Prose are back in the row, where they were before the one-row pass of 2026-12-17 (Kevin, 2027-01-01:
             "comment side bar options shown again"); the ⋯ keeps Accept all, Reject all and History -->
        <span class="rv-switch" role="group" aria-label="How the cards are shown"><button id="rv-v-ctx" aria-pressed="true" title="Cards beside the text they belong to">Inline</button><button id="rv-v-list" aria-pressed="false" title="Every card as a list, unplaced ones too">List</button><button id="rv-v-clean" aria-pressed="false" title="Read the article as if every pending change were accepted: no strikethroughs, numbers or highlights (the cards stay in a list, so you can still decide)">Clean</button></span>
        <button id="rv-lint" class="rv-btn" title="Every prose check on this article: typos, spacing, British spellings, em dashes, leftover notes, repeats, words you don't use">Prose</button>
        <button id="rv-resolved" class="rv-btn" aria-pressed="false" title="Show resolved comment threads in the list" style="display:none">Resolved <span id="rv-n-res">0</span></button>
        <button id="rv-maps" class="rv-btn" title="Turn Google Maps search links into real place pins" style="display:none">Resolve maps <span id="rv-n-maps">0</span></button>
        <span class="rv-more"><button id="rv-more" class="rv-ico" title="More">&#8943;</button>
          <div class="rv-dd"><button id="rv-all-yes">Accept all changes</button><button id="rv-all-no">Reject all changes</button><button id="rv-history">History… (Ctrl+Alt+H)</button></div></span>
      </div>
      <div class="rv-line"><div class="rv-status" id="rv-status"></div><div class="rv-check" id="rv-check"></div></div>
      <div class="rv-shadow" id="rv-shadow"></div>
      <div class="rv-voice" id="rv-voice" style="display:none" title="How this article measures against your live pages. Click for the numbers."></div>
      <div class="rv-body" id="rv-body"><div class="rv-list" id="rv-list"></div><div class="rv-canvas" id="rv-canvas"></div></div>
      <div id="rv-toast"></div>`;
    side.appendChild(pane);
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); svg.id = 'rv-lines'; document.body.appendChild(svg);
    $('rv-close').onclick = () => toggle(false);
    $('rv-lint').onclick = runLint;
    $('rv-voice').onclick = () => { state.voiceOpen = !state.voiceOpen; renderVoice(); };
    $('rv-maps').onclick = resolveMaps;
    $('rv-refresh').onclick = () => refresh();
    hashOpen();                                   // /browser?review=<path>: opened from Claude's pass
    $('rv-f-all').onclick = () => setFilter('all');
    $('rv-f-changes').onclick = () => setFilter('changes');
    $('rv-f-comments').onclick = () => setFilter('comments');
    $('rv-filter').onchange = e => setFilter(e.target.value);
    if ($('rv-prev')) $('rv-prev').onclick = () => step(-1);
    if ($('rv-next')) $('rv-next').onclick = () => step(1);
    $('rv-more').onclick = e => { e.stopPropagation(); $('rv-more').parentElement.classList.toggle('open'); };
    document.addEventListener('click', () => { const m = $('rv-more'); if (m) m.parentElement.classList.remove('open'); });
    $('rv-all-yes').onclick = () => decideAll(true);
    $('rv-history').onclick = () => { $('rv-more').parentElement.classList.remove('open'); if (window.openHistory) window.openHistory(); };
    $('rv-all-no').onclick = () => decideAll(false);
    $('rv-new').onmousedown = e => { e.preventDefault(); captureSelection(); };
    $('rv-new').onclick = () => newComment();
    $('rv-v-list').onclick = () => setView('list');
    $('rv-v-ctx').onclick = () => setView('contextual');
    $('rv-v-clean').onclick = () => setView('clean');
    $('rv-resolved').onclick = () => { state.showResolved = !state.showResolved; $('rv-resolved').setAttribute('aria-pressed', state.showResolved); renderAll(); };
    // the margin follows the document: re-place the cards whenever anything moves
    const scroller = document.querySelector('.editor-scroll');
    scroller.addEventListener('scroll', () => {
      const cv = $('rv-canvas'); cv.classList.add('scrolling'); clearTimeout(state._st); state._st = setTimeout(() => cv.classList.remove('scrolling'), 150);
      queueLayout();
    }, { passive: true });
    if (NARROW.addEventListener) NARROW.addEventListener('change', () => { state._flowScrolled = null; queueLayout(); });
    // beside the text the margin never scrolls on its own (a focus() or scrollIntoView inside an
    // overflow:hidden box still can), it follows the document; in List it is an ordinary list
    $('rv-canvas').addEventListener('transitionend', () => drawLines());
    $('rv-body').addEventListener('scroll', () => { const b = $('rv-body'); if (!b.classList.contains('list') && !$('rv-canvas').classList.contains('flow') && b.scrollTop) { b.scrollTop = 0; layout(); } else drawLines(); }, { passive: true });
    window.addEventListener('resize', () => queueLayout());
    ed().addEventListener('input', () => { clearTimeout(state._lt); state._lt = setTimeout(layout, 120); });
    ed().addEventListener('load', () => queueLayout(), true);          // images arriving shift the text
    if (window.ResizeObserver) new ResizeObserver(() => queueLayout()).observe(ed());
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => queueLayout());   // cards measured in the fallback font
    ed().addEventListener('click', e => {
      const m = e.target.closest('[data-id]'); if (m && (m.classList.contains('rl') || m.classList.contains('rl-n'))) { jump(m.dataset.id, true); return; }
      const c = e.target.closest('mark.cm'); if (c) { focusThread(c.dataset.cm, true); }
    });
    document.addEventListener('click', e => {           // a highlight in the title or subtitle opens its thread
      const c = e.target.closest && e.target.closest('#ed-masthead mark.cm'); if (c) focusThread(c.dataset.cm, true);
    });
    document.addEventListener('input', e => {           // typing in the banner moves the text the cards sit beside
      if (e.target.closest && e.target.closest('#ed-masthead')) { clearTimeout(state._lt); state._lt = setTimeout(layout, 120); }
    });
    document.addEventListener('keydown', e => {
      if (e.ctrlKey && e.altKey && (e.key === 'm' || e.key === 'M' || e.code === 'KeyM')) { e.preventDefault(); captureSelection(); newComment(); }   // e.code: on a Mac, Option+M types µ
    });
  }
  function toggle(on) {
    const want = on === undefined ? !document.body.classList.contains('review-open') : on;
    if (want) document.body.classList.remove('photos-open');        // one sidebar: the review takes the photo library's place
    document.body.classList.toggle('review-open', want);
    if (want) { renderAll(); startPolling(); pollTasks(); } else drawLines();
  }
  function setFilter(f) {
    state.filter = f;
    for (const k of ['all', 'changes', 'comments']) $('rv-f-' + k).setAttribute('aria-pressed', f === k);
    if ($('rv-filter')) $('rv-filter').value = f;
    renderAll();
  }
  const press = (id, on) => { const b = $(id); if (b) b.setAttribute('aria-pressed', !!on); };
  // Clean (Kevin, 2026-09-29: "read the clean version of a markup, as if the changes were implemented"): the
  // article shows every pending change as accepted and drops the strikethroughs, numbers and comment
  // highlights; the cards stay, as a list, so a decision can still be made from there. Nothing is applied.
  function setView(v) {
    state.clean = v === 'clean'; state.view = state.clean ? 'list' : v;
    ed().classList.toggle('rl-final', state.clean);
    press('rv-v-ctx', v === 'contextual'); press('rv-v-list', v === 'list'); press('rv-v-clean', state.clean);
    renderAll();
  }
  function toast(msg, ms, onClick) {
    const t = $('rv-toast'); t.textContent = msg; t.style.display = 'block';
    t.style.cursor = onClick ? 'pointer' : ''; t.onclick = onClick ? () => { t.style.display = 'none'; onClick(); } : null;
    clearTimeout(t._h); t._h = setTimeout(() => t.style.display = 'none', ms || 3500);
  }
  // Kevin, 2026-09-29: the "comments waiting" notice should take him to the article. The click is the
  // user gesture the File System Access API needs, so the Articles panel's own open can run from it.
  function openWaiting() { if (state.rel && window.__apOpen) window.__apOpen(state.rel); }
  function esc(s) { const d = document.createElement('div'); d.textContent = s || ''; return d.innerHTML; }
  // ONE key rule for every comment, reply and edit box, the same as the Queue tab's reply and note boxes (Kevin,
  // 2026-11-15: "Make Enter vs Ctrl+Enter the same in every reply box"): Enter posts, Ctrl+Enter posts too, Shift+Enter
  // is a new line, Ctrl+Shift+Enter is the draft's Send to Claude. A held-down Enter (auto-repeat) and an IME
  // composition never post, so nothing goes twice. -> 'send' | 'claude' | 'hold' (swallowed) | null (the key goes through)
  function enterAct(e) {
    if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229 || e.altKey) return null;
    if (e.shiftKey && !(e.ctrlKey || e.metaKey)) return null;                    // Shift+Enter: a new line
    e.preventDefault(); e.stopPropagation();
    if (e.repeat) return 'hold';
    return e.shiftKey ? 'claude' : 'send';
  }
  // Kevin, 2026-12-17: "remove 'enter posts and...' instructions in comments": the keys are unchanged, the line is gone
  const keyHint = () => '';

  // ---- Autofill for the comment, reply and edit boxes (Kevin, 2026-12-24: "common commands are link, reword, synonym.
  // when I start typing and it matches, it should fill in the word in light grey and then I hit tab and it shows that I
  // typed the word and I can keep writing the comment before submitting it"). Two or more letters at the start of a word
  // that begin one of the words below show the rest of it in light gray just after the caret; Tab types it in, keeping
  // the letters as typed (Li -> Link). Any other key keeps writing, and Tab with nothing in gray moves on as usual.
  // The gray is a see-through copy of the text laid over the box (pointer-events: none), so the box itself is untouched.
  const AUTOFILL = ['link', 'reword', 'synonym'];
  function autofillWord(ta) {
    if (ta.selectionStart !== ta.selectionEnd) return '';
    const at = ta.selectionStart, v = ta.value;
    if (at < v.length && !/\s/.test(v[at])) return '';                     // only at the end of a word
    const m = /(^|[^\p{L}\p{N}'])([\p{L}]{2,})$/u.exec(v.slice(0, at));
    if (!m) return '';
    const typed = m[2], low = typed.toLowerCase();
    const w = AUTOFILL.find(x => x.length > low.length && x.startsWith(low));
    if (!w) return '';
    const rest = w.slice(low.length);
    return typed === typed.toUpperCase() && typed.length > 1 ? rest.toUpperCase() : rest;
  }
  function attachAutofill(ta) {
    if (ta._af) return; ta._af = true;
    const g = document.createElement('div');
    g.className = 'rv-af'; g.setAttribute('aria-hidden', 'true');
    ta.parentNode.insertBefore(g, ta);                                       // before it: the CSS after a box is textarea+...
    let rest = '';
    const draw = () => {
      rest = document.activeElement === ta ? autofillWord(ta) : '';
      if (!rest) { g.style.display = 'none'; g.textContent = ''; return; }
      const cs = getComputedStyle(ta);
      const bl = parseFloat(cs.borderLeftWidth) || 0, br = parseFloat(cs.borderRightWidth) || 0;
      const bar = Math.max(0, ta.offsetWidth - ta.clientWidth - bl - br);   // a scrollbar narrows the text the same way
      Object.assign(g.style, { display: 'block', left: ta.offsetLeft + 'px', top: ta.offsetTop + 'px',
        width: (ta.offsetWidth - bar) + 'px', height: ta.offsetHeight + 'px',
        fontFamily: cs.fontFamily, fontSize: cs.fontSize, fontWeight: cs.fontWeight, fontStyle: cs.fontStyle, letterSpacing: cs.letterSpacing, lineHeight: cs.lineHeight, textTransform: cs.textTransform,
        padding: cs.padding, borderStyle: 'solid', borderColor: 'transparent', borderWidth: cs.borderWidth, textIndent: cs.textIndent });
      g.textContent = '';
      const typed = document.createElement('span'); typed.className = 't'; typed.textContent = ta.value.slice(0, ta.selectionStart);
      const gray = document.createElement('span'); gray.className = 'g'; gray.textContent = rest;
      // a touch keyboard has no Tab key (stress 2026-12-25, A17): a tap (or click) on the gray word takes it too
      gray.addEventListener('pointerdown', e => { e.preventDefault(); e.stopPropagation(); take(); });
      g.append(typed, gray);
      g.scrollTop = ta.scrollTop;
    };
    ta.addEventListener('input', draw);
    ta.addEventListener('focus', draw);
    ta.addEventListener('blur', draw);
    ta.addEventListener('scroll', () => { g.scrollTop = ta.scrollTop; });
    ta.addEventListener('click', draw);
    ta.addEventListener('keyup', e => { if (/^(Arrow|Home|End|Page)/.test(e.key)) draw(); });
    const take = () => {
      const add = autofillWord(ta);
      if (!add) return false;
      ta.setRangeText(add, ta.selectionStart, ta.selectionEnd, 'end');
      ta.dispatchEvent(new Event('input', { bubbles: true }));               // the draft's autosave and state see it
      if (document.activeElement !== ta) ta.focus();
      return true;
    };
    ta.addEventListener('keydown', e => {
      if (e.key !== 'Tab' || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
      if (!autofillWord(ta)) return;                                         // nothing in gray: Tab moves on as usual
      e.preventDefault(); e.stopPropagation();
      take();
    });
    if (window.ResizeObserver) new ResizeObserver(draw).observe(ta);
    draw();
  }
  // typing over a proposed change did nothing and said nothing (its marks are read-only, so the keys just vanished; stress test
  // 2026-12-25 B0): the first keystroke that lands on one says which change it is and what to do
  let rlHintAt = 0;
  document.addEventListener('keydown', e => {               // keydown: Chrome sends no beforeinput over read-only marks
    if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing || !(e.key.length === 1 || e.key === 'Backspace' || e.key === 'Delete' || e.key === 'Enter')) return;
    const e0 = ed(); if (!e0 || !e0.contains(e.target)) return;
    const s = getSelection(); if (!s.rangeCount) return;
    const r = s.getRangeAt(0), el = n => n && (n.nodeType === 1 ? n : n.parentElement);
    let m = el(r.startContainer) && el(r.startContainer).closest('ins.rl, del.rl');
    if (!m && !r.collapsed) m = [...e0.querySelectorAll('ins.rl[data-id], del.rl[data-id]')].find(x => { try { return r.intersectsNode(x); } catch (err) { return false; } });
    if (!m || !m.dataset.id || !e0.contains(m) || Date.now() - rlHintAt < 4000) return;
    rlHintAt = Date.now();
    const c = byId(m.dataset.id);
    toast(`These words are proposed change ${c && c.n ? '#' + c.n : m.dataset.id}: accept or reject it first, then edit them.`, 6000);
  }, true);
  document.addEventListener('focusin', e => {
    const ta = e.target;
    if (ta && ta.tagName === 'TEXTAREA' && ta.closest && ta.closest('.rv-cm')) attachAutofill(ta);
  });
  function plain(h) { const t = document.createElement('template'); t.innerHTML = h || ''; return t.content.textContent; }   // security (stress 2026-12-18, test 3): an inert <template>, never a live <div>, so an <img onerror> in untrusted change text cannot run while we read its text
  function dirty() { ed().dispatchEvent(new Event('input', { bubbles: true })); if (window.setDirty) try { window.setDirty(true); } catch (e) {} }
  const H = () => window.__History;

  // ------------------------------------------------------------------ boot
  async function boot(rel) {
    // threads whose save failed exist only in this tab: the same article opened again (a merge reopen)
    // used to lose them (stress test 2026-10-09)
    const carry = state.key && saveFails[state.key] && state.rel === rel ? state.comments.threads.slice() : [];
    // a half-written comment belongs to the article it was started on: carried over, it posted the old
    // article's anchor under the new one (QA 2026-10-08)
    if (state.draft) { try { unwrapMark(state.draft.id); } catch (e) {} state.draft = null; }
    state.rel = rel; state.slug = null; state.key = null; state.changes = []; state.st = {}; state.last = {}; state.comments = { threads: [] }; state.hidden = []; state.active = null; state.lint = [];
    // two opens in quick succession both marked every change, so the sentence read three times over
    const gen = state._bootGen = (state._bootGen || 0) + 1;
    let r;
    try { r = await (await fetch(API + '/review/for?rel=' + encodeURIComponent(rel), { cache: 'no-store' })).json(); }
    catch (e) { console.warn('review: server not reachable', e); return; }
    if (gen !== state._bootGen) return;
    state.slug = r.slug; state.key = r.comments_key; state.comments = r.comments || { threads: [] };
    { const have = new Set(state.comments.threads.map(t => t.id)), gone = new Set(state.comments.deleted || []);
      const add = carry.filter(t => !have.has(t.id) && !gone.has(t.id));
      if (add.length) { state.comments.threads.push(...add); setTimeout(saveComments, 0); } }
    // a proposal lives in the article as tracked-change marks, which a fresh open does not have: its thread
    // goes back to "sent" so the poll below proposes it again (the card used to show "Claude proposed" with
    // no tick, no Use and no Send; stress test 2026-10-09)
    state.comments.threads.forEach(t => { if (isTask(t) && t.status === 'proposed' && (t.edit || t.edits)) t.status = 'sent'; });
    state.meta = { title: r.title, before: r.words_before, target: r.words_target, tlabel: r.target_label, created: r.created };   // cards show the round's time (QA 2026-10-08: dropped here)
    state.decided = r.decided || [];
    if (state.awaitingFile) { state.view = 'contextual'; press('rv-v-ctx', true); press('rv-v-list', false); }
    state.awaitingFile = false;
    snapshotDisk(rel);                                   // so a later change on disk can be noticed
    // marks drawn by an earlier boot of this article come off first: booted twice, the round's marks were
    // drawn inside the first set, every change nested in itself (QA 2026-10-08)
    { const e0 = ed(); if (e0.querySelector('del.rl, ins.rl, sup.rl-n')) {
        e0.querySelectorAll('sup.rl-n, ins.rl').forEach(x => x.remove());
        e0.querySelectorAll('del.rl').forEach(x => unwrap(x)); e0.normalize(); } }
    if (r.slug) {
      state.changes = r.changes;
      for (const id in r.decisions) { state.last[id] = r.decisions[id]; if (r.decisions[id] === false) state.st[id] = false; }   // a saved Reject stays rejected (stress test 2026-10-23)
      injectMarks();
    }
    anchorComments();
    // the undo history starts over only when a round's marks were drawn into the article: the reset ran on
    // every answer, seconds after opening, and wiped the edits made meanwhile (stress test 2026-10-09)
    if (H() && r.slug && state.changes.length) H().reset();
    renderAll();
    if (state.comments.threads.some(isTask)) { startPolling(); pollTasks(); }
    else if (state.comments.threads.length || state.changes.length) startPolling();   // replies from another tab reach a tab whose pane is shut (stress test 2026-10-23)
    // something to review opens the margin; otherwise the photo sidebar is the default
    // (Kevin, 2026-09-26: "default to photos bar open unless there are any comments to review")
    const pendingReview = state.changes.some(c => state.last[c.id] === undefined) || state.comments.threads.some(t => !t.resolved);
    if (pendingReview) toggle(true);
    else if (![...document.body.classList].some(k => /-open$/.test(k)) && typeof window.togglePhotoPanel === 'function') { toggle(false); window.togglePhotoPanel(); }
    if (state.changes.length) toast(`${state.changes.length} proposed changes to review`, 4000);
  }

  // ------------------------------------------------------------------ marks
  const ENT = s => s.replace(/&mdash;/g, '—').replace(/&ndash;/g, '–').replace(/&nbsp;/g, ' ')
                    .replace(/&rsquo;/g, '’').replace(/&lsquo;/g, '‘').replace(/&hellip;/g, '…');
  function locate(html, needle) {          // the proposal was matched against the file; the DOM re-serialises entities
    if (!needle) return null;
    if (html.indexOf(needle) >= 0) return needle;
    const n2 = ENT(needle); if (html.indexOf(n2) >= 0) return n2;
    return loose(html, n2) || loose(html, needle);
  }
  // Same text, different spacing (Kevin, 2026-09-29: "sometimes when I send to claude, the output isn't
  // written as a red line"). A third of Claude's answers missed on whitespace alone: pasted text
  // carries line breaks and &nbsp; inside sentences, and the model's find either kept them or
  // turned them into plain spaces, so it no longer matched the live text character for character.
  // Any run of spaces, line breaks or non-breaking spaces matches any other; the match must be unique.
  function loose(html, needle) {
    const parts = needle.split(/(?:\s|&nbsp;| )+/).filter(Boolean);
    if (!parts.length) return null;
    const esc = x => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    let re; try { re = new RegExp(parts.map(esc).join('(?:\\s|&nbsp;|\\u00a0)+'), 'g'); } catch (e) { return null; }
    const hits = html.match(re);
    return hits && hits.length === 1 ? hits[0] : null;
  }
  window.__rvLocate = locate;               // test seam
  // WHERE a change's text is, as [key, index], or null. A find that trimTags shortened ("…</h2>" was what made
  // it unique in the file) can occur more than once in the live HTML, and a bare phrase can also sit in the
  // editor's own table of contents or inside an attribute (a map pin's data-name): the first hit was marked
  // and "applied" at the wrong spot (stress test 2026-10-23). The untrimmed find places it when it can;
  // otherwise the hit has to be the only one outside the chrome and outside a tag.
  function chromeRanges(html) {
    const out = [], re = /<div[^>]*\b(?:class="[^"]*\bed-toc\b[^"]*"|id="toc-b")[^>]*>/g; let m;
    while ((m = re.exec(html))) {
      let depth = 1, i = m.index + m[0].length;
      const t = /<\/?div\b[^>]*>/g; t.lastIndex = i; let x;
      while (depth && (x = t.exec(html))) { depth += x[0][1] === '/' ? -1 : 1; i = x.index + x[0].length; }
      out.push([m.index, i]);
    }
    return out;
  }
  function hitsOf(html, key) { const a = []; let i = -1; while ((i = html.indexOf(key, i + 1)) >= 0) a.push(i); return a; }
  function locateAt(html, needle, full) {
    if (!needle) return null;
    if (full && full !== needle) {
      const k = locate(html, full);
      if (k && hitsOf(html, k).length === 1) {
        const inner = locate(k, needle);
        if (inner) return [inner, html.indexOf(k) + k.indexOf(inner)];
      }
    }
    const key = locate(html, needle); if (!key) return null;
    const chrome = chromeRanges(html);
    const inTag = i => key.indexOf('>') < 0 && html.lastIndexOf('<', i) > html.lastIndexOf('>', i);
    const ok = hitsOf(html, key).filter(i => !chrome.some(([a, b]) => i >= a && i < b) && !inTag(i));
    return ok.length === 1 ? [key, ok[0]] : null;
  }
  window.__rvLocateAt = locateAt;
  // A Claude answer is placed only where its text occurs once, and not inside a pending change. Matched
  // twice, it landed on the first one, not the one commented on; matched inside a round change's
  // deletion, accepting both lost Claude's edit (QA 2026-10-08). Otherwise the card offers it (Use).
  function soleSpot(h, key) {
    const i = h.indexOf(key);
    if (i < 0 || h.indexOf(key, i + 1) >= 0) return false;
    const pre = h.slice(0, i);
    for (const tag of ['del', 'ins']) {
      const o = pre.lastIndexOf('<' + tag + ' class="rl');
      if (o >= 0 && pre.lastIndexOf('</' + tag + '>') < o) return false;
    }
    return true;
  }
  function injectMarks(only) {               // only: just these changes, numbered after the existing ones
    const e = ed(); let html = e.innerHTML;
    const spans = [];
    const list = only || state.changes;
    let n = only ? Math.max(0, ...state.changes.map(c => c.n || 0)) : 0;
    // Every uncommitted change is marked, whatever the server has recorded for it: a decision
    // only becomes real when it is applied in this text and saved. (The standalone review page
    // stored "accept all" as a UI default, which once left this loop with nothing to mark.)
    for (const c of list) {
      if (c.kind === 'grammar') { trimTags(c); c.struct = !balanced(c.find) || !balanced(c.replace); }
      if (c.kind === 'insert') c.struct = false;
      if (c.kind === 'insert') {                 // zero-width span right after the anchor
        const at = locateAt(html, c.after); if (!at) { state.hidden.push(c.id); continue; }
        const i = at[1] + at[0].length; spans.push([i, i, c, '']); continue;
      }
      // a stored rejection is a decision: it is not marked again on reopen (stress test 2026-10-23)
      if (!only && state.st[c.id] === false) continue;
      const at = locateAt(html, c.kind === 'grammar' ? c.find : c.sentence, c.kind === 'grammar' ? c.findFull : null);
      if (!at) { state.hidden.push(c.id); continue; }
      const [key, i] = at;
      // a find that starts inside a tag (an href, an alt) cannot be wrapped in <del>/<ins>:
      // the marks would land inside the tag and mangle it. It is applied whole instead.
      if (html.lastIndexOf('<', i) > html.lastIndexOf('>', i)) {
        // QA 2026-10-02: the chip used to be spliced at the match start, i.e. inside the href, and the
        // saved file carried the mangled tag. The marked span now starts at the tag's own "<".
        c.struct = true;
        spans.push([html.lastIndexOf('<', i), i + key.length, c, key]);
        continue;
      }
      spans.push([i, i + key.length, c, key]);
    }
    spans.sort((a, b) => a[0] - b[0] || (b[1] - b[0]) - (a[1] - a[0]));
    const outer = [];
    for (let i = 0; i < spans.length;) {
      const [s0, e0, c] = spans[i]; const inner = [];
      let j = i + 1; while (j < spans.length && spans[j][0] < e0) { inner.push(spans[j][2]); j++; }
      c.inner = inner.map(x => x.id); inner.forEach(x => x.inside = c.id);
      outer.push(spans[i]); i = j;
    }
    let out = '', pos = 0;
    for (const [s0, e0, c, key] of outer) {
      out += html.slice(pos, s0); n++; c.n = n;
      out += markHtml(c, html.slice(s0, e0), n);
      pos = e0;
    }
    out += html.slice(pos);
    let m = n; for (const [, , c] of outer) for (const id of c.inner) { m++; byId(id).n = m; }
    for (const id of state.hidden) if (!byId(id).n) { m++; byId(id).n = m; }
    e.innerHTML = out;
    if (window.restoreSlotButtons) window.restoreSlotButtons(e);
  }
  // A fix may be anchored with the tag that follows it ("…traveled</div>" so it matches the end
  // of a card and nothing else). The tag is not part of the change: wrapping it in <del> split
  // the fact card's closing tag and, once accepted, pushed the remaining cards out of the grid.
  function trimTags(c) {
    if (c._trimmed) return; c._trimmed = true; c.findFull = c.find;
    // trailing: a shared run of CLOSING tags, but ONLY when their openers sit outside the
    // change. A find that ends at "</b>" whose "<b>" opens INSIDE it (a sentence whose tail
    // clause is bold) is balanced as written; stripping that "</b>" left an open <b> inside
    // the <del> and the <ins>, the parser re-balanced around it, and accepting the change
    // bolded the whole sentence. Same guard as the leading run below.
    const END = /(<\/[a-z][^>]*>\s*)+$/i;
    let a = (c.find.match(END) || [''])[0], b = (c.replace.match(END) || [''])[0];
    if (a && a === b) {
      const shut = [...a.matchAll(/<\/([a-z][a-z0-9]*)/gi)].map(m => m[1].toLowerCase());
      const rest = c.find.slice(0, -a.length);
      if (!shut.some(n => new RegExp('<' + n + '[ >]', 'i').test(rest))) { c.find = rest; c.replace = c.replace.slice(0, -b.length); }
    }
    // leading: a shared run of CLOSING tags. "</b> — the manuscript library…" closes a <b>
    // that opened before the change, so it is unchanged text and belongs outside the marks.
    // Left in, the parser closed the <b> AND the <del> around it, the old text fell out of
    // the <del>, and accepting kept both versions (Yerevan r7: Matenadaran, Ararat, Moscow
    // Cinema all shipped with the old bullet and the new one run together).
    const SHUT = /^(\s*<\/[a-z][^>]*>)+/i;
    a = (c.find.match(SHUT) || [''])[0]; b = (c.replace.match(SHUT) || [''])[0];
    if (a && a === b) { c.find = c.find.slice(a.length); c.replace = c.replace.slice(b.length); }
    // leading: a shared run of OPENING tags, but only when none of them closes inside the
    // change (a shared "<b>…</b>" belongs to the text; stripping it would leave a stray </b>)
    const TAG = /^(\s*<[a-z][^>]*>)+/i;
    a = (c.find.match(TAG) || [''])[0]; b = (c.replace.match(TAG) || [''])[0];
    if (a && a === b) {
      const names = [...a.matchAll(/<([a-z][a-z0-9]*)/gi)].map(m => m[1].toLowerCase());
      const rest = c.find.slice(a.length);
      if (!names.some(n => new RegExp('</' + n + '\\s*>', 'i').test(rest))) { c.find = rest; c.replace = c.replace.slice(b.length); }
    }
  }
  // Can this fragment sit inside an inline <del>/<ins> without the parser moving it? Only if
  // every tag it opens it also closes, in order. "…sour cream</li><li><div…>" cannot: the
  // </li> closes the <ins> with it and the new list item lands outside, unmarked, as live
  // DOM. That is how the r7 photo placeholders arrived as dead "[PHOTO]" text on the wrong
  // side of the line, and how a new heading arrived with its old paragraph still in front.
  const VOID = /^(area|base|br|col|embed|hr|img|input|link|meta|source|track|wbr)$/i;
  function balanced(h) {
    // a fragment that ends or starts partway through a tag ("…walkable <a href=") is never balanced: the regex
    // below skips the half tag, the change was wrapped inline, and accepting it put the <ins> inside the href,
    // mangled the link and lost the text after it (Tunis r5, 2026-12-14). Unbalanced = swapped whole on Accept.
    if (/<[^>]*$/.test(h || '') || /^[^<]*>/.test(h || '')) return false;
    const stack = [];
    for (const m of (h || '').matchAll(/<(\/?)([a-z][a-z0-9]*)[^>]*?(\/?)>/gi)) {
      const [, close, name, self] = m; const n = name.toLowerCase();
      if (self || VOID.test(n)) continue;
      if (!close) { stack.push(n); continue; }
      if (stack.pop() !== n) return false;
    }
    return !stack.length;
  }
  // security (stress 2026-12-18, test 3): a change's `replace`/`html` is raw markup from a round proposal or a Claude thread
  // edit (.tmp/redline/...), which the server draft guard never scans (it only scans a draft's article body). Wrapped live
  // into the editor it would run an <img onerror> / javascript: link on the Access origin. Clean it in an inert <template>
  // (no load, no script runs there) with the editor's own neutralize rules BEFORE it goes into the DOM, so nothing executes.
  function rvClean(html) {
    if (!html || !/[<&]/.test(html) || !window.__edNeutralize) return html == null ? '' : html;
    const t = document.createElement('template');
    t.innerHTML = String(html);
    try { window.__edNeutralize(t.content); } catch (x) {}
    return t.innerHTML;
  }
  function markHtml(c, oldHtml, n) {
    const ce = ' contenteditable="false"';
    // A change that crosses a block boundary is not wrapped at all. The original stays
    // exactly as it is, a chip marks the spot, the pane shows the before and after, and
    // Accept swaps the whole fragment in one piece (decide()).
    if (c.struct)
      return `<ins class="rl ed struct" data-id="${c.id}"${ce}></ins><sup class="rl-n" data-id="${c.id}"${ce}>${n}</sup>${oldHtml}`;
    if (c.kind === 'insert')
      return `<ins class="rl ed blk" data-id="${c.id}"${ce}>${rvClean(c.html)}</ins><sup class="rl-n" data-id="${c.id}"${ce}>${n}</sup>`;
    if (c.kind === 'grammar')
      return `<del class="rl ed" data-id="${c.id}"${ce}>${oldHtml}</del><ins class="rl ed" data-id="${c.id}"${ce}>${rvClean(c.replace)}</ins><sup class="rl-n" data-id="${c.id}"${ce}>${n}</sup>`;
    const cls = c.dest_file ? 'mv' : 'rm';
    return `<del class="rl ${cls}" data-id="${c.id}"${ce}>${oldHtml}</del>` +
           (c.bridge_before ? `<ins class="rl ${cls}" data-id="${c.id}"${ce}>${esc(c.bridge_before)}</ins>` : '') +
           `<sup class="rl-n" data-id="${c.id}"${ce}>${n}</sup>`;
  }
  const byId = id => state.changes.find(c => c.id === id);
  const inDom = id => !!ed().querySelector(`[data-id="${cssq(id)}"]`);
  function unwrap(el) { const p = el.parentNode; while (el.firstChild) p.insertBefore(el.firstChild, el); p.removeChild(el); }
  function pending() { return state.changes.filter(c => state.st[c.id] === undefined && inDom(c.id)); }

  // a decision made from the keyboard keeps the keyboard in the margin: focus moves to the card that is
  // active next (QA 2026-10-08: focus fell back to the page, with no keyboard way to the next card)
  document.addEventListener('keydown', e => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target && e.target.closest && e.target.closest('#rv-canvas .rv-card button')) state._kbd = true;
  }, true);
  function focusActiveCard() {
    if (!state._kbd) return; state._kbd = false;
    setTimeout(() => { const b = document.querySelector('#rv-canvas .rv-card.active button'); if (b) b.focus({ preventScroll: true }); }, 0);
  }
  function decide(id, accept, silent) {
    const c = byId(id); if (!c) return;

    const marks = [...ed().querySelectorAll(`[data-id="${cssq(id)}"]`)];
    if (!marks.length) {
      if (accept && !silent) { toast('This change is not in the open text, so there is nothing to apply. Reject it, or make the edit by hand.', 6000); return; }
      state.st[id] = accept; post(id, accept); if (!silent) renderAll(); return;
    }
    const holder = marks[0].closest('p,li,div.copy,div');
    const ref = marks[0].previousElementSibling || marks[0].parentElement;   // where the change was, once its marks are gone
    if (accept && c.struct) {
      // The fragment was never wrapped: it sits right after this change's own chip and number, so that is the
      // only place it is looked for (a bare locate took the first hit anywhere, and a passage edited since the
      // proposal was "accepted" with nothing applied; stress test 2026-10-23). Comment and lint highlights
      // inside it would stop the find matching; they are drawn from anchors, so they come off and are redrawn.
      // An empty class="" left by a decided neighbour means nothing and is dropped before matching.
      ed().querySelectorAll('mark.cm:not(.draft), mark.lint').forEach(unwrap); ed().normalize();
      ed().querySelectorAll('.rl-hit').forEach(x => x.classList.remove('rl-hit'));   // the jump highlight is transient; on the chip it hid the chip from the search
      const e = ed(), h = e.innerHTML.replace(/ class=""/g, '');
      const cm = new RegExp('<ins class="rl ed struct[^"]*" data-id="' + id + '"').exec(h);   // ids are letters and digits
      const cs = cm ? cm.index : -1;
      const se = cs >= 0 ? h.indexOf('</sup>', cs) : -1, fs = se >= 0 ? se + 6 : -1;
      let key = null, gapLen = 0;
      if (fs >= 0) { const tail = h.slice(fs), k = locate(tail, c.find); const off = k ? tail.indexOf(k) : -1;
        // drawn chrome may sit between the chip and the fragment: the editor puts its table of contents right before
        // the first <h2>, so an intro above that heading had the box in the gap and could never be accepted
        // (Ohrid round 2, 2026-10-24). Chrome is redrawn, so it may go with the passage; real text may not.
        let blank = off >= 0 && !tail.slice(0, off).trim();
        if (off >= 0 && !blank) { const t = document.createElement('template'); t.innerHTML = tail.slice(0, off);
          t.content.querySelectorAll('[data-chrome]').forEach(x => x.remove()); blank = !t.innerHTML.trim(); }
        if (blank) { key = k; gapLen = off; } }
      if (!key) {
        if (!silent) toast('This passage was edited after the change was proposed, so the change no longer fits. Reject it, or make the edit by hand.', 7000);
        return;
      }
      // the typo fixes proposed INSIDE this passage go into its new text (unless rejected already): the
      // replacement still had the old wording, so a fix shown as accepted never reached the page (QA 2026-10-08)
      const rep = (c.inner || []).reduce((t, i) => { const g = byId(i);
        return g && g.kind === 'grammar' && g.find && state.st[i] !== false && t.includes(g.find) ? t.split(g.find).join(g.replace) : t; }, c.replace);
      if (H()) H().checkpoint();
      e.innerHTML = h.slice(0, cs) + rep + h.slice(fs + gapLen + key.length);   // chip, number, gap and fragment out; the new text in
      anchorComments();
    } else {
      if (H()) H().checkpoint();
      for (const m of marks) {
        if (m.tagName === 'SUP') { m.remove(); continue; }
        if (m.tagName === 'DEL') { accept ? m.remove() : unwrap(m); }
        else if (m.tagName === 'INS') { accept ? unwrap(m) : m.remove(); }
      }
      if (accept && holder && holder.isConnected && !holder.textContent.trim() && !holder.querySelector('img,.img-slot-empty,picture,.photo-ph')) holder.remove();
    }
    if (accept) {
      // an accepted change can carry a [PHOTO] marker; make it the same live, clickable slot
      // a marker becomes when the article is opened, instead of dead text until the next open
      const e = ed();
      if (window.adoptPlaceholders) window.adoptPlaceholders(e);
      if (window.restoreSlotButtons) window.restoreSlotButtons(e);
      if (window.restoreMapButtons) window.restoreMapButtons(e);
    }
    state.st[id] = accept; state.last[id] = accept;
    if (c.task) {                              // an answer from Claude: the thread follows the decision
      const th = state.comments.threads.find(t => t.id === c.task);
      // the tick applies the edit AND clears the comment it answered (Kevin, 2026-09-27); a cross leaves it open, marked rejected
      const open = state.changes.some(x => x.task === c.task && x.id !== id && state.st[x.id] === undefined);
      if (th && !open) {
        const any = accept || state.changes.some(x => x.task === c.task && state.st[x.id] === true);
        th.status = any ? 'applied' : 'rejected'; stamp(th);     // stamped: the newest state wins in the store (stress test 2026-10-09)
        if (any) { th.resolved = true; th.anchor = { before: '', quote: plain(c.replace).replace(/\s+/g, ' ').trim().slice(0, 120), after: '' }; }
        anchorComments(); saveComments();
      }
      // a Claude edit you accepted is saved at once: no "did that land?", no stale copy on reload
      if (accept && window.saveFile) setTimeout(() => { try { if (typeof fileHandle !== 'undefined' && fileHandle) window.saveFile({ auto: true }); } catch (e) {} }, 400);
    }
    if (accept) resolveAnsweredThreads();
    if (H() && H().label) H().label((accept ? 'Accepted' : 'Rejected') + (c.task ? ' Claude: ' : ': ') + plain(c.replace || c.sentence || '').replace(/\s+/g, ' ').slice(0, 48));
    const posted = { [id]: accept };
    if (c.inner && c.inner.length) {
      // the layout change replaced the whole passage, so a fix inside it was "accepted" but never in the
      // text (QA 2026-10-08). It is accepted only if its words are in what went in; otherwise it is
      // recorded as not applied, so Decided never offers to reverse a change that did not happen.
      const flat = t => plain(t || '').replace(/\s+/g, ' ').trim();
      if (accept) { ed().querySelectorAll('mark.cm:not(.draft), mark.lint').forEach(unwrap); ed().normalize(); }   // a comment's mark across the words hid the find (stress test 2026-10-09)
      if (accept) c.inner.forEach(i => {
        const g = byId(i); let v = false;
        if (g && g.kind === 'grammar' && g.replace) {
          if (flat(ed().innerHTML).includes(flat(g.replace))) v = true;            // went in with the new text
          else {                                                                  // it only overlapped the passage: apply it where it now stands
            const h = ed().innerHTML.replace(/ class=""/g, ''), k = locate(h, g.find);
            if (k && h.indexOf(k) === h.lastIndexOf(k)) { ed().innerHTML = h.replace(k, () => rvClean(g.replace)); v = true; }
          }
        }
        state.st[i] = v; state.last[i] = v; posted[i] = v;
      });
      else reinject(c.inner);
      if (accept) anchorComments();
    }
    post(posted);
    if (H()) H().touch(); dirty();
    previewDecision(null);
    focusActiveCard();
    if (!silent) { renderAll(); advanceFrom(id, holder && holder.isConnected ? holder : ref); }
  }
  // A round's Claude reply on a comment names the changes that answer it: "Round krushevo-r10 (g34): ..." or
  // "(g07, g03)". Accepting those changes used to leave the comment open, so every answered comment had to be
  // resolved by hand afterwards (Kevin, 2026-10-31: "when I accept a claude comment in the editor, the comment still
  // lingers and i have to click it again to make it go away"). Once every change a reply names is decided and at least
  // one was accepted, the thread resolves itself. All rejected leaves it open, so it can be answered again.
  // The changes a thread's Claude reply names for the OPEN round: "Round krushevo-r10 (g34)", or "In round 5 (g02)" when
  // the open round's slug ends in -r5, with "g19 to g21" read as a range. Shared by the auto-resolve below and by the
  // tick on a comment card (resolve).
  // QA 2026-11-10, three forms real replies use: a hyphen range "(g01-g04)" (only g01 and g04 were read, so a rewrite
  // split over four changes came out half-applied), "(g20, carried from r6 g22)" (the r6 id is ANOTHER round's g22, and
  // the open round's unrelated g22 was accepted), and "round" must be a whole word ("around 7 (g50)" named g50).
  function namedChanges(t) {
    if (!state.slug || !t) return [];
    const esc = state.slug.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const n = /-r(\d+)$/.exec(state.slug);
    const re = new RegExp('\\bround\\s+(?:' + esc + (n ? '|' + n[1] : '') + ')\\s*\\(([^)]*)\\)', 'i');
    const rep = (t.replies || []).filter(r => r.author === 'Claude' && re.test(r.text || '')).pop();
    if (!rep) return [];
    let txt = rep.text.match(re)[1];
    // an id qualified by a round ("carried from r6 g22", "r6's g22", "round 6 g22") is that round's change: dropped
    // unless the round named is the open one
    txt = txt.replace(/(?:\bround\s+|\br)(\d+)(?:'s|’s)?\s*:?\s*([a-z]\d{1,3})\b/gi, (m, r, g) => (n && r === n[1] ? ' ' + g : ' '));
    // ranges: "g19 to g21", "g01-g04", "g01–g04", "g01 - 04"
    txt = txt.replace(/\b([a-z])(\d{1,3})\s*(?:to|-|–|—)\s*\1?(\d{1,3})\b/gi, (m, p, a, b) => {
      if (+b < +a) return m;
      const o = []; for (let i = +a; i <= +b && o.length < 60; i++) o.push(p + String(i).padStart(a.length, '0')); return o.join(', '); });
    return [...new Set(txt.match(/\b[a-z]\d{1,3}\b/gi) || [])].filter(x => byId(x));
  }
  function resolveAnsweredThreads() {
    if (!state.slug || !state.comments || !state.comments.threads) return;
    let changed = false;
    for (const t of state.comments.threads) {
      if (t.resolved) continue;
      const ids = namedChanges(t);
      if (!ids.length || ids.some(x => state.st[x] === undefined)) continue;
      if (!ids.some(x => state.st[x] === true)) continue;
      t.resolved = true; t.resolved_by = 'round'; stamp(t); unwrapMark(t.id); changed = true;   // not Kevin's click: the Shadow reviewer's scoring must not read it as his acceptance (2026-11-06)
    }
    if (changed) { saveComments(); renderAll(); }
  }
  function reinject(ids) {                   // a rejected cut keeps its sentence, so its grammar fixes are offered again
    const e = ed(); let html = e.innerHTML;
    for (const id of ids) {
      const c = byId(id); const key = locate(html, c.find); if (!key) continue;
      html = html.replace(key, () => markHtml(c, key, c.n));   // a function: "$$" in the text is literal
    }
    e.innerHTML = html; if (window.restoreSlotButtons) window.restoreSlotButtons(e);
  }
  function decideAll(accept) {
    const list = pending(); if (!list.length) return;
    if (!confirm(`${accept ? 'Accept' : 'Reject'} all ${list.length} remaining changes?`)) return;
    // one step: each decide() took its own checkpoint, so Ctrl+Z after Accept all brought back one change at a
    // time (stress test 2026-11-15). The group records the article before and after the whole batch.
    const all = () => { list.forEach(c => decide(c.id, accept, true)); };
    if (H() && H().group) H().group(all); else { if (H()) H().checkpoint(); all(); }
    if (H() && H().label) H().label(`${accept ? 'Accepted' : 'Rejected'} all ${list.length} changes`);
    renderAll(); toast(`${accept ? 'Accepted' : 'Rejected'} ${list.length} changes.`);
  }
  async function post(map, accept) {
    if (!state.slug) return;
    const body = typeof map === 'string' ? { [map]: accept } : map;
    return sendDecisions(state.slug, body);
  }
  /* stress 2026-12-09 A-m6: a decision the server never got (signed out, or any outage) was only toasted, so after a reload a
     rejected change came back undecided (accepts are re-sent by the commit after a save; rejects never were). A failed one is
     kept per round and sent again: every 30 s, after the next save, and as soon as the sign-in is back. A later decision on
     the same change replaces it, and one that went through takes it off the list. */
  const decFails = {};
  let decTimer = 0;
  const decWhy = () => window.__signedOutActive ? 'Your sign-in has expired: the decision is kept here and saved when you sign in again.' : 'Could not save the decision yet: it is kept here and tried again.';
  async function sendDecisions(slug, body) {
    try {
      const res = await fetch(API + `/review/${slug}/decisions`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (!/json/i.test(res.headers.get('content-type') || '') || res.status === 401 || res.status >= 500) throw new Error('HTTP ' + res.status);
      const r = await res.json();
      if (!res.ok) {                            // the server read it and said no (a round gone): final, not tried again
        if (decFails[slug]) { for (const id of Object.keys(body)) delete decFails[slug][id]; if (!Object.keys(decFails[slug]).length) delete decFails[slug]; }
        toast('The decision was not saved: ' + ((r && r.error) || 'HTTP ' + res.status), 7000); return false;
      }
      const left = decFails[slug];
      if (left) { for (const id of Object.keys(body)) if (left[id] === body[id]) delete left[id]; if (!Object.keys(left).length) delete decFails[slug]; }
      if (r && r.kept && r.kept.length) {       // another tab accepted and saved it: the text is in the file, so it stays accepted
        r.kept.forEach(id => { state.st[id] = true; state.last[id] = true; });
        toast('That change was already accepted and saved from another tab, so it stays. To take it back, open List, show the decided changes and choose Reject there.', 8000);
        renderAll();
      }
      return true;
    }
    catch (e) {
      decFails[slug] = Object.assign(decFails[slug] || {}, body);
      clearTimeout(decTimer); decTimer = setTimeout(retryDecisions, 30000);
      toast(decWhy(), 6000);
      return false;
    }
  }
  function retryDecisions() {
    clearTimeout(decTimer); decTimer = 0;
    for (const slug of Object.keys(decFails)) { const b = Object.assign({}, decFails[slug]); if (Object.keys(b).length) sendDecisions(slug, b); }
  }
  function syncFromDom() {                   // after undo/redo the DOM is the truth
    // marks of a change this round no longer tracks (it was accepted, saved and committed): an undo
    // brought them back, but the file already has the change, so it stays applied here too
    const orphans = () => [...ed().querySelectorAll('[data-id]')].filter(m => (m.matches('ins.rl,del.rl,sup.rl-n')) && !byId(m.dataset.id));
    // a whole-passage (layout) change is drawn as a chip in front of the OLD passage, untouched: taking the chip off left the
    // old words in the page under a toast saying the change stays, and the next save wrote them back over a change that
    // decisions.json and progress.json both call accepted (stress test 2026-12-18). Its new text is put in again, as decide() does.
    let put = 0;
    for (const chip of orphans().filter(m => m.matches('ins.rl.struct'))) {
      const id = chip.dataset.id, d = state.decided.find(x => x.id === id && x.accepted && x.find);
      if (!d || !/^[A-Za-z0-9_-]+$/.test(id)) continue;
      ed().querySelectorAll('mark.cm:not(.draft), mark.lint').forEach(unwrap); ed().normalize();
      const e = ed(), h = e.innerHTML.replace(/ class=""/g, '');
      const cm = new RegExp('<ins class="rl ed struct[^"]*" data-id="' + id + '"').exec(h), cs = cm ? cm.index : -1;
      const se = cs >= 0 ? h.indexOf('</sup>', cs) : -1, fs = se >= 0 ? se + 6 : -1;
      if (fs < 0) continue;
      const tail = h.slice(fs), k = locate(tail, d.find), off = k ? tail.indexOf(k) : -1;
      if (off < 0) continue;
      const t = document.createElement('template'); t.innerHTML = tail.slice(0, off);
      t.content.querySelectorAll('[data-chrome]').forEach(x => x.remove());
      if (t.innerHTML.trim()) continue;
      e.innerHTML = h.slice(0, cs) + rvClean(d.replace) + h.slice(fs + off + k.length);
      if (window.setDirty) try { window.setDirty(true); } catch (err) {}
      put++;
    }
    const orphan = orphans();
    if (orphan.length || put) {
      for (const m of orphan) { if (m.tagName === 'DEL') m.remove(); else if (m.tagName === 'INS') unwrap(m); else m.remove(); }
      toast('That change is already saved and committed, so it stays. To take it back, open List, show the decided changes and choose Reject instead.', 7000);
    }
    const changed = {};
    for (const c of state.changes) {
      if (state.hidden.includes(c.id)) continue;      // never located: not in the page is not a decision (stress test 2026-10-23)
      const present = inDom(c.id);
      if (present && state.st[c.id] !== undefined) { state.st[c.id] = undefined; changed[c.id] = null; }
      else if (!present && state.st[c.id] === undefined && state.last[c.id] !== undefined) { state.st[c.id] = state.last[c.id]; changed[c.id] = state.last[c.id]; }
    }
    if (Object.keys(changed).length) post(changed);
    anchorComments(); renderAll();
  }
  // a click that ends a text selection is a copy, not a jump: jump/focusThread re-render the margin, which wiped the
  // selection and, inside a change card's nested thread, took the focus out of the reply box (Kevin, 2026-10-30:
  // "I can't reply to that comment" / "make the text in the comments copiable")
  const selecting = () => { const s = window.getSelection(); return !!(s && !s.isCollapsed && String(s).trim()); };
  function jump(id, fromDoc) {
    state.active = id;
    ed().querySelectorAll('.rl-hit').forEach(x => x.classList.remove('rl-hit'));
    const marks = [...ed().querySelectorAll(`[data-id="${cssq(id)}"]`)];
    marks.forEach(m => (m.closest('p,li,div.copy') || m).classList.add('rl-hit'));
    // scroll only when the change is out of view: centering it on every jump made the
    // article leap on each Accept, even when the next change was already on screen
    if (marks[0] && !fromDoc) reveal(marks[0]);
    renderAll();
    const card = document.querySelector(`.rv-card[data-id="${cssq(id)}"]`); if (card) card.scrollIntoView({ block: 'nearest' });
  }
  // a change's first mark can be hidden (its number, a cut shown as accepted in a preview, a mark inside a folded
  // block): its rectangle is 0 x 0 at the window's corner, and the jump scrolled the article to the top instead of
  // to the change (stress test 2026-11-15). The jump goes to the first mark of the change that can be seen, else
  // to the nearest block around it that can.
  function visibleAnchor(el) {
    const seen = x => { const r = x.getBoundingClientRect(); return r.width > 0 || r.height > 0; };
    if (!el || seen(el)) return el;
    const key = el.dataset && el.dataset.id ? `[data-id="${cssq(el.dataset.id)}"]` : el.dataset && el.dataset.cm ? `[data-cm="${cssq(el.dataset.cm)}"]` : null;
    if (key) { const m = [...ed().querySelectorAll(key)].find(seen); if (m) return m; }
    for (let p = el.parentElement; p && p !== ed(); p = p.parentElement) if (seen(p)) return p;
    return null;
  }
  function reveal(el) {                      // the smallest scroll that brings the change into view, with some context
    el = visibleAnchor(el); if (!el) return;
    const sc = document.querySelector('.editor-scroll'); if (!sc) { el.scrollIntoView({ block: 'center' }); return; }
    const r = el.getBoundingClientRect(), s = sc.getBoundingClientRect(), M = 120;
    if (r.top >= s.top + 24 && r.bottom <= s.bottom - 24) return;                 // already on screen: leave the page alone
    if (r.top < s.top + 24) sc.scrollTop -= (s.top + M) - r.top;
    else sc.scrollTop += r.bottom - (s.bottom - M);
  }
  function step(dir) {
    const order = pending().map(c => c.id); if (!order.length) return;
    const i = order.indexOf(state.active); jump(order[(i + dir + order.length) % order.length]);
  }
  function advanceFrom(id, from) {           // Word moves to the next change after Accept / Reject
    const order = pending(); if (!order.length) { state.active = null; renderAll(); return; }
    let next = null;
    if (from && from.isConnected) {
      const placed = order.map(c => [c, ed().querySelector(`[data-id="${cssq(c.id)}"]`)]).filter(x => x[1]);
      placed.sort((a, b) => (a[1].compareDocumentPosition(b[1]) & Node.DOCUMENT_POSITION_FOLLOWING) ? -1 : 1);
      const below = placed.filter(x => from.compareDocumentPosition(x[1]) & Node.DOCUMENT_POSITION_FOLLOWING);
      // the next change down the page, or, after the last one, the nearest above it
      next = below.length ? below[0][0] : (placed.length ? placed[placed.length - 1][0] : null);
    }
    if (!next) {
      const idx = state.changes.findIndex(c => c.id === id);
      next = order.find(c => state.changes.indexOf(c) > idx) || order[0];
    }
    // the next card lights up; the article itself stays where Kevin left it (a scroll on
    // every Accept was "disruptive", 2026-09-26). Clicking the card still reveals its text.
    jump(next.id, true);
  }

  // ------------------------------------------------------------------ save
  function prepareForSave(saveEl) {
    saveEl.querySelectorAll('sup.rl-n').forEach(x => x.remove());
    saveEl.querySelectorAll('ins.rl').forEach(x => x.remove());          // undecided insertions do not ship
    saveEl.querySelectorAll('del.rl').forEach(unwrap);                   // undecided deletions stay as original text
    saveEl.querySelectorAll('mark.cm').forEach(unwrap);                  // comment anchors never ship
  }
  // Before the editor writes the article: would it strand a moved sentence or take a Maps link off the
  // site? (QA 2026-10-08: that check ran only AFTER the save, refused, and the sentence was lost.)
  // Only a save with an accepted cut can; anything else is ok at once.
  async function precheck(html) {
    if (!state.slug) return { ok: true };
    const accepted = Object.keys(state.st).filter(id => state.st[id] === true);
    if (!accepted.some(id => { const c = byId(id); return c && c.kind === 'cut'; })) return { ok: true };
    try {
      let body = JSON.stringify({ accepted, html }); const headers = { 'Content-Type': 'application/json' };
      if (typeof CompressionStream !== 'undefined') {
        body = await new Response(new Blob([body]).stream().pipeThrough(new CompressionStream('gzip'))).arrayBuffer();
        headers['Content-Encoding'] = 'gzip';
      }
      const resp = await fetch(API + `/review/${state.slug}/precheck`, { method: 'POST', headers, body });
      if (!resp.ok) throw new Error('the photo server answered ' + resp.status);     // a 400 with no problems in it read as "all clear"
      const r = await resp.json();
      // a move that cannot be placed would lose its sentence: that blocks the save. A Maps link taken off
      // the site by a cut Kevin accepted is his call: it saves, with a warning naming the links.
      const warn = r.lost && r.lost.length ? ['this save takes ' + r.lost.length + ' Google Maps link' + (r.lost.length === 1 ? '' : 's') +
        ' off the site (the cut removed the only one): ' + r.lost.map(u => decodeURIComponent((u.split('/place/')[1] || u).split('/')[0]).replace(/\+/g, ' ')).join(', ')] : [];
      if (!(r.problems || []).length) return { ok: true, warn };
      const why = r.problems.map(x => 'change ' + ((byId(x.id) || {}).n || x.id) + ' cannot be placed (' + x.why + ')');
      return { ok: false, why };
    } catch (e) {
      return { ok: false, why: [(e && /answered \d+/.test(e.message) ? e.message : 'the photo server is not answering') + ', and an accepted move needs it to write the supporting article'] };
    }
  }

  // the context of every anchored comment, re-read from where its mark sits NOW: an edit just before or after a
  // comment used to leave its stored context stale, and the next open looked for words that were no longer there
  // (stress test 2026-11-06). Called after every save.
  function recaptureAnchors() {
    if (!state.comments || !state.comments.threads) return;
    const root = ed(); if (!root) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = []; let text = ''; let n;
    while ((n = walker.nextNode())) { if (n.parentElement.closest('sup.rl-n,ins.rl')) continue; nodes.push([n, text.length]); text += n.nodeValue; }
    const off = new Map(nodes);
    let changed = false;
    for (const t of state.comments.threads) {
      if (t.resolved || !t.anchor || t.anchor.where || isGeneral(t.anchor)) continue;
      const marks = cmQA(`mark.cm[data-cm="${cssq(t.id)}"]`); if (!marks.length) continue;
      const first = marks[0].firstChild, last = marks[marks.length - 1].lastChild;
      if (!first || !last || !off.has(first) || !off.has(last)) continue;
      const i = off.get(first), e = off.get(last) + last.nodeValue.length;
      const a = { quote: text.slice(i, e), before: text.slice(Math.max(0, i - 40), i), after: text.slice(e, e + 40) };
      if (!a.quote.trim()) continue;
      if (a.quote !== t.anchor.quote || a.before !== t.anchor.before || a.after !== t.anchor.after) { t.anchor = a; t.unanchored = false; changed = true; }
    }
    if (changed) saveComments();
  }
  async function onSaved() {
    try { recaptureAnchors(); } catch (e) {}
    if (state.rel) await snapshotDisk(state.rel);    // our own write is not a change to warn about
    { const b = $('rv-banner'); if (b && /changed on disk/.test(b.textContent)) b.style.display = 'none'; }   // the save merged it
    if (Object.keys(decFails).length) retryDecisions();   // A-m6: a save went through, so the server answers again
    if (!state.slug) return;
    const sent = Object.keys(state.st).filter(id => state.st[id] === true);
    if (!sent.length) return;
    try {
      const r = await (await fetch(API + `/review/${state.slug}/commit`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ accepted: sent }) })).json();
      // accepted changes the server did not record (their new words are not in the saved page as the round wrote them): they
      // were dropped here as committed, never sent again, and the round stayed open with no card to show why (r4 g01 and g05,
      // r5 g06; stress test 2026-12-18). They stay accepted in the margin and are sent again with the next save.
      const left = new Set(Array.isArray(r.unrecorded) ? r.unrecorded : []);
      const accepted = sent.filter(id => !left.has(id));
      if (r.ok && left.size) toast(left.size + ' accepted change(s) could not be confirmed in the saved article (' + sent.filter(id => left.has(id)).map(id => { const c = byId(id); return c && c.n ? '#' + c.n : id; }).join(', ') +
        '): the round stays open. Reject them if you rewrote those words yourself.', 12000);
      // accepted and then rewritten by hand before the save (Sahara r11 g07, stress test 2026-12-25): the server counts them as
      // done with his words kept, and says which, so the round can close instead of waiting on a change with nothing left to do
      const hand = Array.isArray(r.by_hand) ? r.by_hand : [];
      const handNote = hand.length ? ` ${hand.map(id => { const c = byId(id); return c && c.n ? '#' + c.n : id; }).join(', ')} ${hand.length === 1 ? 'was' : 'were'} already changed by you: your words are kept and ${hand.length === 1 ? 'it counts' : 'they count'} as done.` : '';
      if (r.ok) {
        if (!left.size) toast(`Saved. ${r.applied} accepted change(s) committed` + (r.destination_writes ? `, ${r.destination_writes} sentence(s) written into supporting articles.` : '.') + handNote, hand.length ? 10000 : 6000);
        // a saved decision stays reversible under Decided (in List) instead of vanishing with its card:
        // Kevin, 2026-09-30, could not reject #15 once the autosave had committed it
        const slug = state.slug, keep = (c, v) => { if (c && c.kind === 'grammar' && !state.decided.some(x => x.round === slug && x.id === c.id))
          state.decided.push({ round: slug, id: c.id, n: c.n, section: c.section, find: c.find, replace: c.replace, accepted: v }); };
        accepted.forEach(id => keep(byId(id), true));
        state.changes = state.changes.filter(c => !accepted.includes(c.id)); accepted.forEach(id => delete state.st[id]);
        if (r.complete) {
          state.changes.filter(c => state.st[c.id] === false).forEach(c => keep(c, false));
          state.slug = null; state.changes = [];
          toast('Review complete: every change is decided and applied. To change your mind on one, open List and show the decided changes.' + handNote, hand.length ? 12000 : 7000);
        }
        renderAll();
      } else toast('Saved the article, but the supporting-article writes failed: ' + (r.problems || []).join(' | '), 12000);
    } catch (e) { toast('Saved the article, but could not reach the server to commit the moves.', 8000); }
  }

  // ------------------------------------------------------------------ comments
  let _range = null;
  function captureSelection() {
    const s = window.getSelection();
    const z = s && s.rangeCount ? zoneOf(s.anchorNode) : null;
    const ok = s && s.rangeCount && !s.isCollapsed && (z ? zoneOf(s.focusNode) === z : ed().contains(s.anchorNode));   // a banner selection stays in its line
    _range = ok ? s.getRangeAt(0).cloneRange() : null;
    _caret = s && s.rangeCount && ed().contains(s.anchorNode) ? s.anchorNode : null;
  }
  function rangeText(range) {                 // what findRange() will look for: sup.rl-n and ins.rl left out
    const w = document.createTreeWalker(rootOf(range.startContainer), NodeFilter.SHOW_TEXT); let out = '', n;
    while ((n = w.nextNode())) {
      if (!range.intersectsNode(n) || n.parentElement.closest('sup.rl-n,ins.rl')) continue;
      const a = n === range.startContainer ? range.startOffset : 0, b = n === range.endContainer ? range.endOffset : n.nodeValue.length;
      out += n.nodeValue.slice(a, b);
    }
    return out;
  }
  function textAround(range) {
    const quote = rangeText(range) || range.toString();
    const root = rootOf(range.startContainer), z = zoneOf(range.startContainer);
    const pre = range.cloneRange(); pre.collapse(true); pre.setStart(root, 0);
    const post = range.cloneRange(); post.collapse(false); post.setEnd(root, root.childNodes.length);
    const a = { quote, before: pre.toString().slice(-40), after: post.toString().slice(0, 40) };
    if (z) a.where = z;                        // 'title' | 'lead': the hero banner, not the article body
    return a;
  }
  function newComment() {
    if (state.draft) { toast('Another comment is in progress.'); return; }
    if (!_range || !_range.toString().trim()) return newGeneral();
    if (state.filter === 'changes') setFilter('all'); toggle(true);
    state.draft = { range: _range, anchor: textAround(_range), id: 'c' + Date.now().toString(36) };
    state.active = state.draft.id;               // the draft is the card that is pinned and kept on screen
    // Word highlights the anchor while the draft is open
    wrapRange(_range, state.draft.id, true);
    renderAll();
    setTimeout(() => { const ta = document.querySelector('.rv-cm.draft textarea'); if (ta) ta.focus(); }, 0);
  }
  function newGeneral() {                     // nothing selected: a comment on the section the caret is in, or on the article
    if (state.filter === 'changes') setFilter('all'); toggle(true);
    const h = sectionAt(_caret);
    const anchor = { quote: '', before: '', after: '', where: 'general' };
    if (h) { anchor.section = h.id || ''; anchor.sectionText = h.textContent.replace(/\s+/g, ' ').trim(); }
    state.draft = { anchor, id: 'c' + Date.now().toString(36), general: true };
    state.active = state.draft.id;               // pinned and kept on screen, like a draft on a selection
    _caret = null;
    renderAll();
    const el = generalEl(anchor); if (el && el.scrollIntoView) { const r = el.getBoundingClientRect(); if (r.top < 0 || r.top > innerHeight) el.scrollIntoView({ block: 'start' }); }
    setTimeout(() => { const ta = document.querySelector('.rv-cm.draft textarea'); if (ta) ta.focus(); }, 0);
  }
  function wrapRange(range, id, draft, kind) {   // one <mark> per text node, so the article's own structure is never touched
    kind = kind || 'cm';
    const walker = document.createTreeWalker(rootOf(range.startContainer), NodeFilter.SHOW_TEXT);
    const nodes = []; let n, first = null;
    const keep = x => range.intersectsNode(x) && x.nodeValue.trim() && !x.parentElement.closest('sup.rl-n');
    // stress test 2026-12-18 (scale): every text node of the article was tested for EACH highlight (850 open comments on a
    // 1.4 MB page froze the editor for 18 s on open). A range between two text nodes is walked from its first to its last only.
    if (range.startContainer.nodeType === 3 && range.endContainer.nodeType === 3) {
      walker.currentNode = range.startContainer;
      for (n = range.startContainer; n; n = walker.nextNode()) { if (keep(n)) nodes.push(n); if (n === range.endContainer) break; }
    } else while ((n = walker.nextNode())) if (keep(n)) nodes.push(n);
    for (let t of nodes) {
      const s0 = t === range.startContainer ? range.startOffset : 0, e0 = t === range.endContainer ? range.endOffset : t.nodeValue.length;
      if (e0 <= s0) continue;
      if (e0 < t.nodeValue.length) t.splitText(e0);
      if (s0 > 0) t = t.splitText(s0);
      const m = document.createElement('mark'); m.className = kind + (draft ? ' draft' : ''); m.dataset[kind] = id;
      t.parentNode.insertBefore(m, t); m.appendChild(t); first = first || m;
    }
    return first;
  }
  function unwrapMark(id) { cmQA(`mark.cm[data-cm="${cssq(id)}"]`).forEach(unwrap); }
  function postDraft(text, toClaude) {
    const d = state.draft; if (!d || !text.trim()) return;
    if (toClaude && isGeneral(d.anchor)) { toClaude = false; toast('A general comment is answered in the next round, not as a live edit.', 4500); }
    if (toClaude && d.anchor && d.anchor.where) { toClaude = false; toast('Title and subtitle: left as a comment (live edits work in the article text only).', 4500); }
    const m = cmQ(`mark.cm[data-cm="${cssq(d.id)}"]`); if (m) m.classList.remove('draft');
    const t = { id: d.id, author: AUTHOR, text: text.trim(), created: new Date().toISOString(), anchor: d.anchor, resolved: false, replies: [] };
    if (toClaude) { t.kind = 'task'; t.status = 'sent'; t.sentAt = new Date().toISOString(); stamp(t); }
    state.comments.threads.push(t);
    state.draft = null; _range = null; state.active = d.id;
    (toClaude ? beforeSend(t) : Promise.resolve()).then(saveComments).then(() => { if (toClaude) { toast('Sent. The edit lands here when Claude answers.', 4000); pollTasks(); } }); renderAll();
  }
  // ---- tasks: comments sent to Claude come back with an edit that goes into this text ----
  const isTask = t => t.kind === 'task' || t.kind === 'rewrite';
  // What Claude needs to answer against the text as it is NOW: the blocks the comment's
  // highlight sits in (a whole list when it spans items), marks stripped. And the article is
  // saved first, so the answerer's copy of the rest of the page matches the screen too.
  function liveContext(id) {
    const marks = [...cmQA(`mark.cm[data-cm="${cssq(id)}"]`)];
    if (!marks.length) return '';
    const blocks = [];
    for (const m of marks) {
      let b = m.closest('li') ? (m.closest('ul, ol') || m.closest('li')) : m.closest('p, h2, h3, h4, blockquote, figcaption, .img-caption, div.fn-sub-hd');
      if (b && ed().contains(b) && !blocks.includes(b)) blocks.push(b);
    }
    return blocks.map(b => b.outerHTML.replace(/<mark class="(?:cm|lint)\b[^>]*>([\s\S]*?)<\/mark>/g, '$1')
                                       .replace(/<(del|ins) class="rl[^"]*"[^>]*>[\s\S]*?<\/\1>/g, m => /^<ins/.test(m) ? '' : m.replace(/<\/?del[^>]*>/g, ''))
                                       .replace(/<sup class="rl-n[^>]*>[\s\S]*?<\/sup>/g, '')).join('\n');
  }
  async function beforeSend(t) {
    try { t.live = liveContext(t.id); } catch (e) { t.live = ''; }
    try {
      if (typeof fileHandle !== 'undefined' && fileHandle && window.saveFile && typeof isDirty !== 'undefined' && isDirty) await window.saveFile({ auto: true });
    } catch (e) {}
  }
  // "moved it to gyumri.html" in a reply: the file name opens that article, "#more-stops" jumps here
  const linkFiles = s => s.replace(/\b([a-z0-9-]+\.html)(#[a-z0-9-]+)?\b/g, (m, f, h) => `<button class="rp-open" data-file="${f}" data-hash="${h || ''}" title="Open ${f}">${m}</button>`)
                          .replace(/(^|[\s(])#([a-z][a-z0-9-]+)\b/g, (m, pre, id) => `${pre}<button class="rp-open" data-hash="#${id}" title="Go to #${id}">#${id}</button>`);
  document.addEventListener('click', e => {
    const b = e.target.closest && e.target.closest('.rp-open'); if (!b) return;
    e.preventDefault(); e.stopPropagation();
    const f = b.dataset.file, h = b.dataset.hash;
    if (f && state.rel && !state.rel.endsWith('/' + f)) {
      const rel = state.rel.replace(/[^/]+$/, '') + f;
      if (window.__apOpen) window.__apOpen(rel);
      return;
    }
    const el = h && ed().querySelector(h); if (el) el.scrollIntoView({ block: 'center' });
  }, true);
  // 5: right-click on a selection sends one of the common asks straight to Claude
  const QUICK = [['Rewrite', 'rewrite'], ['Shorter', 'make this shorter'], ['Less formal', 'less formal, more like me'],
                 ['Synonym', 'synonym'], ['Link this', 'link this (Maps pin for a place, my article if I have one)'],
                 ['Look this up', 'look this up and fill it in, with the source in the reply']];
  // A quick pick leaves a COMMENT on the selection, for the next review round (Kevin, 2026-10-15: the live
  // "send to Claude" edits were not going through; "just leave the comment instead").
  function quickTask(text, range) {
    const a = textAround(range), id = 'c' + Date.now().toString(36);
    wrapRange(range, id, false);
    const t = { id, author: AUTHOR, text, created: new Date().toISOString(), anchor: a, resolved: false, replies: [] };
    state.comments.threads.push(t);
    state.active = id; if (state.filter === 'changes') setFilter('all');
    saveComments(); renderAll(); toggle(true);
    toast('Comment left: ' + text, 3000);
  }
  function quickMenu(x, y, range) {
    let m = document.getElementById('rv-quick'); if (m) m.remove();
    m = document.createElement('div'); m.id = 'rv-quick';
    m.innerHTML = `<div class="qh">${CLAUDE_MARK} Comment for the next round</div>` + QUICK.map(([l], i) => `<button data-i="${i}">${l}</button>`).join('') +
                  '<button data-i="c" class="qc">Comment…</button>';
    m.style.left = Math.min(x, innerWidth - 190) + 'px'; m.style.top = Math.min(y, innerHeight - 260) + 'px';
    document.body.appendChild(m);
    const esc = e => { if (e.key === 'Escape') { m.remove(); document.removeEventListener('keydown', esc); } };
    document.addEventListener('keydown', esc);
    m.onclick = e => {
      const b = e.target.closest('button'); if (!b) return;
      m.remove(); document.removeEventListener('keydown', esc);
      if (b.dataset.i === 'c') { _range = range; newComment(); return; }
      quickTask(QUICK[+b.dataset.i][1], range);
    };
    setTimeout(() => document.addEventListener('mousedown', function off(ev) { if (!m.contains(ev.target)) { m.remove(); document.removeEventListener('mousedown', off); } }), 0);
  }
  document.addEventListener('contextmenu', e => {
    const inBanner = !!(e.target.closest && e.target.closest('#ed-masthead [data-mh]'));
    if (!ed() || !(ed().contains(e.target) || inBanner) || !state.rel) return;
    const s = getSelection(); if (!s.rangeCount || s.isCollapsed || !(ed().contains(s.anchorNode) || (inBanner && zoneOf(s.anchorNode) && zoneOf(s.anchorNode) === zoneOf(s.focusNode)))) return;
    e.preventDefault();
    quickMenu(e.clientX, e.clientY, s.getRangeAt(0).cloneRange());
  });
  // the Claude app icon itself (Images/web/ui/claude-icon.png), served by the photo server
  const CLAUDE_MARK = '<img class="claude-mark" src="' + API + '/site/Images/web/ui/claude-icon.png" alt="" width="16" height="16">';
  // Author avatars (2026-11-07): assets/avatars/avatars.js, when it is there, exposes window.avatarFor(author) ->
  // an <img>/<svg> element or null. A card header shows it before the name (24px, round) in place of the initial;
  // without the script, or for an author it does not know, the initial stays as it always was.
  const avInit = (a, cls) => `<span class="av${cls ? ' ' + cls : ''}" data-au="${esc(a || '')}">${esc((a || '?')[0])}</span>`;
  function applyAvatars(root) {
    if (typeof window.avatarFor !== 'function') return;
    root.querySelectorAll('.av[data-au]').forEach(s => {
      let el = null; try { el = window.avatarFor(s.dataset.au); } catch (e) { el = null; }
      if (!(el instanceof Element)) return;
      s.textContent = ''; s.classList.add('pic'); s.appendChild(el.cloneNode(true));
    });
  }
  function sendToClaude(id) {
    const t = state.comments.threads.find(x => x.id === id); if (!t) return;
    if (t.anchor && t.anchor.where) { toast((isGeneral(t.anchor) ? 'A general' : 'A title or subtitle') + ' comment is answered in the next round, not live.', 4500); return; }
    t.kind = 'task'; t.status = 'sent'; t.sentAt = new Date().toISOString(); t.resolved = false; delete t.edit; delete t.edits; stamp(t);
    beforeSend(t).then(saveComments).then(pollTasks); renderAll(); toast('Sent to Claude.');
  }
  // the cloud editor: the comments sent to Claude, answered by the cloud's answer_tasks job (worker/blog_jobs.mjs, a routine)
  // instead of waiting for the laptop. Asked only once nothing has picked the comment up for two minutes, so a laptop that
  // is answering it is never doubled.
  async function cloudAnswer(id) {
    const meta = document.querySelector('meta[name="suite-api"]'); if (!meta) return;
    const base = (meta.getAttribute('content') || '').replace(/\/+$/, '').replace(/\/ed$/, '');
    const rel = /^Drafts\/(Upcoming|Full Articles)\/[^<>"|?*]+\.html$/.test(state.rel || '') ? state.rel : null;
    const jid = 'j' + Array.from(crypto.getRandomValues(new Uint8Array(12)), b => 'abcdefghijklmnopqrstuvwxyz0123456789'[b % 36]).join('');
    let j = null;
    try {
      const r = await fetch(base + '/api/jobs', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
        body: JSON.stringify(Object.assign({ id: jid, kind: 'answer_tasks' }, rel ? { rel } : {})) });
      j = await r.json();
    } catch (e) { j = null; }
    if (!j || !j.ok) { toast('Could not start it: ' + ((j && j.error) || 'the cloud did not answer') + '.', 6000); return; }
    (state.cloudAsked = state.cloudAsked || {})[id] = Date.now();
    renderAll(); toast('Claude is answering it in the cloud.');
  }
  let _pollT = null;
  const ageSec = iso => iso ? Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000) : 0;
  const ageText = sec => sec < 60 ? Math.round(sec) + 's' : sec < 3600 ? Math.round(sec / 60) + ' min' : Math.round(sec / 360) / 10 + ' h';
  function tickAges() {
    let needNote = false;
    document.querySelectorAll('#review-pane .chip.sent .age').forEach(a => {
      const sec = ageSec(a.dataset.since); a.textContent = ' · ' + ageText(sec);
      if (sec > 120 && !a.closest('.rv-card').querySelector('.wait-note')) needNote = true;
    });
    if (needNote && !state.draft) renderAll();
  }
  function startPolling() {
    if (_pollT) return;
    // the server pushes 'changed' the moment the comment store is written; the poll stays as a
    // slow fallback for when the stream drops (sleep, a server restart)
    let pushed = false, es = null;
    // the stream is held only while the tab shows: each tab held one for good, Chrome allows six
    // connections to a host, and the sixth tab hung every request (stress test 2026-10-09)
    const open = () => {
      if (es || document.hidden) return;
      try {
        es = new EventSource(API + '/api/tasks/stream');
        es.onopen = () => { pushed = true; pollTasks(true); };
        es.onmessage = () => pollTasks(true);
        es.onerror = () => { pushed = false; };
      } catch (e) { es = null; }
    };
    const shut = () => { if (es) { try { es.close(); } catch (e) {} es = null; pushed = false; } };
    // ...and only while an answer from Claude is awaited: a tab with nothing pending holds no connection
    // (six tabs each holding one hung every request to the server; stress test 2026-10-09). The rest
    // of the time a 10 s poll brings in other tabs' comments.
    const waiting = () => state.comments.threads.some(t => isTask(t) && !t.resolved && t.status === 'sent');
    document.addEventListener('visibilitychange', () => { if (document.hidden) shut(); else if (waiting()) open(); });
    window.addEventListener('pagehide', shut);
    if (waiting()) open();
    // a hidden tab does not poll (it fetched the comments every second with the stream down, stress test 2026-10-09)
    let tick = 0;
    _pollT = setInterval(() => {
      if (document.hidden) return;
      if (waiting()) open(); else shut();
      tick++;
      if (!pushed) pollTasks(tick % 10 === 0);
    }, 1000);
    let pushN = 0;
    setInterval(() => { if (pushed && !document.hidden) pollTasks((++pushN % 6) === 0); }, 5000);   // every 30 s a full read: deletions from another tab (stress test 2026-10-15)
    setInterval(tickAges, 1000);
  }
  async function pollTasks(force) {
    if (!state.key || state._polling) return;
    // force: the server pushed a change, so fetch even with nothing waiting here (a task from
    // another tab, or one Claude's session added); the idle poll still skips
    if (!force && !state.comments.threads.some(t => isTask(t) && !t.resolved && !['applied', 'proposed', 'rejected', 'offered'].includes(t.status))) return;
    state._polling = true;
    // the article can change while the fetch is in flight: without this check every thread of the old
    // article looked like "another tab's comment" and was saved into the new one (121 Meteora threads
    // landed in greece__athens, 2026-11-30)
    const key = state.key, gen = state._bootGen;
    let r; try { r = await (await fetch(API + `/comments/${key}`, { cache: 'no-store' })).json(); } catch (e) { state._polling = false; return; }
    state._polling = false;
    if (state.key !== key || state._bootGen !== gen) return;
    let touched = false;
    { const mine = state.comments.deleted || (state.comments.deleted = []), add = (r.deleted || []).filter(x => typeof x === 'string' && x.startsWith('shadow-consent') && !mine.includes(x));   // another tab's "I've reviewed" or Undo
      if (add.length) { mine.push(...add); touched = true; } }
    // a thread another tab deleted goes here too (QA 2026-10-08: it stayed on screen in the other tab)
    { const gone = new Set(r.deleted || []);
      if (gone.size) { const keep = state.comments.threads.filter(t => !gone.has(t.id));
        if (keep.length !== state.comments.threads.length) {
          state.comments.threads.filter(t => gone.has(t.id)).forEach(t => { try { unwrapMark(t.id); } catch (e) {} });
          state.comments.threads = keep; touched = true; } } }
    for (const st of (r.threads || [])) {
      let t = state.comments.threads.find(x => x.id === st.id);
      // a task this tab has never seen (another tab, or added while it was closed) may arrive
      // already answered: take it in and let the code below apply its edit in the same pass
      if (!t) {
        if (!isTask(st)) { state.comments.threads.push(st); touched = true; continue; }   // another tab's comment
        t = Object.assign({}, st, { status: (st.edit || st.edits) && !['applied', 'rejected', 'offered'].includes(st.status) ? 'sent' : st.status });
        state.comments.threads.push(t); touched = true;
      }
      // a reply edited in another tab (stress test 2026-10-09: an idle tab put the first version back)
      const takeReplies = () => {
        for (const rp of (st.replies || [])) {
          const mine = (t.replies || []).find(x => x.id === rp.id);
          if (!mine) { (t.replies = t.replies || []).push(rp); touched = true; }
          else if ((rp.edited || '') > (mine.edited || '')) { Object.assign(mine, { text: rp.text, edited: rp.edited }); touched = true; }
        }
      };
      if (!isTask(t)) {
        // another tab resolved, reopened or edited it since this tab last did (QA 2026-10-08: tab B
        // never heard of A's resolve, and B's next save reopened the thread)
        if (st.at && (!t.at || st.at > t.at)) {
          Object.assign(t, { text: st.text, resolved: !!st.resolved, at: st.at });
          touched = true;
        }
        takeReplies();
        continue;
      }
      // Claude's replies and status arrive; Kevin's own edits to the thread stay
      takeReplies();
      // another tab accepted (or rejected, or could not place) the proposal this tab still shows as tracked
      // marks: the same decision here, so the two tabs agree and the next save merges cleanly
      if (t.status === 'proposed' && ['applied', 'rejected', 'offered'].includes(st.status) && st.at && (!t.at || st.at > t.at)) {
        state.changes.filter(c => c.task === t.id).forEach(c => { try { decide(c.id, st.status === 'applied', true); } catch (e) {} });
        state.changes = state.changes.filter(c => c.task !== t.id);
        Object.assign(t, { status: st.status, at: st.at, edit: st.edit || t.edit, edits: st.edits || t.edits, resolved: !!st.resolved });
        touched = true; continue;
      }
      if (st.edits && st.edits.length && !['applied', 'offered', 'proposed', 'rejected'].includes(t.status)) { t.edits = st.edits; touched = applyTaskEdits(t) || touched; }
      else if (st.edit && t.status !== 'applied' && t.status !== 'offered' && t.status !== 'proposed' && t.status !== 'rejected') { t.edit = st.edit; touched = applyTaskEdit(t) || touched; }
      // an edit that was applied but never saved: the article was reopened and the old sentence is
      // back. If its find is in the text again, apply it again rather than showing a done chip over undone text.
      else if (st.edit && t.status === 'applied' && !t.resolved && locate(ed().innerHTML.replace(/<\/?mark[^>]*>/g, '').replace(/ class=""/g, ''), st.edit.find)) { t.edit = st.edit; t.status = 'sent'; touched = applyTaskEdit(t) || touched; }
      else if (st.status && st.status !== t.status && t.status !== 'applied' && t.status !== 'offered') { t.status = st.status; touched = true; }
      if (st.resolved && !t.resolved && t.status !== 'applied') { t.resolved = true; touched = true; }
    }
    if (touched) {
      anchorComments(); saveComments();
      // never rebuild the cards under a comment or reply being written: the box would be
      // re-created mid-click. The next render (post, decide, resolve) shows the new state.
      const writing = state.draft || (document.activeElement && document.activeElement.closest('#review-pane textarea'));
      if (writing) queueLayout(); else renderAll();
    }
  }
  // the edit goes into the editor's copy (never the file): undoable, and the article is unsaved
  let _typedAt = 0;
  document.addEventListener('input', e => { if (ed() && ed().contains(e.target)) _typedAt = Date.now(); }, true);
  // one instruction, several places ("link every place in this section"): one tracked change each
  // where the caret is, as the words before it: a tracked change above shifts every text offset by the
  // length of its replacement, and the next keystrokes landed mid-word (stress test 2026-10-09)
  function caretCtx(e) {
    const sel = window.captureSel ? captureSel(e) : null; if (!sel) return null;
    return { sel, ctx: e.textContent.slice(Math.max(0, sel.s - 48), sel.s) };
  }
  function caretBack(e, k) {
    if (!k || !window.restoreSel) return;
    const t = e.textContent, i = k.ctx.length >= 12 ? t.indexOf(k.ctx) : -1;
    try { if (i >= 0 && t.indexOf(k.ctx, i + 1) < 0) restoreSel(e, { s: i + k.ctx.length, e: i + k.ctx.length }); else restoreSel(e, k.sel); } catch (err) {}
  }
  function applyTaskEdits(t) {
    if (Date.now() - _typedAt < 2500) return false;
    const e = ed();
    e.querySelectorAll('mark.cm:not(.draft), mark.lint').forEach(unwrap);
    e.normalize();
    // the caret is kept: these rebuilds sent the next keystrokes to the top of the article (stress test 2026-10-09)
    const keep = caretCtx(e);
    let h = e.innerHTML.replace(/ class=""/g, ''); e.innerHTML = h;
    const fresh = [];
    t.edits.forEach((x, i) => {
      const cid = 'tk' + t.id + '-' + i;
      if (state.changes.some(c => c.id === cid)) return;
      const key = locate(h, x.find); if (!key || !soleSpot(h, key)) return;
      fresh.push({ id: cid, kind: 'grammar', section: 'Claude', find: key, replace: x.replace, count: 1, task: t.id,
                   note: i ? '' : ((t.replies || []).filter(r => r.author === 'Claude').map(r => r.text).pop() || '') });
    });
    anchorLint(false);
    if (!fresh.length) { t.status = 'offered'; stamp(t); t.edit = t.edits[0]; toast("Claude's edit no longer matches the text here; it is on the card with a Use button.", 7000); return true; }
    if (H() && H().label) { H().label('Claude proposed: ' + t.text.slice(0, 48)); H().checkpoint(); }
    state.changes.push(...fresh); injectMarks(fresh);
    caretBack(e, keep);
    t.status = 'proposed'; stamp(t); t.proposedAt = new Date().toISOString(); state.active = fresh[0].id;
    toast('Claude proposed ' + fresh.length + ' change' + (fresh.length === 1 ? '' : 's') + ': ' + t.text.slice(0, 50), 5000);
    return true;
  }
  function applyTaskEdit(t) {
    // never while Kevin is typing: the swap resets the caret. The next poll tries again.
    if (Date.now() - _typedAt < 2500) return false;
    const e = ed();
    // comment and lint highlights are <mark>s inside the text; a find wider than one quote
    // would never match through them. They are derived from anchors, so drop them, match on
    // the bare text, and put them back after.
    e.querySelectorAll('mark.cm:not(.draft), mark.lint').forEach(unwrap);
    e.normalize();
    const keep = caretCtx(e);
    const h = e.innerHTML.replace(/ class=""/g, '');
    const key0 = locate(h, t.edit.find), key = key0 && soleSpot(h, key0) ? key0 : null;
    const relint = () => anchorLint(false);
    if (key) {
      // the answer goes in as a TRACKED CHANGE: old text struck, new text underlined, a tick
      // and a cross on its card, exactly like a review round. Nothing is applied until
      // Kevin accepts it; the thread card keeps the reply and says "Claude proposed".
      const cid = 'tk' + t.id;
      if (!state.changes.some(c => c.id === cid)) {
        const c = { id: cid, kind: 'grammar', section: 'Claude', find: key, replace: t.edit.replace, count: 1, task: t.id,
                    note: (t.replies || []).filter(r => r.author === 'Claude').map(r => r.text).pop() || '' };
        if (H() && H().label) { H().label('Claude proposed: ' + t.text.slice(0, 48)); H().checkpoint(); }
        state.changes.push(c);
        e.innerHTML = h;
        injectMarks([c]);
        caretBack(e, keep);
      }
      relint();
      t.status = 'proposed'; stamp(t); t.proposedAt = new Date().toISOString();
      state.active = cid;
      toast('Claude proposed: ' + t.text.slice(0, 70) + ' (tick to accept)', 5000);
      return true;
    }
    relint();
    t.status = 'offered'; stamp(t);          // the text moved on; the card offers the replacement instead
    toast("Claude's edit no longer matches the text here; it is on the card with a Use button.", 7000);
    // its quote may be what moved: re-anchor on the text either side of it, so the card
    // with the Use button still has a place beside the passage instead of only in the List
    if (!findRange(t.anchor)) {
      const a = t.anchor || {};
      for (const q of [(a.after || '').trim().slice(0, 40), (a.before || '').trim().slice(-40)]) {
        if (q.length > 8 && findRange({ quote: q })) { t.anchor = { before: '', quote: q, after: '' }; break; }
      }
    }
    return true;
  }
  function useTaskEdit(t) {
    const marks = [...cmQA(`mark.cm[data-cm="${cssq(t.id)}"]`)];
    // words inside a pending round change: Use put the whole answer into them and the sentence read twice
    // (QA 2026-10-08). That change is decided first.
    if (marks.some(m => m.closest('del.rl, ins.rl'))) { toast('Accept or reject the proposed change on these words first: Claude’s edit is on the same text.', 7000); return; }
    if (H()) H().checkpoint();
    // the edit's own passage first, when it is in the text exactly once; otherwise the commented words
    // (a stale answer: its passage moved on, the comment marks where it belongs)
    const bare = (() => { const c = ed().cloneNode(true); c.querySelectorAll(`mark.cm[data-cm="${cssq(t.id)}"]`).forEach(m => m.replaceWith(...m.childNodes)); return c.innerHTML.replace(/ class=""/g, ''); })();
    const own = locate(bare, t.edit.find);
    if (own && soleSpot(bare, own)) {
      marks.forEach(unwrap); ed().normalize();
      ed().innerHTML = ed().innerHTML.replace(/ class=""/g, '').replace(own, () => rvClean(t.edit.replace));
    } else if (marks.length) {
      marks[0].innerHTML = rvClean(t.edit.replace); marks.slice(1).forEach(m => { m.textContent = ''; }); marks.forEach(unwrap);
    } else { toast('The passage is no longer in the text; paste it by hand from the card.'); return; }
    if (window.adoptPlaceholders) window.adoptPlaceholders(ed());
    if (window.restoreSlotButtons) window.restoreSlotButtons(ed());
    t.status = 'applied'; stamp(t); t.anchor = { before: '', quote: plain(t.edit.replace).replace(/\s+/g, ' ').trim().slice(0, 120), after: '' };
    dirty(); if (H()) H().touch(); anchorComments(); saveComments(); renderAll();
  }
  function cancelDraft() { if (!state.draft) return; unwrapMark(state.draft.id); state.draft = null; renderAll(); }
  // lite stress run 2026-12-09 (MINOR-2): the save and its retries belong to one article (its comments key), not to the open
  // one. A comment whose save failed in an outage was dropped when another article was opened (the retry ran only while that
  // key was open), and its "unsaved" flag moved to the new article, so every reload there asked "leave page?". Now an
  // article's retries go on after the switch with that article's own comments, and the flag counts per article.
  const saveFails = {}, saveTimers = {}, saveStores = {};
  async function saveComments() {
    if (!state.key) return;
    return saveStore(state.key, state.comments);
  }
  async function saveStore(key, store) {
    clearTimeout(saveTimers[key]); delete saveTimers[key];
    try {
      const r = await fetch(API + `/comments/${key}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(store) });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      // stress test 2026-12-08 (A-M3): after the cloud sign-in ran out, Access's 200 sign-in page counted as saved and the
      // comment lived only in the tab. Both servers answer a comment save with JSON ({ok: true, ...}): only that counts.
      let j = null;
      try { j = /json/i.test(r.headers.get('content-type') || '') ? await r.json() : null; } catch (e) { j = null; }
      if (!j || j.ok === false) throw new Error('the answer was not a saved comment store');
      delete saveFails[key]; delete saveStores[key];
    } catch (e) {
      // tried again every few seconds: a comment whose one POST was reset lived only in the tab and was
      // gone at the next reopen (stress test 2026-10-09). A-M3 (2026-12-08): it gave up after 20 tries (about a minute),
      // so a comment written while signed out, or in a longer outage, was never saved by itself: now every 3 s for a
      // minute, then every 30 s for as long as it is unsaved, and at once when the sign-in comes back
      const n = saveFails[key] = (saveFails[key] || 0) + 1;
      saveStores[key] = store;
      if (n === 1) toast('Could not save comments (server?); trying again');
      clearTimeout(saveTimers[key]);
      // the open article's newest comments when it is still open; else the ones it had when it was left
      saveTimers[key] = setTimeout(() => saveStore(key, state.key === key ? state.comments : store), n <= 20 ? 3000 : 30000);
    }
  }
  function anchorComments() {               // find each unresolved thread's quote in the text and highlight it
    cmQA('mark.cm:not(.draft)').forEach(unwrap);
    const open = [];
    for (const t of state.comments.threads) {
      t.unanchored = false; if (t.resolved || isGeneral(t.anchor)) continue;
      open.push(t);
    }
    if (open.length < 8) { for (const t of open) { const r = findRange(t.anchor); if (r) wrapRange(r, t.id, false); else t.unanchored = true; } return; }
    const missed = anchorMany(open.map(t => ({ anchor: t.anchor, id: t.id })));        // the text read once for all of them (2026-12-18)
    for (const t of open) if (missed.has(t.id)) t.unanchored = true;
  }
  function anchorBanner() {                // the banner was redrawn (a save, a new hero photo): its highlights are gone, put them back
    if (!state.comments || !state.comments.threads) return;
    document.querySelectorAll('#ed-masthead mark.cm:not(.draft)').forEach(unwrap);
    for (const t of state.comments.threads) {
      if (t.resolved || !t.anchor || !t.anchor.where || isGeneral(t.anchor)) continue;
      const r = findRange(t.anchor); t.unanchored = !r; if (r) wrapRange(r, t.id, false);
    }
    queueLayout();
  }
  // the article's text as findRange() reads it: every text node with where its text starts (sup.rl-n and ins.rl left out)
  function textIndex(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = []; let text = ''; let n;
    while ((n = walker.nextNode())) { if (n.parentElement.closest('sup.rl-n,ins.rl')) continue; nodes.push([n, text.length]); text += n.nodeValue; }
    return { nodes, text };
  }
  // where the anchor's quote is in that text: its start offset, or -1
  function findHit(text, anchor) {
    if (!anchor.quote) return -1;
    // every place the quote occurs, scored by how much of the stored context before AND after it agrees; the best
    // wins. It used to key on 12 characters before the quote and otherwise take the FIRST occurrence anywhere, which
    // put a comment on "the old town" in the Struga paragraph on the first "the old town" of the page, and a comment
    // whose context had been rewritten inside a map legend (stress test 2026-11-06). With context stored and several
    // occurrences none of which match it, nothing is anchored (the card says the text moved) rather than a guess.
    const before = anchor.before || '', after = anchor.after || '';
    const hits = []; for (let k = text.indexOf(anchor.quote); k >= 0; k = text.indexOf(anchor.quote, k + 1)) hits.push(k);
    if (!hits.length) return -1;
    const agree = (a, b, fromEnd) => { let n = 0; const L = Math.min(a.length, b.length); while (n < L && (fromEnd ? a[a.length - 1 - n] === b[b.length - 1 - n] : a[n] === b[n])) n++; return n; };
    let i = -1;
    if (hits.length === 1) i = hits[0];
    else if (!before && !after) i = hits[0];                                 // nothing stored to tell them apart
    else {
      const scored = hits.map(k => ({ k, s: agree(text.slice(Math.max(0, k - before.length), k), before, true) + agree(text.slice(k + anchor.quote.length, k + anchor.quote.length + after.length), after, false) }));
      scored.sort((a, b) => b.s - a.s || a.k - b.k);
      if (scored[0].s >= 4 && (scored.length === 1 || scored[0].s > scored[1].s)) i = scored[0].k;
    }
    return i;
  }
  function rangeAt(nodes, i, e) {
    const at = off => { let lo = 0, hi = nodes.length - 1; while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (nodes[mid][1] <= off) lo = mid; else hi = mid - 1; } return [nodes[lo][0], Math.max(0, off - nodes[lo][1])]; };
    const [sn, so] = at(i), [en, eo] = at(e);
    const r = document.createRange(); r.setStart(sn, so); r.setEnd(en, eo); return r;
  }
  function findRange(anchor) {
    const root = anchor.where ? mhZone(anchor.where) : ed();      // a title/subtitle thread is looked for in the banner only
    if (!root) return null;
    const ix = textIndex(root);
    if (!ix.nodes.length) return null;
    const i = findHit(ix.text, anchor);
    if (i < 0) return null;
    return rangeAt(ix.nodes, i, i + anchor.quote.length);
  }
  /* stress test 2026-12-18 (scale): many highlights in the article at once. findRange() read every text node of the article
     again for each one (and wrapRange() did too), so the cost grew with comments x page size: 170 open comments on Djerba cost
     0.34 s on open, 340 cost 0.8 s, 850 on a 1.4 MB page 18.7 s with the page frozen. Wrapping changes no text, only where the
     text nodes split, so the text is read ONCE: every anchor's place is found in it, the ones that overlap no other are wrapped
     from the last to the first (a wrap only splits nodes at or after its own start, so the nodes before it are still as read),
     and only the overlapping ones go the old way, one read each, in their own order, exactly as before.
     items: [{anchor, id, kind}]; -> the Set of ids that found no place. */
  function anchorLint(dropMissing) {         // the prose check's marks, the same way
    const list = (state.lint || []).filter(f => f.anchor);
    if (list.length < 8) { for (const f of list) { const rg = findRange(f.anchor); if (rg) wrapRange(rg, f.id, false, 'lint'); else if (dropMissing) f.anchor = null; } return; }
    const missed = anchorMany(list.map(f => ({ anchor: f.anchor, id: f.id, kind: 'lint' })));
    if (dropMissing) for (const f of list) if (missed.has(f.id)) f.anchor = null;
  }
  function anchorMany(items) {
    const missed = new Set(), slow = [];
    const root = ed(); const ix = root ? textIndex(root) : null;
    const hits = [];
    for (const it of items) {
      if (!ix || !ix.nodes.length || !it.anchor || it.anchor.where) { slow.push(it); continue; }   // the banner's threads: its own text
      const i = findHit(ix.text, it.anchor);
      if (i < 0) { missed.add(it.id); continue; }
      hits.push({ it, i, e: i + it.anchor.quote.length });
    }
    hits.sort((a, b) => a.i - b.i || a.e - b.e);
    let reach = -1, far = -1;                                  // the furthest end so far, and whose it is
    for (let k = 0; k < hits.length; k++) {                    // overlapping (or touching) another: the old way, in the list's order
      if (hits[k].i <= reach) { hits[k].slow = true; hits[far].slow = true; }
      if (hits[k].e > reach) { reach = hits[k].e; far = k; }
    }
    for (let k = hits.length - 1; k >= 0; k--) {
      const h = hits[k]; if (h.slow) continue;
      wrapRange(rangeAt(ix.nodes, h.i, h.e), h.it.id, false, h.it.kind);
    }
    const slowIds = new Set(hits.filter(h => h.slow).map(h => h.it));
    for (const it of items) {
      if (!slowIds.has(it) && !slow.includes(it)) continue;
      const r = findRange(it.anchor); if (r) wrapRange(r, it.id, false, it.kind); else missed.add(it.id);
    }
    return missed;
  }
  function focusThread(id, fromDoc) {
    state.active = id; if (state.filter === 'changes') setFilter('all'); toggle(true);
    cmQA('mark.cm.cm-hit').forEach(x => x.classList.remove('cm-hit'));
    const m = cmQ(`mark.cm[data-cm="${cssq(id)}"]`); if (m) { m.classList.add('cm-hit'); if (!fromDoc) m.scrollIntoView({ block: 'center', behavior: 'auto' }); }
    else if (!fromDoc) { const t = thread(id), g = t && isGeneral(t.anchor) ? generalEl(t.anchor) : null; if (g) g.scrollIntoView({ block: 'start', behavior: 'auto' }); }
    renderAll();
  }
  function thread(id) { return state.comments.threads.find(t => t.id === id); }
  // A comment whose quoted text is gone (rewritten, or edited away) still gets a card: beside the block where
  // the text used to be, found by the words just before or after it, else at the top of the article. With no
  // card there was nothing to click to delete or resolve it (Kevin, 2026-10-06).
  function lostEl(t) {
    if (!t || !t.anchor || t.anchor.where || isGeneral(t.anchor)) return null;
    const norm = s => (s || '').replace(/\s+/g, ' ').trim();
    const blocks = [...ed().querySelectorAll('p, li, h2, h3, h4, blockquote')].filter(x => !x.closest('.rv-card'));
    for (const n of [36, 20]) {
      for (const key of [norm(t.anchor.before).slice(-n), norm(t.anchor.after).slice(0, n)]) {
        if (key.length < 12) continue;
        const hit = blocks.filter(x => norm(x.textContent).includes(key)).pop();   // the innermost block that has it
        if (hit) return hit;
      }
    }
    return generalEl({});
  }
  const stamp = t => { t.at = new Date().toISOString(); };
  // A tick is ONE undo step (QA 2026-11-10 #7): it could accept two changes and close the thread, and Ctrl+Z took back
  // one change at a time and never reopened the thread, so its changes were pending again with no card beside them.
  // The editor's History.group makes the tick's edits one step, and the step carries the threads' closed state (this
  // thread's, and any other the accepted changes closed by themselves): undo puts it back as it was before the tick,
  // redo as it was after. Only the threads the tick changed are touched; each is stamped, so the store keeps the newest.
  const TH_KEYS = ['resolved', 'resolved_by', 'status'];
  const threadSnap = () => new Map(state.comments.threads.map(t => [t.id, TH_KEYS.map(k => t[k])]));
  function threadRestore(snap, ids) {
    for (const id of ids) {
      const t = thread(id), v = snap.get(id); if (!t || !v) continue;
      TH_KEYS.forEach((k, i) => { if (v[i] === undefined) delete t[k]; else t[k] = v[i]; });
      stamp(t); if (t.resolved) unwrapMark(id);
    }
    if (state.tickWarned) ids.forEach(id => state.tickWarned.delete(id));
    saveComments();                                   // the redraw follows: History.apply calls syncFromDom next
  }
  function resolve(id, on) {
    const h = H();
    if (!on || !h || !h.group) return resolveNow(id, on);
    const t = thread(id); if (!t || t.resolved) return resolveNow(id, on);
    const before = threadSnap();
    h.group(() => {
      resolveNow(id, on);
      const after = threadSnap();
      const ids = [...after.keys()].filter(k => before.has(k) && before.get(k).some((v, i) => v !== after.get(k)[i]));
      if (!ids.length) return null;                   // the tick only warned (and maybe applied what it could): text edits only
      if (h.label) h.label('Ticked comment: ' + plain(t.text || '').replace(/\s+/g, ' ').slice(0, 48));
      return { undo: () => threadRestore(before, ids), redo: () => threadRestore(after, ids) };
    });
  }
  function resolveNow(id, on) { const t = thread(id); if (!t) return;
    // Ticking a comment that a round answers also accepts the change(s) its reply names. Kevin ticked the comment card
    // beside each change and the thread closed with nothing applied (North Macedonia r5, 2026-11-08: "some of my comments
    // aren't going through even when I check the box"). Only changes still undecided AND drawn in the text are accepted,
    // so a change that can't apply is never recorded as accepted.
    // A Shadow reviewer thread is the exception: there a tick with no reply means "no, skip it" (Kevin's convention,
    // 2026-11-06), so its changes are decided on their own change cards only.
    // A named change that can't go in (not in the open text, or its passage was edited since) is not passed over in
    // silence: the tick says which and leaves the comment open; a second tick closes it anyway (QA 2026-11-10 #8).
    if (on && !t.resolved && t.author !== 'Shadow reviewer') {
      const pending = namedChanges(t).filter(x => state.st[x] === undefined);
      pending.filter(x => ed().querySelector(`[data-id="${cssq(x)}"]`)).forEach(x => decide(x, true, true));
      const stuck = pending.filter(x => state.st[x] !== true);
      state.tickWarned = state.tickWarned || new Set();
      if (stuck.length && !state.tickWarned.has(id)) {
        state.tickWarned.add(id);
        const gone = stuck.filter(x => !ed().querySelector(`[data-id="${cssq(x)}"]`)), unfit = stuck.filter(x => !gone.includes(x));
        toast([gone.length ? `${gone.join(', ')} ${gone.length === 1 ? 'is' : 'are'} not in the open text` : '',
               unfit.length ? `${unfit.join(', ')} no longer ${unfit.length === 1 ? 'fits its' : 'fit their'} passage (edited since)` : ''].filter(Boolean).join('; ')
              + `, so ${stuck.length === 1 ? 'it was' : 'they were'} not applied. The comment stays open: reject the change or make the edit by hand, or tick again to close it anyway.`, 9000);
        if (pending.length !== stuck.length) renderAll();      // the ones that did go in show as accepted
        return;
      }
      state.tickWarned.delete(id);
    }
    t.resolved = on; if (on) t.resolved_by = 'user'; else delete t.resolved_by; stamp(t); if (on) unwrapMark(id); else if (!isGeneral(t.anchor)) { const r = findRange(t.anchor); if (r) wrapRange(r, id, false); else t.unanchored = true; } saveComments(); renderAll(); }
  function delThread(id) { if (!confirm('Delete this comment thread?')) return; state.comments.threads = state.comments.threads.filter(t => t.id !== id); (state.comments.deleted = state.comments.deleted || []).push(id); unwrapMark(id); saveComments(); renderAll(); }
  // the microphone on a comment box (Kevin, 2026-10-25: "add dictate button into comment"): the editor's own dictation
  // (local Whisper) with the text handed to this box instead of the article; a second click stops the recording
  function dictateInto(ta, btn) {
    const D = window.__dictation;
    if (!D || !D.record) return toast('Dictation lives in the article editor: open an article first.');
    if (D.recording()) { D.record(); return; }
    // the live preview (2026-11-30): the words so far in a gray line under the box (Whisper's in ink as its pieces come
    // back); a line of its own, never in the textarea, so the draft and its autosave only ever get Whisper's text
    const where = () => { const w = ta.closest('.reply') || ta, n = w.nextElementSibling; return n && n.classList.contains('kh') ? n : w; };   // after the key hint (its CSS is textarea+.kh)
    const preview = (ok, gray) => {
      let el = where().nextElementSibling; if (!(el && el.classList.contains('dict-pv'))) el = null;
      if (ok === null || !ta.isConnected || !(ok || gray)) { if (el) { el.remove(); queueLayout(); } return; }
      if (!el) { el = document.createElement('div'); el.className = 'dict-pv'; el.setAttribute('aria-hidden', 'true'); el.innerHTML = '<span class="ok"></span><span class="gr"></span>'; where().after(el); }
      el.firstChild.textContent = ok; el.lastChild.textContent = (ok && gray ? ' ' : '') + gray;
      queueLayout();
    };
    D.record(text => { preview(null); const v = ta.value, sep = v && !/\s$/.test(v) ? ' ' : ''; ta.value = v + sep + text; ta.dispatchEvent(new Event('input')); ta.focus(); },
             (st, txt) => { btn.dataset.state = st; btn.title = st === 'rec' ? 'Recording, click to stop (' + txt.replace('Stop ', '') + ')' : st === 'busy' ? 'Transcribing…' : 'Dictate (click again to stop)'; if (st === 'idle') preview(null); },
             preview);
  }
  function reply(id, text) { const t = thread(id); if (!t || !text.trim()) return; stamp(t); t.replies.push({ id: 'r' + Date.now().toString(36), author: AUTHOR, text: text.trim(), created: new Date().toISOString() }); if (state.replyDrafts) delete state.replyDrafts[id]; saveComments(); renderAll(); }
  function editText(id, rid, text) { const t = thread(id); if (!t) return; stamp(t); if (rid) { const r = t.replies.find(x => x.id === rid); if (r && r.author === AUTHOR) { r.text = text.trim(); r.edited = new Date().toISOString(); } } else if (t.author === AUTHOR) { t.text = text.trim(); t.edited = new Date().toISOString(); } saveComments(); renderAll(); }
  function editInPlace(tx, text, save) {    // swap the comment text for a box, in the card, no dialog
    if (!tx || tx.querySelector('textarea')) return;
    const ta = document.createElement('textarea'); ta.value = text; ta.className = 'edit';
    const act = document.createElement('div'); act.className = 'act';
    act.innerHTML = '<button class="primary" data-a="save" title="Save (Enter)">Save</button><button data-a="cancel" title="Esc">Cancel</button>';
    const old = tx.textContent; tx.textContent = ''; tx.appendChild(ta); tx.insertAdjacentHTML('beforeend', keyHint('saves')); tx.appendChild(act);
    const done = () => { tx.textContent = old; queueLayout(); };
    act.querySelector('[data-a="save"]').onclick = e => { e.stopPropagation(); if (ta.value.trim()) save(ta.value); else done(); };
    act.querySelector('[data-a="cancel"]').onclick = e => { e.stopPropagation(); done(); };
    ta.onkeydown = e => { const k = enterAct(e); if (k === 'send' || k === 'claude') { if (ta.value.trim()) save(ta.value); } if (e.key === 'Escape') done(); };
    ta.oninput = () => queueLayout();
    ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); queueLayout();
  }
  function when(iso) { const d = new Date(iso); return isNaN(d) ? '' : d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }); }

  // ---------------------------------------------------------------- pairing
  // A comment written ABOUT a change is the same conversation as the change, so
  // it rides inside that change's card instead of sitting in a second card
  // further down the margin saying the same thing twice. "Related" means the
  // two actually overlap in the text, not merely share a paragraph, so the test
  // is a range intersection and never a guess.
  function spanOf(sel) {
    const els = [...ed().querySelectorAll(sel)];      // (the banner is left out on purpose: no tracked change lives there to pair with)
    if (!els.length) return null;
    const r = document.createRange();
    try { r.setStartBefore(els[0]); r.setEndAfter(els[els.length - 1]); } catch (e) { return null; }
    return r;
  }
  function hits(a, b) {
    try { return a.compareBoundaryPoints(Range.END_TO_START, b) < 0
              && a.compareBoundaryPoints(Range.START_TO_END, b) > 0; } catch (e) { return false; }
  }
  function pairUp(on) {
    const map = new Map(), taken = new Set();
    const open = on ? state.comments.threads.filter(t => !t.resolved) : [];
    if (!open.length) return { map, taken };
    const spans = pending().map(c => ({ id: c.id, r: spanOf(`[data-id="${cssq(c.id)}"]`) })).filter(x => x.r);
    if (!spans.length) return { map, taken };
    for (const t of open) {
      const tr = spanOf(`mark.cm[data-cm="${cssq(t.id)}"]`);
      if (!tr) continue;
      const hit = spans.find(x => hits(x.r, tr));
      if (!hit) continue;
      if (!map.has(hit.id)) map.set(hit.id, []);
      map.get(hit.id).push(t);
      taken.add(t.id);
    }
    return { map, taken };
  }

  // ------------------------------------------------------------------ render
  // One margin, as in Word's contextual view: change cards and comment cards in document order,
  // each level with the text it belongs to. List is Word's Comments pane: everything, scrolling.
  function items() {
    const out = [];
    const showCh = state.filter !== 'comments';
    const showCm = state.filter !== 'changes';
    // only merge when the margin is showing both; filtering to one or the other
    // is a request to see that one on its own
    const { map: paired, taken } = pairUp(showCh && showCm);
    if (showCh) for (const c of pending()) out.push({ kind: 'change', id: c.id, c, threads: paired.get(c.id), el: ed().querySelector(`[data-id="${cssq(c.id)}"]`) });
    if (showCm) {
      if (state.draft) out.push({ kind: 'draft', id: state.draft.id, el: isGeneral(state.draft.anchor) ? generalEl(state.draft.anchor) : cmQ(`mark.cm[data-cm="${cssq(state.draft.id)}"]`) });
      for (const t of state.comments.threads) if ((!t.resolved || (state.view === 'list' && state.showResolved)) && !taken.has(t.id)) out.push({ kind: 'comment', id: t.id, t, el: isGeneral(t.anchor) ? generalEl(t.anchor) : (cmQ(`mark.cm[data-cm="${cssq(t.id)}"]`) || (t.resolved ? null : lostEl(t))) });
    }
    if (showCh && state.view === 'list') for (const id of state.hidden) if (state.st[id] === undefined) out.push({ kind: 'change', id, c: byId(id), dim: true, el: null });
    if (state.filter !== 'changes') for (const f of state.lint) out.push({ kind: 'lint', id: f.id, f, el: f.anchor ? ed().querySelector(`mark.lint[data-lint="${cssq(f.id)}"]`) : null });
    out.sort((a, b) => { if (!a.el && !b.el) return 0; if (!a.el) return 1; if (!b.el) return -1;
      return (a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING) ? -1 : 1; });
    return out;
  }
  // what is still to fill in this article, as chips; a click goes to the first one
  function blanks() {
    const out = [], w = document.createTreeWalker(ed(), NodeFilter.SHOW_TEXT);
    let n; while ((n = w.nextNode())) {
      if (n.parentElement.closest('.rv-card, sup.rl-n, ins.rl, del.rl')) continue;
      for (const m of n.nodeValue.matchAll(/\[\s*\]|\[(?!PHOTO\])[^\[\]\n]{1,120}\]/g)) out.push([n, m.index, m[0].length]);
    }
    return out;
  }
  function renderChecklist() {
    const el = $('rv-check'); if (!el) return;
    if (!state.rel || state.awaitingFile) { el.innerHTML = ''; return; }
    const b = blanks(), slots = [...ed().querySelectorAll('.img-slot-empty')], maps = typeof mapsPlaceholders === 'function' ? mapsPlaceholders() : [];
    const waiting = state.comments.threads.filter(t => isTask(t) && !t.resolved && (t.status === 'sent' || !t.status));
    const items = [];
    if (b.length) items.push(['blank', b.length + (b.length === 1 ? ' blank' : ' blanks')]);
    if (slots.length) items.push(['photo', slots.length + ' empty photo' + (slots.length === 1 ? '' : 's')]);
    if (maps.length) items.push(['maps', maps.length + ' map link' + (maps.length === 1 ? '' : 's') + ' to resolve']);
    if (waiting.length) items.push(['wait', waiting.length + ' with Claude']);
    el.innerHTML = items.length ? items.map(([k, l]) => `<button data-k="${k}">${l}</button>`).join('') : '<span class="ok">&#10003; nothing left to fill</span>';
    el.querySelectorAll('button').forEach(x => x.onclick = () => {
      const k = x.dataset.k;
      if (k === 'blank') { const [n, i, len] = blanks()[0]; const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + len);
                           const s = getSelection(); s.removeAllRanges(); s.addRange(r); n.parentElement.scrollIntoView({ block: 'center' }); }
      else if (k === 'photo') ed().querySelector('.img-slot-empty').scrollIntoView({ block: 'center' });
      else if (k === 'maps') mapsPlaceholders()[0].scrollIntoView({ block: 'center' });
      else if (k === 'wait') { const t = waiting[0]; const m = cmQ(`mark.cm[data-cm="${cssq(t.id)}"]`); if (m) m.scrollIntoView({ block: 'center' }); }
    });
  }
  // "I've reviewed Shadow's comments" (Kevin, 2026-11-10: "add a way to confirm I reviewed all of the shadow comments as a
  // fail safe in case I just quickly open the article and close it"). Silence counts as a yes on Shadow's price comments
  // (tools/shadow_consent.py) only for threads a click here covers; link comments go through without it, and the click stays
  // his record that he reviewed. Opening or closing an article records nothing.
  // The record is a string in the store's `deleted` list, on purpose: comments_save keeps only `threads` and `deleted` (any
  // other top-level key is dropped), a stamp on a thread is overwritten by the next stale tab's POST, and `deleted` is
  // merged as a union, so nothing a tab posts can take an entry away. It is a log: a click appends a record, Undo appends
  // its cancellation, and tools/shadow_consent.py replays the same log. No thread id can start with these prefixes.
  const SC_ON = 'shadow-consent:', SC_OFF = 'shadow-consent-undo:';
  function shadowConfirmations() {
    const on = [], off = new Set();
    for (const x of state.comments.deleted || []) {
      if (typeof x !== 'string') continue;
      try {
        if (x.startsWith(SC_ON)) { const c = JSON.parse(x.slice(SC_ON.length)); if (c && c.id && c.at && Array.isArray(c.threads)) on.push(c); }
        else if (x.startsWith(SC_OFF)) off.add(JSON.parse(x.slice(SC_OFF.length)).id);
      } catch (e) {}
    }
    return on.filter(c => !off.has(c.id));
  }
  const shadowOpen = () => state.comments.threads.filter(t => t.author === 'Shadow reviewer' && !t.resolved);
  function shadowUnconfirmed() { const covered = new Set(shadowConfirmations().flatMap(c => c.threads)); return shadowOpen().filter(t => !covered.has(t.id)); }
  function logShadow(entry) { (state.comments.deleted = state.comments.deleted || []).push(entry); saveComments(); renderAll(); }
  function confirmShadow() {
    const ids = shadowUnconfirmed().map(t => t.id); if (!state.key || !ids.length) return;
    const id = 'sc-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
    logShadow(SC_ON + JSON.stringify({ id, at: new Date().toISOString(), threads: ids }));
  }
  function undoShadow(id) { logShadow(SC_OFF + JSON.stringify({ id, at: new Date().toISOString() })); }
  // Every click in force can be taken back, not only the newest (QA 2026-11-10: two Shadow passes, two clicks, and
  // Undo reached only the second). The strip's line keeps the newest click and its Undo; when more than one stands, a
  // small "All N" toggle opens the list of them, each with its day, time, how many of its comments are still open, and
  // its own Undo. Undo logs a cancellation of THAT click's id (tools/shadow_consent.py replays the same log), so its
  // comments count as not reviewed again and the button comes back counting them. The list stays shut unless asked for.
  function renderShadowReview() {
    const el = $('rv-shadow'); if (!el) return;
    if (!state.rel || state.awaitingFile) { el.innerHTML = ''; return; }
    const open = shadowOpen(), fresh = shadowUnconfirmed();
    const standing = shadowConfirmations().filter(c => open.some(t => c.threads.includes(t.id)));   // in force, a thread still open
    const stands = standing[standing.length - 1];                                                  // the newest
    const when = c => new Date(c.at);
    const day = c => when(c).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
    const time = c => when(c).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
    if (standing.length < 2) state.scList = false;
    const list = standing.length > 1 && !!state.scList;
    el.innerHTML = (fresh.length ? `<button type="button" id="rv-shadow-ok" class="rv-btn" title="Say you have read Shadow's comments on this article. Until you do, its price comments need your typed yes. After this, price comments you left unanswered can go into the next round.">I've reviewed Shadow's comments (${fresh.length})</button>` : '')
      + (stands ? `<span class="rv-shadow-done">${fresh.length ? 'Earlier ones' : 'Shadow comments'} reviewed ${esc(day(stands))}<button type="button" id="rv-shadow-undo" data-sc="${esc(stands.id)}" title="Take back your newest confirmation (${esc(day(stands))}, ${esc(time(stands))}): its comments count as not reviewed again">Undo</button>`
        + (standing.length > 1 ? `<button type="button" id="rv-shadow-all" aria-expanded="${list}" title="Every confirmation still in force, each with its own Undo">All ${standing.length}</button>` : '') + '</span>' : '')
      + (list ? `<ul class="rv-shadow-list" id="rv-shadow-list">${standing.slice().reverse().map(c => {
          const n = open.filter(t => c.threads.includes(t.id)).length;
          return `<li data-sc="${esc(c.id)}"><span>${esc(day(c))}, ${esc(time(c))} · ${n} comment${n === 1 ? '' : 's'}</span><button type="button" data-sc="${esc(c.id)}" title="Take back this confirmation: its ${n} comment${n === 1 ? '' : 's'} count as not reviewed again">Undo</button></li>`; }).join('')}</ul>` : '');
    if (fresh.length) $('rv-shadow-ok').onclick = confirmShadow;
    // a double-click's second click (detail 2) would land on the row that slid under the pointer (QA 2026-11-10 #5)
    el.querySelectorAll('button[data-sc]').forEach(b => b.onclick = ev => { if (ev.detail > 1) return; undoShadow(b.dataset.sc); });
    const all = $('rv-shadow-all'); if (all) all.onclick = ev => { if (ev.detail > 1) return; state.scList = !state.scList; renderShadowReview(); };
  }
  function renderAll() {
    if (!$('review-pane')) return;
    try { renderChecklist(); } catch (e) {}
    try { renderShadowReview(); } catch (e) {}
    mapsCount();
    const pend = pending(), open = state.comments.threads.filter(t => !t.resolved).length + (state.draft ? 1 : 0);
    const lostAll = state.hidden.filter(id => state.st[id] === undefined).length;   // not found in the open text, still undecided
    $('rv-n-ch').textContent = pend.length + lostAll; $('rv-n-cm').textContent = open;
    { const o = $('rv-filter').options; o[0].textContent = 'All ' + (pend.length + lostAll + open); o[1].textContent = 'Changes ' + (pend.length + lostAll); o[2].textContent = 'Comments ' + open; }
    const nres = state.comments.threads.filter(t => t.resolved).length; $('rv-n-res').textContent = nres; $('rv-resolved').style.display = state.view === 'list' && nres ? '' : 'none';
    const hb = $('btn-review-n'); if (hb) hb.textContent = pend.length + open ? String(pend.length + open) : '';
    const cut = state.changes.filter(c => c.kind === 'cut' && state.st[c.id] === true).reduce((s, c) => s + (c.words || 0), 0);
    // a saved decision leaves state.st (it moves to Decided), and the count went back to 0 after
    // every autosave (QA 2026-10-08): the round's decided changes count too
    const savedDec = (state.decided || []).filter(x => x.round === state.slug && !(x.id in state.st));
    const yes = Object.values(state.st).filter(v => v === true).length + savedDec.filter(x => x.accepted).length,
          no = Object.values(state.st).filter(v => v === false).length + savedDec.filter(x => !x.accepted).length;
    const words = state.meta && state.meta.before && state.meta.target ? ` ·${state.meta.before - cut} words (${state.meta.tlabel} ${state.meta.target})` : '';
    $('rv-status').textContent = state.slug ? `${pend.length} to review${lostAll ? ` · ${lostAll} not found` : ''} · ${yes} accepted · ${no} rejected${words}`
                               : (state.rel ? `${open} open comment${open === 1 ? '' : 's'} · no proposed changes` : '');   // no article: say nothing
    const list = $('rv-list'), canvas = $('rv-canvas');
    list.innerHTML = ''; canvas.innerHTML = '';
    const listMode = state.view === 'list' || state.awaitingFile;
    list.style.display = listMode ? '' : 'none'; canvas.style.display = listMode ? 'none' : '';
    $('rv-body').classList.toggle('list', listMode);
    const host = listMode ? list : canvas;
    if (state.awaitingFile) {
      const file = (state.rel || '').split('/').pop(), n = (state.previewChanges || []).length;
      const p = document.createElement('div'); p.className = 'rv-card rv-cm other wait';
      p.innerHTML = `<div class="who"><span class="av">!</span><b>Waiting for the article</b></div><div class="tx">These comments${n ? ` and ${n} proposed changes` : ''} belong to <b>${esc(file)}</b>.</div><button type="button" class="rv-btn primary rv-open">Open ${esc(file)}</button>`;
      p.style.cursor = 'pointer'; p.title = 'Open ' + file;
      p.onclick = openWaiting;
      host.appendChild(p);
      // the changes themselves, read-only until the article is open (QA 2026-10-08: only their count showed)
      (state.previewChanges || []).forEach((c, k) => {
        const d = document.createElement('div'); d.className = 'rv-card wait-ch';
        const old = plain(c.find || c.sentence || '').replace(/\s+/g, ' ').trim(), nu = plain(c.replace || '').replace(/\s+/g, ' ').trim();
        d.innerHTML = `<div class="who"><b>Change ${k + 1}</b>${c.section ? ' · ' + esc(c.section) : ''}${c.kind === 'cut' ? ' · cut' : ''}</div>` +
          `<div class="tx"><del>${esc(old.slice(0, 300))}</del>${nu ? ' <ins>' + esc(nu.slice(0, 300)) + '</ins>' : ''}</div>`;
        host.appendChild(d);
      });
    }
    const its = items(); let lost = 0;
    for (const it of its) {
      if (!listMode && !it.el) { lost++; continue; }                  // the margin holds only what has a place in the text
      host.appendChild(it.kind === 'change' ? changeCard(it.c, it.dim, it.threads) : it.kind === 'draft' ? card(Object.assign({}, state.draft, { draft: true })) : it.kind === 'lint' ? lintCard(it.f) : card(it.t));
    }
    // decided changes stay out of the way (Kevin, 2026-10-01: "can you hide the Decided comments?"):
    // one collapsed row at the end of List, opened only to change a decision
    const dec = state.filter !== 'comments' ? (state.decided || []) : [];
    if (listMode && dec.length) {
      const h = document.createElement('button'); h.type = 'button'; h.className = 'rv-dec-h' + (state.showDecided ? ' open' : '');
      h.textContent = `${state.showDecided ? 'Hide' : 'Show'} decided changes (${dec.length})`;
      h.onclick = () => { state.showDecided = !state.showDecided; renderAll(); };
      host.appendChild(h);
      if (state.showDecided) [...dec].sort((a, b) => a.round === b.round ? a.n - b.n : (a.round < b.round ? 1 : -1)).forEach(x => host.appendChild(decidedCard(x)));
    }
    const lostCh = state.view !== 'list' && state.filter !== 'comments' ? state.hidden.filter(id => state.st[id] === undefined).length : 0;
    if (lost || lostCh) { const n = document.createElement('div'); n.className = 'rv-note'; n.textContent = `${[lostCh && `${lostCh} change${lostCh === 1 ? '' : 's'}`, lost && `${lost} comment${lost === 1 ? '' : 's'}`].filter(Boolean).join(' and ')} not found in the open text · see List`; host.appendChild(n); }
    if (!host.querySelector(':scope > :not(.rv-note):not(.rv-dec-h)')) {
      const e = document.createElement('div'); e.className = 'rv-empty';
      e.textContent = state.slug && !pend.length && !lostAll && state.filter !== 'comments' ? 'Every change is decided. Save the article to commit them.'
                    : state.slug && !pend.length && lostAll && state.filter !== 'comments' ? `${lostAll} change${lostAll === 1 ? '' : 's'} could not be placed in the open text (see List). Reject ${lostAll === 1 ? 'it' : 'them'} or make the edit by hand.`
                    : state.filter === 'changes' ? 'No changes to review.' : '';
      if (e.textContent) host.appendChild(e);
    }
    layout();
    if (window.ResizeObserver) {
      if (state._ro) state._ro.disconnect();
      state._ro = new ResizeObserver(() => queueLayout());
      host.querySelectorAll(':scope > .rv-card').forEach(c => state._ro.observe(c));
    }
  }
  // Word's Track Changes card: who, when, what, and a tick or a cross that previews its result
  function changeCard(c, dim, threads) {
    const cls = c.kind === 'cut' ? (c.dest_file ? 'mv' : 'rm') : 'ed';
    const label = c.kind === 'grammar' ? 'Replaced' : c.kind === 'insert' ? 'Inserted' : (c.dest_file ? 'Moved' : 'Deleted');
    const d = document.createElement('div');
    d.className = 'rv-card rv-c ' + cls + (state.active === c.id ? ' active' : '') + (dim ? ' dim' : ''); d.dataset.id = c.id;
    // what a change shows on its card: a find that starts inside a tag drops that tag's tail, a photo or a map
    // is named rather than dumped as its SVG labels (stress test 2026-10-23)
    const show = h => { const t = plain((h && !h.startsWith('<') && /^[^<]*>/.test(h)) ? h.replace(/^[^<]*>/, '') : h).replace(/\s+/g, ' ').trim();
      if (t && !/<svg|citymap|<picture/i.test(h || '')) return t.length > 600 ? t.slice(0, 600) + '…' : t;
      return /<picture|<img/i.test(h || '') ? '(a photo)' : /<svg|citymap/i.test(h || '') ? '(a map)' : t || '(markup only)'; };
    const body = c.kind === 'grammar' ? `<del>${esc(show(c.find))}</del> <ins>${esc(show(c.replace))}</ins>`
               : c.kind === 'insert' ? `<ins>${esc(plain(c.html)).slice(0, 600)}${plain(c.html).length > 600 ? '…' : ''}</ins>` : `<del>${esc(plain(c.sentence))}</del>`;
    let meta = '';
    if (c.kind === 'cut') {
      if (c.dest_file) meta += `<div class="m">Moves to <b>${esc(c.dest_file)}</b>${c.dest_replaces ? ` and replaces there: <span class="lose">&ldquo;${esc(plain(c.dest_replaces))}&rdquo;</span>` : ' as a new sentence'}</div>`;
      else if (c.dup_scope === 'itinerary') meta += `<div class="m">Removed only. The article already says this elsewhere.</div>`;
      else if (c.covered_by) meta += `<div class="m">Removed only. A supporting article covers it: &ldquo;${esc(plain(c.covered_by))}&rdquo;</div>`;
      else meta += `<div class="m">Removed only.</div>`;
    }
    if (c.inner && c.inner.length) meta += `<div class="m">Carries grammar fixes ${c.inner.map(i => byId(i).n).join(', ')}.</div>`;
    if (c.note) meta += `<div class="m">${esc(c.note)}</div>`;
    const tm = state.meta && state.meta.created ? when(state.meta.created) : '';
    d.innerHTML = `<div class="who">${avInit(REVIEWER)}<b>${REVIEWER}</b><span class="tm">${tm}</span>
        <span class="acts"><button class="yes" data-v="1" title="Accept this change (hover to preview)">&#10003;</button><button class="no" data-v="0" title="Reject this change (hover to preview)">&#10005;</button></span></div>
      <div class="lbl"><span class="num">${c.n}</span>${label}${c.section ? ' · ' + esc(c.section) : ''}${c.words ? ' · ' + c.words + ' words' : ''}${dim ? ' · <em>not found in the open text</em>' : ''}</div>
      <div class="t">${body}</div>${meta}`;
    applyAvatars(d);
    d.onclick = e => { if (!e.target.closest('button,textarea,.rv-sub') && !selecting()) jump(c.id); };   // .rv-sub: the thread under this change has its own handler
    d.querySelectorAll('.acts button').forEach(b => {
      // the second click of a double-click is not a decision: the next card had slid under the pointer, and a
      // double-click accepted two changes (QA 2026-10-08). Only that click is ignored; quick separate clicks count.
      b.onclick = ev => { ev.stopPropagation(); if (ev.detail > 1) return; decide(c.id, b.dataset.v === '1'); };
      b.onmouseenter = () => previewDecision(c.id, b.dataset.v === '1');
      b.onmouseleave = () => previewDecision(null);
    });
    d.onmouseenter = () => { state.hover = c.id; hoverDoc(c.id, true); drawLines(); };
    d.onmouseleave = () => { state.hover = null; hoverDoc(c.id, false); drawLines(); };
    if (threads && threads.length) {           // the conversation about this change, in the same card
      const sub = document.createElement('div');
      sub.className = 'rv-sub';
      sub.innerHTML = `<div class="lbl2">${threads.length === 1 ? 'Comment on this change' : threads.length + ' comments on this change'}</div>`;
      for (const t of threads) { const el = card(t); el.classList.add('nested'); sub.appendChild(el); }
      d.appendChild(sub);
    }
    return d;
  }
  // A decided, saved change: what was decided, and the other choice. The text is swapped in the
  // editor (an undoable edit, unsaved until Save) and the decision posted to that change's round,
  // open or closed. Grammar changes only: a cut or a move has written other files.
  function decidedCard(x) {
    const d = document.createElement('div');
    d.className = 'rv-card rv-c ed rv-done'; d.dataset.dec = x.round + ':' + x.id;
    d.innerHTML = `<div class="who">${avInit(REVIEWER)}<b>${x.accepted ? 'Accepted' : 'Rejected'}</b><span class="tm">${esc(x.round)}</span></div>
      <div class="lbl"><span class="num">${x.n}</span>Replaced${x.section ? ' · ' + esc(x.section) : ''}</div>
      <div class="t"><del>${esc(plain(x.find))}</del> <ins>${esc(plain(x.replace))}</ins></div>
      <div class="act"><button type="button" data-a="flip">${x.accepted ? 'Reject instead' : 'Accept instead'}</button></div>`;
    applyAvatars(d);
    d.querySelector('[data-a="flip"]').onclick = ev => { ev.stopPropagation(); redecide(x, !x.accepted); };
    d.title = 'Click to show the whole change'; d.onclick = () => { if (selecting()) return; d.classList.toggle('open'); queueLayout(); };
    return d;
  }
  function redecide(x, accept) {
    const e = ed();
    e.querySelectorAll('mark.cm:not(.draft), mark.lint').forEach(unwrap); e.normalize();
    const h = e.innerHTML.replace(/ class=""/g, ''), key = locate(h, accept ? x.find : x.replace);
    if (!key) {
      anchorComments(); renderAll();
      toast(`Change ${x.n} has been edited since it was ${x.accepted ? 'accepted' : 'rejected'}, so its text is not in the article any more. Nothing changed: edit it by hand.`, 9000);
      return;
    }
    if (H()) H().checkpoint();
    e.innerHTML = h.replace(key, () => accept ? rvClean(x.replace) : x.find);    // a function: "$" in the text is literal
    if (window.adoptPlaceholders) window.adoptPlaceholders(e);
    if (window.restoreSlotButtons) window.restoreSlotButtons(e);
    if (window.restoreMapButtons) window.restoreMapButtons(e);
    anchorComments();
    x.accepted = accept;
    sendDecisions(x.round, { [x.id]: accept });                        // A-m6: kept and sent again if it fails
    if (H() && H().label) H().label((accept ? 'Accepted' : 'Rejected') + ' instead: ' + plain(x.replace).replace(/\s+/g, ' ').slice(0, 48));
    if (H()) H().touch(); dirty(); renderAll();
    toast(`Change ${x.n} ${accept ? 'accepted' : 'rejected'} instead. Save to keep it.`, 5000);
  }
  function previewDecision(id, accept) {       // while the tick or cross is hovered the text shows the outcome
    ed().querySelectorAll('.rl-pv-yes,.rl-pv-no').forEach(m => m.classList.remove('rl-pv-yes', 'rl-pv-no'));
    if (id) ed().querySelectorAll(`[data-id="${cssq(id)}"]`).forEach(m => m.classList.add(accept ? 'rl-pv-yes' : 'rl-pv-no'));
    // the preview reflows the text; the cards hold still so the pointer stays on the button
    state.previewing = !!id;
    if (id) drawLines(); else queueLayout();
  }
  function hoverDoc(id, on) { ed().querySelectorAll(`[data-id="${cssq(id)}"]`).forEach(m => m.classList.toggle('rl-hover', on)); }
  function card(t) {                           // a comment thread, Word's modern comment card
    const d = document.createElement('div');
    d.className = 'rv-card rv-cm' + (t.draft ? ' draft' : '') + (t.resolved ? ' resolved' : '') + (state.active === t.id ? ' active' : '') + (t.author && t.author !== AUTHOR ? ' other' : '');
    d.dataset.cm = t.id;
    const gen = isGeneral(t.anchor);
    if (gen) d.dataset.gen = '1';
    const genLbl = !gen ? '' : `<div class="lbl gen">General comment · ${t.anchor.sectionText ? 'on <b>' + esc(t.anchor.sectionText) + '</b>' : 'the whole article'}</div>`;
    if (t.draft) {
      d.innerHTML = `<div class="who">${avInit(AUTHOR, 'me')}<b>${esc(AUTHOR)}</b><span class="tm">draft</span></div>${genLbl}<textarea placeholder="Start the conversation">${esc(t.text || '')}</textarea>${keyHint('posts')}
        <div class="act"><button class="primary" data-a="post" title="Post (Enter)">Post</button><button data-a="send" class="send" title="Post it as an instruction for Claude: the edit lands in this text while you keep writing (Ctrl+Shift+Enter)">${CLAUDE_MARK} Send to Claude</button><button data-a="mic" class="mic" title="Dictate into this comment (click again to stop)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0"/><path d="M12 18v3"/></svg></button><button data-a="cancel" title="Discard (Esc)">Cancel</button></div>`;
      applyAvatars(d);
      d.querySelector('[data-a="post"]').onclick = () => { const v = d.querySelector('textarea').value; if (!v.trim()) return toast('Write the comment first.'); postDraft(v); };
      d.querySelector('[data-a="send"]').onclick = () => postDraft(d.querySelector('textarea').value, true);
      d.querySelector('[data-a="mic"]').onclick = () => dictateInto(d.querySelector('textarea'), d.querySelector('[data-a="mic"]'));
      // the box keeps its focus on mousedown: a blur hid the key hint under it, the button moved up before mouseup and the
      // click was lost, so the mic needed a second click (found 2026-11-30), and so did Post and Send to Claude (launch
      // test 3, 2026-12-06: the button moved 18 px). Every button of the row keeps it.
      d.querySelectorAll('.act button').forEach(b => { b.onmousedown = e => e.preventDefault(); });
      d.querySelector('[data-a="cancel"]').onclick = cancelDraft;
      d.querySelector('textarea').onkeydown = e => { const k = enterAct(e); if (k === 'send' || k === 'claude') { if (e.target.value.trim()) postDraft(e.target.value, k === 'claude'); else toast('Write the comment first.'); } if (e.key === 'Escape') cancelDraft(); };
      // typed text lives in state too: a re-render (the task poll, a decision) rebuilds the card
      d.querySelector('textarea').oninput = e => { if (state.draft) state.draft.text = e.target.value; queueLayout(); };
      return d;
    }
    const av = a => avInit(a, a === AUTHOR ? 'me' : '');
    const replies = (t.replies || []).map(r => `<div class="rp" data-rid="${r.id}"><div class="who">${av(r.author)}<b>${esc(r.author)}</b><span class="tm">${when(r.created)}${r.edited ? ' · edited' : ''}</span>${r.author === AUTHOR ? '<button class="ico" data-a="edit-r" title="Edit">&#9998;</button>' : ''}</div><div class="tx">${linkFiles(esc(r.text))}</div></div>`).join('');
    const chip = !isTask(t) ? '' : t.status === 'applied' ? '<span class="chip done">Claude edited</span>' : t.status === 'offered' ? '<span class="chip wait">edit ready</span>'
               : t.status === 'failed' ? '<span class="chip fail">couldn\'t do it</span>' : t.status === 'answered' ? '<span class="chip done">Claude replied</span>'
               : t.status === 'proposed' ? '<span class="chip wait">Claude proposed · tick to accept</span>' : t.status === 'rejected' ? '<span class="chip fail">rejected</span>'
               : `<span class="chip sent"><span class="spin"></span>waiting for Claude<span class="age" data-since="${esc(t.sentAt || t.created || '')}"></span></span>`;
    // the cloud editor (its staged copy carries the suite-api meta) has no Claude Code session beside it: its own words
    // (launch test 2026-12-05, #11)
    const waitNote = isTask(t) && !t.resolved && (t.status === 'sent' || !t.status) && ageSec(t.sentAt || t.created) > 120
      ? (document.querySelector('meta[name="suite-api"]')
        // Kevin, 2026-12-17: "can you fix all the needs PC issues?" The cloud answers it itself (the answer_tasks routine):
        // one tap starts that job here, where the note used to send him to Laptop jobs or the computer
        ? ((state.cloudAsked || {})[t.id]
          ? '<div class="lbl wait-note">Claude is answering this in the cloud. It usually takes a few minutes; the edit lands here when it is ready.</div>'
          : '<div class="lbl wait-note">Nothing has picked this up yet. <button class="wn-go" data-a="cloud-answer">Answer it in the cloud</button></div>')
        : '<div class="lbl wait-note">Nothing has picked this up yet. Claude answers from the Claude Code session (say <b>answer my tasks</b>, or run <b>/loop answer my editor tasks</b> to have it checked every minute), or on its own with an API key in .env.</div>') : '';
    d.innerHTML = `<div class="who">${av(t.author)}<b>${esc(t.author)}</b><span class="tm">${when(t.created)}${t.edited ? ' · edited' : ''}</span>${chip}
        <span class="acts">${!t.resolved && (!isTask(t) || t.status === 'failed') && t.author !== 'Shadow reviewer' ? '<button class="claude" data-a="send" title="Send to Claude: the edit lands in this text while you keep writing">' + CLAUDE_MARK + '</button>' : ''}${t.resolved ? '' : '<button class="yes" data-a="resolve" title="Resolve thread">&#10003;</button>'}
          <span class="menu"><button class="ico" data-a="more" title="More thread actions">&#8943;</button>
          <div class="dd">${t.resolved ? '<button data-a="reopen">Reopen</button>' : '<button data-a="resolve2">Resolve thread</button>'}${t.author === AUTHOR ? '<button data-a="edit">Edit</button>' : ''}<button data-a="del">Delete thread</button></div></span></span></div>
      ${genLbl}${t.unanchored && !state.awaitingFile ? '<div class="lbl"><em>anchored text no longer in the article</em></div>' : ''}${waitNote}
      <div class="tx">${esc(t.text)}</div>${replies}
      ${t.status === 'offered' && t.edit ? `<div class="alt"><button class="use" data-a="use" title="Put Claude's version in the text">Use</button><span>${esc(plain(t.edit.replace)).slice(0, 700)}</span></div>` : ''}
      ${t.resolved ? '<div class="res">Resolved</div>' : `<div class="reply"><textarea placeholder="Reply">${esc((state.replyDrafts || {})[t.id] || '')}</textarea><button data-a="mic" class="mic" title="Dictate the reply (click again to stop)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0"/><path d="M12 18v3"/></svg></button><button data-a="reply" title="Post reply (Enter)">&#10148;</button></div>${keyHint('posts')}`}`;
    applyAvatars(d);
    d.onclick = e => { if (!e.target.closest('button,textarea,.dd') && !selecting()) focusThread(t.id, false); };
    d.querySelector('[data-a="more"]').onclick = e => { e.stopPropagation(); d.querySelector('.dd').classList.toggle('open'); };
    // once: a double-click counts as one click. The card closes on the first click and the next card slides under the
    // pointer, so the second click closed THAT comment too (and accepted the changes its reply names; QA 2026-11-10).
    // Same guard as the change cards' tick and cross.
    const on = (a, f, once) => { const b = d.querySelector(`[data-a="${a}"]`); if (b) b.onclick = e => { e.stopPropagation(); if (once && e.detail > 1) return; f(); }; };
    on('resolve', () => resolve(t.id, true), true); on('resolve2', () => resolve(t.id, true), true); on('reopen', () => resolve(t.id, false), true); on('del', () => delThread(t.id));
    on('send', () => sendToClaude(t.id)); on('use', () => useTaskEdit(t));
    on('cloud-answer', () => cloudAnswer(t.id), true);
    on('edit', () => editInPlace(d.querySelector(':scope > .tx'), t.text, nt => editText(t.id, null, nt)));
    d.querySelectorAll('[data-a="edit-r"]').forEach(b => b.onclick = e => { e.stopPropagation(); const rp = b.closest('.rp'); const r = t.replies.find(x => x.id === rp.dataset.rid); editInPlace(rp.querySelector('.tx'), r.text, nt => editText(t.id, r.id, nt)); });
    const ta = d.querySelector('.reply textarea');
    if (ta) { on('reply', () => reply(t.id, ta.value)); { const mb = d.querySelector('.reply [data-a="mic"]'); if (mb) { mb.onclick = () => dictateInto(ta, mb); mb.onmousedown = e => e.preventDefault(); } } ta.onkeydown = e => { const k = enterAct(e); if (k === 'send' || k === 'claude') reply(t.id, ta.value); }; ta.oninput = () => { (state.replyDrafts = state.replyDrafts || {})[t.id] = ta.value; queueLayout(); }; }
    d.onmouseenter = () => { state.hover = t.id; const m = cmQ(`mark.cm[data-cm="${cssq(t.id)}"]`); if (m) m.classList.add('cm-hover'); drawLines(); };
    d.onmouseleave = () => { state.hover = null; cmQA('mark.cm.cm-hover').forEach(m => m.classList.remove('cm-hover')); drawLines(); };
    return d;
  }
  // ------------------------------------------------------------------ margin geometry
  const genOf = card => { if (!card.dataset.gen) return null; const t = thread(card.dataset.cm); return generalEl(t ? t.anchor : (state.draft && state.draft.anchor)); };
  const anchorOf = card => card.dataset.gen ? genOf(card) : card.dataset.id ? ed().querySelector(`[data-id="${cssq(card.dataset.id)}"]`)
                         : card.dataset.cm ? (cmQ(`mark.cm[data-cm="${cssq(card.dataset.cm)}"]`) || lostEl(thread(card.dataset.cm)))
                         : card.dataset.lint ? ed().querySelector(`mark.lint[data-lint="${cssq(card.dataset.lint)}"]`) : null;
  // Each card remembers the elements it sits beside, found once when the margin is built and again only if
  // one of them left the DOM (a re-marked thread). Finding 80 anchors by selector on a 200 KB page on every
  // scroll frame cost ~90 ms, so the margin ran at ~10 fps and the cards trailed the text (Kevin, 2026-11-07:
  // "comments get stuck when I scroll past the area they are meant to refer to").
  function anchorEls(card) {
    let els = card._anc;
    if (els && els.length && els.every(e => e.isConnected) && !(card._ancLost && cmQ(`mark.cm[data-cm="${cssq(card.dataset.cm)}"]`))) return els;
    card._ancLost = false;
    if (card.dataset.gen) { const g = genOf(card); els = g ? [g] : []; }
    else if (card.dataset.id) els = [...ed().querySelectorAll(`[data-id="${cssq(card.dataset.id)}"]`)];
    else if (card.dataset.cm) {
      els = cmQA(`mark.cm[data-cm="${cssq(card.dataset.cm)}"]`);
      if (!els.length) { const t = thread(card.dataset.cm), l = t && !t.resolved && lostEl(t); els = l ? [l] : []; card._ancLost = !!l; }
    }
    else if (card.dataset.lint) els = [...ed().querySelectorAll(`mark.lint[data-lint="${cssq(card.dataset.lint)}"]`)];
    else els = [];
    card._anc = els;
    return els;
  }
  function anchorRect(card) {                // first on-page box of the anchor; a hover preview may hide one of its marks
    for (const el of anchorEls(card)) { const r = el.getClientRects()[0]; if (r) return r; }
    return null;
  }
  function queueLayout() { if (state._raf) return; state._raf = requestAnimationFrame(() => { state._raf = 0; layout(); }); }
  const NARROW = window.matchMedia ? window.matchMedia('(max-width: 900px)') : { matches: false };
  function layout() {                          // each card level with its text; the active one exactly, the rest make room
    const canvas = $('rv-canvas'); if (!canvas) return;
    // the hovered tick was destroyed by a redraw (autosave commit, Ctrl+Z, a task poll), so its
    // mouseleave never came: every later layout gave up and the cards stayed stacked at the top
    // (QA 2026-10-08, Kevin's "in-line comments bunch up")
    if (state.previewing && !canvas.querySelector('button:hover')) {
      state.previewing = false;
      ed().querySelectorAll('.rl-pv-yes,.rl-pv-no').forEach(m => m.classList.remove('rl-pv-yes', 'rl-pv-no'));
    }
    if (!document.body.classList.contains('review-open') || canvas.style.display === 'none' || state.previewing) { drawLines(); return; }
    const cards = [...canvas.querySelectorAll(':scope > .rv-card')];      // a thread riding inside a change card is not placed on its own
    // Narrow window (under 900px): the margin is a sheet under the article and the cards flow as a list in
    // document order; nothing is placed beside text there (the sidebar would take most of the width)
    if (NARROW.matches) {
      canvas.classList.add('flow'); canvas.querySelectorAll('.rv-edge').forEach(p => p.remove());
      for (const c of cards) { if (c.style.display) c.style.display = ''; if (c.style.top) c.style.top = ''; }
      const a = cards.find(c => (c.dataset.cm || c.dataset.id || c.dataset.lint) === state.active);
      if (a && a !== state._flowScrolled) { state._flowScrolled = a; a.scrollIntoView({ block: 'nearest' }); }
      drawLines(); return;
    }
    canvas.classList.remove('flow');
    const body = $('rv-body'); if (body.scrollTop) body.scrollTop = 0;
    // the "N not found in the open text" footer covers the pane's last line: the cards are laid out in the space
    // above it, or a draft pinned to the bottom had its Comment / Cancel buttons under the footer (2026-11-15)
    const foot = canvas.querySelector(':scope > .rv-note');
    const bodyR = body.getBoundingClientRect(), top0 = bodyR.top, H = bodyR.height - (foot ? foot.offsetHeight : 0);
    const scR = (document.querySelector('.editor-scroll') || ed()).getBoundingClientRect();
    // READ everything first, then WRITE: a display write followed by an offsetHeight read per card forced a
    // layout for each of the 80 cards on every frame.
    // A card appears only while its text is on the page (Kevin, 2026-10-12: "the in-line comments should only
    // appear when the text shows up on the page"). That includes the selected card: kept on and clamped into
    // the pane, it rode along with the scroll and the clamp shifted every other card by the same thousands
    // of pixels, which is the "stuck" margin of 2026-11-07. Only the draft being typed is kept, pinned to the
    // edge its text left by, so Kevin never types into a box he cannot see (QA 2026-10-08).
    const rows = [], hide = [], show = [];
    for (const c of cards) {
      const r = anchorRect(c);
      const draft = c.classList.contains('draft'), onPage = !!r && r.bottom >= scR.top && r.top <= scR.bottom;
      if (!r || (!onPage && !draft)) { hide.push(c); continue; }
      show.push(c);
      rows.push({ c, id: c.dataset.cm || c.dataset.id || c.dataset.lint, draft, onPage, y: r.top - top0 - 6 });
    }
    for (const c of hide) if (c.style.display !== 'none') c.style.display = 'none';
    for (const c of show) if (c.style.display) c.style.display = '';
    canvas.querySelectorAll('.rv-edge').forEach(p => { if (!rows.length) p.remove(); });
    if (!rows.length) { drawLines(); return; }
    for (const r of rows) r.h = r.c.offsetHeight;                     // one layout flush for every height
    rows.sort((a, b) => a.y - b.y);
    const dr = rows.find(r => r.draft && !r.onPage);
    if (dr) dr.y = Math.max(0, Math.min(dr.y, H - dr.h));             // the draft whose text scrolled off waits at that edge
    // A thread whose text is gone sits beside the block it used to be in (lostEl), or at the top of the article
    // when even that is gone: a dozen of those piled onto the first paragraph pushed every card for text that IS
    // on the page below the pane. Cards with text come first; the lost ones follow underneath, unless one of them
    // is the card Kevin selected.
    const GAP = 8;
    const late = rows.filter(r => r.c._ancLost && r.id !== state.active && !r.draft);
    if (late.length && late.length < rows.length) {
      const main = rows.filter(r => !late.includes(r)), pm = place(main), bottom = Math.max(...main.map((r, i) => pm[i] + r.h)) + GAP;
      let fl = bottom; const pl = late.map(r => { const p = Math.max(r.y, fl); fl = p + r.h + GAP; return p; });
      rows.length = 0; rows.push(...main, ...late);
      finish(rows, pm.concat(pl)); return;
    }
    finish(rows, place(rows));
    function place(rows) {
    // the pivot: the selected card while its text is on the page, else the draft, else the first in view
    let ai = rows.findIndex(r => r.id === state.active); if (ai < 0) ai = rows.findIndex(r => r.draft); if (ai < 0) ai = 0;
    const pos = new Array(rows.length);
    pos[ai] = rows[ai].y;
    let floor = pos[ai] + rows[ai].h + GAP;
    for (let i = ai + 1; i < rows.length; i++) { pos[i] = Math.max(rows[i].y, floor); floor = pos[i] + rows[i].h + GAP; }
    let ceil = pos[ai] - GAP;
    for (let i = ai - 1; i >= 0; i--) { pos[i] = Math.min(rows[i].y, ceil - rows[i].h); ceil = pos[i] - GAP; }
    // level with its text, but never out of sight: a draft for text near the top of the view (or below a
    // tall active card) opened outside the margin and Kevin typed into a box he could not see (QA 2026-10-08).
    // The pivot's text is on the page, so this shift is at most a card's height, never a scroll distance.
    { const h = rows[ai].h;
      let d = 0;
      if (pos[ai] < 0) d = -pos[ai];
      else if (pos[ai] + h > H) d = Math.max(-pos[ai], H - h - pos[ai]);
      if (d) for (let i = 0; i < pos.length; i++) pos[i] += d; }
    // Cards above the active one made room by sliding UP, and with several comments close together
    // they slid above the pane, where overflow:hidden swallowed them: the counter said 6, the margin
    // showed 3 (Kevin, 2026-10-12: "some of them aren't showing up in the sidebar, but the number still
    // says they're there"). A card whose text is in view is never placed above the pane: the ones that
    // would be are laid down from the top instead, in order, and what follows makes room below.
    // Not when Kevin selected a card: that one stays level with its text (2026-11-07), and the cards above
    // it that do not fit are counted in the "▲ N more" pill below rather than pushing it off its line.
    { const first = rows[ai].id === state.active ? -1 : rows.findIndex((r, i) => pos[i] < 0 && r.y > -r.h / 2);   // pushed above the pane, yet its text is in view
      if (first >= 0) {
        let fl = 0;
        for (let i = first; i < rows.length; i++) { pos[i] = Math.max(rows[i].y, fl, 0); fl = pos[i] + rows[i].h + GAP; }
        // only when the pane is too small for all of them does the active card take precedence again
        const over = pos[ai] + rows[ai].h - H;
        if (over > 0) for (let i = 0; i < pos.length; i++) pos[i] -= over;
      } }
    return pos;
    }
    function finish(rows, pos) {
    rows.forEach((r, i) => { const t = pos[i] + 'px'; if (r.c.style.top !== t) r.c.style.top = t; });
    // When the pane cannot hold every card whose text is in view, the ones that had to leave are counted
    // at the edge they left by ("▲ 3 more"); a click brings the nearest one back, and the counter never
    // disagrees with the margin again (Kevin, 2026-10-12)
    { const hidden = rows.map((r, i) => ({ r, i })).filter(x => x.r.y > -x.r.h / 2 && x.r.y < H && (pos[x.i] + x.r.h < 0 || pos[x.i] > H));
      const above = hidden.filter(x => pos[x.i] < 0), below = hidden.filter(x => pos[x.i] > H);
      for (const [cls, list, nearest] of [['up', above, above[above.length - 1]], ['down', below, below[0]]]) {
        let pill = canvas.querySelector('.rv-edge.' + cls);
        if (!list.length) { if (pill) pill.remove(); continue; }
        if (!pill) { pill = document.createElement('button'); pill.type = 'button'; pill.className = 'rv-edge ' + cls; canvas.appendChild(pill); }
        pill.textContent = (cls === 'up' ? '▲ ' : '▼ ') + list.length + ' more comment' + (list.length === 1 ? '' : 's');
        pill.onclick = () => { const c = nearest.r.c; state.active = c.dataset.cm || c.dataset.id || c.dataset.lint; renderAll(); };
      } }
    drawLines(); clearTimeout(state._ld); state._ld = setTimeout(drawLines, 200);   // again once the cards have slid
    }
  }
  function drawLines() {                       // classic Word balloons: a line from each card to the text it is about
    const svg = $('rv-lines'); if (!svg) return;
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    const canvas = $('rv-canvas');
    if (!document.body.classList.contains('review-open') || !canvas || canvas.style.display === 'none' || canvas.classList.contains('flow')) return;
    const br = $('rv-body').getBoundingClientRect(), sc = document.querySelector('.editor-scroll').getBoundingClientRect();
    const er = ed().getBoundingClientRect();
    const top = Math.max(br.top, sc.top);
    svg.style.clipPath = `inset(${top}px 0 0 0)`;
    const NS = 'http://www.w3.org/2000/svg', xg = Math.max(sc.left + 14, er.left - 26);   // the gutter the lines run along
    for (const card of canvas.querySelectorAll(':scope > .rv-card')) {
      if (card.style.display === 'none') continue;
      const cr = card.getBoundingClientRect(); if (cr.bottom < br.top || cr.top > br.bottom) continue;
      const ar = anchorRect(card); if (!ar || ar.bottom < sc.top || ar.top > sc.bottom) continue;
      const id = card.dataset.id || card.dataset.cm || card.dataset.lint, on = state.active === id || state.hover === id;
      const x0 = cr.right, y0 = cr.top + 15, x1 = ar.left - 3, y1 = ar.top + ar.height / 2, ya = ar.top + 1;
      const kind = card.classList.contains('rv-lint') ? 'lint' : card.classList.contains('rv-cm') ? 'cm' : card.classList.contains('mv') ? 'mv' : card.classList.contains('ed') ? 'ed' : 'rm';
      const p = document.createElementNS(NS, 'path');
      // along the top of the line box, then down to the dot: through the middle it read as a strikethrough
      // of the words before the anchor (QA 2026-10-08)
      p.setAttribute('d', `M${x0},${y0} L${xg},${ya} H${x1} V${y1}`);
      p.setAttribute('class', `ln ${kind}${on ? ' on' : ''}`);
      svg.appendChild(p);
      const dot = document.createElementNS(NS, 'circle');
      dot.setAttribute('cx', x1); dot.setAttribute('cy', y1); dot.setAttribute('r', on ? 3 : 2); dot.setAttribute('class', `dt ${kind}${on ? ' on' : ''}`);
      svg.appendChild(dot);
    }
  }

  // ------------------------------------------------------------------ wiring
  document.addEventListener('DOMContentLoaded', buildPane);
  if (document.readyState !== 'loading') buildPane();
  // The article's repo path. The connected site folder knows it for sure, but that folder is
  // usually NOT connected (it exists for images), which is why the first version found nothing
  // to review. Without it, the article's own canonical link names country and file, and the
  // stylesheet depth says whether it is live (1 up), a Drafts page (2) or a full-article draft (3).
  async function resolveRel() {
    if (state.relOverride) return state.relOverride;
    if (window.articleRelPath) { try { const r = await window.articleRelPath(); if (r) return r; } catch (e) {} }
    const head = window.articleHead ? window.articleHead() : '';
    const m = /<link[^>]+rel="canonical"[^>]+href="https?:\/\/[^\/"]+\/([a-z0-9-]+)\/([a-z0-9-]+\.html)"/i.exec(head)
           || /property="og:url"[^>]+content="https?:\/\/[^\/"]+\/([a-z0-9-]+)\/([a-z0-9-]+\.html)"/i.exec(head);
    if (!m) return null;
    const depth = window.articleDepth ? await window.articleDepth() : 1;
    if (depth >= 3) {                       // Drafts/Upcoming|Full Articles|Field Notes: the server knows which (2026-10-24)
      try { const r = await (await fetch(API + '/api/locate?country=' + encodeURIComponent(m[1]) + '&page=' + encodeURIComponent(m[2]), { cache: 'no-store' })).json(); if (r && r.rel) return r.rel; } catch (e) {}
      return 'Drafts/Full Articles/' + m[1] + '/' + m[2];
    }
    return (depth === 2 ? 'Drafts/' : '') + m[1] + '/' + m[2];
  }
  document.addEventListener('article-loaded', async () => {
    const rel = await resolveRel();
    if (rel) boot(rel); else { state.rel = null; renderAll(); toast('Could not tell which article this is, so there is nothing to review.', 5000); }
  });

  // ---- opened from a link: /browser#review=<repo path> ------------------------------------
  // Claude opens the editor here after a pass. The File System Access API cannot open a file
  // without a click, so the pane shows the comments and changes straight away as a list and
  // asks for one click on Open Article; once that article is opened everything anchors in place.
  async function preview(rel) {
    state.rel = rel; state.awaitingFile = true; state.changes = []; state.st = {};
    let r; try { r = await (await fetch(API + '/review/for?rel=' + encodeURIComponent(rel), { cache: 'no-store' })).json(); } catch (e) { return; }
    state.slug = r.slug; state.key = r.comments_key; state.comments = r.comments || { threads: [] };
    state.meta = { title: r.title, before: r.words_before, target: r.words_target, tlabel: r.target_label, created: r.created };   // cards show the round's time (QA 2026-10-08: dropped here)
    state.decided = r.decided || [];
    state.previewChanges = r.changes || [];
    toggle(true); setFilter('all'); setView('list');
    const file = rel.split('/').pop(), nc = (r.comments.threads || []).filter(t => !t.resolved).length, nch = (r.changes || []).length;
    toast(`${nc} comment${nc === 1 ? '' : 's'}${nch ? ` and ${nch} change${nch === 1 ? '' : 's'}` : ''} waiting in ${file}. Click to open it.`, 15000, openWaiting);
  }
  // a query parameter, not the hash: the editor's own view router owns location.hash, and an
  // unknown hash value there left the workspace unbuilt, so the pane had nowhere to go
  function hashOpen() { const rel = new URLSearchParams(location.search).get('review'); if (rel) preview(rel); }

  // ---- changed on disk -------------------------------------------------------------------
  // Claude's commit writes supporting articles, and this article may be open in another window.
  // The editor keeps what it loaded, so a save from a stale copy would overwrite that write.
  async function fetchDisk(rel) {
    // stress test 2026-12-07 (A's step 17): after the cloud sign-in ran out, this read got Access's sign-in page and said the
    // article "changed on disk". Only a site page counts: every article, guide and country page links the site's styles.css
    // (all 298 drafts and pages, 2026-12-07), a sign-in page does not; and nothing is compared once the editor knows the
    // sign-in has expired
    if (window.__signedOutActive) return null;
    try {
      const r = await fetch(API + '/site/' + rel.split('/').map(encodeURIComponent).join('/'), { cache: 'no-store' });
      if (!r.ok || r.redirected) return null;
      const t = await r.text();
      return /styles\.css/.test(t) ? t : null;
    }
    catch (e) { return null; }
  }
  async function snapshotDisk(rel) { state.disk = await fetchDisk(rel); state.diskWarned = false; }
  async function checkDisk() {
    if (!state.rel || state.awaitingFile || state.disk == null || window.__saving) return;
    const now = await fetchDisk(state.rel);
    if (now == null || now === state.disk || state.diskWarned) return;
    if (window.__saving || now === window.__lastWritten) { state.disk = now; return; }   // this editor's own save
    state.diskWarned = true;
    // nothing unsaved here: the article is opened again as it now is, once Kevin pauses (stress test 2026-12-25 Sc); the
    // banner below is for a tab with edits of its own, whose next save merges
    if (window.__reopenOutsideChange && window.__reopenOutsideChange()) return;
    const b = $('rv-banner'); b.innerHTML = 'This article changed on disk since you opened it, from a commit in another window or another editor. ' +
      'Your next save merges that change with your edits; if both touched the same passage, the editor asks which to keep. <button id="rv-banner-x">Dismiss</button>';
    b.style.display = 'block'; $('rv-banner-x').onclick = () => { b.style.display = 'none'; };
    toggle(true);
  }
  window.addEventListener('focus', checkDisk);
  setInterval(checkDisk, 30000);

  // ---- a round that changed elsewhere ---------------------------------------------------
  // a new round (a Claude session's commit) or the open one closed from another tab or the phone: the tab kept the cards
  // it opened with until a reload (stress test 2026-12-25 R1). Checked every 30 s and on focus; with nothing unsaved here the
  // article is opened again as it is (the same quiet reopen as an outside change), else a banner says what is waiting.
  async function checkRound() {
    if (!state.rel || state.awaitingFile || document.hidden || window.__saving || window.__archivedOpen) return;
    const rel = state.rel, slug0 = state.slug;
    let r; try { r = await (await fetch(API + '/review/for?rel=' + encodeURIComponent(rel), { cache: 'no-store' })).json(); } catch (e) { return; }
    if (!r || state.rel !== rel || state.slug !== slug0 || (r.slug || null) === (slug0 || null)) return;
    if (state.roundWarned === r.slug) return;
    const mine = Object.values(state.st).some(v => v === true) || state.draft;       // accepts not yet saved, a comment being typed
    const what = r.slug ? 'A new review round is waiting for this article' : 'This article\'s review round was closed elsewhere';
    const note = r.slug ? '<span><b>New review round.</b> Its changes are in the margin.</span>' : '<span><b>Updated.</b> This article\'s review round was closed elsewhere.</span>';
    if (!mine && window.__reopenOutsideChange && window.__reopenOutsideChange(note)) { state.roundWarned = r.slug; return; }
    state.roundWarned = r.slug;
    const b = $('rv-banner'); b.innerHTML = what + '. Save, then open the article again to see it. <button id="rv-banner-x">Dismiss</button>';
    b.style.display = 'block'; $('rv-banner-x').onclick = () => { b.style.display = 'none'; };
    toggle(true);
  }
  window.addEventListener('focus', checkRound);
  setInterval(checkRound, 30000);

  // ---- prose checks: every check the repo has, on the text as it stands, as margin cards ---
  // The server runs tools/prose_check.py on the editor's own HTML, so unsaved edits count and
  // nothing on disk is touched. A mechanical finding carries a fix, applied here in place.
  async function runLint() {
    if (!ed()) return;
    const b = $('rv-lint'); b.disabled = true; b.textContent = 'Checking…';
    ed().querySelectorAll('mark.lint').forEach(unwrap); state.lint = [];
    let r; try { r = await (await fetch(API + '/review/lint', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ html: ed().innerHTML }) })).json(); }
    catch (e) { toast('Server not reachable'); b.disabled = false; b.textContent = 'Prose'; return; }
    state.lint = r.findings || [];
    anchorLint(true);
    state.voice = null;                       // the Voice line is off (2026-09-27); the word cards stay
    b.disabled = false; b.textContent = 'Prose';
    if (state.filter === 'changes') setFilter('all');
    toggle(true); renderAll();
    toast(state.lint.length ? `${state.lint.length} prose finding(s).` : 'Prose: clean.');
  }
  // One line: "Voice 84 · 21-word sentences (his 16) · ...". Only the signals that are off are
  // listed; click to see all of them. The score is arithmetic against his live pages
  // (tools/voice_check.py), not an opinion.
  function renderVoice() {
    const el = $('rv-voice'); if (!el) return;
    const v = state.voice;
    if (!v || v.score == null) { el.style.display = 'none'; return; }
    el.style.display = '';
    const cls = v.score >= 85 ? 'good' : v.score >= 70 ? 'ok' : 'off';
    let h = `<span class="sc ${cls}">Voice ${v.score}</span>`;
    const off = v.lines.filter(l => !l.ok);
    if (!state.voiceOpen) {
      h += off.length ? off.map(l => `<span class="sg">${esc(l.label)} <b>${l.value}</b> <i>(his ${l.base})</i></span>`).join('')
                      : `<span class="sg">reads like you · ${v.words} words</span>`;
    } else {
      h += `<span class="sg">${v.words} words · vs ${v.baseline_pages || ''} live pages</span>` +
           v.lines.map(l => `<span class="sg ${l.ok ? '' : 'off'}">${esc(l.label)} <b>${l.value}</b> <i>(his ${l.base})</i></span>`).join('');
    }
    el.innerHTML = h;
  }
  function useRewrite(f, text) {
    const marks = [...ed().querySelectorAll(`mark.lint[data-lint="${cssq(f.id)}"]`)];
    if (!marks.length) return;
    marks[0].textContent = text; marks.slice(1).forEach(m => { m.textContent = ''; });
    marks.forEach(unwrap);
    state.lint = state.lint.filter(x => x.id !== f.id);
    dirty(); if (H()) H().touch(); renderAll();
  }
  function lintFix(f) {
    const marks = [...ed().querySelectorAll(`mark.lint[data-lint="${cssq(f.id)}"]`)];
    if (!marks.length || f.fix == null) return;
    marks[0].textContent = f.fix; marks.slice(1).forEach(m => { m.textContent = ''; });
    marks.forEach(unwrap);
    state.lint = state.lint.filter(x => x.id !== f.id);
    dirty(); if (H()) H().touch(); renderAll();
  }
  function lintDrop(f) {
    ed().querySelectorAll(`mark.lint[data-lint="${cssq(f.id)}"]`).forEach(unwrap);
    state.lint = state.lint.filter(x => x.id !== f.id); renderAll();
  }
  function lintCard(f) {
    const d = document.createElement('div');
    d.className = 'rv-card rv-lint ' + (f.severity || 'warn') + (state.active === f.id ? ' active' : ''); d.dataset.lint = f.id;
    if (f.alternatives) {
      d.innerHTML = `<div class="who">${CLAUDE_MARK}<b>rewrite</b><span class="tm"></span>
          <span class="acts"><button class="no" data-a="drop" title="Keep the sentence as it is">&#10005;</button></span></div>
        <div class="t"><del>${esc(f.anchor.quote)}</del></div>
        ${f.alternatives.map((t, i) => `<div class="alt"><button class="use" data-i="${i}" title="Put this one in the text">Use</button><span>${esc(t)}</span></div>`).join('')}
        <div class="m">${esc(f.message)}</div>`;
      d.onclick = e => { if (!e.target.closest('button')) { state.active = f.id; const m = ed().querySelector(`mark.lint[data-lint="${cssq(f.id)}"]`); if (m) reveal(m); renderAll(); } };
      d.querySelectorAll('.use').forEach(b => { b.onclick = e => { e.stopPropagation(); useRewrite(f, f.alternatives[+b.dataset.i]); }; });
      d.querySelector('[data-a="drop"]').onclick = e => { e.stopPropagation(); lintDrop(f); };
      return d;
    }
    const q = f.anchor ? `<div class="t">&ldquo;${esc(f.anchor.quote)}&rdquo;${f.fix != null ? ` &rarr; <ins>${esc(f.fix)}</ins>` : ''}</div>` : '';
    d.innerHTML = `<div class="who"><span class="av lint">!</span><b>${esc(f.kind)}</b><span class="tm">${esc(f.severity || '')}</span>
        <span class="acts">${f.fix != null ? '<button class="yes" data-a="fix" title="Apply this fix">&#10003;</button>' : ''}<button class="no" data-a="drop" title="Dismiss">&#10005;</button></span></div>
      ${q}<div class="m">${esc(f.message)}</div>`;
    d.onclick = e => { if (!e.target.closest('button')) { state.active = f.id; const m = ed().querySelector(`mark.lint[data-lint="${cssq(f.id)}"]`); if (m) m.scrollIntoView({ block: 'center' }); renderAll(); } };
    const fx = d.querySelector('[data-a="fix"]'); if (fx) fx.onclick = e => { e.stopPropagation(); lintFix(f); };
    d.querySelector('[data-a="drop"]').onclick = e => { e.stopPropagation(); lintDrop(f); };
    d.onmouseenter = () => { state.hover = f.id; ed().querySelectorAll(`mark.lint[data-lint="${cssq(f.id)}"]`).forEach(m => m.classList.add('cm-hover')); drawLines(); };
    d.onmouseleave = () => { state.hover = null; ed().querySelectorAll('mark.lint.cm-hover').forEach(m => m.classList.remove('cm-hover')); drawLines(); };
    return d;
  }

  // ---- Maps placeholders -> real pins, in the text the writer is looking at -----------------
  const MAPS_SEARCH = 'https://www.google.com/maps/search/?api=1&query=';
  function mapsPlaceholders() { return [...ed().querySelectorAll('a[href]')].filter(a => (a.getAttribute('href') || '').startsWith(MAPS_SEARCH)); }
  function mapsQuery(a) { const raw = a.getAttribute('href').slice(MAPS_SEARCH.length).split('&')[0]; try { return decodeURIComponent(raw.replace(/\+/g, ' ')).trim(); } catch (e) { return raw; } }
  function mapsCount() { const n = mapsPlaceholders().length; const b = $('rv-maps'); if (b) { b.style.display = n ? '' : 'none'; $('rv-n-maps').textContent = n; } return n; }
  async function resolveMaps() {
    const links = mapsPlaceholders(); if (!links.length) return;
    const qs = [...new Set(links.map(mapsQuery))];
    const b = $('rv-maps'); b.disabled = true; b.firstChild.textContent = 'Resolving… ';
    toast(`Looking up ${qs.length} place(s) on Google Maps. About ten seconds each the first time.`, 8000);
    let r; try { r = await (await fetch(API + '/review/resolve-maps', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ queries: qs }) })).json(); }
    catch (e) { toast('Server not reachable'); b.disabled = false; b.firstChild.textContent = 'Resolve maps '; return; }
    let done = 0, miss = [];
    for (const a of links) { const u = (r.urls || {})[mapsQuery(a)]; if (u) { a.setAttribute('href', u); done++; } else miss.push(mapsQuery(a)); }
    b.disabled = false; b.firstChild.textContent = 'Resolve maps ';
    if (done) { dirty(); if (H()) H().touch(); }
    mapsCount();
    toast(done ? `${done} link(s) now point at the place.${miss.length ? ' Could not resolve: ' + miss.join('; ') : ''}` : 'Nothing resolved: ' + (r.log || miss.join('; ')), 8000);
  }

  // ---- refresh: new comments or changes that arrived while the article was open -----------
  async function refresh() {
    if (!state.rel) return;
    let r; try { r = await (await fetch(API + '/review/for?rel=' + encodeURIComponent(state.rel), { cache: 'no-store' })).json(); } catch (e) { toast('Server not reachable'); return; }
    state.comments = r.comments || { threads: [] }; anchorComments();
    const known = new Set(state.changes.map(c => c.id));
    const fresh = (r.changes || []).filter(c => !known.has(c.id));
    // every kind gets marked, through the same path boot() uses: reinject() only knows
    // grammar finds, so a fresh cut, move or insert used to land in state with no mark
    // and no place in the margin, undecidable until the file was reopened
    if (fresh.length) { state.slug = r.slug; state.changes.push(...fresh); injectMarks(fresh); if (window.review && review.syncFromDom) review.syncFromDom(); }
    renderAll();
    toast(fresh.length ? `${fresh.length} new change(s) added.` : 'Up to date.');
  }
  // A-M3 (2026-12-08): the editor's sign-in watcher calls these when the cloud sign-in is back: unsaved comments go at once
  (window.__onSignedIn = window.__onSignedIn || []).push(() => {
    for (const k of Object.keys(saveFails)) { if (k === state.key) saveComments(); else if (saveStores[k]) saveStore(k, saveStores[k]); }
    if (Object.keys(decFails).length) retryDecisions();   // A-m6
  });
  window.review = {
    unsavedComments: () => Object.keys(saveFails).length > 0 || Object.keys(decFails).length > 0,   // A-m6: decisions too
    unsentDecisions: () => JSON.parse(JSON.stringify(decFails)),
    resnapshot: () => state.rel && snapshotDisk(state.rel),
    toggle, anchorBanner, prepareForSave, onSaved, precheck, syncFromDom, decide, jump, newComment, state, refresh, preview, checkDisk, layout, previewDecision, setFilter, setView, trimTags, pollTasks, sendToClaude,
    // test seam: open an article body under a given repo path without a folder handle
    loadFor(rel, html) { state.relOverride = rel; const e = ed(); e.style.display = ''; e.contentEditable = 'true'; e.innerHTML = html; return boot(rel); }
  };

  const css = document.createElement('style'); css.textContent = `
#review-pane{display:none;flex-direction:column;flex:1;min-height:0;background:#F7F7F4;font:14px/1.5 'Hanken Grotesk',Helvetica,Arial,sans-serif;color:#1C2821}
body.review-open #review-pane{display:flex}
.rv-head{display:flex;align-items:center;gap:.35rem;padding:.55rem .6rem;border-bottom:1px solid #e6e6e2;background:#fff}
.rv-chips{display:flex;gap:.2rem;flex:1}
.rv-chips button,#review-pane .rv-btn,#review-pane .rv-seg button,#review-pane .rv-dd button{font:600 .6rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.06em;text-transform:uppercase;padding:.42rem .55rem;border:1px solid #e0ded8;background:#fff;border-radius:3px;cursor:pointer;color:#1C2821;white-space:nowrap}
.rv-chips button{border-radius:999px;padding:.38rem .62rem}
.rv-chips button[aria-pressed="true"],#review-pane .rv-seg button[aria-pressed="true"],#review-pane #rv-resolved[aria-pressed="true"]{background:#1C2821;color:#fff;border-color:#1C2821}
.rv-chips button span{opacity:.6;margin-left:.2rem}
#review-pane .rv-ico{border:0;background:none;font-size:1.05rem;line-height:1;cursor:pointer;color:#6b7a70;padding:.1rem .3rem}
#review-pane .rv-ico:hover{color:#1C2821}
.rv-tools{display:flex;gap:.25rem;flex-wrap:wrap;align-items:center;padding:.45rem .5rem;border-bottom:1px solid #e6e6e2;background:#fff}
.rv-tools .rv-btn,.rv-tools .rv-seg button{padding:.38rem .42rem;letter-spacing:.04em}   /* one row at the pane's 371px (2026-09-27) */
.rv-seg{display:inline-flex;border:1px solid #e0ded8;border-radius:3px;overflow:hidden}.rv-seg button{border:0!important;border-radius:0!important;border-right:1px solid #e0ded8!important}.rv-seg button:last-child{border-right:0!important}
#review-pane .primary{background:#2D6B50;color:#fff;border-color:#2D6B50}
.rv-more{margin-left:auto;position:relative}
#review-pane [hidden]{display:none!important}
.rv-switch{display:inline-flex;background:#F0F0EB;border-radius:7px;padding:2px;gap:2px}
#review-pane .rv-switch button{font:600 .6rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.06em;text-transform:uppercase;border:0;background:transparent;color:#4f5c54;padding:.42rem .6rem;border-radius:5px;cursor:pointer}
#review-pane .rv-switch button[aria-pressed="true"]{background:#fff;color:#1C2821;box-shadow:0 1px 3px rgba(28,40,33,.14)}
.rv-dd{display:none;position:absolute;right:0;top:1.5rem;background:#fff;border:1px solid #e0ded8;border-radius:3px;box-shadow:0 4px 14px rgba(0,0,0,.08);z-index:6;min-width:170px}
.rv-more.open .rv-dd{display:block}.rv-dd button{display:block;width:100%;text-align:left;border:0!important;border-radius:0!important;text-transform:none!important;letter-spacing:0!important;font-size:.78rem!important;padding:.45rem .7rem!important}
.rv-dd button:hover{background:#F5F5F2}
.rv-voice{display:flex;flex-wrap:wrap;gap:.25rem .5rem;align-items:center;font:.7rem/1.4 'Hanken Grotesk',sans-serif;color:#4c5a52;padding:.35rem .6rem;border-bottom:1px solid #e6e6e2;background:#fff;cursor:pointer}
.rv-voice .sc{font:600 .74rem/1 'Hanken Grotesk',sans-serif;letter-spacing:0;text-transform:none;padding:.25rem .4rem;border-radius:3px;color:#fff;background:#6b7a70}
.rv-voice .sc.good{background:#2D6B50}.rv-voice .sc.ok{background:#9A7B2E}.rv-voice .sc.off{background:#B4553C}
.rv-voice .sg{white-space:nowrap}.rv-voice .sg.off{color:#B4553C}.rv-voice .sg i{color:#8a9790;font-style:normal}
.rv-card .acts .claude{width:26px;height:26px;border:1px solid transparent;border-radius:50%;background:none;cursor:pointer;color:#D97757;padding:0;display:inline-flex;align-items:center;justify-content:center}
.claude-mark{width:16px;height:16px;border-radius:4px;vertical-align:-3px;display:inline-block}
.rv-card .who .claude-mark{width:22px;height:22px;border-radius:50%;flex-shrink:0}
.rv-card .acts .claude:hover{background:#FBEDE6;border-color:#eec3b3}
.rv-card .act .send svg{vertical-align:-3px;margin-right:.15rem;color:#D97757}
.rv-card .chip{font:600 .55rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.06em;text-transform:uppercase;padding:.22rem .4rem;border-radius:999px;margin-left:.35rem;white-space:nowrap}
.rv-card .chip.sent{background:#FBEFC2;color:#5c4a12;display:inline-flex;align-items:center;gap:.3rem}
.rv-card .chip .spin{width:9px;height:9px;border:1.5px solid #c9a94a;border-top-color:transparent;border-radius:50%;animation:rvspin .8s linear infinite;display:inline-block}
@keyframes rvspin{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion: reduce){.rv-card .chip .spin{animation:none;border-top-color:#c9a94a;opacity:.6}}
.rv-card .wait-note .wn-go{font:600 .72rem/1 'Hanken Grotesk',sans-serif;margin-left:.25rem;padding:.3rem .5rem;border:1px solid #2D6B50;background:#2D6B50;color:#fff;border-radius:4px;cursor:pointer}.rv-card .wait-note{color:#5c4a12;background:#FFF8E1;border:1px solid #F1E2A8;border-radius:4px;padding:.35rem .5rem;margin:.35rem 0 0;font-size:.72rem;line-height:1.4}.rv-card .chip.done{background:#E3F0E8;color:#2D6B50}.rv-card .chip.wait{background:#E8EEF7;color:#2f4b78}.rv-card .chip.fail{background:#F8E5E0;color:#B4553C}
.rv-card .act .send{border-color:#b9d4c5;color:#2D6B50}
.rv-check{display:flex;flex-wrap:wrap;gap:.25rem;padding:.3rem .6rem;border-bottom:1px solid #e6e6e2;background:#fff;min-height:0}
.rv-check:empty{display:none}
.rv-shadow{display:flex;flex-wrap:wrap;align-items:center;gap:.3rem .55rem;padding:.35rem .6rem;border-bottom:1px solid #e6e6e2;background:#fff}
.rv-shadow:empty{display:none}
.rv-shadow-done{font:400 .72rem/1.4 'Hanken Grotesk',sans-serif;color:#6b7a70}
#review-pane .rv-shadow-done button{font:inherit;color:#2D6B50;background:none;border:0;border-bottom:1px dotted #2D6B50;padding:0;margin-left:.45rem;cursor:pointer}
/* a double-click on the strip's buttons selected the word "reviewed" (QA 2026-11-10): nothing here is text to copy */
.rv-shadow{-webkit-user-select:none;user-select:none}
#review-pane .rv-shadow-done #rv-shadow-all{color:#6b7a70;border-bottom-color:#9aa59e}
#review-pane .rv-shadow-done #rv-shadow-all[aria-expanded="true"]{color:#1C2821}
.rv-shadow-list{flex-basis:100%;list-style:none;margin:.1rem 0 0;padding:0;font:400 .7rem/1.4 'Hanken Grotesk',sans-serif;color:#6b7a70}
.rv-shadow-list li{display:flex;align-items:baseline;justify-content:space-between;gap:.6rem;padding:.12rem 0;border-top:1px solid #f0f0ec}
#review-pane .rv-shadow-list button{font:inherit;color:#2D6B50;background:none;border:0;border-bottom:1px dotted #2D6B50;padding:0;cursor:pointer;flex:none}
.rv-check button{font:600 .55rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.05em;text-transform:uppercase;padding:.3rem .45rem;border:1px solid #F1E2A8;background:#FFF8E1;color:#5c4a12;border-radius:999px;cursor:pointer}
.rv-check button:hover{background:#FBEFC2}
.rv-check .ok{font:600 .55rem/1.6 'Hanken Grotesk',sans-serif;letter-spacing:.05em;text-transform:uppercase;color:#2D6B50}
.rv-card .rp-open{font:inherit;color:#2D6B50;background:none;border:0;border-bottom:1px dotted #2D6B50;padding:0;cursor:pointer}
#rv-quick{position:fixed;z-index:9999;background:#fff;border:1px solid #e0ded8;border-radius:6px;box-shadow:0 8px 24px rgba(0,0,0,.14);padding:.3rem;min-width:170px;font:13px/1.3 'Hanken Grotesk',sans-serif}
#rv-quick .qh{display:flex;align-items:center;gap:.35rem;font:600 .58rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.08em;text-transform:uppercase;color:#8a9790;padding:.35rem .45rem .45rem}
#rv-quick button{display:block;width:100%;text-align:left;border:0;background:none;padding:.42rem .55rem;border-radius:4px;cursor:pointer;color:#1C2821;font:inherit}
#rv-quick button:hover{background:#F3F6F4}
#rv-quick .qc{border-top:1px solid #eee;border-radius:0 0 4px 4px;color:#6b7a70}
.rv-card .alt{display:flex;gap:.45rem;align-items:flex-start;margin:.3rem 0;font-size:.8rem;line-height:1.4;min-width:0;max-width:100%}.rv-card .alt>span{min-width:0;flex:1 1 auto;overflow-wrap:anywhere}   /* a long offered edit pushed the card's tick off the page (Kevin, 2026-10-24) */
.rv-card .alt .use{flex-shrink:0;font:600 .58rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.06em;text-transform:uppercase;padding:.3rem .45rem;border:1px solid #b9d4c5;background:#E3F0E8;color:#2D6B50;border-radius:3px;cursor:pointer}
.rv-card .alt .use:hover{background:#2D6B50;color:#fff}
.rv-status:empty{display:none}
/* One row (Kevin's picks, 2026-12-17, A1): the filter is one menu, the views and Prose sit in the ⋯ menu, and the counts and
   "nothing left to fill" share a line. The old chips stay in the page, hidden, for the filter's state. */
/* Shown again (Kevin, 2027-01-01: "comment side bar options shown again"): the All / Changes / Comments chips with their
   counts are the filter, as before 2026-12-17; the one-menu filter below stays in the page, hidden, and follows them */
#review-pane .rv-filter{display:none!important}
#review-pane .rv-filter{appearance:none;-webkit-appearance:none;font:600 .72rem/1 'Hanken Grotesk',sans-serif;color:#1C2821;height:1.9rem;padding:0 1.5rem 0 .6rem;border:1px solid #e0ded8;border-radius:6px;cursor:pointer;
  background:#fff url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%236b7a70' stroke-width='1.5'/%3E%3C/svg%3E") no-repeat right .5rem center}
#review-pane .rv-filter:focus-visible{outline:2px solid #2D6B50;outline-offset:1px}
.rv-dd-h{font:600 .7rem/1 'Hanken Grotesk',sans-serif;color:#6b7a70;padding:.6rem .7rem .3rem}
#review-pane .rv-dd .rv-switch{display:flex;margin:0 .5rem .4rem}
#review-pane .rv-dd .rv-switch button{flex:1;width:auto;display:inline-block;text-align:center;border-radius:5px!important;padding:.4rem .3rem!important;font-size:.72rem!important}
#review-pane .rv-dd .rv-switch button:hover{background:#fff}
#review-pane .rv-dd hr{border:0;border-top:1px solid #eeede8;margin:.2rem 0}
#review-pane .rv-dd{min-width:210px}
.rv-line{display:flex;flex-wrap:wrap;align-items:center;gap:.1rem .6rem;padding:.4rem .6rem;border-bottom:1px solid #e6e6e2;background:#fff}
.rv-line:not(:has(> :not(:empty))){display:none}
.rv-line .rv-status,.rv-line .rv-check{padding:0;border:0;background:none}
.rv-line .rv-check .ok{font:600 .78rem/1.4 'Hanken Grotesk',sans-serif;letter-spacing:0;text-transform:none;color:#2D6B50}
.rv-status{font:400 .78rem/1.4 'Hanken Grotesk',sans-serif;letter-spacing:0;text-transform:none;color:#6b7a70;padding:.4rem .6rem;border-bottom:1px solid #e6e6e2;background:#fff}
.rv-body{flex:1;overflow:hidden;position:relative}.rv-body.list{overflow:auto}.rv-list{padding:.5rem}.rv-canvas{position:relative;height:100%}
#rv-banner{background:#FBEFC2;color:#5c4a12;font-size:.78rem;padding:.5rem .6rem;border-bottom:1px solid #E8C86A}#rv-banner button{font:600 .6rem/1 'Hanken Grotesk',sans-serif;margin-left:.3rem;border:1px solid #E8C86A;background:#fff;border-radius:3px;padding:.25rem .4rem;cursor:pointer}
.rv-dec-h{display:block;width:100%;text-align:left;background:none;border:0;border-top:1px solid #e6e6e2;margin-top:.6rem;font:600 .62rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.08em;text-transform:uppercase;color:#8a9790;padding:1rem .6rem .5rem;cursor:pointer}.rv-dec-h:hover{color:#2D6B50}.rv-dec-h::before{content:'▸';display:inline-block;margin-right:.4rem;transition:transform .15s}.rv-dec-h.open::before{transform:rotate(90deg)}.rv-dec-h:first-child{border-top:0;margin-top:0;padding-top:.5rem}.rv-dec-h:focus-visible{outline:2px solid #2D6B50;outline-offset:-2px}
.rv-card.rv-done{cursor:pointer}.rv-card.rv-done .who b{font-weight:600}.rv-card.rv-done .t{opacity:.8;display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}.rv-card.rv-done.open .t{display:block}
.rv-done .act{display:flex;gap:.3rem;margin-top:.45rem}.rv-done .act button{font:600 .6rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.06em;text-transform:uppercase;padding:.35rem .55rem;border:1px solid #e0ded8;background:#fff;border-radius:3px;cursor:pointer;color:#1C2821}.rv-done .act button:hover{border-color:#b9d4c5;color:#2D6B50}.rv-done .act button:focus-visible{outline:2px solid #2D6B50;outline-offset:1px}
.rv-empty,.rv-note{font-size:.8rem;color:#8a9790;padding:.9rem .6rem}.rv-canvas .rv-note{position:absolute;left:0;right:0;bottom:0;background:#F7F7F4;border-top:1px solid #e6e6e2;font-size:.7rem;padding:.4rem .6rem}
/* cards: one shape for a change and a comment, Word's margin */
.rv-card{border:1px solid #e3e2dc;border-radius:6px;padding:.5rem .6rem .55rem;background:#fff;box-shadow:0 1px 2px rgba(0,0,0,.04);font-size:.82rem}
.rv-canvas .rv-card{position:absolute;left:.5rem;right:.6rem;transition:top .16s ease-out}
.rv-canvas .rv-note{z-index:1}.rv-canvas .rv-card.draft,.rv-canvas .rv-card.active{z-index:2}
.rv-canvas.scrolling .rv-card{transition:none}
/* under 900px the margin is a sheet below the article and the cards flow as a list */
.rv-canvas.flow{height:auto;padding:.5rem}.rv-canvas.flow .rv-card{position:static;left:auto;right:auto;margin:0 0 .45rem;transition:none}.rv-body:has(> .rv-canvas.flow){overflow:auto}
.rv-list .rv-card{margin:0 0 .45rem}
.rv-card:hover{border-color:#c5c9c0}.rv-card.active{border-color:#1C2821;box-shadow:0 0 0 2px rgba(28,40,33,.1)}
.rv-card.dim{opacity:.65}
.rv-card .who{display:flex;align-items:center;gap:.4rem;min-height:22px;font-size:.72rem;color:#6b7a70}.rv-card .who b{color:#1C2821;font-size:.78rem}.rv-card .who .tm{white-space:nowrap}
.rv-card .av{width:22px;height:22px;border-radius:50%;background:#9A7B2E;color:#fff;font:700 .68rem/22px 'Hanken Grotesk',sans-serif;text-align:center;flex-shrink:0}
.rv-card .av.me{background:#2D6B50}.rv-card.wait .av{background:#B4553C}
/* author pictures (assets/avatars, no disc since 2026-11-07): bare drawing, 28 px; Kevin's hiker and the ninja's rim are drawn in currentColor, so the slot sets the ink (the editor has no dark theme) */
.rv-card .av.pic{width:28px;height:28px;background:none;border-radius:0;color:#1C2821;overflow:visible;display:inline-flex;align-items:center;justify-content:center;line-height:0;font-size:0}
.rv-card .av.pic>img,.rv-card .av.pic>svg{width:100%;height:100%;display:block;object-fit:contain}.rv-cm .rp .av.pic{width:22px;height:22px}
.rv-card .acts{margin-left:auto;display:flex;align-items:center;gap:.1rem}
.rv-card .acts .yes,.rv-card .acts .no{width:26px;height:26px;border:1px solid transparent;border-radius:50%;background:none;cursor:pointer;font-size:.9rem;line-height:1;color:#6b7a70;padding:0}
.rv-card .acts .yes:hover{background:#E3F0E8;color:#2D6B50;border-color:#b9d4c5}.rv-card .acts .no:hover{background:#F8E5E0;color:#B4553C;border-color:#e9c4ba}
.rv-c .lbl{display:flex;align-items:center;gap:.35rem;font:400 .74rem/1.2 'Hanken Grotesk',sans-serif;letter-spacing:0;text-transform:none;color:#6b7a70;margin-top:.35rem}
.rv-c .lbl em{font-style:normal;color:#9A7B2E;text-transform:none;letter-spacing:0}
.rv-c .num{background:#8a9790;color:#fff;border-radius:8px;padding:.15rem .4rem;font-size:.56rem}
.rv-c.rm .num{background:#B4553C}.rv-c.ed .num{background:#2557A7}.rv-c.mv .num{background:#2D6B50}
.rv-c .t{margin:.3rem 0 0;line-height:1.45}.rv-c .t del{color:#B4553C;text-decoration:line-through}.rv-c.mv .t del{color:#2D6B50;text-decoration:line-through double;text-decoration-thickness:1px}.rv-c .t ins{color:#2557A7;text-decoration:underline}
.rv-c .m{font-size:.72rem;color:#6b7a70;margin-top:.3rem}.rv-c .m b{color:#2D6B50}.rv-c .m .lose{color:#B4553C}
.rv-cm .act{display:flex;gap:.3rem;margin-top:.45rem}
.rv-cm button{font:600 .6rem/1 'Hanken Grotesk',sans-serif;letter-spacing:.06em;text-transform:uppercase;padding:.35rem .55rem;border:1px solid #e0ded8;background:#fff;border-radius:3px;cursor:pointer;color:#1C2821}
.rv-c .rv-sub{margin:.55rem 0 0;padding:.45rem 0 0;border-top:1px dashed #e0ded8}
.rv-c .rv-sub .lbl2{font:400 .74rem/1.2 'Hanken Grotesk',sans-serif;letter-spacing:0;text-transform:none;color:#8a9790;margin-bottom:.3rem}
.rv-canvas .rv-card.nested,.rv-list .rv-card.nested{position:static;left:auto;right:auto;margin:.3rem 0 0;border:0;border-left:2px solid #d9d6cd;border-radius:0;box-shadow:none;padding:.1rem 0 .1rem .5rem;background:transparent;transition:none}
.rv-card.nested:hover{border-left-color:#9A7B2E}
.rv-card.nested.active{box-shadow:none;border-left-color:#1C2821}
.rv-cm.nested.other{border-left:2px solid #9A7B2E}
.rv-cm.draft{border-color:#2D6B50}.rv-cm.resolved{opacity:.6}.rv-cm.other{border-left:3px solid #9A7B2E}.rv-cm.wait{border-left-color:#B4553C}
.rv-cm .lbl{font-size:.7rem;color:#9A7B2E;margin-top:.2rem}
.rv-cm .menu{position:relative}.rv-cm .ico{border:0!important;background:none!important;font-size:1rem;padding:0 .2rem!important;color:#6b7a70}
.rv-cm .dd{display:none;position:absolute;right:0;top:1.4rem;background:#fff;border:1px solid #e0ded8;border-radius:3px;box-shadow:0 4px 14px rgba(0,0,0,.08);z-index:3;min-width:150px}
.rv-cm .dd.open{display:block}.rv-cm .dd button{display:block;width:100%;text-align:left;border:0!important;border-radius:0!important;text-transform:none!important;letter-spacing:0!important;font-size:.78rem!important;padding:.45rem .7rem!important}
.rv-cm .dd button:hover{background:#F5F5F2}
.rv-cm .tx{font-size:.84rem;margin:.3rem 0 0;white-space:pre-wrap}
/* an idle card shows a few lines of each text so a cluster of comments fits the pane; the active one shows all */
.rv-canvas .rv-cm:not(.active):not(.draft) .tx,.rv-canvas .rv-cm:not(.active):not(.draft) .rp .tx{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.rv-edge{position:absolute;left:50%;transform:translateX(-50%);z-index:4;border:1px solid #c9d8cf;border-radius:999px;background:#eef4f0;color:#2D6B50;font:600 11px/1 Hanken Grotesk,sans-serif;letter-spacing:.04em;padding:.35rem .7rem;cursor:pointer;box-shadow:0 1px 3px rgba(0,0,0,.08)}
.rv-edge.up{top:4px}.rv-edge.down{bottom:4px}.rv-edge:hover{background:#2D6B50;color:#fff}.rv-cm .rp{margin:.5rem 0 0 .4rem;padding-left:.55rem;border-left:2px solid #e6e6e2}
.rv-cm .rp .av{width:18px;height:18px;line-height:18px;font-size:.6rem}
.rv-cm textarea.edit{margin-top:0;min-height:64px}
.rv-cm textarea{width:100%;min-height:54px;font:13px/1.45 'Hanken Grotesk',sans-serif;padding:.4rem;border:1px solid #e0ded8;border-radius:3px;margin-top:.4rem;resize:vertical}
/* the autofill's gray rest of a word (2026-12-24): a see-through copy of the box's text, laid over it */
.rv-cm .rv-af{position:absolute;z-index:2;pointer-events:none;box-sizing:border-box;overflow:hidden;white-space:pre-wrap;overflow-wrap:break-word;word-wrap:break-word;margin:0;background:transparent;color:transparent}.rv-cm .rv-af .t{color:transparent}.rv-cm .rv-af .g{color:#a7b0ab;pointer-events:auto;cursor:pointer}
/* the key hint shows only while its box has the focus, so a column of cards stays quiet (2026-11-21) */
.rv-cm .kh{display:none;font:400 .68rem/1.3 'Hanken Grotesk',sans-serif;color:#6b7a70;margin-top:.2rem;letter-spacing:0;text-transform:none;white-space:normal}
.rv-cm textarea:focus+.kh,.rv-cm .reply:focus-within+.kh{display:block}
.rv-cm .reply{display:flex;gap:.3rem;align-items:flex-end;margin-top:.4rem}.rv-cm .reply textarea{min-height:32px;margin:0;flex:1}
.rv-cm .reply button{padding:.4rem .5rem;font-size:.8rem;color:#2D6B50}
.rv-cm .mic{padding:.3rem .45rem;color:#1C2821;display:inline-flex;align-items:center}.rv-cm .reply .mic{padding:.4rem .45rem}.rv-cm .mic svg{width:12px;height:12px}
.rv-cm .dict-pv{font:400 .78rem/1.4 'Hanken Grotesk',sans-serif;color:#1C2821;margin:.3rem 0 .1rem;pointer-events:none;user-select:none}.rv-cm .dict-pv .gr{color:#9aa59f}
.rv-cm .mic[data-state="rec"]{color:#C0533A;border-color:#C0533A;background:rgba(192,83,58,.08)}.rv-cm .mic[data-state="rec"] svg{animation:rv-pulse 1.1s ease-in-out infinite}.rv-cm .mic[data-state="busy"]{opacity:.7;cursor:progress}
@keyframes rv-pulse{50%{opacity:.35}}
.rv-cm .res{font:400 .74rem/1.2 'Hanken Grotesk',sans-serif;letter-spacing:0;text-transform:none;color:#2D6B50;margin-top:.45rem}
#review-pane .rv-open{margin-top:.5rem}
#rv-toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:10001;background:#1C2821;color:#fff;padding:.6rem 1rem;border-radius:4px;font:13px/1.4 'Hanken Grotesk',sans-serif;max-width:640px;display:none}
/* connector lines from card to text */
#rv-lines{position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:4;display:none}
body.review-open #rv-lines{display:block}
#rv-lines .ln{fill:none;stroke:#C9C3B4;stroke-width:1;stroke-dasharray:3 3}
#rv-lines .ln.cm{stroke:#D9BE63}#rv-lines .ln.ed{stroke:#8FA8D6}#rv-lines .ln.mv{stroke:#8CB9A2}#rv-lines .ln.rm{stroke:#D9A395}
#rv-lines .ln.on{stroke-dasharray:none;stroke-width:1.5;stroke:#1C2821}
#rv-lines .dt{fill:#C9C3B4}#rv-lines .dt.cm{fill:#D9BE63}#rv-lines .dt.ed{fill:#8FA8D6}#rv-lines .dt.mv{fill:#8CB9A2}#rv-lines .dt.rm{fill:#D9A395}#rv-lines .dt.on{fill:#1C2821}
/* marks inside the editor */
#editor del.rl,#editor ins.rl{border-radius:2px;cursor:pointer;text-decoration-thickness:1.5px!important}
#editor del.rm,#editor del.ed{color:#B4553C!important;text-decoration:line-through!important}
#editor ins.ed{color:#2557A7!important;text-decoration:underline!important;text-underline-offset:2px}
#editor ins.blk{display:block;text-decoration:none!important;box-shadow:inset 3px 0 0 #2557A7;padding-left:.6rem}#editor ins.blk *{color:#2557A7!important;text-decoration:underline;text-underline-offset:2px}
#editor.rl-final ins.blk{box-shadow:none;padding-left:0}#editor.rl-final ins.blk *{color:inherit!important;text-decoration:none}
#editor ins.blk.rl-pv-yes{box-shadow:none;padding-left:0}#editor ins.blk.rl-pv-yes *{color:inherit!important;text-decoration:none;background:#E3F0E8}
#editor del.mv{color:#2D6B50!important;text-decoration:line-through double!important;text-decoration-thickness:1px!important}
#editor ins.mv{color:#2D6B50!important;text-decoration:underline double!important;text-decoration-thickness:1px!important;text-underline-offset:2px}
#editor del.rl *,#editor ins.rl *{color:inherit!important}
#editor ins.rl.struct{text-decoration:none!important;background:none}#editor ins.rl.struct::before{content:'\\00b6  layout change';font:400 .72rem/1 'Hanken Grotesk',sans-serif;letter-spacing:0;color:#6b5a1e;background:#FFF3B0;border:1px solid #e6d27a;border-radius:3px;padding:.12rem .35rem;margin-right:.2rem;vertical-align:middle}
#editor sup.rl-n{font:600 .62rem/1 'Hanken Grotesk',sans-serif!important;color:#fff!important;background:#8a9790;border-radius:8px;padding:.15rem .3rem;margin-left:.15rem;vertical-align:super;cursor:pointer;user-select:none;text-decoration:none!important}
#editor .rl-hit del.rl,#editor .rl-hit ins.rl,#editor del.rl-hover,#editor ins.rl-hover{background:#FFF3B0}#editor .rl-hit sup.rl-n,#editor sup.rl-hover{background:#1C2821}
#editor :is(p,li,div.copy):has(del.rl,ins.rl){box-shadow:-2px 0 0 0 #C9C3B4;padding-left:.5rem}
#editor.rl-final del.rl,#editor.rl-final sup.rl-n{display:none}#editor.rl-final ins.rl{color:inherit!important;text-decoration:none!important;background:none}
#editor.rl-final :is(p,li,div.copy):has(del.rl,ins.rl){box-shadow:none;padding-left:0}
#editor.rl-final ins.blk{box-shadow:none;padding-left:0}#editor.rl-final ins.blk *{color:inherit!important;text-decoration:none}
#editor.rl-final ins.rl.struct::before{display:none}
#editor.rl-final mark.cm,#editor.rl-final mark.lint{background:none!important;border-bottom:0!important;cursor:text}
#editor.rl-final .rl-hit del.rl,#editor.rl-final .rl-hit ins.rl,#editor.rl-final ins.rl-hover{background:none}
/* hover preview of a tick or cross: the text as it would read after that decision */
#editor del.rl-pv-yes,#editor sup.rl-pv-yes,#editor sup.rl-pv-no,#editor ins.rl-pv-no{display:none}
#editor ins.rl-pv-yes,#editor del.rl-pv-no{color:inherit!important;text-decoration:none!important;background:#E3F0E8!important}
#editor del.rl-pv-no{background:#FBEFC2!important}
#editor mark.cm{background:#F1EFE8;color:inherit;border-bottom:2px solid #D9BE63;cursor:pointer}
.rv-cm .lbl.gen{font-size:11px;color:#2D6B50;margin:2px 0 6px;letter-spacing:.01em}
.rv-cm .lbl.gen b{font-weight:600}
#ed-masthead mark.cm{background:rgba(245,217,106,.30);color:inherit;border-bottom:2px solid #F5D96A;cursor:pointer;border-radius:1px}
#ed-masthead mark.cm.draft{background:rgba(126,212,168,.34);border-bottom-color:#7ED4A8}
#ed-masthead mark.cm.cm-hit,#ed-masthead mark.cm.cm-hover{background:rgba(245,217,106,.62)}
#editor mark.cm.draft{background:#E3F0E8;border-bottom-color:#2D6B50}
#editor mark.cm.cm-hit,#editor mark.cm.cm-hover{background:#F5D96A}
#editor mark.lint{background:#FBEFC2;color:inherit;border-bottom:2px solid #E8C86A;cursor:pointer}
#editor mark.lint.cm-hover{background:#F5D96A}
.rv-lint{border-left:3px solid #E8C86A}.rv-lint.error{border-left-color:#B4553C}.rv-lint.info{border-left-color:#8a9790}
.rv-lint .av.lint{background:#9A7B2E}.rv-lint .t{margin:.3rem 0 0;line-height:1.45}.rv-lint .t ins{color:#2557A7;text-decoration:none;font-weight:600}
.rv-lint .m{font-size:.72rem;color:#6b7a70;margin-top:.3rem}
#rv-lines .ln.lint{stroke:#E8C86A}#rv-lines .dt.lint{fill:#E8C86A}
`; document.head.appendChild(css);
})();

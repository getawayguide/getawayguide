"""Dictation in the editor (Kevin, 2026-10-24; better dictation 2026-11-21: "look into ways to improve the voice
dictation too"). A real headless Chrome with a FAKE microphone that plays a spoken clip (Windows' own text-to-speech),
the editor served by a SPARE photo server on its own port (the live :5003 / :5002 / :5009 are never touched or
restarted), the article handed to window.loadFile as text through a stub handle (nothing on disk is written).

  D1  Dictate as before: Ctrl+Alt+D, talk, Ctrl+Alt+D -> ONE new paragraph after the caret's paragraph, the place
      names right (Kairouan from the Tunisia drafts' vocabulary), the green flash, the label back to "Dictate",
      one Ctrl+Z takes it all away; the button's own click does the same; a level meter moves while it records
  D2  Esc while recording: nothing is sent, nothing changes
  D3  spoken commands: "new paragraph" makes two paragraphs, "scratch that" drops the sentence before it; one undo step
  D4  a long dictation goes in pieces WHILE he talks (the pieces reach the server before he stops) and comes out as
      one paragraph with every name
  D5  Ctrl+Alt+Shift+D puts the text at the caret, inside the paragraph, no new paragraph
  D6  a voice memo (.m4a, AAC) through Shift+click's file chooser: paragraphs at the long pause, the names right
  D7  the comment box's route (window.__dictation.record) still hands the text to its caller
  D8  the microphone failing: blocked / missing / busy each say so; a silent mic says it heard nothing
  D9  the server route: ?warm=1, a non-WAV body (m4a) decodes, ?prev= is accepted, the vocabulary prompt is clean and
      inside Whisper's budget (no numbered pins, "Google Maps", or the start cut off)
  The live preview (2026-11-30, Kevin: "live preview from Chrome, then Whisper polish"). A fake-mic Chrome cannot reach
  Google's recognizer, so these put a FAKE webkitSpeechRecognition in the page that sends interim/final results on a
  timer, with the names deliberately wrong ("carry on" for Kairouan), so the landed text proves it is Whisper's.
  (D1-D8 run with the real recognizer, which fails in a headless Chrome: they are the "error = old behavior" case too.)
  D10 the gray shows under the caret's paragraph while he talks, the paragraph below moves down to make room, the
      article's DOM / undo stack / dirty flag do not change; a save while it shows writes exactly what a save before
      wrote; at the end Whisper's text lands, the preview is gone, one Ctrl+Z restores the article with no preview
  D11 a long dictation: Whisper's pieces replace the gray they cover while he still talks (aligned word by word)
  D12 the status line's toggle turns it off mid-recording (and remembers it); off from the start = no recognizer at all
  D13 the recognizer failing (network) or missing: a quiet "live preview unavailable", no toast, the text lands as before
  D14 Ctrl+Alt+Shift+D: the preview is a card at the caret (no room made in the page), the text lands at the caret
  D15 a voice memo never starts the recognizer
  D16 the comment box: the gray line under the box, never in the textarea; Whisper's text only goes in

    python tools/test_dictation.py            (needs nothing running; starts and stops its own server on :5031)
    python tools/test_dictation.py server     (D9 only: no browser)
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.request

import numpy as np
import soundfile as sf
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "tools"))
PORT = int(os.environ.get("DICTATION_TEST_PORT", "5031"))
SPARE = "http://127.0.0.1:%d" % PORT
OUT = ROOT / ".tmp" / "qa" / "dictation"
CLIPS = OUT / "clips"
CLIPS.mkdir(parents=True, exist_ok=True)
REL = "Drafts/Upcoming/tunisia/sousse.html"          # read only: the vocabulary comes from it and the other Tunisia drafts
PAGE = ROOT / REL
TEXT = PAGE.read_text(encoding="utf-8", newline="")

checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


# ---------------------------------------------------------------- clips (Windows text-to-speech, made once)
SAY = {
    "short": "We took the louage from Sousse to Kairouan this morning, and the Great Mosque was by far the highlight of the day.",
    "cmd": "We reached Kairouan before lunch. New paragraph. The medina was quiet in the afternoon. The bus was late. Scratch that. The louage was late.",
    "l1": "We took the louage from Sousse to Kairouan this morning, and the Great Mosque was by far the highlight of the day.",
    "l2": "From Djerba we drove south to Tataouine, where the old granaries were used in Star Wars.",
    "l3": "The train from Sousse to Tunis takes about two hours, and the first class seats are only a few dinars more.",
    "l4": "Sidi Bou Said is only twenty minutes from Tunis on the TGM train, and the blue doors are worth the stop.",
}


def make_clips():
    need = [k for k in SAY if not (CLIPS / (k + ".raw.wav")).is_file()]
    if need:
        ps = ["Add-Type -AssemblyName System.Speech",
              "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)"]
        for k in need:
            ps += ["$s = New-Object System.Speech.Synthesis.SpeechSynthesizer", "$s.SelectVoice('Microsoft David Desktop')",
                   "$s.SetOutputToWaveFile('%s', $f)" % str(CLIPS / (k + ".raw.wav")), "$s.Speak('%s')" % SAY[k].replace("'", "''"), "$s.Dispose()"]
        subprocess.run(["powershell", "-NoProfile", "-Command", "; ".join(ps)], check=True, capture_output=True, timeout=180)
    raw = {k: sf.read(CLIPS / (k + ".raw.wav"), dtype="float32")[0] for k in SAY}
    z = lambda s: np.zeros(int(16000 * s), dtype="float32")
    # the fake mic plays a 48 kHz file best; a quiet half second before the speech and room after it
    def write(name, parts):
        a = np.concatenate(parts)
        n48 = int(len(a) * 3)
        a48 = np.interp(np.linspace(0, len(a) - 1, n48), np.arange(len(a)), a).astype("float32")
        sf.write(CLIPS / (name + ".wav"), a48, 48000, subtype="PCM_16")
        return len(a) / 16000.0
    dur = {}
    dur["short"] = write("short", [z(2.0), raw["short"], z(1.0)])
    dur["cmd"] = write("cmd", [z(2.0), raw["cmd"], z(1.0)])
    dur["long"] = write("long", [z(2.0), raw["l1"], z(1.2), raw["l2"], z(1.2), raw["l3"], z(1.2), raw["l4"], z(1.0)])
    dur["silent"] = write("silent", [z(6.0)])
    # a voice memo: 30+ words, a 3.5 s pause (a new paragraph), more words; AAC in an .m4a like the iPhone's
    memo = np.concatenate([z(0.5), raw["l1"], z(0.8), raw["l3"], z(3.5), raw["l2"], z(0.8), raw["l4"], z(0.5)])
    import av
    out = CLIPS / "memo.m4a"
    if not out.is_file():
        with av.open(str(out), "w", format="mp4") as c:
            st = c.add_stream("aac", rate=16000)
            st.layout = "mono"
            pcm = (np.clip(memo, -1, 1) * 32767).astype("<i2")
            for i in range(0, len(pcm), 1024):
                fr = av.AudioFrame.from_ndarray(pcm[i:i + 1024].reshape(1, -1), format="s16", layout="mono")
                fr.sample_rate = 16000
                for p in st.encode(fr):
                    c.mux(p)
            for p in st.encode(None):
                c.mux(p)
    dur["memo"] = len(memo) / 16000.0
    return dur


# ---------------------------------------------------------------- the spare server
def start_server():
    env = dict(os.environ, PHOTO_EDITOR_PORT=str(PORT), PHOTO_EDITOR_NO_WORKER="1", PYTHONIOENCODING="utf-8")
    log = open(OUT / "server.log", "w", encoding="utf-8")
    p = subprocess.Popen([sys.executable, "-u", str(ROOT / "tools" / "photo_editor.py")], cwd=str(ROOT), env=env,
                         stdout=log, stderr=subprocess.STDOUT, creationflags=0x08000000 if sys.platform == "win32" else 0)
    for _ in range(120):
        try:
            urllib.request.urlopen(SPARE + "/browser", timeout=2).read(64)
            return p
        except Exception:
            time.sleep(0.5)
    p.kill()
    raise SystemExit("the spare photo server did not start (see .tmp/qa/dictation/server.log)")


def post(path, body, ctype="audio/wav"):
    req = urllib.request.Request(SPARE + path, data=body, method="POST", headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")


# ---------------------------------------------------------------- the browser
OPEN = """async ([text, name]) => { folderHandle = null; window.__disk = text; window.__writes = 0;
  const bytes = new TextEncoder().encode(text);
  const h = { kind: 'file', name, getFile: async () => new File([bytes], name, { type: 'text/html' }),
    createWritable: async () => ({ write: async d => { window.__disk = d; window.__writes++; }, close: async () => {} }) };
  return await window.loadFile(h); }"""
CARET_END_OF_P = """(i) => { const ed = document.getElementById('editor'); const ps = [...ed.querySelectorAll('p')].filter(p => p.textContent.trim().length > 40);
  const p = ps[i]; p.scrollIntoView({ block: 'center' }); const r = document.createRange(); r.selectNodeContents(p); r.collapse(false);
  ed.focus(); const s = getSelection(); s.removeAllRanges(); s.addRange(r); return p.textContent.slice(0, 60); }"""
CARET_MID_OF_P = """(i) => { const ed = document.getElementById('editor'); const ps = [...ed.querySelectorAll('p')].filter(p => p.textContent.trim().length > 40);
  const p = ps[i]; const w = document.createTreeWalker(p, NodeFilter.SHOW_TEXT); let t = w.nextNode(); while (t && t.nodeValue.trim().length < 20) t = w.nextNode();
  const k = t.nodeValue.indexOf(' ', 12); const r = document.createRange(); r.setStart(t, k + 1); r.collapse(true);
  ed.focus(); const s = getSelection(); s.removeAllRanges(); s.addRange(r); return [p.textContent, k]; }"""
PCOUNT = "() => document.querySelectorAll('#editor p, #editor li').length"
EDHTML = "() => document.getElementById('editor').innerHTML"


def browser(pw, wav, allow=True):
    args = ["--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required"]
    if wav:
        args.append("--use-file-for-fake-audio-capture=%s%%noloop" % str(wav).replace("\\", "/"))
    if allow:
        args.append("--use-fake-ui-for-media-stream")
    return pw.chromium.launch(args=args)


def new_page(b, transcribe_log):
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_init_script("try { localStorage.setItem('editorAutosave', 'off'); localStorage.removeItem('dict-settings'); } catch (e) {}")
    try:
        ctx.grant_permissions(["microphone"], origin=SPARE)
    except Exception:
        pass
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
    pg.on("dialog", lambda d: d.dismiss())

    def handler(route):
        req = route.request
        u = req.url
        if req.method == "OPTIONS":
            return route.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Access-Control-Allow-Methods": "*"})
        if "/api/transcribe" in u:
            transcribe_log.append({"t": time.time(), "url": u, "bytes": len(req.post_data_buffer or b"")})
            return route.continue_(url=u.replace("http://127.0.0.1:5003", SPARE))
        if req.resource_type == "image":
            return route.fulfill(status=200, body=b"", headers={"Content-Type": "image/png", "Access-Control-Allow-Origin": "*"})
        if "/comments/" in u and req.method == "GET":
            return route.fulfill(status=200, body='{"threads": []}', headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"})
        if "/review/for" in u and req.method == "GET":
            r = {"changes": [], "comments": {"threads": []}, "comments_key": "dict__page", "decided": [], "decisions": {}, "slug": None}
            return route.fulfill(status=200, body=json.dumps(r), headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"})
        if req.method == "POST":
            return route.fulfill(status=200, body='{"ok":true,"queued":[],"threads":[],"decisions":{},"kept":[],"warn":[],"why":[]}',
                                 headers={"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"})
        return route.continue_(url=u.replace("http://127.0.0.1:5003", SPARE))
    pg.route(re.compile(r"^http://127\.0\.0\.1:5003/.*"), handler)
    # "commit", then the editor's own globals: a domcontentloaded wait now and then never returned (11-21, a busy box)
    pg.goto(SPARE + "/browser", wait_until="commit", timeout=120000)
    pg.wait_for_function("() => typeof window.loadFile === 'function' && !!window.__dictation && !!document.getElementById('editor')", timeout=120000)
    pg.wait_for_timeout(1200)
    pg.evaluate("r => { window.articleRelPath = async () => r; try { window.review.state.relOverride = r; } catch (e) {} }", REL)
    pg.evaluate(OPEN, [TEXT, "sousse.html"])
    pg.wait_for_timeout(3000)
    pg.evaluate("() => { try { _spellWalkToken++; } catch (e) {} }")
    pg.evaluate("r => { window.articleRelPath = async () => r; }", REL)
    # every toast the editor shows, for the D8 checks
    pg.evaluate("() => { window.__toasts = []; const t = window.toast; window.toast = (m, ms) => { window.__toasts.push(m); return t && t(m, ms); }; }")
    return ctx, pg, errs


def wait_idle(pg, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = pg.evaluate("() => [document.getElementById('tb-dictate').dataset.state || '', document.querySelector('#tb-dictate span').textContent]")
        if st[0] == "idle" and st[1] == "Dictate":
            return time.time() - t0
        pg.wait_for_timeout(200)
    return None


def has(text, *names):
    t = text.lower()
    return all(n.lower() in t for n in names)


# ---------------------------------------------------------------- the live preview's fake recognizer
# window.__srScript = [{at: ms, res: [[text, final], ...]}, ...] (each step is the whole result list at that moment), or
# {error: 'network', at: ms}. Every instance is counted (window.__srMade) and its stop/abort logged (window.__srLog).
FAKE_SR = """() => {
  window.__srMade = 0; window.__srLog = [];
  window.webkitSpeechRecognition = window.SpeechRecognition = function () {
    const me = this; window.__srMade++; me.timers = [];
    me.start = () => {
      window.__srLog.push('start');
      const sc = window.__srScript || [];
      if (sc.error) { me.timers.push(setTimeout(() => { me.onerror && me.onerror({ error: sc.error }); me.onend && me.onend(); }, sc.at || 300)); return; }
      sc.forEach(st => me.timers.push(setTimeout(() => {
        const res = st.res.map(([t, f]) => Object.assign([{ transcript: t, confidence: 0.9 }], { isFinal: !!f }));
        me.onresult && me.onresult({ resultIndex: 0, results: res });
      }, st.at)));
    };
    me.stop = () => { window.__srLog.push('stop'); setTimeout(() => { me.timers.forEach(clearTimeout); me.onend && me.onend(); }, 60); };
    me.abort = () => { window.__srLog.push('abort'); me.timers.forEach(clearTimeout); setTimeout(() => me.onend && me.onend(), 10); };
  };
}"""
# what Chrome "hears" (the names wrong on purpose) and when, seconds into the clip
CHROME = {
    "l1": "we took the lou edge from sues to carry on this morning and the great mosque was by far the highlight of the day",
    "l2": "from jerba we drove south to tattooing where the old granaries were used in star wars",
    "l3": "the train from sues to tunis takes about two hours and the first class seats are only a few dinars more",
    "l4": "sea the boo side is only twenty minutes from tunis on the tgm train and the blue doors are worth the stop",
}
WRONG = ("lou edge", "carry on", "tattooing", "jerba")   # whole words: the article itself says "Djerba"


def sr_script(spans):
    """spans: [(start_s, end_s, text)] -> the fake's steps: words come in over each span, final 0.4 s after it ends"""
    steps, done = [], []
    for a, b, text in spans:
        w = text.split()
        t = a + 0.5
        while t < b:
            n = max(1, int(len(w) * (t - a) / (b - a)))
            steps.append({"at": int(t * 1000), "res": [[x, 1] for x in done] + [[" ".join(w[:n]), 0]]})
            t += 0.5
        done.append(text)
        steps.append({"at": int((b + 0.4) * 1000), "res": [[x, 1] for x in done]})
    return steps


def raw_len(k):
    return sf.info(str(CLIPS / (k + ".raw.wav"))).duration


PV_STATE = """() => { const o = document.getElementById('dict-pv'), c = document.getElementById('dict-pv-css');
  return { shown: !!o && o.style.visibility !== 'hidden', cls: o ? o.className : null, ok: o ? o.firstChild.textContent : '', gr: o ? o.lastChild.textContent : '',
    css: c ? c.textContent : null, top: o ? o.getBoundingClientRect().top : null, api: window.__dictation.preview(),
    bar: (document.querySelector('#dict-live .dl-pv') || {}).textContent || null, note: (document.querySelector('#dict-live .dl-note') || {}).textContent || '' }; }"""
# the top (in the scrolled page) of the block after the long paragraph i, the one dictation goes under
NEXT_TOP = """(i) => { const ed = document.getElementById('editor'); const ps = [...ed.querySelectorAll('p')].filter(p => p.textContent.trim().length > 40);
  const n = ps[i].nextElementSibling, sc = document.querySelector('.editor-scroll'); return n ? n.getBoundingClientRect().top + (sc ? sc.scrollTop : 0) : null; }"""
CARET_P = """() => { const sel = getSelection(); const p = sel.anchorNode && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement).closest('p, li');
  return { text: p ? p.textContent : null, cls: p ? p.className : null, prev: p && p.previousElementSibling ? p.previousElementSibling.textContent.slice(0, 50) : null }; }"""
NO_PV = "() => !document.getElementById('dict-pv') && !document.getElementById('dict-pv-css')"


def first_diff(a, b):
    i = next((j for j in range(min(len(a), len(b))) if a[j] != b[j]), min(len(a), len(b)))
    return [i, a[max(0, i - 80):i + 80], b[max(0, i - 80):i + 80]]


def clean(t):
    t = (t or "").lower()
    return not any(re.search(r"\b" + w + r"\b", t) for w in WRONG)


def run(only=None):
    want = lambda tag: not only or only == "all" or tag in only.split(",")
    dur = make_clips()
    srv = start_server()
    try:
        with sync_playwright() as pw:
          if only != "server":
              # ------------------------------------------------ D1: the old behavior, by key and by click
              if want("D1"):
                log = []
                b = browser(pw, CLIPS / "short.wav")
                ctx, pg, errs = new_page(b, log)
                pg.evaluate(CARET_END_OF_P, 1)
                n0 = pg.evaluate(PCOUNT)
                before = pg.evaluate(EDHTML)
                host = pg.evaluate("() => { const n = getSelection().anchorNode; return (n.nodeType === 1 ? n : n.parentElement).closest('p').textContent.slice(0, 50); }")
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(1500)
                st = pg.evaluate("() => [document.getElementById('tb-dictate').dataset.state, document.querySelector('#tb-dictate span').textContent]")
                ok("D1 recording: the button is red and counts", st[0] == "rec" and st[1].startswith("Stop 0:"), st)
                lv = []
                for _ in range(8):
                    pg.wait_for_timeout(300)
                    lv.append(pg.evaluate("() => { const m = document.querySelector('#tb-dictate .dict-lvl'); return m ? m.style.transform : null; }"))
                ok("D1 a level meter moves while it records", any(x and x != "scaleX(0)" and x != "scaleX(0.000)" for x in lv), lv)
                pg.wait_for_timeout(int((dur["short"] - 2.5) * 1000) + 400)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(300)
                flash_seen = False
                t_wait = wait_idle(pg)
                res = pg.evaluate("""() => { const sel = getSelection(); const p = sel.anchorNode && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement).closest('p');
                  return { text: p ? p.textContent : null, cls: p ? p.className : null, prev: p && p.previousElementSibling ? p.previousElementSibling.textContent.slice(0, 50) : null }; }""")
                n1 = pg.evaluate(PCOUNT)
                ok("D1 one new paragraph after the caret's paragraph", n1 == n0 + 1 and res["prev"] == host, [n0, n1, res])
                ok("D1 the words and the names right (Kairouan, Great Mosque)", res["text"] and has(res["text"], "took the", "Kairouan", "Great Mosque", "highlight"), res["text"])
                ok("D1 the green flash", "dictated" in (res["cls"] or ""), res["cls"])
                ok("D1 one request, the whole recording (a short dictation is not cut in pieces)",
                   len([x for x in log if "warm=1" not in x["url"]]) == 1, log)
                ok("D1 the label is back to Dictate", pg.evaluate("() => document.querySelector('#tb-dictate span').textContent") == "Dictate")
                pg.wait_for_timeout(4300)
                ok("D1 the flash goes and leaves no class attribute", pg.evaluate("() => !document.querySelector('#editor [class=\"\"]') && !document.querySelector('#editor .dictated')"))
                pg.keyboard.press("Control+z")
                pg.wait_for_timeout(500)
                ok("D1 one Ctrl+Z takes it all away", pg.evaluate(EDHTML) == before and pg.evaluate(PCOUNT) == n0, pg.evaluate(PCOUNT))
                ok("D1 no page errors", not errs, errs)
                ctx.close(); b.close()

                # the button's own click (and a second click to stop), the same clip
                log = []
                b = browser(pw, CLIPS / "short.wav")
                ctx, pg, errs = new_page(b, log)
                pg.evaluate(CARET_END_OF_P, 2)
                n0 = pg.evaluate(PCOUNT)
                pg.click("#tb-dictate")
                pg.wait_for_timeout(int(dur["short"] * 1000) + 300)
                pg.click("#tb-dictate")
                wait_idle(pg)
                ok("D1 click / click: a new paragraph with the text", pg.evaluate(PCOUNT) == n0 + 1 and
                   has(pg.evaluate("() => getSelection().anchorNode.textContent || ''"), "Kairouan"), pg.evaluate("() => getSelection().anchorNode.textContent"))
                ctx.close(); b.close()

              # ------------------------------------------------ D2: Esc cancels
              if want("D2"):
                log = []
                b = browser(pw, CLIPS / "short.wav")
                ctx, pg, errs = new_page(b, log)
                pg.evaluate(CARET_END_OF_P, 1)
                before = pg.evaluate(EDHTML)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(2500)
                pg.keyboard.press("Escape")
                pg.wait_for_timeout(2500)
                ok("D2 Esc: nothing sent, nothing changed, the button idle",
                   not [x for x in log if "warm=1" not in x["url"]] and pg.evaluate(EDHTML) == before and
                   pg.evaluate("() => document.querySelector('#tb-dictate span').textContent") == "Dictate" and
                   not pg.evaluate("() => document.querySelector('#tb-dictate .dict-lvl')"), log)
                ctx.close(); b.close()

              # ------------------------------------------------ D3: spoken commands
              if want("D3"):
                log = []
                b = browser(pw, CLIPS / "cmd.wav")
                ctx, pg, errs = new_page(b, log)
                pg.evaluate(CARET_END_OF_P, 1)
                n0 = pg.evaluate(PCOUNT)
                before = pg.evaluate(EDHTML)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(int(dur["cmd"] * 1000) + 300)
                pg.keyboard.press("Control+Alt+d")
                wait_idle(pg)
                got = pg.evaluate("""() => { const sel = getSelection(); const p = (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement).closest('p');
                  return [p.previousElementSibling.textContent, p.textContent]; }""")
                ok("D3 'new paragraph' makes two paragraphs", pg.evaluate(PCOUNT) == n0 + 2 and has(got[0], "Kairouan", "lunch") and has(got[1], "medina"), got)
                ok("D3 'scratch that' drops the sentence before it", "bus" not in got[1].lower() and got[1].lower().count("was late") == 1
                   and "scratch" not in " ".join(got).lower() and "paragraph" not in " ".join(got).lower(), got)
                pg.keyboard.press("Control+z")
                pg.wait_for_timeout(500)
                ok("D3 one Ctrl+Z takes both away", pg.evaluate(EDHTML) == before)
                ctx.close(); b.close()

              # ------------------------------------------------ D4: a long dictation in pieces while he talks
              if want("D4"):
                log = []
                b = browser(pw, CLIPS / "long.wav")
                ctx, pg, errs = new_page(b, log)
                pg.evaluate(CARET_END_OF_P, 1)
                n0 = pg.evaluate(PCOUNT)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(int(dur["long"] * 1000) + 300)
                t_stop = time.time()
                sent_before = len([x for x in log if "warm=1" not in x["url"]])
                pg.keyboard.press("Control+Alt+d")
                waited = wait_idle(pg)
                text = pg.evaluate("() => getSelection().anchorNode.textContent || ''")
                ok("D4 pieces went to the server while it was still recording", sent_before >= 1, log)
                ok("D4 one paragraph with every name", pg.evaluate(PCOUNT) == n0 + 1 and has(text, "took the", "Kairouan", "Djerba", "Tataouine", "Tunis", "TGM"), text)
                print("    D4: %.1f s of speech, %d piece(s) sent before stop, %.1f s from stop to text" % (dur["long"], sent_before, waited or -1))
                ok("D4 no page errors", not errs, errs)
                ctx.close(); b.close()
                # the same clip with {"live": false}: the old way, one request after stop (for the report)
                log2 = []
                b = browser(pw, CLIPS / "long.wav")
                ctx, pg, errs = new_page(b, log2)
                pg.evaluate("() => { window.__dictation.settings.live = false; }")
                pg.evaluate(CARET_END_OF_P, 1)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(int(dur["long"] * 1000) + 300)
                pg.keyboard.press("Control+Alt+d")
                waited_old = wait_idle(pg)
                text_old = pg.evaluate("() => getSelection().anchorNode.textContent || ''")
                ok("D4 with live off: one request after stop, the same names", len([x for x in log2 if "warm=1" not in x["url"]]) == 1 and has(text_old, "Kairouan", "Tunis"), [log2, text_old])
                print("    D4: whole recording after stop: %.1f s from stop to text (pieces: %.1f s)" % (waited_old or -1, waited or -1))
                ctx.close(); b.close()

              # ------------------------------------------------ D5: at the caret
              if want("D5"):
                log = []
                b = browser(pw, CLIPS / "short.wav")
                ctx, pg, errs = new_page(b, log)
                orig, k = pg.evaluate(CARET_MID_OF_P, 1)
                n0 = pg.evaluate(PCOUNT)
                pg.keyboard.press("Control+Alt+Shift+d")
                pg.wait_for_timeout(int(dur["short"] * 1000) + 300)
                pg.keyboard.press("Control+Alt+d")
                wait_idle(pg)
                now = pg.evaluate("""() => { const sel = getSelection(); return (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement).closest('p').textContent; }""")
                ok("D5 at the caret: inside the same paragraph, no new one", pg.evaluate(PCOUNT) == n0 and has(now, "Kairouan") and now != orig
                   and now.startswith(orig[:12]), [now[:200], orig[:80]])
                ok("D5 mid-sentence the first word goes lower case, no closing period before lower-case text, spaces right", " we took the" in now and "  " not in now and "the day." not in now, now[:300])
                ctx.close(); b.close()

              # ------------------------------------------------ D6: a voice memo through Shift+click
              if want("D6"):
                log = []
                b = browser(pw, None)
                ctx, pg, errs = new_page(b, log)
                pg.evaluate(CARET_END_OF_P, 1)
                n0 = pg.evaluate(PCOUNT)
                before = pg.evaluate(EDHTML)
                with pg.expect_file_chooser() as fc:
                    pg.click("#tb-dictate", modifiers=["Shift"])
                fc.value.set_files(str(CLIPS / "memo.m4a"))
                labels = []
                t0 = time.time()
                while time.time() - t0 < 180:
                    lb = pg.evaluate("() => document.querySelector('#tb-dictate span').textContent")
                    if lb not in labels:
                        labels.append(lb)
                    if lb == "Dictate" and len(labels) > 1:
                        break
                    pg.wait_for_timeout(150)
                got = pg.evaluate("""() => [...document.querySelectorAll('#editor p.dictated')].map(p => p.textContent)""")
                ok("D6 the memo shows its progress", any(re.match(r"Transcribing \d+/\d+", x) for x in labels), labels)
                ok("D6 paragraphs at the long pause, the names right", len(got) == 2 and has(got[0], "Kairouan", "Tunis") and has(got[1], "Djerba", "Tataouine", "Tunis")
                   and pg.evaluate(PCOUNT) == n0 + 2, got)
                pg.keyboard.press("Control+z")
                pg.wait_for_timeout(500)
                ok("D6 one Ctrl+Z takes the memo away", pg.evaluate(EDHTML) == before)
                ok("D6 no page errors", not errs, errs)
                ctx.close(); b.close()

              # ------------------------------------------------ D7: the comment box's route
              if want("D7"):
                log = []
                b = browser(pw, CLIPS / "short.wav")
                ctx, pg, errs = new_page(b, log)
                n0 = pg.evaluate(PCOUNT)
                pg.evaluate(FAKE_SR)
                pg.evaluate("() => { window.__got = null; window.__st = []; window.__dictation.record(t => { window.__got = t; }, (s, t) => window.__st.push(s)); }")
                pg.wait_for_timeout(int(dur["short"] * 1000) + 300)
                pg.evaluate("() => window.__dictation.record()")
                for _ in range(200):
                    if pg.evaluate("() => window.__got !== null"):
                        break
                    pg.wait_for_timeout(200)
                got = pg.evaluate("() => [window.__got, window.__st, document.querySelector('#tb-dictate span').textContent]")
                ok("D7 the caller gets the text; the article and the toolbar button are left alone",
                   got[0] and has(got[0], "Kairouan") and pg.evaluate(PCOUNT) == n0 and "rec" in got[1] and got[1][-1] == "idle" and got[2] == "Dictate", got)
                ok("D7 a caller with no preview box: no recognizer, no gray (2026-11-30)",
                   pg.evaluate("window.__srMade") == 0 and pg.evaluate("() => !document.getElementById('dict-pv')"), pg.evaluate("window.__srMade"))
                ctx.close(); b.close()

              # ------------------------------------------------ D8: the mic failing
              if want("D8"):
                for name, msg in (("NotAllowedError", "blocked"), ("NotFoundError", "No microphone"), ("NotReadableError", "would not start")):
                    b = browser(pw, None)
                    ctx, pg, errs = new_page(b, [])
                    pg.evaluate("n => { navigator.mediaDevices.getUserMedia = async () => { const e = new Error('x'); e.name = n; throw e; }; }", name)
                    pg.keyboard.press("Control+Alt+d")
                    pg.wait_for_timeout(600)
                    t = pg.evaluate("() => window.__toasts.join(' | ')")
                    ok("D8 %s says so (%s)" % (name, msg), msg in t and pg.evaluate("() => document.querySelector('#tb-dictate span').textContent") == "Dictate", t)
                    ctx.close(); b.close()
                b = browser(pw, CLIPS / "silent.wav")
                ctx, pg, errs = new_page(b, [])
                pg.evaluate(CARET_END_OF_P, 1)
                before = pg.evaluate(EDHTML)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(5200)
                pg.keyboard.press("Control+Alt+d")
                wait_idle(pg)
                t = pg.evaluate("() => window.__toasts.join(' | ')")
                ok("D8 a silent mic: a hint while recording and 'heard nothing' after, nothing added",
                   "hears nothing" in t and "heard nothing" in t and pg.evaluate(EDHTML) == before, t)
                ctx.close(); b.close()

              # ================================================ the live preview (2026-11-30)
              sl = raw_len("short")
              short_script = sr_script([(2.0, 2.0 + sl, CHROME["l1"])])

              def pv_page(clip, script):
                  log = []
                  b = browser(pw, CLIPS / (clip + ".wav")) if clip else browser(pw, None)
                  ctx, pg, errs = new_page(b, log)
                  pg.evaluate(FAKE_SR)
                  pg.evaluate("s => { window.__srScript = s; }", script)
                  return log, b, ctx, pg, errs
              asks = lambda log: len([x for x in log if "warm=1" not in x["url"]])

              # ------------------------------------------------ D10: shows, never in the article, replaced, one undo
              if want("D10"):
                log, b, ctx, pg, errs = pv_page("short", short_script)
                host = pg.evaluate(CARET_END_OF_P, 1)
                n0 = pg.evaluate(PCOUNT)
                before = pg.evaluate(EDHTML)
                pg.evaluate("async () => { await saveFile({ force: true }); }")
                disk0, w0 = pg.evaluate("[window.__disk, window.__writes]")
                hist0 = pg.evaluate("() => JSON.stringify(window.__History.depth())")
                nxt0 = pg.evaluate(NEXT_TOP, 1)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(int((2.0 + sl * 0.6) * 1000))
                s = pg.evaluate(PV_STATE)
                nxt1 = pg.evaluate(NEXT_TOP, 1)
                ok("D10 the gray shows while he talks (Chrome's interim words)", s["shown"] and "we took the" in s["gr"] and not s["ok"] and s["cls"] == "" and s["api"]["on"], s)
                ok("D10 room is made under the caret's paragraph: the block below moves down, the gray sits above it",
                   s["css"] and "::after" in s["css"] and nxt1 > nxt0 + 10 and s["top"] is not None and s["top"] < nxt1 - (pg.evaluate("() => document.querySelector('.editor-scroll').scrollTop")), [nxt0, nxt1, s])
                ok("D10 the article is untouched while it shows: the same DOM, no undo step, not dirty",
                   pg.evaluate(EDHTML) == before and pg.evaluate("() => JSON.stringify(window.__History.depth())") == hist0 and not pg.evaluate("isDirty"),
                   [pg.evaluate("() => JSON.stringify(window.__History.depth())"), hist0, pg.evaluate("isDirty")])
                pg.evaluate("async () => { await saveFile({ force: true }); }")
                disk1, w1 = pg.evaluate("[window.__disk, window.__writes]")
                ok("D10 a save while the gray shows writes exactly what a save before it wrote", w1 > w0 and disk1 == disk0 and clean(disk1) and "dict-pv" not in disk1,
                   [w0, w1, len(disk0), len(disk1), first_diff(disk0, disk1)])
                ok("D10 the status line shows the toggle, on", s["bar"] == "Live preview on" and not s["note"], s)
                pg.wait_for_timeout(int((sl * 0.4 + 1.0) * 1000) + 300)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(400)
                s_busy = pg.evaluate(PV_STATE)
                ok("D10 the gray stays while Whisper works (Chrome stopped listening)", s_busy["shown"] and "highlight" in s_busy["gr"] and "stop" in pg.evaluate("window.__srLog"), [s_busy, pg.evaluate("window.__srLog")])
                wait_idle(pg)
                res = pg.evaluate(CARET_P)
                ok("D10 Whisper's text lands (Kairouan, none of Chrome's words) and the gray is gone",
                   has(res["text"] or "", "Kairouan", "Great Mosque") and clean(res["text"]) and pg.evaluate(NO_PV) and not pg.evaluate("() => window.__dictation.preview().on"), res)
                ok("D10 as before: one new paragraph after the caret's, the green flash, one request",
                   pg.evaluate(PCOUNT) == n0 + 1 and res["prev"] == host[:50] and "dictated" in (res["cls"] or "") and asks(log) == 1, [res, asks(log), host[:50]])
                ok("D10 one recognizer, stopped at the end", pg.evaluate("window.__srMade") == 1, pg.evaluate("[window.__srMade, window.__srLog]"))
                pg.wait_for_timeout(4300)
                pg.keyboard.press("Control+z")
                pg.wait_for_timeout(500)
                ok("D10 one Ctrl+Z restores the article exactly, and no preview comes back", pg.evaluate(EDHTML) == before and pg.evaluate(PCOUNT) == n0 and pg.evaluate(NO_PV))
                pg.evaluate("() => window.__History.apply(1)")
                pg.wait_for_timeout(300)
                pg.evaluate("async () => { await saveFile(); }")
                disk2 = pg.evaluate("window.__disk")
                ok("D10 the save after it: Whisper's text, nothing of the preview", "Kairouan" in disk2 and clean(disk2) and "dict-pv" not in disk2 and disk2 != disk0,
                   ["Kairouan" in disk2, clean(disk2), "dict-pv" in disk2, first_diff(disk0, disk2)])
                ok("D10 no page errors", not errs, errs)
                ctx.close(); b.close()

              # ------------------------------------------------ D11: Whisper's pieces replace the gray as they come
              if want("D11"):
                L = {k: raw_len(k) for k in ("l1", "l2", "l3", "l4")}
                spans, t = [], 2.0
                for k in ("l1", "l2", "l3", "l4"):
                    spans.append((t, t + L[k], CHROME[k])); t += L[k] + 1.2
                log, b, ctx, pg, errs = pv_page("long", sr_script(spans))
                pg.evaluate(CARET_END_OF_P, 1)
                n0 = pg.evaluate(PCOUNT)
                pg.keyboard.press("Control+Alt+d")
                t0 = time.time(); samples = []
                while time.time() - t0 < dur["long"] + 0.3:
                    samples.append(pg.evaluate(PV_STATE)); pg.wait_for_timeout(250)
                pg.keyboard.press("Control+Alt+d")
                wait_idle(pg)
                text = pg.evaluate("() => getSelection().anchorNode.textContent || ''")
                mixed = [x for x in samples if x["api"].get("whisper")]
                ok("D11 a Whisper piece came back while he talked and took the place of its gray", mixed and all(x["ok"] == x["api"]["whisper"] for x in mixed),
                   [len(samples), len(mixed)])
                first = mixed[0] if mixed else {}
                ok("D11 the gray left is only what Whisper has not done yet (its words dropped, Kairouan in ink)",
                   first and has(first["ok"], "Kairouan") and "lou edge" not in first["gr"] and "carry on" not in first["gr"] and first["shown"], first)
                ok("D11 the gray after it still shows the newer words", any(x["gr"] and ("tunis" in x["gr"] or "boo side" in x["gr"]) for x in mixed), [x["gr"][:80] for x in mixed[:6]])
                ok("D11 one paragraph with every name, none of Chrome's words, no preview left",
                   pg.evaluate(PCOUNT) == n0 + 1 and has(text, "Kairouan", "Djerba", "Tataouine", "Tunis") and clean(text) and pg.evaluate(NO_PV), text)
                ok("D11 no page errors", not errs, errs)
                ctx.close(); b.close()

              # ------------------------------------------------ D12: the toggle
              if want("D12"):
                log, b, ctx, pg, errs = pv_page("short", short_script)
                host = pg.evaluate(CARET_END_OF_P, 1)
                n0 = pg.evaluate(PCOUNT)
                before = pg.evaluate(EDHTML)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(int((2.0 + sl * 0.4) * 1000))
                s0 = pg.evaluate(PV_STATE)
                pg.click("#dict-live .dl-pv")
                pg.wait_for_timeout(400)
                s1 = pg.evaluate(PV_STATE)
                stored = pg.evaluate("() => JSON.parse(localStorage.getItem('dict-settings') || '{}')")
                ok("D12 the toggle mid-recording: the gray goes at once, the recognizer is stopped, the article unchanged",
                   s0["shown"] and not s1["shown"] and s1["css"] is None and not s1["api"]["on"] and "abort" in pg.evaluate("window.__srLog") and pg.evaluate(EDHTML) == before, [s0, s1])
                ok("D12 the toggle says off and is remembered", s1["bar"] == "Live preview off" and stored.get("livePreview") is False, [s1["bar"], stored])
                pg.wait_for_timeout(int((sl * 0.6 + 1.0) * 1000) + 300)
                pg.keyboard.press("Control+Alt+d")
                wait_idle(pg)
                res = pg.evaluate(CARET_P)
                ok("D12 the text then lands exactly as before (after the caret's paragraph, one request)",
                   pg.evaluate(PCOUNT) == n0 + 1 and res["prev"] == host[:50] and has(res["text"] or "", "Kairouan") and asks(log) == 1 and pg.evaluate(NO_PV), [res, asks(log)])
                ctx.close(); b.close()
                # off from the start (the setting): no recognizer is ever made
                log, b, ctx, pg, errs = pv_page("short", short_script)
                pg.evaluate("() => { window.__dictation.settings.livePreview = false; }")
                pg.evaluate(CARET_END_OF_P, 1)
                before = pg.evaluate(EDHTML)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(4500)
                s = pg.evaluate(PV_STATE)
                ok("D12 off from the start: no recognizer, no gray, the toggle says off",
                   pg.evaluate("window.__srMade") == 0 and not s["shown"] and s["bar"] == "Live preview off" and not s["note"], [s, pg.evaluate("window.__srMade")])
                pg.keyboard.press("Escape")
                pg.wait_for_timeout(800)
                ok("D12 Esc still cancels: nothing sent, nothing changed, no status line left", pg.evaluate(EDHTML) == before and asks(log) == 0
                   and not pg.evaluate("() => document.getElementById('dict-live')"))
                ctx.close(); b.close()

              # ------------------------------------------------ D13: the recognizer failing or missing
              if want("D13"):
                log, b, ctx, pg, errs = pv_page("short", {"error": "network", "at": 600})
                host = pg.evaluate(CARET_END_OF_P, 1)
                n0 = pg.evaluate(PCOUNT)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(2500)
                s = pg.evaluate(PV_STATE)
                ok("D13 a network error: no gray, a quiet 'live preview unavailable' in the status line, no toast",
                   not s["shown"] and not s["api"]["on"] and s["note"] == "live preview unavailable" and not [t for t in pg.evaluate("window.__toasts") if "preview" in t.lower()], [s, pg.evaluate("window.__toasts")])
                pg.wait_for_timeout(int((sl + 0.5) * 1000))
                pg.keyboard.press("Control+Alt+d")
                wait_idle(pg)
                res = pg.evaluate(CARET_P)
                ok("D13 ... and the text lands exactly as before", pg.evaluate(PCOUNT) == n0 + 1 and res["prev"] == host[:50] and has(res["text"] or "", "Kairouan")
                   and asks(log) == 1 and pg.evaluate("window.__srMade") == 1 and not errs, [res, asks(log), pg.evaluate("window.__srMade"), errs])
                ctx.close(); b.close()
                log, b, ctx, pg, errs = pv_page("short", short_script)
                pg.evaluate("() => { window.webkitSpeechRecognition = undefined; window.SpeechRecognition = undefined; }")
                pg.evaluate(CARET_END_OF_P, 1)
                before = pg.evaluate(EDHTML)
                pg.keyboard.press("Control+Alt+d")
                pg.wait_for_timeout(2000)
                s = pg.evaluate(PV_STATE)
                st = pg.evaluate("() => document.getElementById('tb-dictate').dataset.state")
                ok("D13 no recognizer in this browser: recording as before, the quiet note, no errors",
                   st == "rec" and not s["shown"] and s["note"] == "live preview unavailable" and not errs, [st, s, errs])
                pg.keyboard.press("Escape")
                pg.wait_for_timeout(800)
                ok("D13 ... and Esc cancels as before", pg.evaluate(EDHTML) == before and asks(log) == 0)
                ctx.close(); b.close()

              # ------------------------------------------------ D14: at the caret
              if want("D14"):
                log, b, ctx, pg, errs = pv_page("short", short_script)
                orig, k = pg.evaluate(CARET_MID_OF_P, 1)
                # the card is drawn only inside the scrolling pane (hidden below its fold, by design): bring the caret's
                # paragraph into view. Since the 11-30 Sousse rewrite it sat at y~1230 in the 900 px window (2026-12-01)
                pg.evaluate("""() => { const r = getSelection().getRangeAt(0), e = r.startContainer.parentElement;
                  e.scrollIntoView({ block: 'center' }); }""")
                pg.wait_for_timeout(300)
                n0 = pg.evaluate(PCOUNT)
                before = pg.evaluate(EDHTML)
                pg.keyboard.press("Control+Alt+Shift+d")
                pg.wait_for_timeout(int((2.0 + sl * 0.6) * 1000))
                s = pg.evaluate(PV_STATE)
                caret_bottom = pg.evaluate("() => { const r = getSelection().getRangeAt(0).getClientRects(); return r.length ? r[r.length - 1].bottom : null; }")
                ok("D14 at the caret: a gray card just under the caret, no room made in the page, the article untouched",
                   s["shown"] and s["cls"] == "bubble" and s["css"] is None and "we took the" in s["gr"] and caret_bottom is not None
                   and 0 <= s["top"] - caret_bottom <= 12 and pg.evaluate(EDHTML) == before, [s, caret_bottom])
                pg.wait_for_timeout(int((sl * 0.4 + 1.0) * 1000) + 300)
                pg.keyboard.press("Control+Alt+d")
                wait_idle(pg)
                now = pg.evaluate("""() => { const sel = getSelection(); return (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement).closest('p').textContent; }""")
                ok("D14 the text lands at the caret as before (lower-case 'we took the', same paragraph), Whisper's words, no preview left",
                   pg.evaluate(PCOUNT) == n0 and " we took the" in now and has(now, "Kairouan") and now.startswith(orig[:12]) and clean(now) and pg.evaluate(NO_PV), now[:300])
                pg.keyboard.press("Control+z")
                pg.wait_for_timeout(500)
                ok("D14 one Ctrl+Z takes it away", pg.evaluate(EDHTML) == before)
                ctx.close(); b.close()

              # ------------------------------------------------ D15: a voice memo never starts the recognizer
              if want("D15"):
                log, b, ctx, pg, errs = pv_page(None, short_script)
                pg.evaluate(CARET_END_OF_P, 1)
                n0 = pg.evaluate(PCOUNT)
                with pg.expect_file_chooser() as fc:
                    pg.click("#tb-dictate", modifiers=["Shift"])
                fc.value.set_files(str(CLIPS / "memo.m4a"))
                seen, labels, t0 = False, [], time.time()
                while time.time() - t0 < 180:
                    lb = pg.evaluate("() => document.querySelector('#tb-dictate span').textContent")
                    seen = seen or pg.evaluate("() => !!document.getElementById('dict-pv')")
                    if lb not in labels:
                        labels.append(lb)
                    if lb == "Dictate" and len(labels) > 1:
                        break
                    pg.wait_for_timeout(200)
                got = pg.evaluate("""() => [...document.querySelectorAll('#editor p.dictated')].map(p => p.textContent)""")
                ok("D15 a voice memo: no recognizer, no gray, the memo's two paragraphs as before",
                   pg.evaluate("window.__srMade") == 0 and not seen and len(got) == 2 and pg.evaluate(PCOUNT) == n0 + 2 and has(got[0], "Kairouan"), [pg.evaluate("window.__srMade"), seen, got])
                ctx.close(); b.close()

              # ------------------------------------------------ D16: the comment box
              if want("D16"):
                log, b, ctx, pg, errs = pv_page("short", short_script)
                n0 = pg.evaluate(PCOUNT)
                before = pg.evaluate(EDHTML)
                pg.evaluate(CARET_END_OF_P, 1)
                pg.evaluate("() => window.review.newComment()")
                try:
                    pg.wait_for_selector(".rv-cm.draft [data-a=\"mic\"]", timeout=8000)
                    have_card = True
                except Exception:
                    have_card = False
                ok("D16 a draft comment card with its mic", have_card)
                if have_card:
                    pg.click(".rv-cm.draft [data-a=mic]")   # a real mouse click: it used to miss (the key hint hid on blur and the button moved up)
                    pg.wait_for_timeout(int((2.0 + sl * 0.6) * 1000))
                    mid = pg.evaluate("""() => { const d = document.querySelector('.rv-cm.draft'), p = d && d.querySelector('.dict-pv');
                      return { pv: p ? p.textContent : null, ta: d ? d.querySelector('textarea').value : null, art: !!document.getElementById('dict-pv'), bar: !!document.getElementById('dict-live') }; }""")
                    ok("D16 the gray line under the comment box, the textarea still empty, nothing drawn in the article",
                       mid["pv"] and "we took the" in mid["pv"] and mid["ta"] == "" and not mid["art"] and not mid["bar"], mid)
                    pg.wait_for_timeout(int((sl * 0.4 + 1.0) * 1000) + 300)
                    pg.click(".rv-cm.draft [data-a=mic]")   # a real mouse click: it used to miss (the key hint hid on blur and the button moved up)
                    v = ""
                    for _ in range(300):
                        v = pg.evaluate("() => { const t = document.querySelector('.rv-cm.draft textarea'); return t ? t.value : ''; }")
                        if v:
                            break
                        pg.wait_for_timeout(200)
                    pg.wait_for_timeout(300)
                    end = pg.evaluate("() => ({ pv: !!document.querySelector('.rv-cm .dict-pv'), lbl: document.querySelector('#tb-dictate span').textContent, n: document.querySelectorAll('#editor p, #editor li').length })")
                    ok("D16 Whisper's text goes in the box (Kairouan, none of Chrome's words), the gray line goes, the article and toolbar untouched",
                       has(v, "Kairouan") and clean(v) and not end["pv"] and end["lbl"] == "Dictate" and end["n"] == n0, [v, end])
                ok("D16 no page errors", not errs, errs)
                ctx.close(); b.close()

        # ------------------------------------------------ D9: the server route itself
        if want("D9") or only == "server":
          r = post("/api/transcribe?warm=1", b"")
          ok("D9 ?warm=1 answers ok without audio", r.get("ok") and r.get("warm"), r)
          m4a = (CLIPS / "memo.m4a").read_bytes()
          t0 = time.time()
          r = post("/api/transcribe?rel=" + urllib.request.quote(REL), m4a, "audio/mp4")
          ok("D9 an .m4a body decodes on the server (PyAV) and transcribes", r.get("ok") and has(r.get("text", ""), "Kairouan"), r)
          wav = (CLIPS / "short.raw.wav").read_bytes()
          r = post("/api/transcribe?rel=" + urllib.request.quote(REL) + "&prev=" + urllib.request.quote("We got up early."), wav)
          ok("D9 ?prev= is accepted", r.get("ok") and has(r.get("text", ""), "Kairouan"), r)
          r = post("/api/transcribe", b"not audio at all", "application/octet-stream")
          ok("D9 junk is a 400 with the old message", r.get("ok") is False and "could not be read" in r.get("error", ""), r)
          import importlib.util
          spec = importlib.util.spec_from_file_location("pe_for_prompt", ROOT / "tools" / "photo_editor.py")
          src = (ROOT / "tools" / "photo_editor.py").read_text(encoding="utf-8")
          ok("D9 the prompt builder is in the server", "def _dictation_prompt(rel, budget=200, count_tokens=None)" in src)
          from tokenizers import Tokenizer
          tk = Tokenizer.from_file(str(ROOT / ".tmp/photo_editor/models/faster-whisper-small.en/tokenizer.json"))
          ct = lambda s: len(tk.encode(s).ids)
          ns = {}
          start = src.index("_DICT_JUNK = {")
          end = src.index('@app.route("/api/transcribe"')
          exec(compile("import re, os, threading\nfrom pathlib import Path\nROOT = %r\n" % str(ROOT) + src[start:end], "prompt", "exec"), ns)
          for rel, must in (("north-macedonia/krushevo.html", ["North Macedonia.", "Krushevo", "Bitola", "Ohrid"]),
                            ("Drafts/Upcoming/tunisia/sousse.html", ["Tunisia.", "Sousse", "Kairouan", "Tataouine", "Djerba"]),
                            ("albania/field-notes.html", ["Albania.", "Gjirokastër", "Sarandë"])):
              p = ns["_dictation_prompt"](rel, 200, ct)
              ok("D9 vocabulary for %s: starts with the country, has the towns, fits Whisper's budget, no pins or furniture" % rel,
                 p.startswith(must[0]) and all(m in p for m in must) and ct(p) <= 200 and not re.search(r"(^|, )\d+(,|\.)", p)
                 and "Google Maps" not in p and "Explore More" not in p and "(" not in p, p)
    finally:
        srv.kill()
    n_fail = sum(1 for c in checks if not c[1])
    print("\n%d/%d passed" % (len(checks) - n_fail, len(checks)))
    return n_fail


if __name__ == "__main__":
    sys.exit(1 if run(sys.argv[1] if len(sys.argv) > 1 else None) else 0)

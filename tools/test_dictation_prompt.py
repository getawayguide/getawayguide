"""The dictation prompt of a LATER piece keeps the place names (Fable's stress test 2026-11-23, O6).

A long dictation or a voice memo goes to /api/transcribe in pieces; each piece after the first carries the text before it
(?prev=). The server used to cut the vocabulary from 200 to 150 tokens for those pieces, and with the Tunisia drafts
grown, "Tataouine" fell off the list: test_dictation D6 heard "Tataouan" twice. Now the names keep the same 200-token
list the first piece gets, and the earlier text gets what is left of the 223 tokens Whisper reads (it keeps the END of a
longer prompt), cut from its start.

No server, no model: the prompt code is run straight from tools/photo_editor.py's source (the way test_dictation D9 does)
with the model's own tokenizer.

  P1  a later piece's prompt starts with the country and has every town the first piece's prompt has (Tataouine too)
  P2  it fits Whisper's 223 tokens, counted the way faster-whisper counts it (with the leading space)
  P3  it ends with the text before (its tail), so the piece still continues the sentence
  P4  no text before: the prompt is the first piece's, unchanged; no article: the text before alone, unchanged
  P5  the route builds its prompt with this function (not the old 150-token cut)

    python tools/test_dictation_prompt.py
    PE_SOURCE=<path> python tools/test_dictation_prompt.py     (another copy of the server: the checks fail on the old one)
"""
import os
import pathlib
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "tools"))
SRC = pathlib.Path(os.environ.get("PE_SOURCE") or ROOT / "tools" / "photo_editor.py").read_text(encoding="utf-8")
checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  :: " + str(info)[:700]), flush=True)


from tokenizers import Tokenizer  # noqa: E402
tk = Tokenizer.from_file(str(ROOT / ".tmp/photo_editor/models/faster-whisper-small.en/tokenizer.json"))
ct = lambda s: len(tk.encode(s).ids)
ns = {}
start, end = SRC.index("_DICT_JUNK = {"), SRC.index('@app.route("/api/transcribe"')
exec(compile("import re, os, threading\nfrom pathlib import Path\nROOT = %r\n" % str(ROOT) + SRC[start:end], "prompt", "exec"), ns)
full = ns.get("_dictation_full_prompt")
PREV = ("We left Douz early and the road south ran flat and empty for hours, past the salt pans and a few date "
        "palms, until the ksour started to show on the ridges and the driver pointed out where the films were made")
CASES = [("Drafts/Upcoming/tunisia/sousse.html", "Tunisia.", ["Sousse", "Kairouan", "Tataouine", "Djerba", "Tunis"]),
         ("north-macedonia/krushevo.html", "North Macedonia.", ["Krushevo", "Bitola", "Ohrid"]),
         ("albania/field-notes.html", "Albania.", ["Gjirokastër", "Sarandë"])]
if not full:
    ok("P1-P5 the server has _dictation_full_prompt(rel, prev, count_tokens)", False, "missing")
else:
    for rel, head, towns in CASES:
        first = ns["_dictation_prompt"](rel, 200, ct)
        later = full(rel, PREV[-200:], ct)
        names = [n.strip(" .") for n in first[len(head):].split(",")]
        ok("P1 %s: a later piece starts with the country and keeps every name of the first piece's list (%d)" % (rel, len(names)),
           later.startswith(head) and all(n in later for n in names) and all(t in later for t in towns), later[:400])
        ok("P2 %s: it fits the 223 tokens Whisper reads (%d)" % (rel, ct(" " + later)), ct(" " + later) <= 223)
        tail = later[len(first):].strip()
        ok("P3 %s: it ends with the text before, cut from its start (%d words kept)" % (rel, len(tail.split())),
           tail and PREV.endswith(tail) and later.startswith(first), tail)
        ok("P4 %s: no text before -> the first piece's prompt, unchanged" % rel, full(rel, "", ct) == first)
    ok("P4 no article: the text before alone, as before", full("", PREV[-200:], ct) == PREV[-200:].strip())
    long_prev = " ".join([PREV] * 6)
    p = full(CASES[0][0], long_prev, ct)
    ok("P2 a very long text before still fits, names first", ct(" " + p) <= 223 and "Tataouine" in p, ct(" " + p))
    route = SRC[SRC.index('@app.route("/api/transcribe"'):SRC.index('@app.route("/api/locate")')]
    ok("P5 the route builds its prompt with _dictation_full_prompt (no 150-token cut)",
       "_dictation_full_prompt(" in route and "budget=150" not in route, re.findall(r".*prompt.*", route)[:4])

bad = [c for c in checks if not c[1]]
print("\n%d/%d passed" % (len(checks) - len(bad), len(checks)))
sys.exit(1 if bad else 0)

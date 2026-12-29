"""tools/caption_style.py: Kevin's caption rules, the retrieval of his closest captions, and the cleaner (2026-12-29).

No network, nothing written outside a temp folder. The corpus is a small made-up one, plus the live pages' fallback.

    python tools/test_caption_style.py
"""
import json
import pathlib
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import caption_style as C  # noqa: E402

checks = []


def ok(name, cond, info=""):
    checks.append((name, bool(cond), info))


# the cleaner
ok("clean: quotes and label go", C.clean_caption('"Caption: the view from the tower."') == "The view from the tower")
ok("clean: em dash becomes a comma", C.clean_caption("The harbor \u2014 at dusk") == "The harbor, at dusk")
ok("clean: a closing ! stays", C.clean_caption("Not a bad view to enjoy a coffee!") == "Not a bad view to enjoy a coffee!")
ok("clean: ! inside a closing aside stays", C.clean_caption("Rent a moped (and gas comes in a water bottle!)") == "Rent a moped (and gas comes in a water bottle!)")
ok("clean: other ! become periods", C.clean_caption("Wow! Great view!") == "Wow. Great view!")
ok("clean: photo of goes", C.clean_caption("photo of the ribat") == "The ribat")
ok("clean: first line only", C.clean_caption("The ribat\nSecond line") == "The ribat")

# page kinds match the editor's articleContext
ok("kind", [C.page_kind(x) for x in ("tunisia/tunisia-itinerary.html", "tunisia/top-10-tunisia.html", "armenia/field-notes.html", "tunisia/sousse.html", "")]
   == ["itinerary", "top10", "field-notes", "city", ""])

rows = [
    {"tier": "live", "caption": "The massive portion sizes at Al Mataam Al Shaabi", "page": "tunisia/sousse.html", "country": "tunisia", "layout": "single",
     "heading": "Where to eat", "alts": ["Grilled chicken with rice and fries"]},
    {"tier": "live", "caption": "The Ribat of Monastir at golden hour", "page": "tunisia/monastir.html", "country": "tunisia", "layout": "single",
     "heading": "The Ribat", "alts": ["A stone fortress by the sea"]},
    {"tier": "live", "caption": "The old bazaar and a kebap shop", "page": "north-macedonia/skopje.html", "country": "north-macedonia", "layout": "pair",
     "heading": "Old Bazaar", "alts": ["A lane of shops", "A kebap grill"]},
    {"tier": "editor", "caption": "Hamida burning incense as the traditional welcome to her home", "page": "Upcoming/tunisia/takrouna.html",
     "country": "tunisia", "layout": "single", "heading": "Meeting Hamida", "alts": ["A woman holding an incense burner"]},
    {"tier": "edit", "page": "Upcoming/tunisia/sousse.html", "before": "Grilled chicken served with salad, fries, yellow rice, and assorted dips at a restaurant in Tunisia",
     "after": "The massive portion sizes at Al Mataam Al Shaabi", "before_by": "kevin"},
]
with tempfile.TemporaryDirectory() as td:
    p = pathlib.Path(td) / "corpus.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    got = C.load_corpus(p)
    ok("load: captions and edits kept", len(got) == 5, len(got))
    ok("load: kind filled from the page", next(r for r in got if r.get("caption", "").startswith("The Ribat"))["kind"] == "city")

    near = C.similar(got, heading="Where to eat in Sousse", paragraph="grilled chicken at Al Mataam", alts=["A plate of grilled chicken"], layout="single", kind="city", country="Tunisia", k=3)
    ok("similar: the food caption comes first", near and near[0]["caption"].startswith("The massive portion"), [r["caption"] for r in near])
    near = C.similar(got, heading="Old Bazaar", alts=["shops", "kebap"], layout="pair", k=1)
    ok("similar: a pair finds the pair", near and near[0]["layout"] == "pair")
    near = C.similar(got, heading="Where to eat", alts=["grilled chicken"], k=5, skip={"The massive portion sizes at Al Mataam Al Shaabi"})
    ok("similar: a skipped caption never comes back", all(not r["caption"].startswith("The massive") for r in near))
    near = C.similar(got, k=10, per_page=1)
    ok("similar: per page limit", len({r["page"] for r in near}) == len(near))

    body = {"heading": "Where to eat in Sousse", "paragraph": "grilled chicken", "alts": ["A plate of grilled chicken"], "count": 1, "kind": "city",
            "country": "Tunisia", "city": "Sousse", "examples": ["The Ribat of Monastir at golden hour", "A draft caption"], "current": "Old one"}
    t = C.prompt_text(body, got)
    ok("prompt: the ask names a single photo", t.startswith("Write the caption for this photo."))
    ok("prompt: Kevin's captions are listed", "KEVIN'S CAPTIONS for similar photos" in t and "The massive portion sizes" in t)
    ok("prompt: his rewrite is shown", "HOW KEVIN REWRITES" in t and "-> The massive portion sizes" in t)
    ok("prompt: page captions marked by who wrote them", "- * The Ribat of Monastir at golden hour" in t and "- A draft caption" in t)
    ok("prompt: the current caption is shown", "CURRENT CAPTION (write a different one): Old one" in t)
    t2 = C.prompt_text(dict(body, count=2, pair=True), got)
    ok("prompt: a pair is asked for as a pair", t2.startswith("Write the caption for this pair of photos."))
    t3 = C.prompt_text(dict(body, count=3), got)
    ok("prompt: three photos are a row of three", t3.startswith("Write the caption for this row of three photos."))
    t4 = C.prompt_text({"count": 1}, [])
    ok("prompt: nothing known, no place", "No place is known" in t4)

# no corpus file: the live pages' captions are read (public already)
live = C.load_corpus(pathlib.Path(tempfile.gettempdir()) / "no-such-caption-corpus.jsonl")
ok("fallback: live pages read when the file is missing", len(live) > 100 and all(r["tier"] == "live" for r in live), len(live))
ok("fallback: no draft text", all(not str(r.get("page", "")).startswith(("Upcoming", "Full Articles", "Drafts")) for r in live))

# the rules carry the measured habits and keep the safety lines
for must in ("KEVIN'S CAPTIONS", "Never guess a landmark", "American English", "No em dashes", "Reply with ONLY the caption", "PAIR", "ROW OF THREE"):
    ok("rules: " + must, must in C.CAPTION_RULES)

# v3: draft captions that read like a saved auto-caption are not learned from; live ones outweigh drafts
ok("auto: a material start looks auto", C.looks_auto("Stone vaults and a palm tree in the ancient granary"))
ok("auto: a country tail looks auto", C.looks_auto("Fishing boats moored by the harbor in Tunisia"))
ok("auto: his own voice never does", not C.looks_auto("The grilled fish from Grillez vos poissons, my favorite meal in Tunisia"))
ok("auto: a named subject does not", not C.looks_auto("The Ribat of Monastir at golden hour"))
t_rows = [
    {"tier": "editor", "caption": "Colorful houses line the waterfront in Bizerte", "page": "Upcoming/tunisia/bizerte.html", "layout": "single", "heading": "The Old Port", "alts": ["houses waterfront"], "_tok": set(C.tokens("Colorful houses line the waterfront in Bizerte The Old Port houses waterfront"))},
    {"tier": "editor", "caption": "The Old Port of Bizerte at sunset", "page": "Upcoming/tunisia/bizerte.html", "layout": "single", "heading": "The Old Port", "alts": ["houses waterfront"], "_tok": set(C.tokens("The Old Port of Bizerte at sunset The Old Port houses waterfront"))},
    {"tier": "live", "caption": "The Old Port and its houses on the waterfront", "page": "tunisia/bizerte.html", "layout": "single", "heading": "The Old Port", "alts": ["houses waterfront"], "_tok": set(C.tokens("The Old Port and its houses on the waterfront The Old Port houses waterfront"))},
    {"tier": "editor", "caption": "The harbor walls of the Old Port", "page": "Upcoming/tunisia/bizerte.html", "layout": "single", "heading": "x", "alts": [], "_tok": set(C.tokens("The harbor walls of the Old Port"))},
    {"tier": "edit", "page": "Upcoming/tunisia/bizerte.html", "before": "The harbor walls of the Old Port", "after": "The Old Port, the heart of Bizerte"},
]
tr = [r.get("caption") for r in C.trusted(t_rows)]
ok("trusted: an auto-looking draft caption is dropped", "Colorful houses line the waterfront in Bizerte" not in tr, tr)
ok("trusted: a draft caption he rewrote later is dropped", "The harbor walls of the Old Port" not in tr, tr)
ok("trusted: live and good draft captions stay", "The Old Port and its houses on the waterfront" in tr and "The Old Port of Bizerte at sunset" in tr, tr)
near = C.similar(t_rows, heading="The Old Port", alts=["houses waterfront"], layout="single", k=2)
ok("similar: a live caption outranks an equal draft one", near and near[0]["tier"] == "live", [r["caption"] for r in near])
ok("rewrites: up to five by default", C.REWRITES == 5)
for must in ("At most one adjective", "Never invent a joke", "names both things"):
    ok("rules v3: " + must, must in C.CAPTION_RULES)

# /api/caption uses this module
src = (ROOT / "tools" / "photo_editor.py").read_text(encoding="utf-8")
ok("endpoint: rules and cleaner come from caption_style", "from caption_style import CAPTION_RULES, clean_caption" in src)
ok("endpoint: prompt_text builds the ask", "caption_style.prompt_text(" in src)
ed = (ROOT / "editor.html").read_text(encoding="utf-8")
ok("editor: both callers send the page kind", ed.count("kind: ctx.kind || ''") >= 2)

bad = [c for c in checks if not c[1]]
for name, good, info in checks:
    print(("PASS " if good else "FAIL ") + name + ("" if good or not info else "  (%s)" % (info,)))
print("%d/%d passed" % (len(checks) - len(bad), len(checks)))
sys.exit(1 if bad else 0)

"""Tests for tools/sync_shadow_reviewer.py: the cloud copies of Shadow's files, Claude's rules and the queue notes.

Everything happens in one temp folder (a pretend .tmp/kevin_reviewer, memory folder, drafts repo and base file); the real
Drafts repo, .tmp and the memory folder are never touched, and nothing is committed.

    python tools/test_sync_shadow_reviewer.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_shadow_reviewer as s  # noqa: E402

FAILS = []
ADDR = "someone.x" + "@" + "gmail.com"        # built here, so no scanner sees an address in this file
ADDR2 = "me" + "@" + "icloud.com"


def ok(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "   " + str(detail)))
    if not cond:
        FAILS.append(name)


with tempfile.TemporaryDirectory() as td:
    t = Path(td)
    src, mem, drafts = t / "kr", t / "memory", t / "Drafts"
    (src / "rules").mkdir(parents=True)
    mem.mkdir()
    (drafts / "_state").mkdir(parents=True)
    (src / "brief.md").write_text("brief v1", encoding="utf-8")
    (src / "corpus.jsonl").write_text("{}\n", encoding="utf-8")
    (src / "rules" / "common.md").write_text("rule", encoding="utf-8")
    (src / "notes_private.txt").write_text("not listed", encoding="utf-8")
    (mem / "user_writing_style.md").write_text("---\ndescription: his voice\n---\nwrite to me at " + ADDR,
                                                encoding="utf-8")
    (mem / "feedback_job_application_answers.md").write_text("personal", encoding="utf-8")
    hub = t / "review_hub.md"
    hub.write_text("hub v1", encoding="utf-8")
    pairs = [(hub, "_state/queue/review_hub.md")]
    kw = dict(drafts=drafts, src=src, memory=mem, pairs=pairs, base_file=t / "base.json", conflicts=t / "conflicts",
              memory_notes=["user_writing_style.md", "feedback_writing_standard.md"])

    changed, lines = s.sync(**kw)
    R = drafts / "_state" / "shadow" / "reviewer"
    ok("first run copies the listed reviewer files", (R / "brief.md").read_text() == "brief v1"
       and (R / "rules" / "common.md").is_file() and (R / "corpus.jsonl").is_file(), changed)
    ok("an unlisted reviewer file stays on the laptop", not (R / "notes_private.txt").exists())
    note = (drafts / "_state" / "claude" / "user_writing_style.md").read_text()
    ok("a memory note is copied with its e-mail address blanked", "gmail" not in note and "[his e-mail address]" in note, note)
    ok("a note outside the list is never copied", not (drafts / "_state" / "claude" / "feedback_job_application_answers.md").exists())
    ok("the rules folder gets an index", "his voice" in (drafts / "_state" / "claude" / "README.md").read_text())
    ok("the queue note is copied", (drafts / "_state" / "queue" / "review_hub.md").read_text() == "hub v1")

    changed, lines = s.sync(**kw)
    ok("a second run changes nothing", changed == [] and all("current" in x for x in lines), lines)

    (R / "brief.md").write_text("brief v2 from the cloud", encoding="utf-8")
    (drafts / "_state" / "queue" / "review_hub.md").write_text("hub v2 from the cloud", encoding="utf-8")
    changed, lines = s.sync(**kw)
    ok("a cloud edit comes home to the laptop", (src / "brief.md").read_text() == "brief v2 from the cloud"
       and hub.read_text() == "hub v2 from the cloud", lines)
    ok("...and is not committed again", changed == [], changed)

    (src / "brief.md").write_text("brief v3 laptop", encoding="utf-8")
    (R / "brief.md").write_text("brief v3 cloud", encoding="utf-8")
    changed, lines = s.sync(**kw)
    kept = list((t / "conflicts").rglob("brief.md.*"))
    ok("both changed: the laptop's wins", (R / "brief.md").read_text() == "brief v3 laptop", lines)
    ok("...and the cloud's is kept aside", kept and kept[0].read_text() == "brief v3 cloud", kept)

    (drafts / "_state" / "claude" / "user_writing_style.md").write_text("cloud edit", encoding="utf-8")
    changed, lines = s.sync(**kw)
    ok("the memory folder is never written", ADDR in (mem / "user_writing_style.md").read_text())
    ok("a cloud edit to a note's copy is left alone while the note is unchanged",
       (drafts / "_state" / "claude" / "user_writing_style.md").read_text() == "cloud edit", lines)
    (mem / "user_writing_style.md").write_text("---\ndescription: his voice\n---\nnew rule", encoding="utf-8")
    s.sync(**kw)
    ok("a changed note replaces the copy", (drafts / "_state" / "claude" / "user_writing_style.md").read_text().endswith("new rule"))

    (src / "corpus.jsonl").unlink()
    changed, lines = s.sync(**kw)
    ok("a file removed on the laptop is neither deleted nor brought back", (R / "corpus.jsonl").is_file()
       and not (src / "corpus.jsonl").exists(), lines)

    (src / "model.md").write_text(ADDR2, encoding="utf-8")
    changed, lines = s.sync(**kw)
    ok("a both-ways file holding an e-mail address is skipped", not (R / "model.md").exists() and "SKIPPED" in " ".join(lines), lines)

    (src / "rules" / "common.md").write_bytes(b"rule\n")
    s.sync(**kw)
    (R / "rules" / "common.md").write_bytes(b"rule\r\n")           # git's CRLF checkout of the same text
    changed, lines = s.sync(**kw)
    ok("a copy that differs only in line ends counts as the same", changed == [] and
       (src / "rules" / "common.md").read_bytes() == b"rule\n", lines)

    changed, lines = s.sync(**dict(kw, dry=True))
    ok("--dry-run writes nothing", not (R / "model.md").exists())

# the journal and the album photo index (laptop -> drafts only, 2026-12-06)
import photo_index  # noqa: E402

with tempfile.TemporaryDirectory() as td:
    t = Path(td)
    drafts, base, conflicts = t / "Drafts", t / "base.json", t / "conflicts"
    (drafts / "_state").mkdir(parents=True)
    jr = t / "OneDrive" / "Travel Journals.html"
    jr.parent.mkdir()
    jr.write_bytes(b"<h2>Tunisia</h2> write to " + ADDR.encode())
    copy = drafts / s.JOURNAL_REL
    ok("journal_source skips the drafts copy and takes the first laptop copy",
       s.journal_source([copy, t / "missing.html", jr], copy=copy) == jr)
    changed, line = s.sync_journal(drafts=drafts, source=jr, base_file=base, conflicts=conflicts)
    ok("the journal is copied, its e-mail address blanked", changed == [s.JOURNAL_REL] and b"gmail" not in copy.read_bytes()
       and b"Tunisia" in copy.read_bytes(), line)
    changed, line = s.sync_journal(drafts=drafts, source=jr, base_file=base, conflicts=conflicts)
    ok("a second journal run changes nothing", changed == [] and "current" in line, line)
    copy.write_bytes(b"edited in the cloud")
    jr.write_bytes(b"<h2>Tunisia</h2><h2>Next trip</h2>")
    changed, line = s.sync_journal(drafts=drafts, source=jr, base_file=base, conflicts=conflicts)
    kept = list(conflicts.rglob("Travel Journals.html.*"))
    ok("the laptop's journal wins; a cloud edit is kept aside", copy.read_bytes() == jr.read_bytes() and len(kept) == 1
       and kept[0].read_bytes() == b"edited in the cloud", (line, kept))
    ok("the source journal is never written", jr.read_bytes() == b"<h2>Tunisia</h2><h2>Next trip</h2>")
    changed, line = s.sync_journal(drafts=drafts, source=t / "nowhere.html", base_file=base, conflicts=conflicts)
    ok("no journal on this machine: the copy is left alone", changed == [] and copy.is_file(), line)

    lib = t / "Backup"
    for a in ("Tunisia (2026)", "Amsterdam _ Utrecht (2023)", "_meta"):
        (lib / a).mkdir(parents=True)
    fake = {"Tunisia (2026)": [{"name": "IMG_1.HEIC", "time": "2026:11:15 10:00:00", "lat": 36.8, "lon": 10.1,
                                "place": "Bardo Museum", "city": "Tunis", "w": 3024, "h": 4032, "picked": True}],
            "Amsterdam _ Utrecht (2023)": []}
    idx = drafts / "_state" / "photo_index"
    changed, lines = photo_index.build(index=idx, backup=lib, photos=lambda a: fake[a])
    ok("the index has every album but _meta, in the library's order", photo_index.albums(idx) == sorted(fake), lines)
    r = photo_index.rows("Tunisia (2026)", idx)
    ok("an index row keeps time, place, city and size, never GPS or stars",
       r == [{"name": "IMG_1.HEIC", "time": "2026:11:15 10:00:00", "place": "Bardo Museum", "city": "Tunis", "w": 3024,
              "h": 4032}], r)
    ok("an album the index lacks reads as None", photo_index.rows("Nowhere (2020)", idx) is None)
    changed, lines = photo_index.build(index=idx, backup=lib, photos=lambda a: fake[a])
    ok("a second index build changes nothing", changed == [] and "current" in lines[0], lines)
    fake["Tunisia (2026)"][0]["city"] = "Carthage"
    changed, lines = photo_index.build(index=idx, backup=lib, photos=lambda a: fake[a], dry=True)
    ok("--dry-run reports the change and writes nothing", len(changed) == 1 and photo_index.rows("Tunisia (2026)", idx)[0]["city"] == "Tunis")
    changed, lines = photo_index.build(index=idx, backup=t / "no library", photos=lambda a: fake[a])
    ok("no photo library here: the index is left as it is", changed == [] and photo_index.albums(idx), lines)

print()
print("all passed" if not FAILS else "%d failed" % len(FAILS))
sys.exit(1 if FAILS else 0)

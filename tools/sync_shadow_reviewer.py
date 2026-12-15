"""Keep the cloud's copies of Shadow's reviewer files, Claude's writing rules and the queue notes current
(cloud editor phase 6, 2026-12-04; rules and queue notes added 2026-12-06).

A Claude cloud session (the "Blog drafts" routines) has no laptop: no .tmp/, no ~/.claude memory. It reads copies in the
private drafts repo instead, and Drafts/cloud/link_state.sh links them back to the laptop paths in its checkout:

    laptop (master)                                   drafts repo copy                       direction
    .tmp/kevin_reviewer/ (brief, model, rules,        _state/shadow/reviewer/                both ways
      corpus.jsonl, scorecard, sources/, ...)
    workflows/writing_standard.md, .tmp/nm_standard.md _state/claude/                        both ways
    .tmp/review_hub.md, .tmp/queue_details.md         _state/queue/                          both ways
    tools/ files private to Kevin (PRIVATE_TOOLS)     cloud/tools/                           both ways
    the memory notes on writing, style and review     _state/claude/ (+ README.md index)     laptop -> drafts only
      (MEMORY_NOTES below; e-mail addresses blanked)
    the Travel Journals HTML (paths.JOURNALS: the       _state/journals/Travel Journals.html   laptop -> drafts only
      OneDrive master)
    the album photo index (tools/photo_index.py,        _state/photo_index/                    laptop -> drafts only
      rebuilt from ~/Backup each run)

The last two (2026-12-06, Kevin: "yes fix Shadow's source packs for a brand-new article", journals OK'd for the private
drafts repo only) let tools/article_sources.py build a source pack in a Claude cloud session with the laptop off. The
journal is never written on the laptop side; a cloud edit to its copy is kept in .tmp/state_mirror_conflicts/ and then
replaced by the laptop's text.

Both ways means a three-way compare against what the last run copied (.tmp/state_mirror_base.json): a file changed on one
side only is copied to the other; changed on both, the laptop's wins and the drafts version is kept in
.tmp/state_mirror_conflicts/ (except generated files, which are rebuilt anyway). Nothing is ever deleted on either side.
The memory folder is never written: a cloud edit to a note's copy stays in the drafts repo until the note changes here.

Commits the drafts repo (explicit paths, author getawayguide); drafts-remote-sync pushes it. Idempotent; prints one line
per part. Run from the hourly away-queue tick (runbook 3f), or by hand after a Shadow refresh.

    python tools/sync_shadow_reviewer.py [--dry-run]
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import paths  # noqa: E402

SRC = ROOT / ".tmp" / "kevin_reviewer"
DRAFTS = ROOT / "Drafts"
DST = DRAFTS / "_state" / "shadow" / "reviewer"
BASE_FILE = ROOT / ".tmp" / "state_mirror_base.json"
CONFLICTS = ROOT / ".tmp" / "state_mirror_conflicts"

# Shadow's reviewer folder: what the brief (Step 0 to Output) and its tools read
FILES = ["brief.md", "model.md", "writer_rules.md", "rubric_v2.md", "shadow_lessons.md", "after_article.md",
         "corpus.jsonl", "last_refresh.json", "scorecard.md", "scores.md", "comparison.md", "comment_sections.json",
         "finished_state.json", "program.md", "loop.md", "backtest/split.json"]
REVIEWER_DIRS = ["rules", "sources"]
# rebuilt by a tool from other files: on a two-sided change the laptop's copy wins with no conflict copy kept
GENERATED = re.compile(r"^(?:corpus\.jsonl|scorecard\.md|shadow_lessons\.md|comment_sections\.json|sources/.*)$")

# The memory notes a cloud session needs to write and review in his voice (Kevin 2026-12-06: "Yes, copy them").
# Writing, style, review rounds, article conventions, links, and the agent rules that keep his details out of requests.
# NOT copied: notes about devices, accounts, his life, job applications, the laptop's housekeeping.
MEMORY_NOTES = [
    "user_writing_style.md", "feedback_writing_standard.md", "feedback_draft_from_review_patterns.md",
    "feedback_review_workflow.md", "feedback_rewrite_shadow_order.md", "feedback_first_drafts_long.md",
    "feedback_lookup_dont_ask.md", "feedback_keep_map_pins.md", "feedback_draft_gmaps_links.md",
    "feedback_field_notes_location_links.md", "feedback_field_notes_fuller_sentences.md",
    "feedback_field_notes_title_format.md", "feedback_fuego_hike_leave.md", "feedback_city_intro_layout.md",
    "feedback_new_article_workflow.md", "feedback_one_article_rhythm.md", "feedback_no_bold_first_link.md",
    "feedback_country_index_pages.md", "feedback_itinerary_map_protocol.md", "feedback_publish_field_notes_protocol.md",
    "feedback_queue_item_text.md", "feedback_explain_tests_plainly.md", "feedback_agents_no_email_in_requests.md",
    "feedback_article_pipeline_models.md", "feedback_image_files.md", "feedback_commit_with_pathspec.md",
    "project_kevin_reviewer.md", "reference_comparison_table_format.md",
    # 2026-12-14 (Kevin: move blog work to Claude cloud sessions): the round rules, the working rules and the tool notes a cloud
    # session needs to work without the laptop
    "feedback_prose_edits_as_rounds.md", "feedback_redline_find_rules.md", "feedback_interesting_history.md",
    "feedback_batch_tasks_finish_all.md", "feedback_cloud_fresh_clone_check.md", "feedback_full_screenshot_qa.md",
    "feedback_new_blocks_in_editor.md", "feedback_no_public_photo_paths.md", "feedback_prepush_formatting_fix.md",
    "feedback_same_format_means_template.md", "feedback_test_cleanup_never_in_real_folders.md",
    "feedback_short_chart_artifacts.md", "project_city_maps.md", "project_crosslink_tool.md", "project_drafts_layout.md",
    "project_explore_more.md", "project_guide_cards.md", "project_prose_qa.md", "project_site_search.md",
    "project_cloud_editor_goal.md", "reference_netlify_manual_publish.md", "reference_toc_live.md",
    "reference_sync_guides.md", "reference_fill_slots.md", "reference_review_hub.md",
    "reference_getapps_deploy_from_main.md",
]
PRIVATE_TOOLS = ["jobs.json", "offline_backup_task.xml", "country_plans/tunisia.json"]
# laptop path -> drafts repo path (relative to Drafts/), both ways
PAIRS = [
    (ROOT / "workflows" / "writing_standard.md", "_state/claude/writing_standard.md"),
    (ROOT / ".tmp" / "nm_standard.md", "_state/claude/nm_standard.md"),
    (ROOT / ".tmp" / "review_hub.md", "_state/queue/review_hub.md"),
    (ROOT / ".tmp" / "queue_details.md", "_state/queue/queue_details.md"),
    # Kevin's private tool files (2026-12-06 scan: they name personal jobs, accounts or trip details), kept out of the
    # site repo by .git/info/exclude; a cloud session gets them linked into its checkout's tools/ (cloud/link_state.sh)
] + [(ROOT / "tools" / r, "cloud/tools/" + r) for r in PRIVATE_TOOLS]
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@(?:gmail|googlemail|icloud|me|mac|outlook|hotmail|live|yahoo|proton(?:mail)?)\.(?:com|me)\b",
                   re.I)


def _h(b):
    """content hash, line ends ignored (git on Windows checks the drafts repo out with CRLF)"""
    return hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest() if b is not None else None


def _read(p):
    try:
        return p.read_bytes() if p.is_file() else None
    except OSError:
        return None


def reviewer_pairs(src=SRC, drafts=DRAFTS):
    """(laptop path, drafts rel) for every reviewer file on either side"""
    dst = drafts / "_state" / "shadow" / "reviewer"
    rels = set()
    for root in (src, dst):
        for f in FILES:
            if (root / f).is_file():
                rels.add(f)
        if root.is_dir():
            rels.update(p.name for p in root.glob("*.py"))
        for d in REVIEWER_DIRS:
            if (root / d).is_dir():
                rels.update(p.relative_to(root).as_posix() for p in (root / d).rglob("*")
                            if p.is_file() and "__pycache__" not in p.parts and not p.name.startswith("_err"))
    return [(src / r, "_state/shadow/reviewer/" + r) for r in sorted(rels)]


def redact(b):
    return EMAIL.sub(b"[his e-mail address]", b)


def memory_index(notes):
    """README.md for _state/claude: one line per note, from its front matter"""
    lines = ["# Claude's rules for cloud sessions (copied from the laptop; do not edit here)", "",
             "Written by `tools/sync_shadow_reviewer.py` from Kevin's Claude memory notes on writing, style and review, plus the",
             "two writing standards. Read `user_writing_style.md`, `feedback_writing_standard.md` and `writing_standard.md` before",
             "writing anything in his voice, and `feedback_review_workflow.md` before answering margin comments or building a round.",
             "The Travel Blog `CLAUDE.md` (American spelling, no em dashes in paragraph prose, the image rules) still applies.", ""]
    for name, b in notes:
        m = re.search(rb"(?m)^description:\s*(.+)$", b)
        d = m.group(1).decode("utf-8", "replace").strip().strip('"') if m else ""
        lines.append("- `%s`: %s" % (name, d[:220]))
    lines += ["- `writing_standard.md`: the writing standard (workflows/writing_standard.md), learned from his finished guides",
              "- `nm_standard.md`: the article standard he is converging on (skeleton, transport, photos, intro, links)",
              "- `cloud_lessons.md`: what Kevin taught cloud sessions (written in the cloud; read it every session, add to it when he",
              "  corrects you)", ""]
    return "\n".join(lines).encode("utf-8")


def sync(drafts=DRAFTS, src=SRC, memory=None, pairs=None, base_file=BASE_FILE, conflicts=CONFLICTS, dry=False,
         memory_notes=None):
    """-> (changed drafts rels, report lines). Copies files; never commits."""
    memory = Path(memory) if memory is not None else paths.CLAUDE_MEMORY
    pairs = PAIRS if pairs is None else pairs
    try:
        base = json.loads(base_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        base = {}
    new_base = dict(base)
    changed, report = [], {"shadow reviewer": [], "claude rules": [], "queue notes": [], "private tools": []}
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")

    def part(rel):
        return ("shadow reviewer" if rel.startswith("_state/shadow/") else "queue notes" if rel.startswith("_state/queue/")
                else "private tools" if rel.startswith("cloud/tools/") else "claude rules")

    def put(path, b):
        if not dry:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b)

    # both ways: the reviewer folder, the two standards, the two queue notes
    for lap, rel in reviewer_pairs(src, drafts) + [(p, r) for p, r in pairs]:
        L, D = _read(lap), _read(drafts / rel)
        hl, hd, hb = _h(L), _h(D), base.get(rel)
        if L is None and D is None:
            continue
        if hl == hd:
            new_base[rel] = hl
            continue
        pre = "_state/shadow/reviewer/"
        gen = rel.startswith(pre) and bool(GENERATED.match(rel[len(pre):]))
        if L is not None and (D is None or hd == hb or hb is None):
            if EMAIL.search(L):
                report[part(rel)].append("SKIPPED %s (it holds an e-mail address)" % rel)
                continue
            if D is not None and hb is None and not gen:       # first run: keep the drafts version it replaces
                put(conflicts / (rel + "." + stamp), D)
            put(drafts / rel, L)
            changed.append(rel)
            report[part(rel)].append(rel)
            new_base[rel] = hl
        elif D is not None and ((L is None and hb is None) or (L is not None and hl == hb)):
            if EMAIL.search(D):
                report[part(rel)].append("SKIPPED %s <- drafts (it holds an e-mail address)" % rel)
                continue
            put(lap, D)                                        # a cloud session's change comes home
            report[part(rel)].append("%s <- drafts" % rel)
            new_base[rel] = hd
        elif L is None:
            continue                                           # removed on the laptop: never resurrected, never deleted
        else:                                                  # both changed: the laptop wins, the cloud's is kept
            if not gen:
                put(conflicts / (rel + "." + stamp), D)
            put(drafts / rel, L)
            changed.append(rel)
            report[part(rel)].append("%s (both changed: laptop kept%s)" % (rel, "" if gen else
                                     ", drafts copy in .tmp/state_mirror_conflicts"))
            new_base[rel] = hl

    # one way: the memory notes, addresses blanked, plus their index
    notes = []
    for name in (memory_notes if memory_notes is not None else MEMORY_NOTES):
        b = _read(memory / name)
        if b is None:
            continue
        b = redact(b)
        notes.append((name, b))
        rel = "_state/claude/" + name
        D = _read(drafts / rel)
        if _h(D) == _h(b):
            new_base[rel] = _h(b)
            continue
        if D is not None and base.get(rel) == _h(b):
            continue                                           # only the cloud copy changed: leave it
        put(drafts / rel, b)
        changed.append(rel)
        report["claude rules"].append(rel)
        new_base[rel] = _h(b)
    if notes:
        idx, rel = memory_index(notes), "_state/claude/README.md"
        if _h(_read(drafts / rel)) != _h(idx):
            put(drafts / rel, idx)
            changed.append(rel)
            report["claude rules"].append(rel)

    if not dry:
        base_file.parent.mkdir(parents=True, exist_ok=True)
        base_file.write_text(json.dumps(new_base, indent=1, sort_keys=True), encoding="utf-8")
    lines = []
    for name, items in report.items():
        if not items:
            lines.append("%s: cloud copy current" % name)
        else:
            shown = ", ".join(i.replace("_state/shadow/reviewer/", "").replace("_state/claude/", "")
                              .replace("_state/queue/", "").replace("cloud/tools/", "") for i in items[:12])
            more = " (+%d more)" % (len(items) - 12) if len(items) > 12 else ""
            lines.append("%s: %s %s%s" % (name, "would update" if dry else "updated", shown, more))
    return changed, lines


JOURNAL_REL = "_state/journals/Travel Journals.html"


def journal_source(journals=None, copy=None):
    """the laptop's journal: the first of paths.JOURNALS that exists, never the drafts repo's copy itself"""
    copy = Path(copy or paths.JOURNALS_COPY)
    for p in (journals if journals is not None else paths.JOURNALS):
        p = Path(p)
        try:
            if p.is_file() and p.resolve() != copy.resolve() and p.resolve() != (DRAFTS / JOURNAL_REL).resolve():
                return p
        except OSError:
            continue
    return None


def sync_journal(drafts=DRAFTS, source=None, base_file=BASE_FILE, conflicts=CONFLICTS, dry=False):
    """laptop -> drafts only: the journal HTML. -> (changed drafts rels, report line). Never deletes, never writes the source."""
    source = journal_source() if source is None else Path(source)
    if source is None or not source.is_file():
        return [], "journals: no journal on this machine; cloud copy left as it is"
    L = redact(source.read_bytes())
    D = _read(drafts / JOURNAL_REL)
    try:
        base = json.loads(base_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        base = {}
    hl, hd = _h(L), _h(D)
    if hl == hd:
        line = "journals: cloud copy current"
    else:
        if not dry:
            if D is not None and hd != base.get(JOURNAL_REL):        # edited in the cloud: keep that version, the laptop's wins
                stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
                (conflicts / (JOURNAL_REL + "." + stamp)).parent.mkdir(parents=True, exist_ok=True)
                (conflicts / (JOURNAL_REL + "." + stamp)).write_bytes(D)
            (drafts / JOURNAL_REL).parent.mkdir(parents=True, exist_ok=True)
            (drafts / JOURNAL_REL).write_bytes(L)
        line = "journals: %s %s (%d KB, from %s)" % ("would update" if dry else "updated", JOURNAL_REL.split("/")[-1],
                                                    len(L) // 1024, "/".join(source.parts[-3:-1]))
    if not dry:
        base[JOURNAL_REL] = hl
        base_file.parent.mkdir(parents=True, exist_ok=True)
        base_file.write_text(json.dumps(base, indent=1, sort_keys=True), encoding="utf-8")
    return ([] if hl == hd else [JOURNAL_REL]), line


def sync_photo_index(drafts=DRAFTS, dry=False):
    """laptop -> drafts only: the album photo index, rebuilt from ~/Backup. -> (changed drafts rels, report lines)"""
    import photo_index
    changed, lines = photo_index.build(index=drafts / "_state" / "photo_index", dry=dry)
    return [p.relative_to(drafts).as_posix() for p in changed], lines


def commit(changed, drafts=DRAFTS):
    if not changed:
        return 0
    git = ["git", "-C", str(drafts), "-c", "user.name=getawayguide", "-c", "user.email=noreply@getawayguide.io"]

    def run(args):
        # 2026-12-08: the hourly tick and the 5-minute drafts sync both commit in Drafts/ and met at :28 three times
        # ("index.lock: File exists", exit 128): another git's lock is waited out (up to ~40 s), never removed
        for i in range(8):
            r = subprocess.run(git + args, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode == 0 or "index.lock" not in (r.stderr or ""):
                return r
            time.sleep(5)
        return r
    r = run(["add", "--"] + changed)
    if r.returncode:
        raise subprocess.CalledProcessError(r.returncode, "git add", r.stdout, r.stderr)
    if subprocess.run(git + ["diff", "--cached", "--quiet", "--"] + changed).returncode == 0:
        return 0                                               # the same content once git normalized it: nothing to commit
    names = sorted({c.split("/")[1] for c in changed})
    msg = "Cloud copies refreshed (%s): %s" % (", ".join(names), ", ".join(c.split("/")[-1] for c in changed[:8]))
    return run(["commit", "-q", "-m", msg, "--"] + changed).returncode


def main(argv):
    dry = "--dry-run" in argv
    if not (DRAFTS / "_state").is_dir():
        print("shadow reviewer: no Drafts/_state here; nothing to do")
        return 0
    changed, lines = sync(dry=dry)
    jc, jline = sync_journal(dry=dry)
    try:
        pc, plines = sync_photo_index(dry=dry)
    except Exception as e:                                     # never let the index stop the rest of the sync
        pc, plines = [], ["photo index: failed (%s: %s)" % (type(e).__name__, str(e)[:200])]
    changed += jc + pc
    lines += [jline] + plines
    rc = 0 if dry else commit(changed)
    for line in lines:
        print(line + ("" if rc == 0 else " (commit failed)"))
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

# Workflow: take a country from journal to published

**Objective.** Turn a trip journal into a published country (itinerary, top-10,
city guides, index) while spending Kevin's attention on writing rather than on
mechanics.

**This is not the field-notes workflow.** A field-notes page is one page of
lightly-dressed journal and can ship the same day. A country like Armenia is
seven pages, a photo pipeline, route and city maps, cross-page dedupe, and
several rounds of Kevin rewriting and commenting. It is a bigger job and it
should take longer. The goal is not to make it a two-day job.

## Why this file exists

The Armenia itinerary was drafted in about four hours on 2026-09-11, between
14:02 and 18:04: journal extract, field notes, outline, full draft, voice pass.
It shipped eleven days later.

Those eleven days were roughly twenty narrow revision passes, each discovered
one at a time, each leaving a hand-made backup (`.tmp/armenia-itinerary-before-*.html`):

    voice, unslop, intro, image paths, cascade, highlights, de-template, hero,
    day 6-7, table of contents, overlap, prose, gyumri link, slimming, images, map

Nearly all of them are mechanical and recur on **every** article. None of them
were hard. They were slow because they arrived one per sitting instead of as a
list, and because several of them changed structure *after* the prose had
already been polished, which meant polishing it again.

**Kevin's editing rounds are not the waste.** He will rewrite sections and
leave comments, and that is what makes these publishable rather than generated.
Expect several rounds and design for them.

The waste is everything that makes a round *cost a day*: a mechanical problem
that should never have reached him, a structural change that invalidates prose
he already fixed, and a turnaround that takes a sitting because nothing was
batched. This file fixes the order so his rounds are about the writing and
arrive back quickly.

## The rule that saves the most time

**Lock structure before touching prose.**

Armenia polished voice on day 1, then changed the hero, the highlights, the
template and the spacing on day 4, rewrote days 6-7 on day 7, and slimmed the
whole thing on day 11. Every one of those invalidated prose that had already
been worked. Prose is the *last* thing that gets attention, because everything
above it moves the words around.

## Stage 0 — source material

    python tools/youtube_transcript.py <url>     # if there is video
    .tmp/journal-<country>.txt                   # extract from Travel Journals.html

The journals live at `~/Documents/Travel Journals/Travel Journals.html`, one
`<div class="entry">` per day with `<div class="when">Mon 18 Dec 2017</div>`.
The round-the-world year is day-numbered AND dated (`Day 1 · Tue 23 May 2023`).

Output: an outline and a field-notes text file. Do not write prose yet.

## Stage 1 — draft

    python tools/learn_from_comments.py --brief     # READ THIS FIRST, every time

That prints what Kevin's past review comments keep asking for, counted from the
editor margin. It is the cheapest thing in this file: 48% of his comments on
Armenia were asking for a link he should not have had to ask for. Satisfy the
checklist in the draft and those rounds are about the writing instead.

Template is `ruta-de-las-flores.html` (see the new-article memory). Draft every
page of the country in one sitting: itinerary, top-10, each city, index.

Drafting them together is what makes Stage 2 cheap. It also surfaces overlap
between pages while it is still easy to cut.

## Stage 2 — structure (lock it here)

Everything in this stage moves words around, so all of it happens before prose.

Section order, heading names and intro shape come from `workflows/writing_standard.md` for the page type (Kevin,
2026-11-30: "make this the standard for writing things from now on"). Writers start from it, never from older briefs.

- [ ] Hero chosen (`python tools/hero_picker.py`)
- [ ] Section order and day grouping final
- [ ] Every city or guide page opens with an intro BEFORE the contents box, the way
      `greece/thessaloniki.html` does: a bold one-line verdict, what the place is like,
      an honest expectation, then how long to give it and where it sits in the trip.
      Paragraphs above the first `<h2>` land above the contents box. No "Practical
      Notes" section: those facts belong in the intro (Kevin, 2026-10-10)
- [ ] Highlights block present and correct
- [ ] De-templated: no two pages share a skeleton sentence
- [ ] Table of contents correct (this broke once sitewide, commit 5115557)
- [ ] Overlap between the country's own pages cut
- [ ] Length settled. Slimming AFTER polishing is pure waste.

Only when this list is done does anything below it happen.

## Stage 3 — mechanics (no judgment calls, no round trip)

Photos, in this exact order (CLAUDE.md, "Image System"):

    python tools/recompress_desktop.py
    python tools/add_picture_mobile.py
    python tools/gen_mobile_jpg.py
    python tools/gen_image_tiers.py --country <Country>
    python tools/gen_mobile_webp.py
    python tools/fix_img_perf.py
    python tools/fix_case.py

`gen_image_tiers.py` is the step that was missing when Kosovo shipped with one un-tiered
JPEG and no WebP. It builds every `-1x/-2x/-3x` and `-mob-1x/-3x` file from the archival
originals. It does NOT rewrite the page; `python tools/tier_srcsets.py <page>` does (added
2026-09-30): every single-size `<picture>` becomes the full 1x/2x/3x + WebP form with real
widths and the site's `sizes`, and a folder name with a space is encoded (Orgov's unencoded
space had been sending desktop the phone image). It only rewrites a block when every file it
names exists, and re-running it changes nothing.

Then `python tools/fit_image_tiers.py <page>` (added 2026-09-30, after Kevin found blurry photos on
Yerevan): it renders the page, measures how wide each photo is actually drawn (desktop and phone,
cover-cropping included), cuts the 1x/2x/3x files again from the original at those widths and
writes `sizes` to match. A photo whose files are already cut at those widths, after its original was
last written, is skipped (2026-10-16: it used to re-cut every photo of the page on every run, about
10 s each); `--force` cuts them all again. `tier_srcsets` only guesses from the photo's shape, and the tiers
`gen_image_tiers` cuts are anchored on the old desktop copy (600 px for a pair photo), which is
too small for a photo shown full width. The Launch tab's render check flags any photo still softer
than the screen.
(`python tools/draft_images.py <draft>` runs this whole list on a draft.)

Then:

- [ ] Maps: `tools/itinerary_map.py` + `tools/embed_itinerary_map.py`, city maps
      via `tools/city_map.py`
- [ ] Place links resolved: `python tools/resolve_draft_maps.py`
- [ ] Spacing rhythm (one standard for field notes, guides, itineraries,
      enforced in artifact.css, commit 0443179)
- [ ] `python tools/strip_paste_artifacts.py` if anything came from Google Docs
- [ ] `python tools/fix_list_weight.py` - hand-styled `list-style:none` lists carry an
      inline `font-weight:300` the draft builder wrote. The published CSS overrides it
      (artifact.css forces 400 !important), but the EDITOR does not, so the bullets look
      lighter than the prose while you write and normal once shipped. Dropping the dead
      inline weight makes the editor agree with the page.

**These need no human.** Do not queue them behind a review round.

## Stage 4 — prose

    python tools/americanize.py --dry-run     # then without the flag
    python tools/lint_prose.py --drafts
    python tools/normalize_quotes.py

Then the voice pass and the de-slop pass, against the writing-style memory.
This is the first point at which the words are worth real attention, because
nothing above will move them again.

## Stage 5 — one review round

    python tools/redline.py open <slug>

Kevin reviews **voice and substance only**. Anything mechanical that reaches
this stage is a failure of Stage 3, not a review item.

Answer his comments as thread replies plus a new proposal round. Never edit
directly, never answer in chat (see the review-workflow memory).

Afterwards, fold the round back into the process:

    python tools/learn_from_comments.py        # what he asked for that was new

Anything mechanical he had to ask for belongs in Stage 1's checklist or in a tool,
not in a note to try harder next time. The tool also pulls out comments that are
not about the writing at all: he reports editor bugs in the margin, because that
is where he is standing when he hits one, and they die there otherwise.

## Stage 6 — publish

**Start at the Launch tab** in the editor (Ctrl+Alt+5, added 2026-09-30). Choose the country and
press Run Claude's checks: every mechanical check in this file runs over the whole country at
once, and the Overview shows what is left per page. It also proposes turning Google Maps links
into links to the country's own articles (Apply selected). Kevin's judgment checks sit beside
it with a tick each. A country is ready when both columns are clear.

**Field notes at launch.** The Field notes sub-tab says whether the country's live field notes
stay up (the default: they keep linking to the articles) or retire with this launch. When it says
retire, run `python tools/retire_field_notes.py <slug>` once the country page is live: the country
becomes an In-Depth Guide like El Salvador (destinations card and map, `FULL_GUIDES`, the nav on
every page), every other link moves to the country page, and the field notes become a redirect.
It refuses to run before the country page exists; `--dry-run` shows what it will do.
When it says keep, run `python tools/retire_field_notes.py <slug> --keep-field-notes` instead.

**Guide cards (added 2026-10-23).** Either way, the same run ends with `tools/guide_cards.py` on a
kept field-notes page: each city section whose guide is now live gets the guide card under its
heading (cover photo and title from the country page's card, plus "Want the detailed version? I wrote
a full dedicated guide for <City> with maps, photos and the places I went."). A section is matched to
its guide by the links in it, else by name (`#athens` → `athens.html`, `#naxos` and `#ios` →
`naxos-ios.html`), else by `ALIASES` in the tool (`#sailing` → `blue-cruise.html`). The Launch tab's
"Field notes point to the new guides" check lists the sections that will get a card, and flags a live
guide with no card (its button runs the tool). So the country page card has to exist first: the
card's title and photo come from it.

**Explore More (added 2026-10-23).** Every live article and field-notes page ends with three related
articles ("Explore More": three photo cards on desktop and tablet, three thumbnail rows on a phone).
`tools/explore_more.py` picks them by Kevin's rules (same country's itinerary and top 10, then its
articles, then the neighbors' itinerary and top 10, articles and field notes; nearest first) and both
launch tools run it over the whole site at the end, because a new page changes everyone's picks. A slot
Kevin switched in the editor (the ⇄ Explore More panel next to Thumbnails) is a pin in
`tools/explore_pins.json` and survives every rerun. The Launch tab's "Explore More cards at the end of
every page" check flags a live page without the block or a card pointing at a page that is not there.

Pick the destination-card photo first. It is the one publish decision that needs
Kevin: the default is `Images/dest-cards/<Name>_1.JPG`, but he often names a
different shot (India used `India_3.JPG`). If it is not the `_1`, crop it to keep
the subject and add the slug to `SRC_OVERRIDE` in `tools/gen_og_images.py` so the
OG image comes from the same photo. Check it survives the 1.9:1 mobile crop.

    python tools/publish_country.py <slug> --name "Name" --iso2 xx --continent europe --thumb <path> --dry-run
    python tools/publish_country.py <slug> --name "Name" --iso2 xx --continent europe --thumb <path>
    python tools/lint_site.py
    python tools/screenshot.py <page>.html      # read all three widths
    python tools/gen_search_index.py

**Always `--dry-run` first.** This publish touches every page on the site (the nav
is regenerated on all of them), and the script has been silently broken before: a
2026-07 restructure left it reporting success while inserting nothing.

One run does the rest, so do not do these by hand: SEO metadata (it asserts
`SEO metadata: complete`, and anything else means the country is not finished),
the grouped nav on every page, the destinations card and `fieldNotesMap` entry,
`localize_flags` for the new flag, OG images, JSON-LD, the sitemap, the city-map
pin and accommodation checks, and `update_draft_nav` so the remaining drafts do
not drift. If `archive/` shows up in `git status` afterwards, that is a bug:
`git checkout HEAD -- archive/`.

Do not push until Kevin asks.

**Offline backup (added 2026-12-01).** After a launch, and whenever the external drive (D:) is plugged in and
`python tools/offline_backup.py status` shows a set over 7 days old, run `python tools/offline_backup.py`
(`--dry-run` first if unsure). It mirrors the site, Drafts, tools, get apps and Claude's memory to `D:\Projects`,
writes verified git bundles of all three repos, adds journals and photos (never videos), and rewrites
`D:\Projects\RESTORE.md`. It also backs up Anki (`%APPDATA%\Anki2`, databases via SQLite's backup API). Photo
originals (`Images/`, not `Images/web/`) are never removed from the drive. If it exits 3 (HELD), a mirror set would
remove more than 5% or 500 files: read the list, then rerun with `--allow-removals` only if the removals are expected.
Removed and replaced files wait 30 days in `D:\Projects\_superseded\`. Automatic run: the Task Scheduler task
"Offline backup to D" (`tools/offline_backup_task.xml`; `offline-backup` in `tools/jobs.json`, launchd on a Mac)
runs `--if-due 7` at logon and when a disk is attached; it does nothing unless D: is in and a set is due, a held set
waits for Kevin, and each run leaves one line in `.tmp/offline_backup/auto.log`.

## Drafts are version-controlled now

`Drafts/` is its own **local-only** git repo (initialized 2026-09-22). Use
`git diff` instead of writing `.tmp/<slug>-before-<thing>.html` by hand, and
commit after each stage above.

It has **no remote and a pre-push hook that refuses**, deliberately: the parent
repo is public, and neither `robots.txt` nor `_config.yml` excludes `Drafts/`,
so anything committed there would be readable on github.com and served on
getawayguide.io. Keep unpublished writing out of it.

## What good looks like

Not a deadline. Two things to watch instead:

1. **Nothing mechanical reaches Kevin.** If a review comment is about an image
   path, spacing, a broken anchor or a typo, Stage 3 or 4 failed. Add the check
   there rather than just fixing the instance, or it recurs next country.
2. **A round trips back fast.** His comments should come back answered in the
   same sitting where possible, not the next day. Batch the mechanical work so
   it is never what he is waiting on.

Rounds of real editing are expected and are not a problem to solve. A country
taking a week because Kevin rewrote three sections is fine. A country taking a
week because image paths were discovered on day four is not.

#!/usr/bin/env python3
"""Pin down what tools/standard_check.py flags, on scratch prose in a temp folder (nothing in the repo is written).

  - first person in any case, with the plural possessives: "Ours fell on a Friday" is a weekday of his visit; "US
    citizens" is not "us"
  - rule-3 provenance phrases: "calls it", "commonly listed as", "lists the", "according to", "per the", and a figure or
    open/closed state qualified by "when I went"; his scene use ("covered in white blossoms when I went") passes
  - a data site named as where a number came from ("on Cheapflights", "Numbeo puts"); a site the reader books with
    (GetYourGuide, "book it on Booking.com") passes
  - the month or season of the visit named more than once is a WARN (the itinerary may name it twice)
  - star-wars-tunisia is a themed guide, not an experience guide, so "What to Bring" is not required
  - quoted speech carries no date of his; a weekday that comes with what goes on that day is a WARN (Krushevo's
    Sunday market), "fell on a Friday" stays a FAIL
  - his finished pages (serbia, north-macedonia, armenia, greece, turkiye) stay at 0 FAIL

    python tools/test_standard_check.py
"""
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import standard_check as sc

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        sys.stdout.buffer.write(("FAIL %s %s\n" % (name, detail)).encode("utf-8"))


TMP = Path(tempfile.mkdtemp(prefix="test_standard_check_"))
PAD = ("You will want a full day here, and you should start early. Your best bet is the first bus, which you can catch "
       "from the main station. ") * 3


def run(body, typ="guide", name="page.md"):
    """one scratch prose file -> (fail kinds, warn kinds, the result)"""
    p = TMP / name
    p.write_text(body + "\n\n" + PAD + "\n", encoding="utf-8")
    r = sc.check(str(p), typ, "TND")
    return [k for k, _ in r["fails"]], [k for k, _ in r["warns"]], r


def fails_on(sentence, kind, typ="guide"):
    f, _, _ = run(sentence, typ)
    return kind in f


# 1. first person, any case, with ours/us
check("Ours fell on a Friday is a weekday of his visit",
      fails_on("Ours fell on a Friday, so the market was mostly shut.", "weekday of his visit"))
check("our (lowercase) counts as first person for a date",
      fails_on("The tour picked up our group on November 24 in Sousse.", "date of his visit"))
_, _, r = run("US citizens get 90 days without a visa. US dollars are not accepted.")
check("US is not us", r["we"] == 0, r["we"])
_, _, r = run("The guide walked us up the hill. Ours was the last group. We stopped twice.")
check("us, Ours and We are counted in the we rate", r["we"] > 0, r["we"])

# 2. provenance phrases
for s in ["Dougga is a Roman town, and UNESCO calls it the best-preserved Roman small town in North Africa.",
          "Hours — commonly listed as 9 AM to 5 PM, but they aren't posted reliably.",
          "The operator's own site lists the same tour at €350 (about $380).",
          "According to the agency, it opens at 9 AM.",
          "Per the timetable, the bus leaves at 8 AM.",
          "It was open when I went, so don't believe anyone who says it's closed.",
          "Entry was 20 TND ($7) when I went."]:
    check("provenance: %s" % s[:50], fails_on(s, "provenance talk"))
for s in ["Locals jokingly call it the Belgrade Sea, and it's a great place to swim.",
          "He called it Meteoron, meaning suspended in the air.",
          "It sits on a green hillside that was covered in white blossoms when I went.",
          "There were hardly any other tourists when I went, and it only takes 15 minutes or so to walk up."]:
    check("no provenance: %s" % s[:50], not fails_on(s, "provenance talk"))

# 2b. a data site named as the source of a number
for s in ["The car is the average daily rate at Tunis-Carthage Airport on Cheapflights, times three days.",
          "Rooms average $40 a night on Booking.com in the low season.",
          "Numbeo puts a meal at a cheap restaurant at about $8."]:
    check("site as source: %s" % s[:50], fails_on(s, "source named in the sentence"))
for s in ["I booked this tour on GetYourGuide, which was $23 including lunch.",
          "My tour cost $348 on GetYourGuide, and that covered the minibus.",
          "You can book it on Booking.com for about $40 a night.",
          "Every route and schedule is in Google Maps.",
          "As with most hikes here, this one isn't on Google Maps or AllTrails, and there is only one sign."]:
    check("not a source: %s" % s[:50], not fails_on(s, "source named in the sentence"))

# 3. the month or season of the visit, more than once
twice = ("In late November 2026, I spent 3 days on the tour.\n\n"
         "I went in late November, and the weather was against the tour.\n\n"
         "In November, the sea off Sousse averages about 21°C (70°F).")
_, w, _ = run(twice)
check("month of the visit twice is a WARN", any(k.startswith("month or season of the visit") for k in w), w)
_, w, _ = run("In late November 2026, I spent 3 days on the tour.\n\nIn November, the sea off Sousse averages 21°C.")
check("once is fine, and a climate fact is not his visit", not any(k.startswith("month or season") for k in w), w)
_, w, _ = run("I visited at the end of May, when it was green.\n\nI was here in the summer of 2025 and it was hot.")
check("a season counts too", any(k.startswith("month or season") for k in w), w)
_, w, _ = run("I spent 8 days here at the end of May 2026.\n\nI visited at the end of May: the lake was calm.", "itinerary")
check("the itinerary may name it twice (7b)", not any(k.startswith("month or season") for k in w), w)
_, w, _ = run("I'd go in spring or fall.\n\nIf I were to do it again, I would book later in the summer.")
check("advice in I'd / I would is not his visit", not any(k.startswith("month or season") for k in w), w)

# 4. page type
check("star-wars-tunisia is themed", sc.guess_type("star-wars-tunisia.html") == "themed", sc.guess_type("star-wars-tunisia.html"))
check("sahara-desert-tour is still an experience guide", sc.guess_type("sahara-desert-tour.html") == "experience")
check("blue-cruise is still an experience guide", sc.guess_type("blue-cruise.html") == "experience")
_, w, r = run("## Overview\n\nThe sets are in the south.\n\n## The Sites I Visited\n\nMos Espa is the big one.", "themed")
check("themed: no What to Bring warning", "heading missing" not in w, r["warns"])
_, w, _ = run("## Overview\n\nThe tour runs three days.", "experience")
check("experience still wants What to Bring", "heading missing" in w, w)

# 5. quoted speech, and a weekday with what goes on that day
check("quoted speech carries no weekday of his",
      not fails_on('When nobody picked up, she sent me to the square, saying "sometimes a driver waits there, even on a '
                   'Sunday." This is where I waited.', "weekday of his visit"))
f, w, _ = run("I first arrived early on a Sunday morning, and there was a small farmers market going on.")
check("Krushevo's Sunday market is a WARN, not a FAIL", "weekday of his visit" not in f
      and any(k.startswith("weekday in a first-person") for k in w), (f, w))
check("a plain diary weekday is still a FAIL", fails_on("I went on a Wednesday and took the early bus.", "weekday of his visit"))

# 6. his finished pages stay at 0 FAIL (they define what is right)
finished = sorted(p for c in ("serbia", "north-macedonia", "armenia", "greece", "turkiye")
                  for p in (ROOT / c).glob("*.html") if p.name != "field-notes.html")
check("finished pages found", len(finished) >= 20, len(finished))
for p in finished:
    r = sc.check(str(p), sc.guess_type(p.name), "TND")
    check("finished page has 0 FAIL: %s/%s" % (p.parent.name, p.name), not r["fails"], r["fails"][:3])

for f in TMP.iterdir():
    f.unlink()
TMP.rmdir()
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)

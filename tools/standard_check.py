"""standard_check.py: does a draft follow workflows/writing_standard.md sections 2 and 3?

    python tools/standard_check.py <page.html | prose.md> [...] [--type guide|itinerary|top10|daytrip|experience|themed|index]
    python tools/standard_check.py --measure <finished pages...>      prints the rates only (to refresh the standard's tables)

Read-only. Checks, per file:
  FAIL  a source cited in the sentence: "(<external link>)", "according to", "as of <date>", "which is what I paid", "reported",
        "calls it", "commonly listed as", "lists it/the", "per the", a figure or open/closed qualified by "when I went"
  FAIL  a data site named as where a number came from, no parentheses: "the average rate on Cheapflights", "Numbeo puts"
        (a site the reader books or plans with, GetYourGuide, Google Maps, Busbud, is a tool and is never flagged)
  FAIL  a date of his visit (Month + day in a first-person sentence) or a weekday something happened to him
        ("ours fell on a Friday"); WARN a weekday in a first-person sentence that also says what goes on that day
        (Krushevo: "I first arrived early on a Sunday morning, and there was a small farmers market going on")
  WARN  the month or season of his visit named more than once on a page (the itinerary may name it twice, 7b)
  FAIL  first-person rate above his finished pages for the type; WARN "you" rate below
  WARN  companions ("my friend", "from the hostel", "people from the tour", "split up", "met up")
  WARN  paragraphs that open on I / We / My (diary openers) above 30%
  WARN  required headings for the type missing (guide: Getting to, ... Itself, Where to Eat, Where to Stay)
  WARN  a local-currency price with no USD in the same sentence (--currency TND, default TND)
Exit code 1 when any FAIL. Limits come from the measured table in the standard (section 3); change them there first.
Every FAIL rule is held at 0 on his finished pages (serbia, north-macedonia, armenia, greece, turkiye); the tests in
tools/test_standard_check.py run them. Text inside quotation marks (someone else's words) is not checked for dates.
"""
import io, re, sys

LIMITS = {  # type: (max I per 1k, min you per 1k); "themed" (Star Wars) has no finished model and takes the guide's
    "guide": (20, 8), "itinerary": (19, 8), "top10": (20, 8), "daytrip": (17, 8), "experience": (18, 8), "themed": (20, 8),
    "index": (40, 0)}
REQUIRED = {"guide": [r"Getting to ", r"Itself", r"Where to Eat", r"Where to Stay"],
            "daytrip": [r"Overview|Getting to |Itself"], "experience": [r"Overview", r"What to Bring"],
            "top10": [r"^1\. ", r"^10\. "], "itinerary": [], "themed": [], "index": []}
VISIT_MONTH_MAX = {"itinerary": 2}   # 7b: once in the route lead, and When to Visit may say it again; every other type once
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
DAYS = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday"
# first person, any case, with the plural possessives ("Ours fell on a Friday"); "US" (the country) is not "us"
FIRST = r"\b(?:I|I['’](?:d|m|ve|ll)|[Mm]y|[Mm]e|[Mm]ine|[Ww]e|[Ww]e['’](?:d|re|ve|ll)|[Oo]ur|[Oo]urs|[Uu]s)\b"
WE = r"\b(?:[Ww]e|[Ww]e['’](?:d|re|ve|ll)|[Oo]ur|[Oo]urs|[Uu]s)\b"
# provenance talk (rule 3 of section 2): the phrases that say where a figure came from instead of stating it
PROVENANCE = (r"\b[Aa]ccording to\b|\bas of (%s|20\d\d|early|late|mid)|which is what I paid|\b(is|are|was) reported to\b"
              r"|\breported in (%s)|\b[Pp]er the\b|that page predates|\bI couldn't find\b|\bcalls it\b"
              r"|\b(commonly|usually|often|generally|widely|typically|normally) listed (online )?(as|at)\b"
              r"|\blists (it|them|the)\b")
# a figure or an open/closed state qualified by his visit ("20 TND when I went", "It was open when I went"); his
# finished pages use "when I visited" for a scene ("covered in white blossoms when I went"), which is fine
FIGURE = r"(\$ ?\d|€ ?\d|£ ?\d|\b\d[\d,.]* ?(TND|dinars?|denars?|lira|dram|euros?|dollars?|lek|KM|dinar)\b|\b\d{1,2}(:\d\d)? ?[AP]M\b|\b(open|closed|shut|free)\b)"
WHEN_I_WENT = FIGURE + r"[^.;!?]{0,25}\bwhen (I|we) (went|visited|was there|were there|was here|were here)\b"
# data sites: named in a sentence, they are a citation, not a tool (a booking or planning site is section 2 rule 5)
DATA_SITES = (r"Cheapflights|Kayak|Skyscanner|Expedia|Momondo|Google Flights|Numbeo|Rome2Rio|Wikipedia|TripAdvisor|"
              r"Tripadvisor|Lonely Planet|Booking(?:\.com)?|Hostelworld|Agoda|Rentalcars(?:\.com)?|Statista|Budget Your Trip")
SITE_AS_SOURCE = (r"\b(on|from|at|per|via|by|in) (%s)\b|\b(%s)['’]?s? (lists|puts|shows|says|quotes|reports|rates|ranks|"
                  r"estimates|gives|has it|prices)\b" % (DATA_SITES, DATA_SITES))
NUMBER = r"\d|\b(one|two|three|four|five|six|seven|eight|nine|ten|dozen|hundred)\b"
BOOK_VERB = r"\b(book|booked|reserve|reserved|buy|bought|download|app)\b"
# the month or season of his visit
SEASON = r"(?:(?:early|mid-?|late) )?(?:%s|spring|summer|fall|autumn|winter)" % "January|February|March|April|May|June|July|August|September|October|November|December"
VISIT_MONTH = (r"\b(?:I|[Ww]e)\b (?:visited|went|was|were|came|spent|traveled|travelled|arrived|did|took|stayed|flew)\b"
               r"[^.;:!?]{0,50}?\b(?:in|during|at the end of|at the start of|at the beginning of)\s+(?:the )?" + SEASON + r"\b"
               r"|\b[Ii]n (?:the )?" + SEASON + r"(?: \d{4})?, (?:I|[Ww]e)\b")
QUOTED = r'"[^"]{1,200}"|“[^”]{1,200}”'


def guess_type(name):
    n = name.lower()
    if "itinerary" in n or "itin" in n: return "itinerary"
    if "top-10" in n or "top10" in n: return "top10"
    if "index" in n: return "index"
    if "day-trip" in n: return "daytrip"
    if "star-wars" in n: return "themed"      # a themed guide, not a tour: no "What to Bring" (plan section 6.7)
    if "tour" in n or "cruise" in n: return "experience"
    return "guide"


def load(path):
    """-> (paragraph texts, heading texts, raw text with citation markers kept as [[CITE:label]])"""
    s = open(path, encoding="utf-8").read()
    if path.lower().endswith((".html", ".htm")):
        s = re.sub(r"<(script|style|svg|nav|footer)\b.*?</\1>", "", s, flags=re.S)
        i = s.find("<h1"); s = s[i:] if i >= 0 else s
        j = s.find('id="explore-more"'); s = s[:j] if j > 0 else s
        s = re.sub(r'<figure class="(citymap-fig|itinerary-map).*?</figure>', "", s, flags=re.S)
        s = re.sub(r'<div class="(tour-box|toc-[a-z]+|f-card|f-box|bc[ "]).*?</div>', "", s, flags=re.S)
        s = re.sub(r"\(\s*<a\b[^>]*href=\"(https?://[^\"]*)\"[^>]*>([^<]{2,60})</a>\s*\)",
                   lambda m: m.group(0) if re.search(r"google\.[a-z.]+/maps|goo\.gl|maps\.app", m.group(1)) else " [[CITE:%s]] " % m.group(2), s)
        heads = [re.sub(r"<[^>]+>", "", h).strip() for h in re.findall(r"<h[23]\b[^>]*>(.*?)</h[23]>", s, flags=re.S)]
        heads += [re.sub(r"<[^>]+>", "", h).strip() for h in re.findall(r'<div class="[^"]*(?:v-head|day-head)[^"]*"[^>]*>(.*?)</div>', s, flags=re.S)]
        blocks = re.findall(r"<(?:p|li)\b[^>]*>(.*?)</(?:p|li)>", s, flags=re.S)
        paras = [re.sub(r"\s+", " ", re.sub(r"&[a-z#0-9]+;", " ", re.sub(r"<[^>]+>", " ", b))).strip() for b in blocks]
    else:
        s = re.sub(r"\A---.*?\n---\n", "", s, flags=re.S)
        s = re.sub(r"^<<<\n.*?^>>>\n", "", s, flags=re.S | re.M)
        s = re.sub(r"\(\s*\[([^\]]{2,60})\]\((https?://[^)\s]+)\)\s*\)",
                   lambda m: m.group(0) if re.search(r"google\.[a-z.]+/maps|goo\.gl|maps\.app", m.group(2)) else " [[CITE:%s]] " % m.group(1), s)
        s = re.sub(r"\[([^\]]+)\]\((?:[^()\s]|\([^()\s]*\))+\)", r"\1", s)
        heads = [re.sub(r"\s*\{#[^}]*\}", "", h).strip() for h in re.findall(r"^#{2,3} (.+)$", s, flags=re.M)]
        heads += [h.split("|")[-1].strip() for h in re.findall(r"^=(?:SECTION|DAY) (.+)$", s, flags=re.M)]
        s = re.sub(r"^=[A-Z]+.*$", "", s, flags=re.M)      # the itinerary source's =SECTION / =DAY / =PHOTO marker lines
        paras = [re.sub(r"[*_]", "", b).strip() for b in re.split(r"\n\s*\n|\n(?=- )", s)
                 if b.strip() and not re.match(r"\s*(#|=|\[PHOTO|\[MAP|> )", b)]
        paras = [re.sub(r"^- ", "", p) for p in paras]
    return [p for p in paras if p], heads


def sentences(text):
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+(?=[A-Z\[\"“])", text) if x.strip()]


def check(path, typ, currency):
    paras, heads = load(path)
    text = " ".join(paras)
    words = len(re.sub(r"\[\[CITE:[^\]]*\]\]", "", text).split()) or 1
    per = lambda n: round(n / words * 1000, 1)
    i_rate = per(len(re.findall(r"\b(I|I'd|I'm|I've|I'll|my|My|me)\b", text)))
    you_rate = per(len(re.findall(r"\b(you|You|you'll|You'll|your|Your|you're|You're|you'd)\b", text)))
    we_rate = per(len(re.findall(WE, text)))
    excl = per(text.count("!"))
    fails, warns, visit_months = [], [], []
    for s in sentences(text):
        for m in re.finditer(r"\[\[CITE:([^\]]*)\]\]", s):
            fails.append(("source cited in the sentence", "(%s) … %s" % (m.group(1), s[:110])))
        if re.search(PROVENANCE % (MONTHS, MONTHS), s) or re.search(WHEN_I_WENT, s):
            fails.append(("provenance talk", s[:140]))
        if re.search(SITE_AS_SOURCE, s) and re.search(NUMBER, s) and not re.search(BOOK_VERB, re.sub(DATA_SITES, "", s), re.I):
            fails.append(("source named in the sentence", s[:140]))
        if re.search(VISIT_MONTH, s):
            visit_months.append(s[:140])
        own = re.sub(QUOTED, " ", s)                  # someone else's words carry no date of his
        first = re.search(FIRST, own)
        if first and re.search(r"\b(%s) \d{1,2}\b" % MONTHS, own):
            fails.append(("date of his visit", s[:140]))
        if first and re.search(r"\b(on|On|last|that|a|A|for|until|to) (a |the )?(%s)\b(?!s)" % DAYS, own) and not re.search(r"\b(closed|shut|open|avoid|Avoid|every|leaves?|runs?|departs?) [^.]{0,30}(%s)" % DAYS, own):
            if not re.search(r"\b(fell|falls|landed|happened|was|were) on (a |the )?(%s)" % DAYS, own) and re.search(
                    r"\b(market|closed|shut|open|quiet|deserted|empty|busy|crowded|packed|holiday|prayers?|service|mass)\b", own):
                warns.append(("weekday in a first-person sentence (advice or diary?)", s[:140]))
            else:
                fails.append(("weekday of his visit", s[:140]))
        if not re.search(r"recommend|pointed me", s) and re.search(r"\bmy friend\b|\ba friend from\b|from (the|my) hostel\b|father and daughter|people from (the|my) (tour|desert tour)|\bsplit up\b|\bmet up\b|\btravelers? (from|who)\b.*\b(I|we)\b", s):
            warns.append(("companion", s[:140]))
        if currency and re.search(r"\b\d[\d,.]* ?%s\b" % currency, s) and "$" not in s:
            warns.append(("price without USD", s[:120]))
    if len(visit_months) > VISIT_MONTH_MAX.get(typ, 1):
        for x in visit_months: warns.append(("month or season of the visit named %d times" % len(visit_months), x))
    openers = sum(1 for p in paras if re.match(r"(I|We|My|On my|After|Then I|Next,? I|From there,? (I|we))\b", p))
    share = round(openers / max(1, len(paras)) * 100)
    lim_i, lim_you = LIMITS[typ]
    if i_rate > lim_i: fails.append(("first-person rate", "I/1k = %s, his %s pages run at or under %s" % (i_rate, typ, lim_i)))
    if you_rate < lim_you: warns.append(("second-person rate", "you/1k = %s, his pages run at or over %s" % (you_rate, lim_you)))
    if share > 30: warns.append(("diary openers", "%d%% of paragraphs and bullets open on I / We / My / After" % share))
    if excl == 0 and words > 1500: warns.append(("no exclamation mark", "his pages run 0.4 to 2.7 per 1,000 words"))
    for rx in REQUIRED[typ]:
        if not any(re.search(rx, h) for h in heads): warns.append(("heading missing", "nothing matches /%s/" % rx))
    return dict(words=words, i=i_rate, you=you_rate, we=we_rate, excl=excl, openers=share, fails=fails, warns=warns, heads=heads)


def main():
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    args = sys.argv[1:]
    measure = "--measure" in args
    typ = args[args.index("--type") + 1] if "--type" in args else None
    cur = args[args.index("--currency") + 1] if "--currency" in args else "TND"
    files = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--type", "--currency"))]
    bad = 0
    if measure: print("%-34s %6s %6s %6s %6s %5s %8s" % ("page", "words", "I/1k", "you/1k", "we/1k", "!/1k", "openers%"))
    for f in files:
        t = typ or guess_type(f.replace("\\", "/").split("/")[-1])
        r = check(f, t, None if measure else cur)
        if measure:
            print("%-34s %6d %6s %6s %6s %5s %8s" % (f.replace("\\", "/").split("/")[-1][:34], r["words"], r["i"], r["you"], r["we"], r["excl"], r["openers"])); continue
        print("\n== %s  (%s)  %d words | I %s  you %s  we %s  ! %s per 1k | diary openers %d%%" % (f, t, r["words"], r["i"], r["you"], r["we"], r["excl"], r["openers"]))
        for kind in sorted({k for k, _ in r["fails"]}):
            items = [x for k, x in r["fails"] if k == kind]
            print("  FAIL %s x%d" % (kind, len(items)))
            for x in items[:6]: print("       - " + x)
            if len(items) > 6: print("       … %d more" % (len(items) - 6))
        for kind in sorted({k for k, _ in r["warns"]}):
            items = [x for k, x in r["warns"] if k == kind]
            print("  warn %s x%d" % (kind, len(items)))
            for x in items[:4]: print("       - " + x)
        if not r["fails"] and not r["warns"]: print("  clean")
        bad += bool(r["fails"])
    sys.exit(1 if bad and not measure else 0)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Google autocomplete harvester for keyword maps (roadmap step R6, 2026-11-07; Python port 2026-12-15).

The same tool as tools/keyword_suggest.ps1, for every OS: a Claude cloud session (Linux, no PowerShell) and the Mac. Same
input, same requests, same JSONL out, so tools/keyword_summarize.py reads either.

    python tools/keyword_suggest.py --seeds .tmp/keywords/raw/kotor.seeds.txt --out .tmp/keywords/raw/kotor.jsonl
                                    [--delay-ms 150] [--no-expand]
    python tools/keyword_summarize.py .tmp/keywords/raw/kotor.jsonl

Free source, no account: suggestqueries.google.com, the list the search box shows. Generic browser User-Agent only.
NEVER put an email address or any of Kevin's details in a request.

Seeds file: one seed per line ("kotor", "things to do in kotor", "kotor to perast"); blank lines and # lines skipped.
For each seed it asks for the seed, the question prefixes (how/what/is/...) and the suffixes (" vs", " or", " to", ...),
unless --no-expand. Each request is one JSONL line {"seed","query","suggestions":[...]} in Google's order (order = rough
relative popularity). A request that fails three times is written with no suggestions, as the PowerShell version does.
"""
import argparse
import json
import sys
import time
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
PREFIXES = ["how", "what", "is", "are", "can you", "do you need", "best", "where", "when", "why", "which"]
SUFFIXES = [" ", " vs", " or", " to", " from", " in", " for", " with", " without", " worth"]
URL = "https://suggestqueries.google.com/complete/search?client=firefox&hl=en&gl=us&q="


def queries(seed, expand=True):
    out = [seed]
    if expand:
        out += ["%s %s" % (p, seed) for p in PREFIXES]
        out += [seed + s for s in SUFFIXES]
    return out


def suggest(q, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(URL + urllib.parse.quote(q, safe=""), headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                return list(json.loads(r.read().decode("utf-8", "replace"))[1])
        except Exception:
            time.sleep(1.5 * (i + 1))
    return []


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--delay-ms", type=int, default=150)
    ap.add_argument("--no-expand", action="store_true")
    a = ap.parse_args(argv)
    with open(a.seeds, encoding="utf-8-sig") as f:
        seeds = [s.strip() for s in f if s.strip() and not s.strip().startswith("#")]
    n = 0
    with open(a.out, "w", encoding="utf-8", newline="\n") as w:
        for seed in seeds:
            for q in queries(seed, not a.no_expand):
                w.write(json.dumps({"seed": seed, "query": q, "suggestions": suggest(q)}, ensure_ascii=False,
                                   separators=(",", ":")) + "\n")
                w.flush()
                n += 1
                time.sleep(a.delay_ms / 1000)
    print("wrote %d queries for %d seeds to %s" % (n, len(seeds), a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())

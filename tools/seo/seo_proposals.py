# -*- coding: utf-8 -*-
"""Generate SEO title / H1 / description proposals for review (writes nothing to the site).

Grounded in each page's own content: the country name from the H1 and the city names from
its <h2> section headings, so the long-tail terms in the title are places the page actually
covers rather than a template guess.

    py tools/seo/seo_proposals.py   -> .tmp/seo_proposals.json + a printed summary
"""
import html, json, re, subprocess, sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import os
# tools/seo/<this file> -> the site root. Run from anywhere: the paths below are relative to the root.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))

SKIP_SECTIONS = {"general", "other places to consider", "other", "other towns",
                 "other places", "day trips", "itinerary", "getting around",
                 "explore more"}   # the related-article cards' heading (Serbia launch, 2026-11-13: "Belgrade & Explore More")
BRAND = "getawayguide"
TITLE_MAX = 60


def txt(h):
    # unescape: heading markup carries &amp;/&#39;, and those must never reach a <title>
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", h))).strip()


NOT_A_PLACE = re.compile(r"^(day trip|other|general|getting|itinerary|where |what |how |"
                         r"when |why |tips|planning|logistics|food|budget|explore more)", re.I)   # Explore More: the related-article cards (2026-11-13)


def place_names(headings, country):
    """Section headings reduced to the place name a searcher would actually type."""
    out = []
    for h in headings:
        h = re.sub(r"\s*\([^)]*\)", "", h).strip()          # drop "(Fraser Island)" asides
        if NOT_A_PLACE.match(h) or len(h) > 26 or not h:
            continue
        # "Albanian Riviera - Himarë" -> prefer the segment that isn't just the country again
        parts = [p.strip() for p in re.split(r"\s*[–—-]\s*", h) if p.strip()]
        if len(parts) > 1:
            root = country.lower()[:5]
            parts = [p for p in parts if not p.lower().startswith(root)] or parts
            h = parts[-1]
        # drop a heading that just restates one already picked ("Coron" then
        # "Coron to El Nido Boat Tour") - it burns title characters for no new term
        if h and not any(p.lower() in h.lower() or h.lower() in p.lower() for p in out):
            out.append(h)
    return out


def build_title(country, cities):
    """Lead with the keyword, then as many real place names as fit in ~60 chars."""
    for n in (3, 2, 1, 0):
        picks = cities[:n]
        if picks:
            # a name that already contains "&" ("Canggu & Seminyak") would give
            # "Canggu & Seminyak & Ubud" - fall back to commas throughout
            joiner_ok = not any("&" in p for p in picks)
            if len(picks) == 1:
                places = picks[0]
            elif joiner_ok:
                places = ", ".join(picks[:-1]) + " & " + picks[-1]
            else:
                places = ", ".join(picks)
            t = "%s Travel Guide: %s" % (country, places)
        else:
            t = "%s Travel Guide" % country
        if len(t) <= TITLE_MAX or n == 0:
            return t


def main():
    os.chdir(ROOT)
    import git_history          # `git ls-files` answers nothing without history: stop rather than propose for no page
    git_history.require(ROOT, "seo_proposals.py")
    files = sorted(f for f in subprocess.run(
        ["git", "ls-files", "*/field-notes.html"], capture_output=True, text=True
    ).stdout.split() if not f.startswith(("Drafts/", "archive/")))   # git's * crosses slashes

    dates = json.load(open(".tmp/seo_dates.json", encoding="utf-8"))
    out = []
    for f in files:
        s = open(f, encoding="utf-8", errors="replace").read()
        if 'http-equiv="refresh"' in s:      # retired field notes: a redirect stub, no title to propose
            continue
        h1 = txt(re.search(r"<h1[^>]*>(.*?)</h1>", s, re.S).group(1))
        # The H1 is where the country name comes from, but this script has already RUN once
        # and rewrote those H1s to "<Country> Travel Guide". Without stripping that suffix a
        # re-run yields "Albania Travel Guide Travel Guide" and would corrupt every page it
        # already fixed. Keep the generator idempotent.
        h1 = re.sub(r"\s+Travel Guide$", "", h1).strip()
        cities = place_names([txt(m.group(1))
                              for m in re.finditer(r"<h2[^>]*>(.*?)</h2>", s, re.S)], h1)
        cur_t = txt(re.search(r"<title>(.*?)</title>", s, re.S).group(1))
        d = re.search(r'<meta[^>]*name="description"[^>]*content="(.*?)"', s, re.S)
        cur_d = txt(d.group(1)) if d else ""
        d0 = dates.get(f, {})
        out.append({
            "file": f, "country": h1, "cities": cities,
            "title_old": cur_t, "title_new": build_title(h1, cities),
            "h1_old": h1, "h1_new": "%s Travel Guide" % h1,
            "desc_old": cur_d, "desc_len": len(cur_d),
            "desc_flag": ("TOO LONG" if len(cur_d) > 160 else
                          "THIN" if len(cur_d) < 70 else "ok"),
            "published": d0.get("published", ""), "modified": d0.get("content_modified", ""),
        })

    json.dump(out, open(".tmp/seo_proposals.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    print("%-14s %-62s %s" % ("country", "proposed <title>", "len"))
    for r in out:
        print("%-14s %-62s %3d" % (r["country"][:14], r["title_new"][:62], len(r["title_new"])))
    print("\nover %d chars: %d" % (TITLE_MAX, sum(1 for r in out if len(r["title_new"]) > TITLE_MAX)))
    print("descriptions:  ok %d | thin %d | too long %d"
          % (sum(1 for r in out if r["desc_flag"] == "ok"),
             sum(1 for r in out if r["desc_flag"] == "THIN"),
             sum(1 for r in out if r["desc_flag"] == "TOO LONG")))
    print("\nwrote .tmp/seo_proposals.json")


if __name__ == "__main__":
    main()

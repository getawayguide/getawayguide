#!/usr/bin/env python3
"""
gen_sitemap.py — generate sitemap.xml for getawayguide.io and register it in robots.txt.

Walks live HTML pages (excludes Drafts/, .tmp/, .git/, and robots-disallowed pages),
emits clean URLs, and uses each file's last git-commit date as <lastmod>.

Usage: python tools/gen_sitemap.py
Re-run any time you add/rename pages (or wire it into the publish flow).
"""
import os, glob, subprocess, datetime, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOMAIN = "https://getawayguide.io"
EXCLUDE = {"editor.html", "404.html"}   # private/tool pages, and the noindex 404
TODAY = datetime.date.today().isoformat()

def rel(p): return os.path.relpath(p, ROOT).replace("\\", "/")

def url_for(r):
    if r == "index.html": return DOMAIN + "/"
    if r.endswith("/index.html"): return "%s/%s/" % (DOMAIN, r[:-len("/index.html")])
    return "%s/%s" % (DOMAIN, r)

def priority(r):
    if r == "index.html": return "1.0"
    if r in ("destinations.html", "posts.html", "resources.html"): return "0.8"
    if r.endswith("field-notes.html") or r.endswith("/index.html"): return "0.7"
    if r.endswith(".html") and "/" in r: return "0.6"   # article sub-pages
    if r in ("contact.html", "privacy.html"): return "0.3"
    return "0.6"

def changefreq(r):
    if r in ("index.html", "destinations.html", "posts.html"): return "weekly"
    if r in ("contact.html", "privacy.html", "about.html"): return "yearly"
    return "monthly"

def git_lastmod(path):
    # no history (the cloud box ships without .git) would make every <lastmod> today without a word: stop instead
    import git_history
    git_history.require(ROOT, "gen_sitemap.py")
    try:
        out = subprocess.run(["git", "-C", ROOT, "log", "-1", "--format=%cs", "--", rel(path)],
                             capture_output=True, text=True, timeout=15).stdout.strip()
        return out or TODAY
    except Exception:
        return TODAY

def robots_disallows():
    """The paths robots.txt tells crawlers to stay out of.

    Read rather than hardcoded, so the sitemap can never contradict robots
    again. It used to: the exclude list named Drafts/, .tmp/ and .git/ but not
    archive/, so every regeneration published 48 archive URLs that robots.txt
    forbids. That is a "Submitted URL blocked by robots.txt" error in Search
    Console, and archive/ is a duplicate of every live page, which is the last
    thing to hand a crawler.
    """
    rp = os.path.join(ROOT, "robots.txt")
    if not os.path.exists(rp):
        return []
    out = []
    for line in open(rp, encoding="utf-8"):
        line = line.split("#")[0].strip()
        if line.lower().startswith("disallow:"):
            v = line.split(":", 1)[1].strip().lstrip("/")
            if v:
                out.append(v)
    return out


DISALLOW = robots_disallows()

pages = []
for p in glob.glob(os.path.join(ROOT, "**", "*.html"), recursive=True):
    r = rel(p)
    # tools/ holds helper pages (ig_post_page.html, 2026-11-07), never site content
    if r.startswith(("Drafts/", ".tmp/", ".git/", "tools/", "_content/", "workflows/", "assets/")): continue
    if os.path.basename(r) in EXCLUDE: continue
    if any(r == d or r.startswith(d) for d in DISALLOW): continue
    # a retired page's redirect stub (retire_field_notes.py) is noindex: the page it sends readers to is listed
    src = open(p, encoding="utf-8", errors="replace").read()
    if 'http-equiv="refresh"' in src: continue
    # a page that asks not to be indexed (links.html, the Instagram bio page) must not be submitted either:
    # Search Console reports that as "Submitted URL marked noindex"
    if re.search(r'<meta[^>]+name=["\']robots["\'][^>]+noindex', src, re.I): continue
    pages.append(r)
pages.sort(key=lambda r: (r != "index.html", r))   # homepage first

lines = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
for r in pages:
    lines += ["  <url>",
              "    <loc>%s</loc>" % url_for(r),
              "    <lastmod>%s</lastmod>" % git_lastmod(os.path.join(ROOT, r)),
              "    <changefreq>%s</changefreq>" % changefreq(r),
              "    <priority>%s</priority>" % priority(r),
              "  </url>"]
lines.append("</urlset>")
open(os.path.join(ROOT, "sitemap.xml"), "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
print("Wrote sitemap.xml with %d URLs" % len(pages))

# register sitemap in robots.txt (idempotent)
rp = os.path.join(ROOT, "robots.txt")
robots = open(rp, encoding="utf-8").read() if os.path.exists(rp) else "User-agent: *\n"
if "Sitemap:" not in robots:
    if not robots.endswith("\n"): robots += "\n"
    robots += "\nSitemap: %s/sitemap.xml\n" % DOMAIN
    open(rp, "w", encoding="utf-8", newline="\n").write(robots)
    print("Added Sitemap line to robots.txt")
else:
    print("robots.txt already references a sitemap")

"""Berlin Startup Jobs RSS feeds -> shared rows. Berlin only (country-specific, off by default).

berlinstartupjobs.com is a WordPress site; each category has an RSS feed, for example
https://berlinstartupjobs.com/engineering/feed/ . Its robots.txt allows everything outside /wp-admin/,
and its terms for job postings say ads are public and may be read by crawlers. One request per feed.

    <item><title>Role // Company</title><link>...</link><pubDate>RFC 822</pubDate>
          <category>...</category> (several) <description>teaser HTML</description></item>

The site sometimes answers scripts with a bot-protection page instead of the feed. The scanner then
raises SourceBlocked and the scan reports it; it never tries to get around the check.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from .common import ScanContext, SourceInfo, clean_html, employment_of, http_get

INFO = SourceInfo("berlin_startup_jobs", "Berlin Startup Jobs category RSS feeds", region="DE (Berlin)",
                  terms_note="robots.txt allows the feeds; ads are public per the site's terms")


def split_title(title: str) -> tuple[str, str]:
    """'Backend Engineer // Demo GmbH' -> ('Backend Engineer', 'Demo GmbH')."""
    role, sep, company = (title or "").rpartition("//")
    return (role.strip(), company.strip()) if sep else ((title or "").strip(), "")


def parse_feed(xml_text: str) -> list[dict]:
    """Rows from one RSS document, with a `_when` datetime (None when the date is unreadable)."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise RuntimeError(f"feed is not XML ({e}); the site may have changed") from e
    rows = []
    for it in root.iter("item"):
        role, company = split_title(it.findtext("title") or "")
        cats = [c.text or "" for c in it.findall("category")]
        try:
            when = parsedate_to_datetime(it.findtext("pubDate") or "")
        except (TypeError, ValueError):
            when = None
        teaser = clean_html(it.findtext("description") or "").replace("Read more »", "").strip()
        rows.append({"url": (it.findtext("link") or "").strip(), "title": role, "company": company,
                     "location": "Berlin", "description": teaser + ("\nTags: " + ", ".join(cats) if cats else ""),
                     "refnr": "", "posted": when.date().isoformat() if when else "", "term": "berlin_startup_jobs",
                     "source": "berlin_startup_jobs", "employment": employment_of(role + " " + " ".join(cats)),
                     "company_size": "", "_when": when})
    return rows


def collect(ctx: ScanContext) -> list[dict]:
    since = datetime.now(timezone.utc) - timedelta(days=ctx.since_days)
    out = []
    for feed in ctx.source_cfg("berlin_startup_jobs").get("feeds") or []:
        r = http_get(ctx, feed)
        r.raise_for_status()
        for row in parse_feed(r.text):
            when = row.pop("_when")
            if when is None or when >= since:
                out.append(row)
    return out

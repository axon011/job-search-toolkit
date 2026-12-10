"""munich-startup.de job board -> shared rows. Munich only (country-specific, off by default).

The Munich startup platform lists startup job ads at https://www.munich-startup.de/jobs/stellenangebote .
Its robots.txt allows everything but /api/. The page is server-rendered; each ad is a card

    <a class="card-msp-base ..." href="/jobs/anzeige/<id>"> company, title, level, employment, start </a>

with the texts in that order (checked 2026-12-10). Cards carry no posting date, so the scan window does
not apply here; triage skips ads you already evaluated. Many ads are internships, working-student and
sales roles, which the variant filters sort out.
"""
from __future__ import annotations

import html
import re

from .common import ScanContext, SourceInfo, employment_of, http_get

BASE = "https://www.munich-startup.de"
INFO = SourceInfo("munich_startup", "munich-startup.de job board (server-rendered list page)", region="DE (Munich)",
                  terms_note="robots.txt allows /jobs; no terms clause on automated reading found")
CARD_RE = re.compile(r'<a[^>]*class="card-msp-base[^"]*"[^>]*href="(/jobs/anzeige/(\d+)[^"]*)"[^>]*>(.*?)</a>', re.S)
TEXT_RE = re.compile(r">([^<>]+)<")


def parse_cards(page_html: str) -> list[dict]:
    """Rows from one list page. Raises RuntimeError when the page has no cards at all, so a layout
    change shows up as an error and not as a quiet day."""
    rows = []
    for href, ad_id, inner in CARD_RE.findall(page_html or ""):
        parts = [html.unescape(x).strip() for x in TEXT_RE.findall(">" + inner + "<") if x.strip()]
        if len(parts) < 2:
            continue
        company, title, labels = parts[0], parts[1], parts[2:]
        rows.append({"url": BASE + href, "title": title, "company": company, "location": "Munich",
                     "description": "Board labels: " + " / ".join(labels), "refnr": ad_id, "posted": "", "term": "munich_startup",
                     "source": "munich_startup", "employment": employment_of(" ".join(labels) + " " + title),
                     "company_size": ""})
    if not rows:
        raise RuntimeError("no job cards in the page (layout changed?)")
    return rows


def collect(ctx: ScanContext) -> list[dict]:
    out = []
    # shortcut: reads the first server-rendered page only (15 of ~30 ads on 2026-12-10). upgrade: if a week of runs shows ads you missed, read the board's paging links too.
    for page in ctx.source_cfg("munich_startup").get("pages") or []:
        r = http_get(ctx, page)
        r.raise_for_status()
        out += parse_cards(r.text)
    return out

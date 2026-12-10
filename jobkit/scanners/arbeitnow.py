"""Arbeitnow public job-board API -> scan CSV.

API: GET https://www.arbeitnow.com/api/job-board-api?page=N  (no key; the site asks you not to abuse it)
Each page holds rows from several country boards (arbeitnow.com is the German one; .co.uk, .fr, .ch, .nl
are others), roughly newest first. Rows: slug, company_name, title, description (HTML), remote, url,
location, created_at (unix seconds). The full ad text comes with the row, so no page fetch is needed.

Etiquette: one request per page, `[sources] delay_seconds` apart, stop as soon as a page is entirely
older than the window, stop on HTTP 401/403/407/429.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from .common import GERMANY_RE, ScanContext, SourceInfo, clean_html, foreign_only, http_get, keep_row

API = "https://www.arbeitnow.com/api/job-board-api"
GERMAN_HOSTS = {"www.arbeitnow.com", "arbeitnow.com", "www.arbeitnow.de", "arbeitnow.de"}
INFO = SourceInfo("arbeitnow", "Arbeitnow public job-board API (German board rows only)", region="DE",
                  terms_note="free public API; the site asks you not to abuse it")


def is_germany(job: dict) -> bool:
    """A row on the German board whose location does not name another country."""
    if urlparse(job.get("url") or "").netloc.lower() not in GERMAN_HOSTS:
        return False
    loc = job.get("location") or ""
    return not (foreign_only(loc) and not GERMANY_RE.search(loc))


def _ts(job: dict) -> datetime:
    return datetime.fromtimestamp(int(job.get("created_at") or 0), timezone.utc)


def to_row(job: dict) -> dict:
    loc = (job.get("location") or "").strip()
    if job.get("remote") and "remote" not in loc.lower():
        loc = (loc + " (remote)").strip()
    return {"url": job.get("url", ""), "title": (job.get("title") or "").strip(),
            "company": (job.get("company_name") or "").strip(), "location": loc,
            "description": clean_html(job.get("description") or ""), "refnr": job.get("slug", ""),
            "posted": _ts(job).date().isoformat(), "term": "arbeitnow", "source": "arbeitnow"}


def filter_jobs(jobs: list[dict], since: datetime, settings, all_titles: bool = False,
                stats: dict | None = None) -> list[dict]:
    """Window + Germany + shared row filter. Pure: tests drive it with saved API rows."""
    stats = stats if stats is not None else {}
    out = []
    for j in jobs:
        if _ts(j) < since:
            stats["old"] = stats.get("old", 0) + 1
            continue
        if not is_germany(j):
            stats["not_germany"] = stats.get("not_germany", 0) + 1
            continue
        row = to_row(j)
        if keep_row(row, settings, all_titles, stats):
            out.append(row)
    return out


def fetch_pages(since: datetime, max_pages: int = 15, delay: float = 1.0, *, get):
    """Yield raw rows page by page; stop when a whole page is older than `since`."""
    for page in range(1, max_pages + 1):
        r = get(page)
        if r.status_code != 200:
            raise RuntimeError(f"page {page}: HTTP {r.status_code}")
        data = r.json().get("data") or []
        if not data:
            return
        yield from data
        if all(_ts(j) < since for j in data):
            return
        time.sleep(delay)


def collect(ctx: ScanContext) -> list[dict]:
    """German-board rows inside the window, in the shared row shape (no title filter yet)."""
    since = datetime.now(timezone.utc) - timedelta(days=ctx.since_days)

    def get(page):
        return http_get(ctx, f"{API}?page={page}")
    raw = fetch_pages(since, max_pages=15, delay=0, get=get)
    return [to_row(j) for j in raw if _ts(j) >= since and is_germany(j)]

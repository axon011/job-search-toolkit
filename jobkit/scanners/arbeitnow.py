"""Arbeitnow public job-board API -> scan CSV.

API: GET https://www.arbeitnow.com/api/job-board-api?page=N  (no key; the site asks you not to abuse it)
Each page holds rows from several country boards (arbeitnow.com is the German one; .co.uk, .fr, .ch, .nl
are others), roughly newest first. Rows: slug, company_name, title, description (HTML), remote, url,
location, created_at (unix seconds). The full ad text comes with the row, so no page fetch is needed.

Etiquette: one request per page, 1 s apart by default, stop as soon as a page is entirely older than
the window, stop on HTTP 401/403/429.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from .common import GERMANY_RE, clean_html, default_out, foreign_only, keep_row, write_csv

API = "https://www.arbeitnow.com/api/job-board-api"
GERMAN_HOSTS = {"www.arbeitnow.com", "arbeitnow.com", "www.arbeitnow.de", "arbeitnow.de"}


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
            "posted": _ts(job).date().isoformat(), "term": "arbeitnow"}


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


def fetch_pages(since: datetime, max_pages: int = 15, delay: float = 1.0, get=None):
    """Yield raw rows page by page; stop when a whole page is older than `since`."""
    if get is None:
        from ..fetch import polite_get
        def get(page):
            return polite_get(f"{API}?page={page}", delay=0)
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


def run(settings, since_days: float = 1, out=None, max_pages: int = 15, all_titles: bool = False,
        echo=print) -> int:
    since = datetime.now(timezone.utc) - timedelta(days=since_days)
    stats: dict = {}
    raw = list(fetch_pages(since, max_pages))
    rows = filter_jobs(raw, since, settings, all_titles, stats)
    path = out or default_out(settings, "arbeitnow")
    n = write_csv(rows, path)
    echo(f"ARBEITNOW {since_days:g}d | {len(raw)} raw | dropped {stats} | {n} rows -> {path}")
    return 0

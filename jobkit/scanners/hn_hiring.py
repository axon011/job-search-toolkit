"""Hacker News "Ask HN: Who is hiring?" (monthly thread) -> shared rows, two requests per run.

The thread is posted by the `whoishiring` account on the first weekday of each month. The HN search
API run by Algolia (linked from https://github.com/HackerNews/API) returns it, and its items endpoint
returns the whole comment tree in one answer, so a run is two requests:

    GET https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=10
        -> hits[]: objectID, title ("Ask HN: Who is hiring? (December 2026)"), created_at
    GET https://hn.algolia.com/api/v1/items/<objectID>
        -> children[]: id, author, created_at, text (HTML)  (top-level comments = one employer each)

By convention a post starts with one line "Company | Role | Location | REMOTE/ONSITE | ...". The
parser splits that line on "|" and guesses which part is the role and which the place. Posts that do
not follow the convention keep the whole first line as the title. Each row links the HN comment.
A post is kept when its first lines match `[sources.hn_hiring] location_regex`.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from .common import ScanContext, SourceInfo, clean_html, employment_of, http_get

SEARCH = "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=10"
ITEM = "https://hn.algolia.com/api/v1/items/"
INFO = SourceInfo("hn_hiring", "Hacker News monthly 'Who is hiring?' thread (HN search API)",
                  terms_note="public HN search API; two requests per run")
TITLE_RE = re.compile(r"^ask hn: who is hiring\?", re.I)
ROLE_RE = re.compile(r"engineer|developer|scientist|research|designer|manager|architect|analyst|devops|\bsre\b|"
                     r"intern|founding|lead|head of|cto|programmer|specialist|ml\b|\bai\b|data", re.I)
WORK_MODE_RE = re.compile(r"\s*(remote|onsite|on-site|hybrid)\b", re.I)
PLACE_RE = re.compile(r"remote|onsite|on-site|hybrid|\b[A-Z][a-z]+(?:,\s*[A-Z][A-Za-z]+)+|\b(?:eu|us|uk|emea)\b", re.I)


def _bare_place(part: str) -> bool:
    """'Berlin', 'New York': short, capitalised, no digits, no role or employment word."""
    return (len(part) <= 40 and part[:1].isupper() and not re.search(r"\d|\$|€|visa|salary", part, re.I)
            and not ROLE_RE.search(part) and not employment_of(part))


def latest_thread(search: dict, now: datetime | None = None) -> dict | None:
    """The newest 'Who is hiring?' story in a search answer (skips 'Who wants to be hired?')."""
    hits = [h for h in search.get("hits") or [] if TITLE_RE.search(h.get("title") or "")]
    return max(hits, key=lambda h: h.get("created_at") or "", default=None)


def first_line(text_html: str) -> str:
    head = re.split(r"<p>|\n", text_html or "", maxsplit=1)[0]
    return clean_html(head).strip()


def split_header(line: str) -> tuple[str, str, str]:
    """(company, title, location) from 'Company | Role | Place | ...'. Best effort, never raises."""
    parts = [p.strip() for p in re.split(r"\s+\|\s+|\s*\|\s*", line or "") if p.strip()]
    if not parts:
        return "", "", ""
    company = re.sub(r"\s*\(.*?\)\s*$", "", parts[0]).strip()
    rest = parts[1:]
    title = next((p for p in rest if ROLE_RE.search(p)), "")
    others = [p for p in rest if p != title and "http" not in p]
    # A city beats a work-mode word: "Berlin | ONSITE" -> "Berlin"; "REMOTE (EU)" alone -> "REMOTE (EU)".
    city = next((p for p in others if not WORK_MODE_RE.match(p)
                 and (_bare_place(p) or ("," in p and PLACE_RE.search(p)))), "")
    mode = next((p for p in others if WORK_MODE_RE.match(p)), "")
    return company, (title or line)[:150], (city or mode)[:120]


def to_row(comment: dict, thread_title: str) -> dict:
    text = comment.get("text") or ""
    head = first_line(text)
    company, title, place = split_header(head)
    return {"url": f"https://news.ycombinator.com/item?id={comment.get('id')}", "title": title,
            "company": company, "location": place, "description": clean_html(text),
            "refnr": str(comment.get("id") or ""), "posted": (comment.get("created_at") or "")[:10],
            "term": thread_title[:60], "source": "hn_hiring", "employment": employment_of(head),
            "company_size": ""}


def filter_comments(children: list[dict], location_regex: str, since: datetime) -> list[dict]:
    """Top-level posts with text, newer than `since`, whose first lines match the location regex."""
    loc = re.compile(location_regex, re.I) if location_regex else None
    out = []
    for c in children or []:
        text = c.get("text") or ""
        if not text or (c.get("author") in (None, "")):        # deleted or dead post
            continue
        ts = c.get("created_at") or ""
        try:
            when = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            continue
        if when < since:
            continue
        if loc and not loc.search(clean_html(text[:600])):
            continue
        out.append(c)
    return out


def collect(ctx: ScanContext) -> list[dict]:
    cfg = ctx.source_cfg("hn_hiring")
    thread = latest_thread(http_get(ctx, SEARCH).json())
    if not thread:
        raise RuntimeError("no 'Ask HN: Who is hiring?' story in the search answer")
    tree = http_get(ctx, ITEM + str(thread["objectID"])).json()
    since = datetime.now(timezone.utc) - timedelta(days=float(cfg.get("max_age_days") or 31))
    kept = filter_comments(tree.get("children") or [], cfg.get("location_regex") or "", since)
    return [to_row(c, thread.get("title") or "") for c in kept]

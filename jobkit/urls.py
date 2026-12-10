"""Posting identity from a URL. The same posting reaches you under many URLs (tracking parameters,
slugs, country subdomains); every dedup step compares `jobid()` instead of the raw URL."""
from __future__ import annotations

import re

_PATTERNS = (
    (re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?#]*?-)?(\d{6,})"), "li"),
    (re.compile(r"linkedin\.com/jobs/.*?currentJobId=(\d{6,})"), "li"),
    (re.compile(r"indeed\.[a-z.]+/.*?[?&](?:jk|vjk)=([0-9a-f]{10,})", re.I), "in"),
    (re.compile(r"glassdoor\.[a-z.]+/.*?jl=(\d{6,})"), "gd"),
    (re.compile(r"xing\.com/jobs/[^/?#]*?-(\d{6,})(?=[/?#]|$)"), "xi"),
    (re.compile(r"arbeitsagentur\.de/jobsuche/jobdetail/([\w-]+)"), "ba"),
    (re.compile(r"news\.ycombinator\.com/item\?id=(\d+)"), "hn"),
    (re.compile(r"startup\.jobs/[^/?#]*?-(\d{6,})(?=[/?#]|$)"), "sj"),
)
URL_RE = re.compile(r"https?://[^\s|<>\"')\]]+")


def jobid(url: str) -> str:
    """Stable key for a posting URL: 'li<id>', 'in<jk>', ... or a slug of the URL."""
    u = (url or "").strip()
    for rx, prefix in _PATTERNS:
        m = rx.search(u)
        if m:
            return prefix + m.group(1).lower()
    u = re.sub(r"[?#].*$", "", u.lower().split("://", 1)[-1]).rstrip("/")
    u = re.sub(r"^www\.", "", u)
    return re.sub(r"[^a-z0-9]+", "-", u)[:80].strip("-")


def canonical(url: str) -> str:
    """The guest-visible form of a LinkedIn URL; other URLs unchanged."""
    m = _PATTERNS[0][0].search(url or "") or _PATTERNS[1][0].search(url or "")
    return f"https://www.linkedin.com/jobs/view/{m.group(1)}" if m else url


def urls_in(text: str) -> list[str]:
    return URL_RE.findall(text or "")


_FOREIGN_LINKEDIN = re.compile(r"https?://(?!de\.|www\.)([a-z]{2})\.linkedin\.com/", re.I)


def foreign_board(url: str, home: str = "de") -> str:
    """Country code when the URL is another country's LinkedIn board, else ''."""
    m = _FOREIGN_LINKEDIN.search(url or "")
    if not m or m.group(1).lower() == home:
        return ""
    return m.group(1).lower()

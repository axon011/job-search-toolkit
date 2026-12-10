"""Fetch a posting page and pull out the job description. Needs the `web` extra (requests, bs4).

Etiquette built in: an honest User-Agent, a delay between requests (the caller's `--delay`), a stop on
HTTP 401/403/407/429 instead of retrying, and the JD cache so a page is fetched once. LinkedIn is read
through its public guest page; nothing here logs in. Respect each site's terms (see README).
"""
from __future__ import annotations

import json
import re
import time

from .urls import canonical

UA = {"User-Agent": "jobkit/0.2 (+https://github.com/axon011/job-search-toolkit)",
      "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"}
STOP_CODES = (401, 403, 407, 429)
CLOSED_RE = re.compile(r"no longer accepting applications|es werden keine bewerbungen mehr angenommen|"
                       r"this job is no longer available|diese stelle ist nicht mehr verf(?:ü|ue)gbar", re.I)
JD_SHAPE_RE = re.compile(
    r"responsibilit|requirement|qualification|what you.ll do|what we.re looking for|your (?:role|profile|tasks)|"
    r"about the role|deine aufgaben|dein profil|ihre aufgaben|ihr profil|was du mitbringst|wir bieten|"
    r"anforderung|das bringst du mit|nice to have|must have|years of experience|berufserfahrung", re.I)
_LD = re.compile(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)
_SELECTORS = ("div.show-more-less-html__markup", "div.description__text", "section.description",
              "[class*='job-description']", "[class*='jobDescription']", "article")


class SourceBlocked(RuntimeError):
    """The site answered with a stop code. Do not retry; slow down or stop for today."""


def _requests():
    try:
        import requests
        from bs4 import BeautifulSoup
    except ImportError as e:  # pragma: no cover - depends on the environment
        raise RuntimeError("fetching needs the web extra: pip install -e '.[web]'") from e
    return requests, BeautifulSoup


def polite_get(url: str, delay: float = 2.0, timeout: float = 30, **kw):
    requests, _ = _requests()
    r = requests.get(url, headers=UA, timeout=timeout, **kw)
    if r.status_code in STOP_CODES:
        raise SourceBlocked(f"HTTP {r.status_code} from {url.split('/')[2]}")
    time.sleep(delay)
    return r


def ld_job_text(html: str) -> str:
    """Plain text of a schema.org JobPosting description embedded in the page, or ''."""
    _, BeautifulSoup = _requests()
    for m in _LD.finditer(html or ""):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        for obj in (d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []):
            if isinstance(obj, dict) and obj.get("@type") == "JobPosting" and obj.get("description"):
                return BeautifulSoup(str(obj["description"]), "html.parser").get_text("\n", strip=True)
    return ""


def fetch_page(url: str, delay: float = 2.0) -> tuple[str, dict]:
    """(jd_text, meta). Raises SourceBlocked on a stop code, RuntimeError when no JD body is found."""
    _, BeautifulSoup = _requests()
    r = polite_get(canonical(url), delay=delay)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    page = soup.get_text("\n", strip=True)
    title = (soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else "")[:120]
    text, from_container = "", False
    for sel in _SELECTORS:
        el = soup.select_one(sel)
        if el:
            t = el.get_text("\n", strip=True)
            if len(t) > len(text):
                text, from_container = t, True
    if len(text) < 600:
        t = ld_job_text(r.text)
        if len(t) >= 600:
            text, from_container = t, True
    closed = bool(CLOSED_RE.search(page[:6000]))
    if len(text) < 600:
        text, from_container = page, False
    meta = {"url": url, "title": title, "closed": "1" if closed else "0", "top": page[:6000]}
    if not closed and len(text) < 600:
        raise RuntimeError(f"no JD body ({len(text)} chars: JS-only page, login wall or removed)")
    if not closed and not from_container and len({m.group(0).lower() for m in JD_SHAPE_RE.finditer(text)}) < 2:
        raise RuntimeError("whole-page fallback with no duties/requirements section; read it by hand")
    return text, meta

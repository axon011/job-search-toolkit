"""Shared by every scanner: the row shape, the scanner interface, the writer and the source-level filters.

Every scanner returns rows with the same keys, so triage and bodyread read any source the same way:

    url,title,company,location,description,refnr,posted,term,source,employment,company_size,flag

`description` is the full ad text when the source gives it (Arbeitnow, Bundesagentur, JobSpy, startup.jobs
search results carry none), which lets bodyread gate the posting without fetching the page. `employment`
is one of EMPLOYMENT (or "" when the source does not say), `company_size` is the source's own text
("11-50", "51 to 200"), and `flag` is a note the scan adds, such as an earlier application there.

The scanner interface is small. A scanner module has:

    INFO = SourceInfo(...)              # name, what it needs, which country, which pip extra
    def collect(ctx: ScanContext) -> list[dict]   # rows in the shape above, before any filter

`collect` may raise. `jobkit.scan` runs each scanner inside a try block, times it and records the
error, so one source that is down never stops the others.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..companies import in_list
from ..config import ABROAD_REGEX, HOME_REGEX
from ..fetch import STOP_CODES, UA, SourceBlocked
from ..filters import TitleFilter

FIELDS = ["url", "title", "company", "location", "description", "refnr", "posted", "term",
          "source", "employment", "company_size", "flag"]
EMPLOYMENT = ("fulltime", "parttime", "student", "internship", "contract", "freelance")

# The Germany example regexes, used by the Germany-only boards (Arbeitnow). Every other scanner reads
# `[search] home_regex` and `abroad_regex` from your settings instead.
GERMANY_RE = re.compile(HOME_REGEX, re.I)
FOREIGN_RE = re.compile(ABROAD_REGEX, re.I)

# Pages a bot-protection service serves instead of the content. Seeing one is a stop, never a retry.
CHALLENGE_RE = re.compile(r"<title>\s*(just a moment|attention required|access denied|"
                          r"performing security verification)", re.I)

__all__ = ["FIELDS", "EMPLOYMENT", "SourceInfo", "ScanContext", "SourceBlocked", "clean_html",
           "foreign_only", "keep_row", "write_csv", "default_out", "employment_of", "http_get"]


@dataclass(frozen=True)
class SourceInfo:
    name: str
    summary: str
    needs: str = "none"          # "none", "API key (optional)", "Telegram login", ...
    region: str = "any"          # "any" or an ISO country code when the source only covers one country
    extra: str = "web"           # the pip extra that installs what it imports
    terms_note: str = ""         # what the site's terms or robots.txt allow, in a few words


@dataclass
class ScanContext:
    """What one scan run asks of every scanner."""
    settings: object
    terms: list[str]
    since_days: float = 1.0
    employment: str = "any"      # "fulltime", "student" or "any": scanners that can filter on the server do
    delay: float = 2.0
    all_titles: bool = False
    echo: object = print
    get: object = None           # injectable HTTP GET for tests: get(url, **kw) -> response
    post: object = None          # injectable HTTP POST for tests
    extra: dict = field(default_factory=dict)

    def source_cfg(self, name: str) -> dict:
        return dict(self.settings.sources.get(name) or {})


def clean_html(s: str) -> str:
    import html
    s = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", s or "", flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()


def foreign_only(location: str, home: re.Pattern | None = None, abroad: re.Pattern | None = None) -> bool:
    """True when a location names an abroad place and no home place. Germany example by default."""
    home, abroad = home or GERMANY_RE, abroad or FOREIGN_RE
    return bool(abroad.search(location or "")) and not home.search(location or "")


def _location_res(settings) -> tuple[re.Pattern | None, re.Pattern | None]:
    s = settings.search
    home, abroad = s.get("home_regex") or "", s.get("abroad_regex") or ""
    return (re.compile(home, re.I) if home else re.compile(r"(?!x)x"),
            re.compile(abroad, re.I) if abroad else None)


def abroad(row: dict, settings) -> bool:
    """The row's location is somewhere you said you do not want (settings `[search] abroad_regex`)."""
    home, away = _location_res(settings)
    return bool(away) and foreign_only(row.get("location", ""), home, away)


def keep_row(row: dict, settings, all_titles: bool = False, stats: dict | None = None) -> bool:
    """Source-level filter shared by all scanners: ghost employers, abroad rows, title drops."""
    stats = stats if stats is not None else {}
    if in_list(row.get("company", ""), settings.lists["ghost_employers"]):
        stats["ghost"] = stats.get("ghost", 0) + 1
        return False
    if abroad(row, settings):
        stats["not_home"] = stats.get("not_home", 0) + 1
        return False
    if not all_titles:
        v = TitleFilter.from_settings(settings).check(row.get("title", ""))
        if v.drop or "title-not-in-lane" in v.flags:
            stats["title"] = stats.get("title", 0) + 1
            return False
    return True


_EMPLOYMENT_WORDS = [
    ("student", r"werkstudent|working[\s-]?student|studentische|\bhiwi\b|student job"),
    ("internship", r"\bintern(?:ship)?\b|praktik|pflichtpraktikum|trainee"),
    ("freelance", r"freelance|freie mitarbeit|freiberuf|contractor\b|\bcontractors?\b"),
    ("contract", r"\bcontract\b|(?<!un)befristet|temporary"),
    ("parttime", r"part[\s-]?time|teilzeit|parttime|minijob"),
    ("fulltime", r"full[\s-]?time|vollzeit|fulltime|unbefristet|permanent"),
]


def employment_of(text: str) -> str:
    """One EMPLOYMENT word for a source's own employment label, or '' when it says nothing known.
    'Werkstudent' -> student, 'Vollzeit' -> fulltime, 'part-time' -> parttime."""
    t = (text or "").lower()
    for word, rx in _EMPLOYMENT_WORDS:
        if re.search(rx, t):
            return word
    return ""


def write_csv(rows: list[dict], out: str | Path) -> int:
    seen, uniq = set(), []
    for r in rows:
        if r["url"] and r["url"] not in seen:
            seen.add(r["url"])
            uniq.append({k: r.get(k, "") for k in FIELDS})
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    with io.open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(uniq)
    return len(uniq)


def default_out(settings, name: str) -> Path:
    return settings.scans_dir / f"{name}_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"


def check_response(r, url: str) -> None:
    """Raise SourceBlocked on a refusal status or a bot-protection page. Never work around either."""
    host = url.split("/")[2] if "//" in url else url
    if r.status_code in STOP_CODES or r.status_code == 503 and CHALLENGE_RE.search(r.text[:3000] or ""):
        raise SourceBlocked(f"HTTP {r.status_code} from {host}")
    if r.status_code == 200 and CHALLENGE_RE.search((r.text or "")[:3000]):
        raise SourceBlocked(f"bot-protection page from {host}")


def http_get(ctx: ScanContext, url: str, **kw):
    """GET with the project's User-Agent, then the ctx delay. Tests inject ctx.get instead."""
    if ctx.get is not None:
        r = ctx.get(url, **kw)
    else:
        import time

        from ..fetch import _requests
        requests, _ = _requests()
        r = requests.get(url, headers={**UA, **kw.pop("headers", {})}, timeout=kw.pop("timeout", 30), **kw)
        time.sleep(ctx.delay)
    check_response(r, url)
    return r

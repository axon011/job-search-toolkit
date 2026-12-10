"""LinkedIn / Indeed search through the JobSpy library (optional `jobspy` extra) -> scan CSV.

JobSpy (https://github.com/speedyapply/JobSpy) scrapes the public search pages of several boards.
Which boards are queried comes from `[search] sites`; this project has only been run with
"linkedin" and "indeed". LinkedIn and Indeed both restrict automated access in their terms; read
README "Scraping etiquette" before running this, keep the volume low, and stop when you get blocked.

JobSpy runs in a subprocess with a timeout, so a hung request cannot freeze a long scan. The
`company_num_employees` column (filled for some Indeed rows) feeds the startup variant's size bracket.
"""
from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
from pathlib import Path

from .common import ScanContext, SourceInfo, employment_of

INFO = SourceInfo("jobspy", "LinkedIn, Indeed, Glassdoor, Google through the JobSpy library", extra="jobspy",
                  terms_note="LinkedIn and Indeed terms restrict automated access; keep volumes small")
_SNIPPET = (
    "import sys\n"
    "from jobspy import scrape_jobs\n"
    "df = scrape_jobs(site_name=sys.argv[1].split(','), search_term=sys.argv[2], location=sys.argv[6],"
    " results_wanted=int(sys.argv[3]), hours_old=int(sys.argv[4]), country_indeed=sys.argv[7],"
    " linkedin_fetch_description=False)\n"
    "df.to_csv(sys.argv[5], index=False)\n"
)


def available() -> bool:
    import importlib.util
    return importlib.util.find_spec("jobspy") is not None


def scrape(term: str, settings, hours: int, timeout: int = 180) -> list[dict]:
    """JobSpy rows for one term, run in a subprocess. Raises RuntimeError when JobSpy fails, so the
    scan summary shows the error instead of a silent zero."""
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tf:
        path = Path(tf.name)
    try:
        s = settings.search
        # shortcut: Indeed's country is derived from search.location, so a city there breaks Indeed. upgrade: add a search.country key once anyone searches by city.
        proc = subprocess.run(
            [sys.executable, "-c", _SNIPPET, ",".join(s["sites"]), term, str(s["results_per_term"]), str(hours),
             str(path), s["location"], s["location"].lower()],
            capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(f"jobspy exit {proc.returncode}: {proc.stderr.strip()[-160:]}")
        with open(path, encoding="utf-8", errors="replace", newline="") as fh:
            return list(csv.DictReader(fh))
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"jobspy timed out after {timeout}s on {term!r}") from None
    finally:
        path.unlink(missing_ok=True)


def to_row(r: dict, term: str) -> dict:
    return {"url": r.get("job_url") or r.get("job_url_direct") or "", "title": r.get("title", ""),
            "company": r.get("company", ""), "location": r.get("location", ""),
            "description": r.get("description") or "", "refnr": r.get("id", ""),
            "posted": r.get("date_posted", ""), "term": term, "source": "jobspy",
            "employment": employment_of(r.get("job_type") or ""),
            "company_size": _nan(r.get("company_num_employees"))}


def _nan(v) -> str:
    """JobSpy's CSV writes missing values as empty strings or 'nan'."""
    s = str(v or "").strip()
    return "" if s.lower() == "nan" else s


def collect(ctx: ScanContext) -> list[dict]:
    if not available():
        raise RuntimeError("jobspy is not installed: pip install -e '.[jobspy]'")
    hours = max(1, int(ctx.since_days * 24))
    rows = []
    for i, term in enumerate(ctx.terms, 1):
        got = scrape(term, ctx.settings, hours)
        rows += [to_row(x, term) for x in got]
        ctx.echo(f"  [jobspy {i}/{len(ctx.terms)}] {term!r}: {len(got)} rows")
    return rows

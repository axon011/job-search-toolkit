"""LinkedIn / Indeed search through the JobSpy library (optional `jobspy` extra) -> scan CSV.

JobSpy (https://github.com/speedyapply/JobSpy) scrapes the public search pages of several boards.
Which boards are queried comes from `[search] sites`; this project has only been run with
"linkedin" and "indeed". LinkedIn and Indeed both restrict automated access in their terms; read
README "Scraping etiquette" before running this, keep the volume low, and stop when you get blocked.

JobSpy runs in a subprocess with a timeout, so a hung request cannot freeze a long scan, and the CSV is
rewritten after every term so a killed run keeps what it found.
"""
from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
from pathlib import Path

from .common import default_out, keep_row, write_csv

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
            print(f"  [jobspy exit {proc.returncode}] {proc.stderr.strip()[-200:]}")
            return []
        with open(path, encoding="utf-8", errors="replace", newline="") as fh:
            return list(csv.DictReader(fh))
    except subprocess.TimeoutExpired:
        print(f"  [jobspy timed out after {timeout}s]")
        return []
    finally:
        path.unlink(missing_ok=True)


def to_row(r: dict, term: str) -> dict:
    return {"url": r.get("job_url") or r.get("job_url_direct") or "", "title": r.get("title", ""),
            "company": r.get("company", ""), "location": r.get("location", ""),
            "description": r.get("description") or "", "refnr": r.get("id", ""),
            "posted": r.get("date_posted", ""), "term": term}


def run(settings, terms=None, hours=None, out=None, all_titles: bool = False, echo=print) -> int:
    if not available():
        echo("jobspy is not installed: pip install -e '.[jobspy]'")
        return 1
    terms = terms or settings.search["terms"]
    hours = hours or settings.search["hours"]
    path = out or default_out(settings, "jobspy")
    rows, stats = [], {}
    for i, term in enumerate(terms, 1):
        got = scrape(term, settings, hours)
        kept = [r for r in (to_row(x, term) for x in got) if keep_row(r, settings, all_titles, stats)]
        rows += kept
        n = write_csv(rows, path)  # rewritten after every term: a killed run keeps what it found
        echo(f"  [{i}/{len(terms)}] {term!r}: {len(got)} raw, {len(kept)} kept, {n} total")
    echo(f"JOBSPY dropped {stats} -> {path}")
    return 0

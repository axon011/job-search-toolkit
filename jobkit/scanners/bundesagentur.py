"""Bundesagentur für Arbeit "Jobsuche" API -> scan CSV with the full description.

Germany's federal job board exposes a public REST API (the key below is a fixed public value the
official web app sends, not a secret). Versions as tested by the original author in 2026: search v6,
detail v4; other versions answered 403. The detail path wants the reference number base64-encoded.

    search: GET .../pc/v6/jobs?was=<term>&wo=<place>&umkreis=<km>&veroeffentlichtseit=<days>
            -> {"stellenangebote" or "ergebnisliste": [...], "maxErgebnisse": n}
    detail: GET .../pc/v4/jobdetails/<base64(refnr)> -> {"stellenbeschreibung": "..."}

Etiquette: a delay between detail calls (default 0.5 s), stop on HTTP 401/403/429.
"""
from __future__ import annotations

import base64
import time

from .common import default_out, keep_row, write_csv

BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc"
SEARCH = BASE + "/v6/jobs"
DETAIL = BASE + "/v4/jobdetails/"
HEADERS = {"X-API-Key": "jobboerse-jobsuche", "Accept": "application/json"}


def _get(url, params=None):
    from ..fetch import UA, _requests
    requests, _ = _requests()
    return requests.get(url, headers={**UA, **HEADERS}, params=params, timeout=30)


def results_of(payload: dict) -> list[dict]:
    """The result list; the API has used both key names."""
    return payload.get("stellenangebote") or payload.get("ergebnisliste") or []


def place_of(job: dict) -> str:
    locs = job.get("stellenlokationen") or []
    if locs:
        a = (locs[0] or {}).get("adresse") or {}
        return ", ".join(x for x in (a.get("ort"), a.get("region")) if x)
    ao = job.get("arbeitsort") or {}
    return ao.get("ort", "") if isinstance(ao, dict) else ""


def to_row(job: dict, term: str) -> dict:
    ref = job.get("refnr") or job.get("referenznummer") or ""
    url = job.get("externeUrl") or job.get("externeURL") or \
        f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}"
    title = job.get("titel") or job.get("stellenangebotsTitel") or job.get("beruf") or ""
    return {"url": url, "title": title, "company": job.get("arbeitgeber") or job.get("firma") or "",
            "location": place_of(job), "description": "", "refnr": ref,
            "posted": (job.get("aktuelleVeroeffentlichungsdatum") or job.get("datumErsteVeroeffentlichung")
                       or "")[:10], "term": term}


def detail_text(payload: dict) -> str:
    return payload.get("stellenbeschreibung") or payload.get("stellenangebotsBeschreibung") or ""


def encode_ref(refnr: str) -> str:
    return base64.b64encode(refnr.encode("utf-8")).decode("ascii")


def run(settings, terms=None, where=None, radius=None, since_days: int = 7, out=None, bodies: bool = True,
        delay: float = 0.5, all_titles: bool = False, echo=print) -> int:
    terms = terms or settings.search["terms"]
    where = settings.search["location"] if where is None else where
    radius = radius or settings.search["radius_km"]
    rows, seen, stats = [], set(), {}
    for term in terms:
        params = {"was": term, "veroeffentlichtseit": since_days, "size": settings.search["results_per_term"],
                  "page": 1}
        if where and where.lower() not in ("germany", "deutschland"):
            params.update(wo=where, umkreis=radius)
        r = _get(SEARCH, params)
        if r.status_code in (401, 403, 429):
            echo(f"  stop: HTTP {r.status_code} on search; try again later")
            break
        r.raise_for_status()
        for job in results_of(r.json()):
            row = to_row(job, term)
            if row["refnr"] in seen or not keep_row(row, settings, all_titles, stats):
                continue
            seen.add(row["refnr"])
            rows.append(row)
    if bodies:
        for row in rows:
            d = _get(DETAIL + encode_ref(row["refnr"]))
            if d.status_code in (401, 403, 429):
                echo(f"  stop: HTTP {d.status_code} on detail; descriptions left empty")
                break
            if d.status_code == 200:
                row["description"] = detail_text(d.json())
            time.sleep(delay)
    path = out or default_out(settings, "bundesagentur")
    n = write_csv(rows, path)
    echo(f"BUNDESAGENTUR {len(terms)} term(s) | dropped {stats} | {n} rows -> {path}")
    return 0

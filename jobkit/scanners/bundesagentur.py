"""Bundesagentur für Arbeit "Jobsuche" API -> scan CSV with the full description.

Germany's federal job board exposes a public REST API (the key below is a fixed public value the
official web app sends, not a secret). Versions as tested by the original author in 2026: search v6,
detail v4; other versions answered 403. The detail path wants the reference number base64-encoded.

    search: GET .../pc/v6/jobs?was=<term>&wo=<place>&umkreis=<km>&veroeffentlichtseit=<days>
            -> {"stellenangebote" or "ergebnisliste": [...], "maxErgebnisse": n}
    detail: GET .../pc/v4/jobdetails/<base64(refnr)> -> {"stellenbeschreibung": "..."}

Etiquette: `[sources] delay_seconds` between calls, stop on HTTP 401/403/407/429 (no retry).
"""
from __future__ import annotations

import base64

from .common import ScanContext, SourceInfo, http_get

BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc"
SEARCH = BASE + "/v6/jobs"
DETAIL = BASE + "/v4/jobdetails/"
HEADERS = {"X-API-Key": "jobboerse-jobsuche", "Accept": "application/json"}
INFO = SourceInfo("bundesagentur", "Bundesagentur fuer Arbeit Jobsuche API, with the full ad text", region="DE",
                  terms_note="public API used by the official web app; its terms still apply")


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
                       or "")[:10], "term": term, "source": "bundesagentur"}


def detail_text(payload: dict) -> str:
    return payload.get("stellenbeschreibung") or payload.get("stellenangebotsBeschreibung") or ""


def encode_ref(refnr: str) -> str:
    return base64.b64encode(refnr.encode("utf-8")).decode("ascii")


def collect(ctx: ScanContext) -> list[dict]:
    """Search every term, then fetch each new posting's description. A stop code ends the run
    (SourceBlocked propagates); the rows found before it are lost, which is the safe side."""
    s = ctx.settings.search
    where = s["location"]
    rows, seen = [], set()
    for term in ctx.terms:
        params = {"was": term, "veroeffentlichtseit": max(1, int(ctx.since_days)),
                  "size": s["results_per_term"], "page": 1}
        if where and where.lower() not in ("germany", "deutschland"):
            params.update(wo=where, umkreis=s["radius_km"])
        r = http_get(ctx, SEARCH, params=params, headers=HEADERS)
        r.raise_for_status()
        for job in results_of(r.json()):
            row = to_row(job, term)
            if row["refnr"] and row["refnr"] not in seen:
                seen.add(row["refnr"])
                rows.append(row)
    for row in rows:
        d = http_get(ctx, DETAIL + encode_ref(row["refnr"]), headers=HEADERS)
        if d.status_code == 200:
            row["description"] = detail_text(d.json())
    return rows

"""The application ledger: one CSV row per application you sent (or prepared).

Schema (header row required; `#` lines are comments; extra columns are ignored):

    id,date_applied,company,role,track,channel,outcome,stage,notes,rejected_date,url

See docs/LEDGER.md for every column. The ledger is the memory of the whole toolkit: dedup reads it to
stop you re-applying to a company inside its cooldown, triage reads it to drop a role you already
applied for, and lane ranking reads it to learn which kinds of roles turn into interviews.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .companies import alias_keys, normalize

COLUMNS = ["id", "date_applied", "company", "role", "track", "channel", "outcome", "stage", "notes",
           "rejected_date", "url"]
REQUIRED = ["id", "date_applied", "company", "role", "outcome"]

OUTCOMES = {
    # outcome value -> dedup status
    "applied": "applied", "pending": "applied", "assessment": "applied", "interview": "applied",
    "offer": "applied", "hired": "applied", "on-hold": "applied",
    "rejected": "rejected",
    "ghosted": "ghosted", "stale": "ghosted",
    "discarded": "discarded", "withdrawn": "discarded", "closed": "discarded",
    "generated": "drafted", "generated-unsent": "drafted",
}
STAGES = ("generated", "applied", "assessment", "interview-r1", "interview-r2", "offer")


class LedgerError(ValueError):
    pass


@dataclass
class Record:
    id: str
    date: str
    company: str
    role: str
    track: str = ""
    channel: str = ""
    outcome: str = ""
    stage: str = ""
    notes: str = ""
    rejected_date: str = ""
    url: str = ""
    key: str = ""
    aliases: list[str] = field(default_factory=list)
    exact_keys: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        """applied | rejected | interviewed | ghosted | discarded | drafted | other."""
        s = OUTCOMES.get(self.outcome.strip().lower(), "other")
        if s == "rejected" and "interview" in self.stage.lower():
            return "interviewed"
        return s

    @property
    def reached_interview(self) -> bool:
        st = self.stage.strip().lower()
        return bool(re.search(r"(?:^|-)interview(?:-|$)|^offer", st)) or \
            self.outcome.strip().lower() in ("interview", "offer", "hired")


def parse_date(s: str) -> date | None:
    try:
        y, m, d = (int(x) for x in str(s).strip()[:10].split("-"))
        return date(y, m, d)
    except (ValueError, TypeError):
        return None


_DASH_GLOSS = re.compile(r"\s+[-–—]\s+")


def _head_key(raw: str) -> str:
    """'Acme - Data Platform team' -> 'acme': the employer before a ' - note'."""
    parts = _DASH_GLOSS.split(re.sub(r"\(.*?\)", " ", raw or "").strip(), maxsplit=1)
    if len(parts) < 2:
        return ""
    k = normalize(parts[0])
    return k if len(k) >= 4 else ""


def _rows(text: str):
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    return csv.DictReader(io.StringIO("\n".join(lines)))


def record_from_row(row: dict) -> Record:
    """A Record from a dict with the ledger columns (CSV and SQLite both build records here)."""
    rec = Record(id=str(row.get("id", "")), date=row.get("date_applied", "") or "", company=row["company"],
                 role=row.get("role", "") or "", track=row.get("track", "") or "",
                 channel=row.get("channel", "") or "", outcome=row.get("outcome", "") or "",
                 stage=row.get("stage", "") or "", notes=row.get("notes", "") or "",
                 rejected_date=row.get("rejected_date", "") or "", url=row.get("url", "") or "")
    rec.key = normalize(rec.company)
    rec.aliases = alias_keys(rec.company)
    rec.exact_keys = [rec.key] + [k for k in (_head_key(rec.company),) if k and k != rec.key]
    rec.aliases += [k for k in rec.exact_keys if k not in rec.aliases]
    return rec


def read(path: str | Path, strict: bool = False) -> list[Record]:
    """Ledger records. A missing file is an empty ledger (dedup then does nothing).

    strict=True raises LedgerError on a missing header column or a bad date, which is what the
    healthcheck uses; normal callers skip bad rows so one typo never stops a scan.
    """
    p = Path(path)
    if not p.exists():
        return []
    if p.suffix in (".sqlite", ".db"):
        from .store import Store
        with Store(p) as st:
            return st.records()
    reader = _rows(p.read_text(encoding="utf-8", errors="replace"))
    header = [h.strip().lower() for h in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise LedgerError(f"{p}: header is missing column(s) {missing}; expected {','.join(COLUMNS)}")
    out = []
    for n, raw in enumerate(reader, 2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        if not row.get("company"):
            continue
        if strict and not parse_date(row.get("date_applied", "")):
            raise LedgerError(f"{p}: row {n}: date_applied {row.get('date_applied')!r} is not YYYY-MM-DD")
        if strict and row.get("outcome", "").lower() not in OUTCOMES:
            raise LedgerError(f"{p}: row {n}: unknown outcome {row.get('outcome')!r}; "
                              f"use one of {sorted(OUTCOMES)}")
        rec = record_from_row(row)
        if rec.key:
            out.append(rec)
    return out


def shift_dates(text: str, newest: date) -> str:
    """Move every date in a ledger CSV by one offset so the newest date_applied lands on `newest`.

    `jobkit init --example` uses this so the synthetic ledger is always "recent" and the cooldown
    examples in the quickstart behave the same on any day. Comment lines pass through unchanged.
    """
    lines = text.splitlines()
    body = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    rows = list(csv.DictReader(io.StringIO("\n".join(body))))
    dates = [d for d in (parse_date(r.get("date_applied", "")) for r in rows) if d]
    if not dates:
        return text
    delta = newest - max(dates)
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0].keys()), lineterminator="\n")
    w.writeheader()
    for r in rows:
        for col in ("date_applied", "rejected_date"):
            d = parse_date(r.get(col, ""))
            if d:
                r[col] = (d + delta).isoformat()
        w.writerow(r)
    comments = [ln for ln in lines if ln.lstrip().startswith("#")]
    return "\n".join(comments + [out.getvalue().rstrip("\n")]) + "\n"

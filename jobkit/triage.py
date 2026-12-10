"""Triage: scan rows in, survivors out, and the URL index written BEFORE any survivor is printed.

Why the order matters: a triage whose output you read but never logged is invisible to tomorrow's
run and to the audit, so the same postings come back and some are never decided. Writing the log
first and aborting if the write fails removes that failure mode.

Per row, in order:
  1. drop a row with no URL; drop duplicate postings inside this run (same jobid)
  2. drop postings already in the evaluated log
  3. title filters (filters.TitleFilter): senior seats, off-lane titles, thesis on a full-time search
  4. drop another country's LinkedIn board, drop ghost employers from config
  5. dedup against the ledger (dedup.Dedup.posting_status): drop inside a cooldown or the same role,
     else keep with an applied-flag note
Uncertain title checks only add a flag; the JD read (bodyread) decides those.

Inputs: scan CSVs (`url,title,company,location[,description,...]`, also JobSpy's `job_url`) and
Telegram feed files (`[time] TAG https://... | title`, as written by the telegram scanner).
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import evallog
from .companies import in_list
from .filters import TitleFilter
from .urls import foreign_board, jobid

csv.field_size_limit(2**31 - 1)

FEED_LINE = re.compile(r"^\s*\[[^\]]*\]\s*\S+\s+(https?://\S+)\s*(?:\|\s*(.*))?$")


def load_feed(path: str | Path) -> list[dict]:
    """Rows {url,title,company,location,description,term} from a scan CSV or a Telegram feed file."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    rd = csv.DictReader(io.StringIO(text))
    names = [(n or "").strip().lower() for n in (rd.fieldnames or [])]
    ukey = next((k for k in ("url", "job_url", "job_url_direct", "link") if k in names), None)
    rows = []
    if ukey:
        for r in rd:
            low = {(k or "").strip().lower(): (v or "") for k, v in r.items()}
            rows.append({"url": (low.get(ukey) or low.get("job_url_direct") or "").strip(),
                         "title": low.get("title", "").strip(), "company": low.get("company", "").strip(),
                         "location": low.get("location", "").strip(),
                         "description": low.get("description", ""), "term": low.get("term", "").strip(),
                         "posted": (low.get("posted") or low.get("date_posted") or "").strip()})
        return rows
    for line in text.splitlines():
        m = FEED_LINE.match(line)
        if m:
            rows.append({"url": m.group(1).strip(), "title": (m.group(2) or "").strip(), "company": "",
                         "location": "", "description": "", "term": "telegram", "posted": ""})
    return rows


@dataclass
class Row:
    url: str
    title: str
    company: str
    location: str
    posted: str = ""
    term: str = ""
    drop: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    applied_note: str = ""
    local: bool = False


def triage(rows: list[dict], settings, dedup, evaluated: set[str]) -> tuple[list[Row], list[Row]]:
    """(kept, dropped). Pure: no file is read or written here."""
    filt = TitleFilter.from_settings(settings)
    local_rx = re.compile(settings.search["local_regex"], re.I) if settings.search["local_regex"] else None
    ghosts = settings.lists["ghost_employers"]
    seen: set[str] = set()
    kept, dropped = [], []
    for r in rows:
        u = (r.get("url") or "").strip()
        if not u:
            continue
        k = jobid(u)
        if k in seen:
            continue
        seen.add(k)
        row = Row(u, r.get("title", ""), r.get("company", ""), r.get("location", ""),
                  r.get("posted", ""), r.get("term", ""))
        if k in evaluated:
            row.drop.append("already-evaluated")
        tv = filt.check(row.title)
        row.drop += tv.drop
        row.flags += tv.flags
        cc = foreign_board(u)
        if cc:
            row.drop.append("foreign-board:" + cc)
        if row.company and in_list(row.company, ghosts):
            row.drop.append("ghost-employer")
        if not row.drop and dedup is not None:
            st, note = dedup.posting_status(row.company, row.title)
            if st == "drop":
                row.drop.append(note)
            elif st == "flag":
                row.applied_note = note
        row.local = bool(local_rx and (local_rx.search(row.location) or local_rx.search(row.title)))
        (dropped if row.drop else kept).append(row)
    return kept, dropped


def drop_reasons(dropped: list[Row]) -> Counter:
    return Counter(w.split(" ")[0].rstrip(":") for r in dropped for w in r.drop)


def log_section(kept, dropped, label, files, today: date, note: str = "") -> list[str]:
    reasons = drop_reasons(dropped)
    lines = ["", f"## {today.isoformat()} - {label}", ""]
    if note:
        lines += [note, ""]
    lines += ["Files: " + ", ".join(Path(f).name for f in files), "",
              f"**{len(kept) + len(dropped)} unique URLs -> {len(kept)} survivors -> {len(dropped)} dropped.** "
              "Drop reasons: " + ", ".join(f"{k} {v}" for k, v in reasons.most_common()), "",
              "SURVIVORS (need a JD read):", ""]
    for r in kept:
        extra = ""
        if r.flags:
            extra += f"  [title-flag: {', '.join(r.flags)}]"
        if r.applied_note:
            extra += f"  [applied-flag: {r.applied_note}]"
        lines.append(f"- {r.company[:40]} | {r.title[:80]} | {r.location[:30]} | {r.url}{extra}")
    if dropped:
        lines += ["", "DROPPED (decided at triage):", ""]
        for r in dropped:
            lines.append(f"- SKIP ({', '.join(r.drop)}) {r.company[:40]} | {r.title[:80]} | {r.url}")
    lines += ["", f"URL index ({len(kept) + len(dropped)}):", ""] + [r.url for r in kept + dropped]
    return lines


def survivor_block(kept: list[Row]) -> list[str]:
    """Printed survivors; bodyread --triage-output parses exactly this shape."""
    out = []
    for r in sorted(kept, key=lambda x: x.posted or "", reverse=True):
        notes = ""
        if r.flags:
            notes += f"title-flag: {','.join(r.flags)} | "
        if r.applied_note:
            notes += f"applied-flag: {r.applied_note} | "
        out.append(f"- {r.company[:34]} | {r.title[:88]}")
        out.append(f"    {r.location[:28]} | {r.posted} | {notes}{r.url}")
    return out


def run(files: list[str], label: str, settings, dedup, note: str = "", dry_run: bool = False,
        local_only: bool = False, today: date | None = None, out=print) -> int:
    today = today or date.today()
    rows, empty = [], []
    for f in files:
        got = load_feed(f)
        if not any(r["url"] for r in got):
            empty.append(f)
        rows += got
    if empty:
        out(f"ABORT: {len(empty)} input file(s) produced zero URLs: {', '.join(map(str, empty))}")
        out("A file with content but no parseable URL is a parser problem, not an empty scan.")
        return 2
    log = settings.evaluated_log
    kept, dropped = triage(rows, settings, dedup, evallog.evaluated_ids(log))
    if not dry_run:
        try:
            evallog.append(log, log_section(kept, dropped, label, files, today, note))
        except OSError as e:
            out(f"ABORT: could not write the URL index to {log} ({e}). Nothing printed.")
            return 2
        out(f"index written to {log}: {len(kept) + len(dropped)} URLs under '{label}'")
    out("=" * 80)
    out(f"TRIAGE {label} | {len(files)} file(s) | {len(kept) + len(dropped)} unique URLs | "
        f"{len(kept)} survivors | {len(dropped)} dropped")
    out("=" * 80)
    out("drop reasons: " + ", ".join(f"{k} {v}" for k, v in drop_reasons(dropped).most_common()))
    if dry_run:
        out("DRY RUN: nothing written, survivors withheld.")
        return 0
    shown = [r for r in kept if r.local] if local_only else kept
    out(f"\nSURVIVORS ({len(shown)}):")
    for line in survivor_block(shown):
        out(line)
    out("\nnext: jobkit bodyread --triage-output <this output saved to a file>")
    return 0

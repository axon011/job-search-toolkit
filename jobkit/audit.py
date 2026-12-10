"""Audit: does every URL in a scan or feed file have a recorded verdict?

Triage and bodyread log as they go, but a scan file can still slip through (a run killed half-way,
a file never triaged). The audit puts every URL of the given files into exactly one bucket:

  logged            a verdict line for this posting exists in the evaluated log
  dedup_blocked     the ledger blocks it (cooldown or same role): handled without a read
  title_dropped     a title rule drops it (senior seat, off-lane): handled without a read
  applied_flagged   a prior application at the company that does NOT block: still needs a verdict
  UNPROCESSED       nothing covers it: still needs a verdict

Exit code 1 when anything is applied_flagged or UNPROCESSED, so a scheduler can alert on it.
"""
from __future__ import annotations

from . import evallog
from .filters import TitleFilter
from .triage import load_feed
from .urls import jobid

BUCKETS = ("logged", "dedup_blocked", "title_dropped", "applied_flagged", "UNPROCESSED")


def audit(rows: list[dict], settings, dedup, evaluated: set[str]) -> dict[str, list[tuple[dict, str]]]:
    filt = TitleFilter.from_settings(settings)
    out: dict[str, list] = {b: [] for b in BUCKETS}
    seen = set()
    for r in rows:
        u = r.get("url", "")
        if not u or jobid(u) in seen:
            continue
        seen.add(jobid(u))
        if jobid(u) in evaluated:
            out["logged"].append((r, ""))
            continue
        st, note = dedup.posting_status(r.get("company", ""), r.get("title", "")) if dedup else ("", "")
        if st == "drop":
            out["dedup_blocked"].append((r, note))
            continue
        tv = filt.check(r.get("title", ""))
        if tv.drop:
            out["title_dropped"].append((r, ",".join(tv.drop)))
        elif st == "flag":
            out["applied_flagged"].append((r, note))
        else:
            out["UNPROCESSED"].append((r, ""))
    return out


def run(files: list[str], settings, dedup, out=print) -> int:
    rows = []
    for f in files:
        rows += load_feed(f)
    res = audit(rows, settings, dedup, evallog.evaluated_ids(settings.evaluated_log))
    total = sum(len(v) for v in res.values())
    out(f"AUDIT: {total} unique URLs in {len(files)} file(s)")
    for b in BUCKETS:
        out(f"  {b:16} {len(res[b]):4}")
    for b in ("applied_flagged", "UNPROCESSED"):
        if res[b]:
            out(f"\n=== {b} ({len(res[b])}) - still need a verdict ===")
            for r, note in res[b]:
                out(f"  {r.get('company', '')[:28]:28} | {r.get('title', '')[:56]:56} | {r['url']}")
                if note:
                    out(f"      {note[:100]}")
    left = len(res["applied_flagged"]) + len(res["UNPROCESSED"])
    out(f"\n{left} unaccounted" if left else "\n0 unaccounted")
    return 1 if left else 0

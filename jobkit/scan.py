"""Run several scanners, filter their rows, write one scan CSV and print a per-source summary.

    jobkit scan                       # the sources in [sources] enabled, plain filter
    jobkit scan startupjobs hn_hiring # just these
    jobkit scan --variant startup     # the variant's terms, sources and filters

Each source runs inside its own try block. A source that raises (network down, HTTP 403/429, a
missing optional package, a changed page) gets its error in the summary and the scan goes on.

Summary columns, per source:

    fetched  rows the source returned (already inside its window and region where it can tell)
    new      of those, URLs not in your evaluated log and not returned by an earlier source this run
    passed   of the new ones, rows that passed the filter (the variant's, or the plain scanner filter)
    seconds  wall time, including the polite delays
    error    why the source stopped, or empty
"""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field

from . import evallog
from .scanners import REGISTRY, load
from .scanners.common import ScanContext, SourceBlocked, default_out, keep_row, write_csv
from .urls import jobid
from .variants import Variant, decide, order


@dataclass
class SourceReport:
    source: str
    fetched: int = 0
    new: int = 0
    passed: int = 0
    seconds: float = 0.0
    error: str = ""
    drops: Counter = field(default_factory=Counter)


def resolve_sources(settings, names: list[str] | None, variant: Variant | None) -> list[str]:
    """Explicit names win, then the variant's list, then `[sources] enabled`. Unknown names raise."""
    chosen = list(names or []) or (variant.sources if variant else []) or list(settings.sources["enabled"])
    unknown = [n for n in chosen if n not in REGISTRY]
    if unknown:
        raise KeyError(f"unknown source(s): {', '.join(unknown)}; known: {', '.join(REGISTRY)}")
    return chosen


def run_sources(names: list[str], ctx: ScanContext, variant: Variant | None, dedup=None,
                evaluated: set[str] | None = None, collectors: dict | None = None):
    """(kept rows, reports). `collectors` maps a name to a collect function (tests inject fakes)."""
    evaluated = set(evaluated or ())
    seen: set[str] = set()
    kept, reports = [], []
    for name in names:
        rep = SourceReport(name)
        t0 = time.monotonic()
        try:
            collect = (collectors or {}).get(name) or load(name).collect
            rows = collect(ctx)
        except SourceBlocked as e:
            rows, rep.error = [], f"blocked: {e} (stopped, not retried)"
        except Exception as e:  # noqa: BLE001 - one broken source must not stop the scan
            rows, rep.error = [], f"{type(e).__name__}: {str(e)[:150]}"
        rep.seconds = time.monotonic() - t0
        rep.fetched = len(rows)
        for row in rows:
            row.setdefault("source", name)
            k = jobid(row.get("url") or "")
            if not row.get("url") or k in seen or k in evaluated:
                continue
            seen.add(k)
            rep.new += 1
            if variant is None:
                stats: dict = {}
                ok = keep_row(row, ctx.settings, ctx.all_titles, stats)
                if not ok:
                    rep.drops.update(stats)
            else:
                d = decide(row, variant, ctx.settings, dedup)
                ok = d.keep
                if ok and d.flag:
                    row["flag"] = d.flag
                elif not ok:
                    rep.drops[d.reason.split(":")[0]] += 1
            if ok:
                rep.passed += 1
                kept.append(row)
        reports.append(rep)
    return kept, reports


def summary(reports: list[SourceReport]) -> list[str]:
    w = max([len(r.source) for r in reports] + [6])
    lines = [f"{'source':{w}}  fetched    new  passed  seconds  error",
             f"{'-' * w}  -------  -----  ------  -------  -----"]
    for r in reports:
        lines.append(f"{r.source:{w}}  {r.fetched:7}  {r.new:5}  {r.passed:6}  {r.seconds:7.1f}  {r.error}")
    tot = [sum(getattr(r, k) for r in reports) for k in ("fetched", "new", "passed")]
    lines.append(f"{'total':{w}}  {tot[0]:7}  {tot[1]:5}  {tot[2]:6}")
    drops = sum((r.drops for r in reports), Counter())
    if drops:
        lines.append("dropped: " + ", ".join(f"{k} {v}" for k, v in drops.most_common()))
    return lines


def run(settings, names=None, variant_name: str | None = None, since=None, terms=None, out=None,
        all_titles: bool = False, use_ledger: bool = True, echo=print) -> int:
    """The `jobkit scan` command. Exit 0 when at least one source ran, 1 when every source failed."""
    variant = Variant.from_settings(settings, variant_name) if variant_name else None
    sources = resolve_sources(settings, names, variant)
    ctx = ScanContext(settings=settings,
                      terms=list(terms or (variant.terms if variant and variant.terms else settings.search["terms"])),
                      since_days=float(since if since is not None else (variant.since_days if variant else 1)),
                      employment=variant.employment if variant else "any",
                      delay=float(settings.sources["delay_seconds"]), all_titles=all_titles, echo=echo)
    dedup = None
    if variant and use_ledger:
        from .dedup import Dedup
        dedup = Dedup.from_settings(settings)
    label = variant.name if variant else "scan"
    echo(f"SCAN {label} | {len(sources)} source(s): {', '.join(sources)} | {ctx.since_days:g} day(s) | "
         f"{len(ctx.terms)} term(s)")
    kept, reports = run_sources(sources, ctx, variant, dedup, evallog.evaluated_ids(settings.evaluated_log))
    if variant:
        kept = order(kept, variant)
    path = out or default_out(settings, label)
    n = write_csv(kept, path)
    for line in summary(reports):
        echo(line)
    echo(f"{n} row(s) -> {path}")
    if n:
        echo(f"next: jobkit triage --files {path} --label {label}")
    return 1 if reports and all(r.error for r in reports) else 0

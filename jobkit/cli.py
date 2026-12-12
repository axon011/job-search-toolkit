"""`jobkit <command>` (or `python -m jobkit <command>`). Run `jobkit <command> -h` for options."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from . import config


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _dedup(settings, use_ledger=True):
    from .dedup import Dedup
    return Dedup.from_settings(settings) if use_ledger else None


def cmd_init(a, s):
    root = Path.cwd()
    made = []
    for name in ("settings", "outliers"):
        src, dst = root / "config" / f"{name}.example.toml", root / "config" / f"{name}.toml"
        if src.exists() and (a.force or not dst.exists()):
            shutil.copyfile(src, dst)
            made.append(str(dst))
    if a.example:
        d = config.load().data_dir
        ex = root / "examples"
        if not ex.is_dir():  # run outside the checkout: use the examples next to the package
            ex = Path(__file__).resolve().parent.parent / "examples"
        (d / "scans").mkdir(parents=True, exist_ok=True)
        pairs = [(ex / "ledger.csv", d / "ledger.csv"), (ex / "scan_example.csv", d / "scans" / "scan_example.csv"),
                 (ex / "telegram_feed.txt", d / "scans" / "tg_example.txt")]
        for src, dst in pairs:
            if src.exists() and (a.force or not dst.exists()):
                if src.name == "ledger.csv":
                    from datetime import date, timedelta

                    from .ledger import shift_dates
                    text = shift_dates(src.read_text(encoding="utf-8"), date.today() - timedelta(days=5))
                    dst.write_text(text, encoding="utf-8")
                else:
                    shutil.copyfile(src, dst)
                made.append(str(dst))
    print("created:\n  " + "\n  ".join(made) if made else "nothing to do (files exist; --force overwrites)")
    return 0


def cmd_gate(a, s):
    from . import gate, outliers
    text = Path(a.jd).read_text(encoding="utf-8", errors="replace") if a.jd and a.jd != "-" else sys.stdin.read()
    import re
    hdr = dict(re.findall(r"^# (title|company): *(.+)$", text[:2000], re.M))
    a.title = a.title or hdr.get("title")
    a.company = a.company or hdr.get("company")
    res = gate.check(text, s, company=a.company, title=a.title, track=a.track,
                     dedup=_dedup(s, not a.no_ledger) if a.company else None)
    flags = outliers.scan(text, outliers.load(s.outliers_path), a.company or "", a.title or "")
    verdict = outliers.suggest(res.verdict, flags)
    print(f"{verdict:9}| {a.jd or '(stdin)'} [track={a.track or s.default_track}]")
    for why, hit in res.hard:
        print(f"   [BLOCK] {why}  <- \"{hit}\"")
    for why, hit in res.soft:
        print(f"   [flag ] {why}  <- \"{hit}\"")
    for f in flags:
        print(f"   [outlier {f['verdict']}] {f['id']}: {f['reason']}  <- \"{f['hit']}\"")
    return 2 if verdict == "BLOCK" else 0


def cmd_outliers(a, s):
    from . import evallog, gate, outliers
    from .bodyread import cache_path, read_cache
    pats = outliers.load(s.outliers_path)
    items = []
    for p in a.paths:
        path = Path(p)
        files = sorted(path.glob("*.txt")) if path.is_dir() else [path]
        for f in files:
            items.append({"label": str(f), "text": f.read_text(encoding="utf-8", errors="replace"),
                          "company": "", "title": "", "gate": ""})
    if a.log_date:
        for v in evallog.verdicts_on(s.evaluated_log, a.log_date):
            c = read_cache(cache_path(s, v["url"]))
            items.append({"label": f"{v['company']} | {v['title']} | {v['url']}", "text": c[0] if c else "",
                          "company": v["company"], "title": v["title"], "gate": v["verdict"]})
    results = []
    for it in items:
        flags = outliers.scan(it["text"], pats, it["company"], it["title"])
        gv = it["gate"] or (gate.check(it["text"], s, title=it["title"] or None).verdict if it["text"] else "")
        results.append({"label": it["label"], "gate": gv or "?", "suggested": outliers.suggest(gv, flags),
                        "outlier_flags": flags})
    if a.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    else:
        for r in results:
            if r["outlier_flags"] or a.all:
                ch = f"{r['gate']} -> {r['suggested']}" if r["suggested"] != r["gate"] else r["gate"]
                print(f"[{ch}] {r['label']}")
                for f in r["outlier_flags"]:
                    print(f"    {f['id']} [{f['verdict']}] {f['reason']}  hit: \"{f['hit']}\"")
        print(f"\n{len(results)} JD(s), {sum(1 for r in results if r['outlier_flags'])} with outlier flags")
    return 2 if any(r["suggested"] == "BLOCK" for r in results) else 0


def cmd_dedup(a, s):
    from .dedup import verdict
    d = _dedup(s)
    hard, soft = d.check(a.company, client=a.client)
    print(f"{verdict(hard, soft)}  {a.company}" + (f" (client: {a.client})" if a.client else ""))
    for why, where in hard:
        print(f"   [BLOCK] {why}\n           {where}")
    for why, where in soft:
        print(f"   [warn ] {why}\n           {where}")
    if a.title:
        st, note = d.posting_status(a.company, a.title)
        print(f"   posting status for {a.title!r}: {st or 'new'} {note}")
    return 2 if hard else 0


def cmd_ledger(a, s):
    """SQLite ledger: import a CSV, add a row, update an outcome, export back to CSV."""
    from .store import Store
    with Store(s.store_path) as st:
        if a.action == "import":
            print(f"imported {st.import_csv(a.arg)} row(s) into {s.store_path}")
        elif a.action == "export":
            print(f"exported {st.export_csv(a.arg)} row(s) to {a.arg}")
        elif a.action == "add":
            if not (a.company and a.date):
                print("add needs --company and --date YYYY-MM-DD")
                return 1
            print(f"added #{st.add(a.company, a.role or '', a.date, a.outcome or 'applied', track=a.track or '', channel=a.channel or '')}")
        elif a.action == "update":
            fields = {k: v for k, v in dict(outcome=a.outcome, stage=a.stage, rejected_date=a.rejected_date).items() if v}
            st.update(int(a.arg), **fields)
            print(f"updated #{a.arg}: {fields}")
    return 0


def cmd_mcp(a, s):
    try:
        from .mcp_server import serve
    except ImportError:
        print('the MCP server needs the extra: pip install -e ".[mcp]"', file=sys.stderr)
        return 1
    return serve(s)


def cmd_triage(a, s):
    from . import triage
    return triage.run(a.files, a.label, s, _dedup(s), a.note, a.dry_run, a.local_only)


def cmd_bodyread(a, s):
    from . import bodyread
    scan = {}
    from .urls import jobid
    for p in a.scan_csv:
        for r in bodyread.parse_csv(p):
            scan[jobid(r["url"])] = r
    if a.triage_output:
        items = [{"url": u, "company": c, "title": t}
                 for u, c, t in bodyread.parse_triage_output(Path(a.triage_output).read_text(encoding="utf-8"))]
    elif a.csv:
        items = bodyread.parse_csv(a.csv)
    else:
        items = [{"url": u} for u in a.urls]
    for it in items:
        row = scan.get(jobid(it["url"]))
        if row:
            it.setdefault("description", row["description"])
            it["company"] = it.get("company") or row["company"]
            it["title"] = it.get("title") or row["title"]
    items = [it for it in items if it["url"].startswith("http")][: a.max or None]
    if not items:
        print("nothing to read")
        return 1
    bodyread.run(items, s, _dedup(s), a.label, a.offline, a.delay, a.dry_run)
    return 0


def cmd_rank(a, s):
    from . import evallog, lane_rank
    d = _dedup(s)
    rates = lane_rank.load_rates(s, d.records)
    if a.rates or not a.log_date:
        print(rates.table())
        if not a.log_date:
            return 0
    picks = lane_rank.order(evallog.verdicts_on(s.evaluated_log, a.log_date), rates, s)
    for i, p in enumerate(picks[: a.top or None], 1):
        print(f"{i:3}. {p['verdict']:8} {p['company'][:28]:28} | {p['title'][:50]:50} | {p['url']}")
        print(f"       {p['lane_note']}")
    return 0


def cmd_audit(a, s):
    from . import audit
    return audit.run(a.files, s, _dedup(s))


def cmd_scan(a, s):
    if a.sources == ["telegram"] and not a.variant:
        from .scanners import telegram  # the feed-file format the audit reads, as before
        return telegram.run(s, int((a.since or 1) * 24), a.out)
    from . import scan
    from .variants import VariantError
    try:
        return scan.run(s, a.sources, a.variant, a.since, a.terms, a.out, a.all_titles, not a.no_ledger)
    except (KeyError, VariantError) as e:
        print(f"scan: {e.args[0] if e.args else e}", file=sys.stderr)
        return 2


def cmd_sources(a, s):
    import importlib.util

    from .scanners import REGISTRY, load
    enabled = set(s.sources["enabled"])
    variants = s.data.get("variants") or {}
    print(f"{'source':20} {'on':3} {'region':13} {'needs':24} {'extra':9} what")
    for name in REGISTRY:
        info = load(name).INFO
        mods = {"web": "requests", "jobspy": "jobspy", "telegram": "telethon"}
        installed = importlib.util.find_spec(mods.get(info.extra, "requests")) is not None
        extra = info.extra + ("" if installed else " (missing)")
        in_vars = [v for v, cfg in variants.items() if name in (cfg.get("sources") or [])]
        on = "on" if name in enabled else "off"
        print(f"{name:20} {on:3} {info.region:13} {info.needs:24} {extra:9} {info.summary}")
        if in_vars:
            print(f"{'':20} {'':3} used by variant(s): {', '.join(in_vars)}")
    print()
    print("Turn a source on in config/settings.toml: [sources] enabled = [...]. Country-specific sources")
    print("are off unless you list them. Sources not included and why: see README.")
    return 0


def cmd_healthcheck(a, s):
    from . import healthcheck
    return healthcheck.run(s)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="jobkit", description=__doc__)
    ap.add_argument("--config", help="settings file (default: config/settings.toml, else the example)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="copy the example config (and with --example, the example data)")
    p.add_argument("--example", action="store_true", help="also copy the synthetic ledger and scan into data/")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("gate", help="BLOCK / REVIEW / GENERATE for one JD (exit 2 on BLOCK)")
    p.add_argument("jd", nargs="?", help="JD text file, or - for stdin")
    p.add_argument("--company")
    p.add_argument("--title", help="posting title (enables the Senior and off-lane checks)")
    p.add_argument("--track", choices=["fulltime", "student", "werkstudent", "any"])
    p.add_argument("--no-ledger", action="store_true", help="skip the ledger check for --company")
    p.set_defaults(fn=cmd_gate)

    p = sub.add_parser("outliers", help="second pass of config patterns over JD files or a day's picks")
    p.add_argument("paths", nargs="*", help="JD .txt files or directories")
    p.add_argument("--log-date", help="YYYY-MM-DD: the GENERATE/REVIEW picks logged that day")
    p.add_argument("--all", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_outliers)

    p = sub.add_parser("dedup", help="have I applied to this company before? (exit 2 on BLOCK)")
    p.add_argument("company")
    p.add_argument("--client", help="the end client behind an agency posting")
    p.add_argument("--title", help="also report the per-posting status for this role title")
    p.set_defaults(fn=cmd_dedup)

    p = sub.add_parser("triage", help="filter scan files and log the URL index before printing survivors")
    p.add_argument("--files", nargs="+", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--note", default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--local-only", action="store_true", help="print only survivors matching search.local_regex")
    p.set_defaults(fn=cmd_triage)

    p = sub.add_parser("bodyread", help="read and gate every survivor's JD, log one verdict per URL")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--triage-output", help="file holding `jobkit triage` output")
    g.add_argument("--csv", help="a scan CSV: read every row (no triage)")
    g.add_argument("--urls", nargs="+")
    p.add_argument("--scan-csv", nargs="*", default=[], help="scan CSV(s) whose descriptions to reuse")
    p.add_argument("--label", default="bodyread")
    p.add_argument("--offline", action="store_true", help="never fetch; use cache and scan descriptions only")
    p.add_argument("--delay", type=float, default=2.5, help="seconds between page fetches")
    p.add_argument("--max", type=int, default=0)
    p.add_argument("--dry-run", action="store_true", help="print verdicts, log nothing")
    p.set_defaults(fn=cmd_bodyread)

    p = sub.add_parser("rank", help="interview rates by lane/channel, or rank a day's picks")
    p.add_argument("--rates", action="store_true")
    p.add_argument("--log-date")
    p.add_argument("--top", type=int, default=0)
    p.set_defaults(fn=cmd_rank)

    p = sub.add_parser("audit", help="does every URL in these scan/feed files have a verdict? (exit 1 if not)")
    p.add_argument("files", nargs="+")
    p.set_defaults(fn=cmd_audit)

    p = sub.add_parser("scan", help="run scanners (network); --variant startup|student for a preset")
    p.add_argument("sources", nargs="*", help="source names (default: the variant's, else [sources] enabled)")
    p.add_argument("--variant", help="a [variants.<name>] table from the settings, e.g. startup or student")
    p.add_argument("--since", type=float, help="window in days (default: the variant's, else 1)")
    p.add_argument("--terms", nargs="+", help="override the search terms")
    p.add_argument("--out")
    p.add_argument("--all-titles", action="store_true", help="plain scan only: keep every title (no lane filter)")
    p.add_argument("--no-ledger", action="store_true", help="variant scan: skip the applied-company check")
    p.set_defaults(fn=cmd_scan)

    p = sub.add_parser("sources", help="list every scanner, whether it is on, and what it needs")
    p.set_defaults(fn=cmd_sources)

    p = sub.add_parser("ledger", help="SQLite ledger: import/export a CSV, add a row, update an outcome")
    p.add_argument("action", choices=["import", "export", "add", "update"])
    p.add_argument("arg", nargs="?", help="CSV path (import/export) or application id (update)")
    p.add_argument("--company")
    p.add_argument("--role")
    p.add_argument("--date", help="date applied, YYYY-MM-DD")
    p.add_argument("--track")
    p.add_argument("--channel")
    p.add_argument("--outcome")
    p.add_argument("--stage")
    p.add_argument("--rejected-date", dest="rejected_date")
    p.set_defaults(fn=cmd_ledger)

    p = sub.add_parser("mcp", help="serve the read-only tools over stdio for an MCP client (needs the mcp extra)")
    p.set_defaults(fn=cmd_mcp)

    p = sub.add_parser("healthcheck", help="check config, data dir, ledger and optional extras")
    p.set_defaults(fn=cmd_healthcheck)
    return ap


def main(argv=None) -> int:
    _utf8()
    a = build_parser().parse_args(argv)
    try:
        s = config.load(a.config)
    except config.ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    return a.fn(a, s) or 0


if __name__ == "__main__":
    sys.exit(main())

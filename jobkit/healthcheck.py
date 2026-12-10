"""Environment check: is this installation able to run every command? Exit 1 on any FAIL.

Replaces the old scanner/pipeline_healthcheck.py, which crashed on every run (it used `os` before a
function-local `import os`, so Python treated the name as unassigned) and checked a private folder
layout. This one checks only what this project needs.
"""
from __future__ import annotations

import importlib.util
import os
import sys

from . import gate, ledger, outliers


def _status(results, name, ok, detail="", warn=False):
    state = "PASS" if ok else ("WARN" if warn else "FAIL")
    results.append((state, name, detail))


def run(settings, out=print) -> int:
    results: list[tuple[str, str, str]] = []
    _status(results, "python >= 3.11", sys.version_info >= (3, 11), sys.version.split()[0])
    _status(results, "settings", True, settings.source)
    if settings.unknown_keys:
        _status(results, "settings keys", False, "unknown: " + ", ".join(settings.unknown_keys), warn=True)
    d = settings.data_dir
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        _status(results, "data dir writable", True, str(d))
    except OSError as e:
        _status(results, "data dir writable", False, f"{d}: {e}")
    if settings.ledger_path.exists():
        try:
            recs = ledger.read(settings.ledger_path, strict=True)
            _status(results, "ledger", True, f"{len(recs)} rows in {settings.ledger_path}")
        except ledger.LedgerError as e:
            _status(results, "ledger", False, str(e))
    else:
        _status(results, "ledger", False, f"none at {settings.ledger_path} (dedup does nothing)", warn=True)
    try:
        pats = outliers.load(settings.outliers_path)
        _status(results, "outlier patterns", True, f"{len(pats)} from {settings.outliers_path.name}")
    except (outliers.OutlierConfigError, OSError) as e:
        _status(results, "outlier patterns", False, str(e))
    probes = [("Fluent German is required.", "BLOCK"), ("German is not required, fluent English is enough.",
                                                         "GENERATE")]
    bad = []
    for text, want in probes:
        got = gate.check(text, settings).verdict
        if (want == "BLOCK") != (got == "BLOCK"):
            bad.append(f"{text!r}: {got}")
    _status(results, "gate self-test", not bad, "; ".join(bad) or "2 probes")
    for mod, extra in (("requests", "web"), ("bs4", "web"), ("jobspy", "jobspy"), ("telethon", "telegram")):
        ok = importlib.util.find_spec(mod) is not None
        _status(results, f"optional: {mod}", ok, "" if ok else f"pip install -e '.[{extra}]'", warn=True)
    if settings.telegram["channel"]:
        has = bool(os.environ.get("TELEGRAM_API_ID") and os.environ.get("TELEGRAM_API_HASH"))
        _status(results, "telegram credentials", has, "" if has else "set TELEGRAM_API_ID / _HASH in .env",
                warn=True)
    for state, name, detail in results:
        out(f"[{state}] {name:26} {detail}")
    fails = sum(1 for s, *_ in results if s == "FAIL")
    warns = sum(1 for s, *_ in results if s == "WARN")
    out(f"\n{len(results) - fails - warns} PASS / {warns} WARN / {fails} FAIL")
    return 1 if fails else 0

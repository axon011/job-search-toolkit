"""Token cost of 10 typical questions: read the files vs call the MCP tools. Synthetic data only.

    python scripts/measure_tokens.py            # 48-row example ledger and a generated 220-row one

Baseline = an agent without the server reads the whole ledger CSV (or the whole ad file) into context.
MCP      = the tool call it writes (name + JSON arguments) plus the text the tool returns.
Schema   = the tool definitions an MCP client loads once per session, reported on its own.
Tokens   = tiktoken cl100k_base when installed, else characters / 4. Either is a stand-in for a Claude
           tokenizer: read the ratio, not the absolute counts.
Every MCP answer is checked against a value computed straight from the CSV, so a cheap wrong answer fails.
A careful agent that greps instead of reading the whole file would spend less; this does not measure it.
"""
from __future__ import annotations

import asyncio
import csv
import json
import os
import random
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobkit import config  # noqa: E402
from jobkit.mcp_server import build  # noqa: E402

try:
    import tiktoken
    _enc = tiktoken.get_encoding("cl100k_base")
    TOKENIZER = "tiktoken cl100k_base"

    def tok(s: str) -> int:
        return len(_enc.encode(s))
except Exception:  # tiktoken missing or its vocabulary cannot be fetched
    TOKENIZER = "characters / 4"

    def tok(s: str) -> int:
        return round(len(s) / 4)


def synthetic_ledger(n: int) -> str:
    rnd = random.Random(7)
    chans = ["board-linkedin", "board-indeed", "company-site", "referral", "telegram", "board-arbeitnow"]
    outs = ["rejected"] * 5 + ["ghosted"] * 3 + ["applied"] * 2 + ["interview"]
    roles = ["AI Engineer", "Data Engineer", "Backend Engineer", "ML Engineer", "Python Developer"]
    lines = ["id,date_applied,company,role,track,channel,outcome,stage,notes,rejected_date,url"]
    d0 = date(2026, 1, 1)
    for i in range(1, n + 1):
        d = d0 + timedelta(days=rnd.randrange(0, 330))
        o = rnd.choice(outs)
        rej = (d + timedelta(days=rnd.randrange(2, 30))).isoformat() if o == "rejected" else ""
        stage = "interview-r1" if o == "interview" else "applied"
        lines.append(f"{i},{d.isoformat()},Synth{i:03d} Labs GmbH,{rnd.choice(roles)},fulltime,{rnd.choice(chans)},"
                     f"{o},{stage},synthetic example row,{rej},")
    return "\n".join(lines) + "\n"


def measure(ledger_text: str, work: Path) -> dict:
    (work / "config").mkdir(parents=True)
    shutil.copy(ROOT / "config" / "settings.example.toml", work / "config" / "settings.toml")
    os.environ["JOBKIT_DATA_DIR"] = str(work / "data")
    (work / "data").mkdir()
    (work / "data" / "ledger.csv").write_text(ledger_text, encoding="utf-8")
    config.reset()
    s = config.load(work / "config" / "settings.toml")
    mcp, tools = build(s, today=date(2026, 12, 1), audit=False)
    recs = list(csv.DictReader(ln for ln in ledger_text.splitlines() if not ln.startswith("#")))
    ads = ROOT / "examples" / "jds"
    first = recs[0]["company"]
    rejected = sum(r["outcome"] == "rejected" for r in recs)
    chan = recs[0]["channel"]
    n_chan = sum(r["channel"] == chan for r in recs)
    adv: dict[str, list[int]] = {}
    for r in recs:
        a = adv.setdefault(r["channel"], [0, 0])
        a[0] += 1
        a[1] += "interview" in r["stage"] or r["outcome"] in ("interview", "offer")
    best = max(adv, key=lambda k: adv[k][1] / adv[k][0])
    months: dict[str, int] = {}
    for r in recs:
        months[r["date_applied"][:7]] = months.get(r["date_applied"][:7], 0) + 1
    q1 = sum("2026-01-01" <= r["date_applied"] <= "2026-03-31" and r["outcome"] == "rejected" for r in recs)

    def ad(n):
        return (ads / n).read_text(encoding="utf-8")

    L = ledger_text
    qs = [
        (f"Have I applied to {first}?", [L], "dedup_check", {"company": first, "title": "", "client": ""},
         lambda o: o["verdict"] != "CLEAR"),
        ("Have I applied to Totally Unknown Corp?", [L], "dedup_check", {"company": "Totally Unknown Corp", "title": "", "client": ""},
         lambda o: o["verdict"] == "CLEAR"),
        (f"Is a '{recs[0]['role']}' role at {first} a repeat?", [L], "dedup_check",
         {"company": first, "title": recs[0]["role"], "client": ""}, lambda o: o["posting"] != "new" or o["verdict"] != "CLEAR"),
        ("How many applications were rejected?", [L], "ledger_query", {"group_by": "outcome"},
         lambda o: o["groups"].get("rejected", 0) == rejected),
        (f"How many came through {chan}?", [L], "ledger_query", {"channel": chan, "limit": 0},
         lambda o: o["count"] == n_chan),
        ("Which channel gets the most interviews per application?", [L], "source_stats", {},
         lambda o: max(v["pct"] for v in o["channels"].values()) == round(100 * adv[best][1] / adv[best][0], 1)),
        ("How many rejections between January and March?", [L], "ledger_query",
         {"outcome": "rejected", "since": "2026-01-01", "until": "2026-03-31", "limit": 0}, lambda o: o["count"] == q1),
        ("How many applications per month?", [L], "ledger_query", {"group_by": "month"},
         lambda o: o["groups"] == dict(sorted(months.items()))),
        ("Does german_c1.txt pass the gate?", [ad("german_c1.txt")], "gate_jd", {"ad": "german_c1.txt"},
         lambda o: o["verdict"] == "BLOCK"),
        ("Does clean.txt pass the gate?", [ad("clean.txt")], "gate_jd", {"ad": "clean.txt"},
         lambda o: o["verdict"] in ("GENERATE", "REVIEW")),
    ]
    schemas = asyncio.run(mcp.list_tools())
    overhead = tok(json.dumps([t.model_dump(mode="json", exclude_none=True) for t in schemas], separators=(",", ":")))
    rows, ok_all = [], True
    for text, files, tool, args, check in qs:
        out = tools.call(tool, **args)
        ok = bool(check(json.loads(out)))
        ok_all &= ok
        rows.append({"q": text, "tool": tool, "files": sum(tok(f) for f in files),
                     "mcp": tok(f"{tool}({json.dumps(args, separators=(',', ':'))})") + tok(out), "ok": ok})
    return {"rows": len(recs), "ledger_tokens": tok(L), "schema": overhead, "questions": rows, "all_ok": ok_all}


def main() -> None:
    cwd = os.getcwd()
    results = []
    try:
        for label, text in (("48-row example ledger", (ROOT / "examples" / "ledger.csv").read_text(encoding="utf-8")),
                            ("220-row generated ledger", synthetic_ledger(220))):
            with tempfile.TemporaryDirectory() as d:
                r = measure(text, Path(d))
                r["label"] = label
                results.append(r)
    finally:
        os.chdir(cwd)
        os.environ.pop("JOBKIT_DATA_DIR", None)
    print(f"tokenizer: {TOKENIZER}")
    bad = False
    for r in results:
        tb = sum(q["files"] for q in r["questions"])
        tm = sum(q["mcp"] for q in r["questions"])
        print(f"\n{r['label']} ({r['rows']} rows = {r['ledger_tokens']} tokens); tool schemas: {r['schema']} tokens")
        print("| # | question | read files | MCP | answer ok |\n|---|---|---:|---:|:-:|")
        for i, q in enumerate(r["questions"], 1):
            print(f"| {i} | {q['q']} | {q['files']} | {q['mcp']} | {'yes' if q['ok'] else 'NO'} |")
        print(f"| | **total** | **{tb}** | **{tm}** (+{r['schema']} schema = {tm + r['schema']}) | |")
        print(f"calls only: {tb / tm:.1f}x fewer; with schema overhead: {tb / (tm + r['schema']):.1f}x")
        bad |= not r["all_ok"]
    if bad:
        sys.exit("an MCP answer disagreed with the CSV")


if __name__ == "__main__":
    main()

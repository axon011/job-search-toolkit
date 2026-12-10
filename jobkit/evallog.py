"""The evaluated-URL log (`<data_dir>/evaluated_urls.md`): a plain Markdown file every step appends to.

It is the toolkit's answer to "did I already look at this posting?". Triage writes a section per run
(survivors, dropped rows with their reason, and the full URL index); bodyread writes one verdict line
per JD it read. Triage skips any posting whose URL already has a verdict line, and `jobkit audit`
proves every scanned URL has one.

Verdict line format written by bodyread (parsed by lane ranking and the outlier pass):

    - REVIEW (German B2 asked, one step above yours: "Gute Deutschkenntnisse") Acme GmbH | AI Engineer | https://... | en, 3d, 40 appl. | fulltime
"""
from __future__ import annotations

import io
import re
from pathlib import Path

from .urls import jobid, urls_in

VERDICT_WORDS = re.compile(r"\b(BLOCK|GENERATE|REVIEW|CLOSED|APPLIED|DISCARD(?:ED)?|REJECTED|DUPLICATE|"
                           r"FETCH-FAILED)\b|\bSKIP \(")
VERDICT_LINE = re.compile(r"^- (GENERATE|REVIEW|BLOCK|CLOSED|FETCH-FAILED) (.*?) \| (https?://\S+) \|(.*)$")


def read_lines(path: Path) -> list[str]:
    p = Path(path)
    if not p.exists():
        return []
    return p.read_text(encoding="utf-8", errors="replace").splitlines()


def evaluated_ids(path: Path) -> set[str]:
    """jobids of every URL that has a verdict line (FETCH-FAILED does not count: it was not read)."""
    out = set()
    for line in read_lines(path):
        if VERDICT_WORDS.search(line) and "FETCH-FAILED" not in line:
            for u in urls_in(line):
                out.add(jobid(u))
    return out


def append(path: Path, lines: list[str]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    # shortcut: no file lock, so two runs appending at once can interleave lines. upgrade: once scans run on a schedule in parallel, lock the file or move the log into the SQLite ledger.
    with io.open(p, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def parse_verdict_line(line: str) -> dict | None:
    """One bodyread verdict line -> {verdict, company, title, url, lang, track}, else None."""
    m = VERDICT_LINE.match(line.rstrip("\n"))
    if not m:
        return None
    verdict, head, url, tail = m.groups()
    cut = head.rfind('") ')
    body = head[cut + 3:] if cut != -1 else head.split(") ", 1)[-1]
    company, sep, title = body.partition(" | ")
    if not sep:
        company, title = "", body
    parts = [x.strip() for x in tail.split(" | ")]
    meta = parts[0] if parts else ""
    return {"verdict": verdict, "company": company.strip(), "title": title.strip(), "url": url,
            "lang": "de" if re.match(r"de\b", meta) else "en", "meta": meta,
            "track": parts[-1] if len(parts) > 1 else ""}


def verdicts_on(path: Path, date: str, verdicts=("GENERATE", "REVIEW")) -> list[dict]:
    """Verdict lines under every heading that carries `date` (YYYY-MM-DD); first sighting of a URL wins."""
    out, seen, label = [], set(), None
    for line in read_lines(path):
        if line.startswith("#"):
            label = line.strip("# ") if date in line else None
            continue
        if label is None:
            continue
        p = parse_verdict_line(line)
        if p and p["verdict"] in verdicts and p["url"] not in seen:
            seen.add(p["url"])
            p["label"] = label
            out.append(p)
    return out

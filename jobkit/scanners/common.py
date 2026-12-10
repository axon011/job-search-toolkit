"""Shared by every scanner: the scan-CSV columns, the writer, and the source-level filters.

Every scanner writes the same columns, so triage and bodyread read any source the same way:

    url,title,company,location,description,refnr,posted,term

`description` is the full ad text when the source gives it (Arbeitnow, Bundesagentur, JobSpy), which
lets bodyread gate the posting without fetching the page.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from pathlib import Path

from ..companies import in_list
from ..filters import TitleFilter

FIELDS = ["url", "title", "company", "location", "description", "refnr", "posted", "term"]

GERMANY_RE = re.compile(
    r"\b(germany|deutschland|bundesweit|deutschlandweit)\b|(?-i:\bDE\b)"
    r"|\b(berlin|hamburg|m(?:ue|ü|u)nchen|munich|k(?:oe|ö)ln|cologne|frankfurt|stuttgart|d(?:ue|ü)sseldorf"
    r"|leipzig|dresden|hannover|hanover|bremen|n(?:ue|ü)rnberg|nuremberg|heidelberg|karlsruhe|mannheim"
    r"|bonn|essen|dortmund|aachen|freiburg|m(?:ue|ü)nster|kiel|rostock)\b", re.I)
FOREIGN_RE = re.compile(
    r"\b(united kingdom|uk|england|london|manchester|ireland|dublin|france|paris|lyon|netherlands|amsterdam"
    r"|rotterdam|belgium|brussels|switzerland|schweiz|z(?:ue|ü|u)rich|geneva|basel|austria|(?:ö|oe)sterreich"
    r"|wien|vienna|poland|warsaw|krak[oó]w|spain|madrid|barcelona|portugal|lisbon|italy|milan|czech|prague"
    r"|denmark|copenhagen|sweden|stockholm|norway|oslo|finland|helsinki|usa|united states|new york"
    r"|san francisco|canada|toronto)\b", re.I)


def clean_html(s: str) -> str:
    import html
    s = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", s or "", flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()


def foreign_only(location: str) -> bool:
    """True when a location names another country and no German place."""
    return bool(FOREIGN_RE.search(location or "")) and not GERMANY_RE.search(location or "")


def keep_row(row: dict, settings, all_titles: bool = False, stats: dict | None = None) -> bool:
    """Source-level filter shared by all scanners: ghost employers, foreign rows, title drops."""
    stats = stats if stats is not None else {}
    if in_list(row.get("company", ""), settings.lists["ghost_employers"]):
        stats["ghost"] = stats.get("ghost", 0) + 1
        return False
    if foreign_only(row.get("location", "")):
        stats["not_germany"] = stats.get("not_germany", 0) + 1
        return False
    if not all_titles:
        v = TitleFilter.from_settings(settings).check(row.get("title", ""))
        if v.drop or "title-not-in-lane" in v.flags:
            stats["title"] = stats.get("title", 0) + 1
            return False
    return True


def write_csv(rows: list[dict], out: str | Path) -> int:
    seen, uniq = set(), []
    for r in rows:
        if r["url"] and r["url"] not in seen:
            seen.add(r["url"])
            uniq.append({k: r.get(k, "") for k in FIELDS})
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    with io.open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(uniq)
    return len(uniq)


def default_out(settings, name: str) -> Path:
    return settings.scans_dir / f"{name}_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"

"""Scan variants: a named set of search terms, sources and row filters (`[variants.<name>]`).

Two come in the example settings:

* startup - full-time roles at small companies. Startup-shaped search terms ("Founding Engineer"), the
  company-size bracket, a stricter seniority skip list.
* student - working-student, internship and part-time roles.

`decide(row, variant, settings, dedup)` is the whole filter, in this order. The first rule that fires
drops the row; the reason is counted in the scan summary.

1. ghost employer (settings `[lists] ghost_employers`)            -> ghost-employer
2. location names an abroad place and no home place               -> abroad
3. employment does not fit the variant                            -> not-fulltime / not-student
4. lead/principal/head-of title, or a variant `skip_titles` hit   -> senior-title / skip-title
5. title outside the lane (`title_regex`, else `[filters] lane_regex`) -> off-lane
6. stated company size above `max_company_size`                   -> company-too-big
7. dedup says drop (rejection inside the cooldown, same role
   already applied)                                               -> the dedup note

An earlier application at the company that is NOT a drop under rule 7 keeps the row and puts the
note in its `flag` column. Hiding every role at a company you once applied to loses good postings.
A row with an unknown size is kept: most sources never state one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .companies import in_list
from .filters import STUDENT, THESIS, TitleFilter, hard_senior
from .scanners.common import abroad

EMPLOYMENT_MODES = ("fulltime", "student", "any")
VARIANT_DEFAULTS = {"terms": [], "sources": [], "employment": "any", "max_company_size": 0,
                    "skip_titles": [], "title_regex": "", "since_days": 1}
NOT_FULLTIME = {"parttime", "student", "internship", "contract", "freelance"}
STUDENT_KINDS = {"parttime", "student", "internship"}


class VariantError(ValueError):
    pass


@dataclass
class Variant:
    name: str
    terms: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    employment: str = "any"
    max_company_size: int = 0
    skip_titles: list[str] = field(default_factory=list)
    title_regex: str = ""
    since_days: float = 1

    @classmethod
    def from_settings(cls, settings, name: str) -> Variant:
        table = (settings.data.get("variants") or {}).get(name)
        if table is None:
            known = ", ".join(sorted(settings.data.get("variants") or {})) or "none"
            raise VariantError(f"no [variants.{name}] in the settings (known: {known})")
        cfg = {**VARIANT_DEFAULTS, **table}
        if cfg["employment"] not in EMPLOYMENT_MODES:
            raise VariantError(f"variants.{name}.employment must be one of {EMPLOYMENT_MODES}")
        for rx in [*cfg["skip_titles"], cfg["title_regex"]]:
            try:
                re.compile(rx)
            except re.error as e:
                raise VariantError(f"variants.{name}: bad regex {rx!r}: {e}") from e
        return cls(name, list(cfg["terms"]), list(cfg["sources"]), cfg["employment"],
                   int(cfg["max_company_size"]), list(cfg["skip_titles"]), cfg["title_regex"],
                   float(cfg["since_days"]))

_SIZE_NUM = re.compile(r"\d[\d.,']*")


def size_upper(text: str) -> int | None:
    """The largest headcount a size label allows: '11-50' -> 50, '51 to 200 employees' -> 200,
    '10,000+' -> 10000, '1.001-5.000' -> 5000. None when there is no number."""
    nums = []
    for m in _SIZE_NUM.findall(text or ""):
        digits = re.sub(r"[.,']", "", m)
        if digits.isdigit():
            nums.append(int(digits))
    return max(nums) if nums else None


@dataclass
class Decision:
    keep: bool
    reason: str = ""
    flag: str = ""


def _employment_ok(row: dict, mode: str) -> str:
    """'' when the row fits the employment mode, else the drop reason."""
    if mode == "any":
        return ""
    kind = row.get("employment") or ""
    title = row.get("title") or ""
    studentish = bool(STUDENT.search(title) or THESIS.search(title))
    if mode == "fulltime":
        return "not-fulltime" if (kind in NOT_FULLTIME or studentish) else ""
    return "" if (kind in STUDENT_KINDS or studentish) else "not-student"


def decide(row: dict, variant: Variant, settings, dedup=None) -> Decision:
    if row.get("company") and in_list(row["company"], settings.lists["ghost_employers"]):
        return Decision(False, "ghost-employer")
    if abroad(row, settings):
        return Decision(False, "abroad")
    why = _employment_ok(row, variant.employment)
    if why:
        return Decision(False, why)
    title = row.get("title") or ""
    if hard_senior(title):
        return Decision(False, "senior-title")
    if any(re.search(rx, title, re.I) for rx in variant.skip_titles):
        return Decision(False, "skip-title")
    f = settings.filters
    tracks = ("student",) if variant.employment in ("student", "any") else ("fulltime",)
    tv = TitleFilter(variant.title_regex or f["lane_regex"], f["offlane_regex"], f["extra_skip_titles"],
                     tracks).check(title)
    if tv.drop:
        return Decision(False, tv.drop[0])
    if "title-not-in-lane" in tv.flags:
        return Decision(False, "off-lane")
    size = size_upper(row.get("company_size") or "")
    if variant.max_company_size and size is not None and size > variant.max_company_size:
        return Decision(False, "company-too-big")
    if dedup is not None:
        st, note = dedup.posting_status(row.get("company") or "", title)
        if st == "drop":
            return Decision(False, note)
        if st == "flag":
            return Decision(True, flag="applied before: " + note)
    return Decision(True)


def order(rows: list[dict], variant: Variant) -> list[dict]:
    """Newest first; with a size bracket, rows from a company of known small size go first."""
    out = sorted(rows, key=lambda r: r.get("posted") or "", reverse=True)
    if variant.max_company_size:
        out.sort(key=lambda r: size_upper(r.get("company_size") or "") is None)
    return out

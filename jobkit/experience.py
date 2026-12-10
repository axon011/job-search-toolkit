"""How many years of experience does a job description ask for?

Every number followed by a time unit is a candidate: "3+ years", "Drei Jahre Berufserfahrung",
"36 months of experience", "2-5 years", "mehrjährige Erfahrung". A candidate counts as a FLOOR only
when its clause talks about experience and nothing excuses it. The excuses are what make this
module longer than one regex; each one exists because a real posting was wrongly blocked without it:

* negated          "no 10 years of experience needed", "keine zehn Jahre Berufserfahrung"
* about the company "founded 5 years ago", "for 8 years in a row", "seit 20 Jahren"
* not experience   "contract for 2 years", "after 3 years", "funded for three years"
* a ceiling        "up to 3 years", "bis zu 3 Jahre"
* a low range      "1-3 years", "zwei bis fünf Jahre": the floor is the low end
* preferred        "ideally 5 years" -> REVIEW, not BLOCK
* an alternative   "5 years or a PhD" -> REVIEW, not BLOCK

`floors()` returns Floor objects; the gate compares them with your own limit from config.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .language import clauses

NUM_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "twelve": 12, "eighteen": 18, "twenty": 20, "twenty-four": 24, "thirty-six": 36,
    "ein": 1, "eins": 1, "einem": 1, "einen": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "fuenf": 5,
    "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "zwölf": 12, "zwoelf": 12,
    "achtzehn": 18, "zwanzig": 20, "vierundzwanzig": 24, "sechsunddreißig": 36,
}
_NUM = r"(\d{1,2}(?:[.,]5)?|" + "|".join(sorted(map(re.escape, NUM_WORDS), key=len, reverse=True)) + r")"
_YEAR = r"(?:years?|yrs?\.?|jahre?n?|jahres)"
_MONTH = r"(?:months?|monate?n?)"
_UNIT = rf"(?:{_YEAR}|{_MONTH})"

_RANGE = re.compile(rf"\b{_NUM}\s*(?:\+\s*)?(?:-|–|—|to|bis|or|oder)\s*{_NUM}\s*\+?\s*(?P<unit>{_UNIT})(?![\w-])", re.I)
_SINGLE = re.compile(rf"\b{_NUM}\s*(?:\+|plus|or\s+more|oder\s+mehr)?\s*(?P<unit>{_UNIT})(?![\w-])", re.I)
_VAGUE = re.compile(r"\bmehrj(?:ä|ae)hrige[nmrs]?\b|\bmehrere\s+jahre\b|\blangj(?:ä|ae)hrige[nmrs]?\b|"
                    r"\b(?:several|multiple|many)\s+years\b|\bextensive\s+(?:professional\s+)?experience\b", re.I)

_EXPERIENCE = re.compile(
    r"experience|erfahrung|berufserfahrung|professional|track\s+record|hands-on|background|"
    r"working\s+(?:as|in|with)|worked|industry|in\s+(?:a\s+)?(?:similar|comparable)\s+role|"
    r"t(?:ä|ae)tigkeit|praxis|berufspraxis|senior", re.I)
_NEGATED_BEFORE = re.compile(r"\b(?:no|keine?n?|ohne|without|nicht|not|don'?t\s+need|do\s+not\s+need|"
                             r"brauchst\s+(?:\w+\s+){0,3}keine?)\s+(?:\w+\s+){0,2}$", re.I)
_NEGATED_AFTER = re.compile(r"\b(?:not\s+(?:required|necessary|needed|a\s+must|mandatory|a\s+requirement)|"
                            r"keine?\s+(?:voraussetzung|pflicht|muss)|kein\s+muss|nicht\s+(?:erforderlich|"
                            r"notwendig|zwingend|vorausgesetzt|n(?:ö|oe)tig)|isn'?t\s+required)\b", re.I)
_ABOUT_US_BEFORE = re.compile(
    r"\b(?:founded|gegr(?:ü|ue)ndet|seit|since|for\s+(?:over|more\s+than|almost|nearly)|"
    r"over\s+the\s+(?:past|last)|in\s+the\s+(?:past|last)|(?:past|last)|existing\s+for|"
    r"(?:we|wir)\s+(?:have|haben)\s+been|history\s+of|bestehen|erfolgreich\s+seit)\s+(?:\w+\s+){0,2}$", re.I)
_ABOUT_US_AFTER = re.compile(r"^\s*(?:ago|old|alt|in\s+a\s+row|in\s+folge|of\s+(?:growth|history|"
                             r"success|existence|innovation)|on\s+the\s+market|am\s+markt)\b", re.I)
_NOT_EXPERIENCE_BEFORE = re.compile(
    r"\b(?:contract|vertrag\w*|befristet\w*|fixed[\s-]term|period|zeitraum|duration|laufzeit|dauer|"
    r"funded|gef(?:ö|oe)rdert|every|alle|after|nach|within|innerhalb|probation|probezeit|warranty|"
    r"garantie|vesting|vest\w*|budget|roadmap|plan|age[d]?|alter|mindestens\s+f(?:ü|ue)r|for\s+at\s+least|"
    r"commitment|commit|stay|bleib\w*|available)\s+(?:\w+\s+){0,3}$", re.I)
_NOT_EXPERIENCE_AFTER = re.compile(r"^\s*(?:-|\s)?(?:degree|program(?:me)?|studium|bachelor|master|ausbildung|"
                                   r"apprenticeship|contract|vertrag|warranty|plan|roadmap|strategy|"
                                   r"projekt|project|of\s+(?:employment|service|age)|betriebszugeh\w*|"
                                   r"old|alt)\b", re.I)
_CEILING_BEFORE = re.compile(r"\b(?:up\s+to|bis\s+zu|maximal|max\.?|h(?:ö|oe)chstens|less\s+than|"
                             r"weniger\s+als|under|unter)\s+$", re.I)
_PREFERRED = re.compile(r"\b(?:ideally|idealerweise|preferably|vorzugsweise|w(?:ü|ue)nschenswert\w*|"
                        r"von\s+vorteil|preferred|nice[\s-]to[\s-]have|(?:is\s+)?an?\s+(?:plus|advantage|"
                        r"asset|bonus)|ein\s+plus)\b", re.I)
_ALTERNATIVE = re.compile(r"\b(?:or|oder|bzw\.?|alternatively|alternativ)\s+(?:\w+\s+){0,3}?(?:a\s+|an\s+)?"
                          r"(?:ph\.?\s?d|doctor\w*|promotion|master\w*|m\.?\s?sc|degree|abschluss\w*|"
                          r"studium|equivalent|comparable|vergleichbar\w*|gleichwertig\w*|qualifi\w*)", re.I)
_ALT_BEFORE = re.compile(r"(?:ph\.?\s?d|doctor\w*|promotion|master\w*|degree|abschluss\w*|studium)[^.;]{0,60}"
                         r"\b(?:or|oder|bzw\.?)\s+(?:(?:at\s+least|mindestens|a|an)\s+)?$", re.I)
_CANDIDATE = re.compile(r"\b(?:you|your|du|dir|dich|dein\w*|ihr(?:e|en)?|sie\s+(?:haben|bringen|verf\w+)|"
                        r"candidate|applicant|bewerber\w*|looking|seek\w*|expect\w*|requir\w*|need\w*|"
                        r"want\w*|hir\w+|ideal\w*|must|should|suchen|erwart\w*|ben(?:ö|oe)tig\w*|"
                        r"voraussetz\w*|mitbring\w*|bringst)\b", re.I)
_ABOUT_US_SUBJECT = re.compile(r"\b(?:our|the|unser\w*|das|die)\s+(?:\w+\s+){0,2}?(?:team|founders?|company|"
                               r"unternehmen|firma|gr(?:ü|ue)nder\w*|leadership|group)\b|\b(?:we|wir)\b", re.I)


@dataclass
class Floor:
    years: float | None   # None = vague ("several years", "mehrjährige")
    kind: str             # "required" | "preferred" | "alternative"
    evidence: str


def _num(tok: str) -> float:
    tok = tok.lower().replace(",", ".")
    return float(tok) if tok[0].isdigit() else float(NUM_WORDS[tok])


def _years(n: float, unit: str) -> float:
    return n / 12.0 if re.match(r"(?i)mon", unit) else n


def _excuse(clause: str, start: int, end: int) -> str | None:
    """'drop' when the number is not an experience floor at all, 'preferred' / 'alternative' when it is
    a soft one, None when it is a real floor."""
    before, after = clause[:start], clause[end:]
    near_before = before[-45:]
    if _NEGATED_BEFORE.search(near_before) or _NEGATED_AFTER.search(after[:70]):
        return "drop"
    if _CEILING_BEFORE.search(near_before):
        return "drop"
    if _ABOUT_US_BEFORE.search(near_before) or _ABOUT_US_AFTER.search(after[:30]):
        return "drop"
    if _NOT_EXPERIENCE_BEFORE.search(near_before) or _NOT_EXPERIENCE_AFTER.search(after[:30]):
        return "drop"
    if _ABOUT_US_SUBJECT.search(before) and not _CANDIDATE.search(clause):
        return "drop"
    if not _EXPERIENCE.search(clause):
        return "drop"
    if _PREFERRED.search(clause):
        return "preferred"
    if _ALTERNATIVE.search(after[:110]) or _ALT_BEFORE.search(before[-110:]):
        return "alternative"
    return None


def clause_floors(clause: str) -> list[Floor]:
    out: list[Floor] = []
    taken: list[tuple[int, int]] = []
    for m in _RANGE.finditer(clause):
        lo = _years(_num(m.group(1)), m.group("unit"))
        hi = _years(_num(m.group(2)), m.group("unit"))
        taken.append(m.span())
        if hi < lo:  # "5 or 3 years"? not a range we understand
            continue
        why = _excuse(clause, m.start(), m.end())
        if why != "drop":
            out.append(Floor(lo, why or "required", m.group(0)))
    for m in _SINGLE.finditer(clause):
        if any(s <= m.start() < e for s, e in taken):
            continue
        n = _years(_num(m.group(1)), m.group("unit"))
        if n > 30:  # "100 years of history", a year number: not a floor
            continue
        why = _excuse(clause, m.start(), m.end())
        if why != "drop":
            out.append(Floor(n, why or "required", m.group(0)))
    for m in _VAGUE.finditer(clause):
        why = _excuse(clause, m.start(), m.end()) if not re.search(r"(?i)erfahrung|experience", m.group(0)) else \
            _excuse(clause, m.start(), m.start())
        if why != "drop":
            out.append(Floor(None, why or "required", m.group(0)))
    return out


def floors(text: str) -> list[Floor]:
    """Every years-of-experience floor the JD states, in reading order."""
    out: list[Floor] = []
    for c in clauses(text):
        out.extend(clause_floors(c))
    return out

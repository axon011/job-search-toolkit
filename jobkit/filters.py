"""The one set of title filters. Scanners, triage, the audit and the gate all call these.

A title decides little on its own: it can drop a posting that is certainly wrong (a "Head of" role,
a cook, a thesis when you are not looking for one) and it can flag one for a closer read. Anything
uncertain is kept and flagged, because a wrongly dropped posting is never seen again while a wrongly
kept one costs one JD read.

Seniority has three outcomes:

* optional seniority - "(Senior)", "Junior/Senior", "Mid-Level / Senior", "(Senior/Lead)": the
  posting is open to your level, so the level words are removed before any check.
* bare "Senior" / "Sr."  - kept at triage; the gate decides from the years the JD asks for.
* lead, principal, staff, head of, director, manager-of-people ... - dropped at triage.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_LEVEL_WORD = r"(?:senior|sr\.?|lead|principal|staff|junior|jr\.?|mid(?:[- ]level)?|associate)"
_LEVEL_SEP = r"\s*(?:[/|,&+–-]|\bor\b|\boder\b|\bund\b|\band\b|\bbis\b|\bto\b)\s*"
# "(Senior)", "(Junior/Senior)", "(Senior/Lead)": a bracket that lists levels including senior/junior.
_OPTIONAL_BRACKET = re.compile(
    r"\((?=[^)]*\b(?:senior|sr|junior|jr)\b)\s*%s-?(?:%s%s)*\s*\)" % (_LEVEL_WORD, _LEVEL_SEP, _LEVEL_WORD),
    re.I)
# "Junior/Senior", "Mid-Level / Senior", "Senior or Junior" outside brackets.
_OPTIONAL_PAIR = re.compile(
    r"\b(?:junior|jr\.?|associate|mid(?:[\s-]?level)?)\s*(?:&|/|\bund\b|\band\b|\bor\b|\boder\b|-)\s*(?:senior|sr\.?)"
    r"(?=\W|$)|\b(?:senior|sr\.?)\s*(?:&|/|\bor\b|\boder\b|-)\s*(?:junior|jr\.?|associate|mid(?:[\s-]?level)?)\b",
    re.I)
_BARE_SENIOR = re.compile(r"\b(senior|sr\.?)(?=\W|$)", re.I)

HARD_SENIOR = re.compile(
    r"\b(lead\b|principal|staff\b|head of|director|chief|\bvp\b|vice president|teamleit|"
    r"leiter\b|leitung\b|architekt(?!ur)|architect\b|"
    r"(?:engineering|team|people|project|program|product|account|sales|delivery|general|it|department)"
    r"\s+manager|managing\s+director)", re.I)
STUDENT = re.compile(r"werkstudent|working[\s-]?student|studentische|\bhiwi\b|praktik|"
                     r"\bintern(?:ship)?\b|trainee|duales studium", re.I)
THESIS = re.compile(r"masterarbeit|abschlussarbeit|bachelorarbeit|master'?s? thesis|diplomarbeit|"
                    r"\bthesis\b|masterand", re.I)
TECH = re.compile(r"engineer|engineering|ingenieur|entwickl|developer|software|programm|\bdata\b|daten|"
                  r"platform|founding|full[- ]?stack|\btech|\bit\b|informati|digital|automat|cloud|"
                  r"devops|\bsre\b|system|analyst|scien|research|forsch|agent|\bapi\b|integration|"
                  r"infrastructure", re.I)


def strip_optional_seniority(title: str) -> str:
    """Title with optional level words removed: '(Senior) AI Engineer' -> ' AI Engineer'."""
    t = _OPTIONAL_BRACKET.sub(" ", title or "")
    return _OPTIONAL_PAIR.sub(" ", t)


def senior_word(title: str) -> str:
    """The bare 'Senior'/'Sr.' of a title, or '' when there is none or it is optional."""
    m = _BARE_SENIOR.search(strip_optional_seniority(title))
    return m.group(1) if m else ""


def hard_senior(title: str) -> str:
    """The lead/principal/head-of word that drops a title at triage, or ''.

    Optional seniority and a bare 'Senior' are removed first; those never drop at triage.
    """
    t = _BARE_SENIOR.sub(" ", strip_optional_seniority(title))
    m = HARD_SENIOR.search(t)
    return m.group(0).strip() if m else ""


@dataclass
class TitleVerdict:
    drop: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)

    @property
    def keep(self) -> bool:
        return not self.drop


class TitleFilter:
    """Title checks configured from settings `[filters]` and the track."""

    def __init__(self, lane_regex: str, offlane_regex: str, extra_skip: list[str] | None = None,
                 tracks: tuple[str, ...] = ("fulltime",)):
        self.lane = re.compile(lane_regex, re.I)
        self.offlane = re.compile(offlane_regex, re.I) if offlane_regex else None
        skips = [s for s in (extra_skip or []) if s.strip()]
        self.extra = re.compile("|".join(skips), re.I) if skips else None
        self.tracks = tuple(tracks)

    @classmethod
    def from_settings(cls, settings) -> TitleFilter:
        f = settings.filters
        return cls(f["lane_regex"], f["offlane_regex"], f["extra_skip_titles"],
                   tuple(settings.candidate["tracks"]))

    def check(self, title: str) -> TitleVerdict:
        v = TitleVerdict()
        t = title or ""
        hs = hard_senior(t)
        if hs:
            v.drop.append("senior-title")
        if "student" not in self.tracks:
            if THESIS.search(t):
                v.drop.append("thesis")
            elif STUDENT.search(t):
                v.flags.append("student-title")
        if self.extra and self.extra.search(t):
            v.drop.append("skip-title")
        in_lane = bool(self.lane.search(t))
        if self.offlane and self.offlane.search(t):
            if in_lane or TECH.search(t):
                v.flags.append("offlane-word")
            else:
                v.drop.append("off-lane")
        if not in_lane and "off-lane" not in v.drop:
            v.flags.append("title-not-in-lane")
        return v

"""What German level does a job description ask for?

Regex walls ("C1 within 60 characters of 'German'") break on word order, on negation and on
sentences that talk about two languages at once. This module reads a JD one clause at a time and
assigns every level word to the language it belongs to:

1. Find the language mentions in the clause (German, English, a few others).
2. Find the cue words: CEFR levels (B2, C1), adjectives (fluent, sehr gut, muttersprachlich),
   optional markers (a plus, von Vorteil, not required) and negations (no German, kein Deutsch).
3. A cue inside brackets right after a language belongs to that language: "English (C1)".
   Any other cue belongs to the nearest language mention within ~45 characters.
4. Languages joined by and/und/comma share cues they do not have themselves:
   "German and English (C1)" asks C1 of both. Languages joined by or/oder are alternatives:
   "Deutsch oder Englisch auf muttersprachlichem Niveau" is satisfied by English.

The result per clause is a GermanRequirement (level, optional, either-or); `assess()` returns the
strictest required one. The gate turns that into BLOCK / REVIEW using your own level from config.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

LEVELS = ["none", "A1", "A2", "B1", "B2", "C1", "C2"]
RANK = {lv: i for i, lv in enumerate(LEVELS)}

# --- language mentions ------------------------------------------------------------------------
# German mentions that are a language, not a market or a company: "Deutsch", "Deutschkenntnisse",
# "deutschsprachig", "German" - but not "Deutschland", "Deutsche Gleiswerke", "German market".
_NOT_LANG_AFTER = (r"(?!\s+(?:market|markets|customers?|clients?|compan(?:y|ies)|law|legal|tax|"
                   r"government|authorities|startups?|mittelstand|engineering|automotive|industry|"
                   r"office|offices|subsidiary|entity|headquarters|team|teams|speaking\s+(?:market|region|"
                   r"countries)|citizenship|residen\w+|work\s+permit))")
_GERMAN = re.compile(
    r"\b(?:deutsch(?!land)(?!e[nrms]?\b)\w*+-?|deutsche[nrms]?\s+sprach\w*|german(?!y)(?!ic)\w*+"
    + _NOT_LANG_AFTER + r")", re.I)
_DE_REGION = re.compile(r"deutschsprachige[nmr]?\s+(?:raum|markt|region|l(?:ä|ae)nder)", re.I)
_ENGLISH = re.compile(r"\b(?:englisch\w*-?|english\w*)", re.I)
_OTHER = re.compile(r"\b(?:french|franz(?:ö|oe)sisch\w*|spanish|spanisch\w*|italian|italienisch\w*|"
                    r"polish|polnisch\w*|dutch|niederl(?:ä|ae)ndisch\w*|portuguese|chinese|mandarin|"
                    r"japanese|arabic|turkish|russian)\b", re.I)

# --- cue words --------------------------------------------------------------------------------
# Ordered longest-first; one alternation so finditer never double-counts "sehr gut" as "gut".
_CUES = [
    ("C2", r"muttersprach\w*|native(?:[\s-]+(?:level|speaker|speaking))?|mother[\s-]+tongue|"
           r"first\s+language|erstsprache|\bc2\b"),
    ("C1", r"\bc1\b|flie(?:ss|ß)end\w*|fluent\w*|fluency|verhandlungssicher\w*|"
           r"sehr\s+gut\w*|very\s+good|excellent|exzellent\w*|ausgezeichnet\w*|hervorragend\w*|"
           r"full\s+professional(?:\s+proficiency)?|business[\s-]+(?:fluent|level|proficiency|german)|"
           r"sprachgewandt\w*|sprachbeherrschung|perfekt\w*|perfect|\bsicher(?:e[snmr]?)?\b|strong|"
           r"in\s+wort\s+und\s+schrift|written\s+and\s+(?:spoken|verbal)|spoken\s+and\s+written"),
    ("B2", r"\bb2\b|\bgut(?:e|es|en|er|em)?\b|\bgood\b|solid\w*|proficien\w*|"
           r"working\s+(?:knowledge|proficiency)|professional\s+working"),
    ("B1", r"\bb1\b|grundlegend\w*|basic|grundkenntnisse|conversational|some\s+knowledge|"
           r"erste\s+kenntnisse|intermediate"),
    ("A2", r"\ba2\b|\ba1\b|beginner|anf(?:ä|ae)nger\w*"),
    ("OPT", r"not\s+(?:required|necessary|mandatory|needed|a\s+must|essential)|"
            r"nicht\s+(?:erforderlich|notwendig|zwingend|vorausgesetzt|n(?:ö|oe)tig|n(?:ö|oe)tig)|"
            r"kein(?:e)?\s+(?:muss|voraussetzung|pflicht)|optional|(?:an?|ein)\s+(?:\w+\s+)?plus|"
            r"von\s+vorteil|vorteilhaft|w(?:ü|ue)nschenswert|nice[\s-]to[\s-]have|"
            r"an?\s+advantage|advantageous|an?\s+asset|bonus|welcome|willkommen|beneficial|desirable|"
            r"preferred|preferably|ideally|idealerweise|helpful|hilfreich|erw(?:ü|ue)nscht|"
            r"is\s+enough|are\s+enough|sufficient|reicht|reichen|gen(?:ü|ue)gt|gen(?:ü|ue)gen|ausreichend"),
    ("NEG", r"\b(?:no|kein\w*|ohne|without|don'?t\s+need|do\s+not\s+need|not\s+need)\b"),
    ("REQ", r"required|erforderlich|vorausgesetzt|zwingend|mandatory|must|voraussetzung|essential|"
            r"necessary|notwendig|n(?:ö|oe)tig|kenntnisse|skills|sprachkenntnisse|language|"
            r"speak\w*|spoken|written|communicat\w*|kommunikation\w*|level|niveau"),
]
_CUE_RE = re.compile("|".join(f"(?P<{name}_{i}>{rx})" for i, (name, rx) in enumerate(_CUES)), re.I)
_COURSE = re.compile(r"\b(?:course|courses|kurs\w*|lessons?|unterricht|classes|lernen|learn\w*|"
                     r"we\s+(?:offer|support|help)|wir\s+(?:bieten|unterst\w+))\b", re.I)
_OR = re.compile(r"^\W*(?:oder|or|bzw\.?|und/oder|and/or|/)\W*(?:\w+\W+){0,3}?$", re.I)
_AND = re.compile(r"^[\s,]*(?:(?:and|und|&|sowie|as\s+well\s+as)\s*)?(?:\w+\s+){0,1}$", re.I)

ATTACH = 45  # max characters between a cue and the language it is attached to


@dataclass
class GermanRequirement:
    level: str            # "none" .. "C2", or "?" when German is required with no level stated
    optional: bool
    either_or: bool       # German OR English satisfies it
    evidence: str

    @property
    def rank(self) -> int:
        return RANK.get(self.level, 0)


def clauses(text: str) -> list[str]:
    """Split on sentence ends, semicolons, bullets and line breaks; keep commas (they carry
    coordination: 'German, English and French at C1')."""
    t = re.sub(r"\b(z\.\s?b|e\.\s?g|i\.\s?e|bzw|ca|etc|inkl|evtl|ggf|mind|min|u\.\s?a)\.", r"\1", text or "", flags=re.I)
    parts = re.split(r"(?<=[.!?])\s+|[;\n\r•·▪●]+|\s[-–]\s(?=[A-ZÄÖÜ])", t)
    return [p.strip() for p in parts if p and p.strip()]


def _mentions(clause: str):
    out = []
    for rx, lang in ((_GERMAN, "de"), (_ENGLISH, "en"), (_OTHER, "xx")):
        for m in rx.finditer(clause):
            if lang == "de" and _DE_REGION.match(clause, m.start()):
                continue
            out.append((m.start(), m.end(), lang))
    out.sort()
    # drop overlaps (e.g. "deutsche sprache" vs "sprach")
    keep = []
    for s, e, lang in out:
        if keep and s < keep[-1][1]:
            continue
        keep.append((s, e, lang))
    return keep


def _cues(clause: str):
    out = []
    for m in _CUE_RE.finditer(clause):
        kind = m.lastgroup.split("_")[0]
        out.append((m.start(), m.end(), kind, m.group(0)))
    return out


def _bracket_owner(clause: str, cue_start: int, mentions) -> int | None:
    """Index of the mention whose '( ... )' contains this cue, if the bracket follows it directly."""
    open_ = clause.rfind("(", 0, cue_start)
    if open_ == -1 or ")" in clause[open_:cue_start]:
        return None
    for i, (_s, e, _) in enumerate(mentions):
        if 0 <= open_ - e <= 3:
            return i
    return None


def _nearest(cue_s: int, cue_e: int, mentions) -> int | None:
    best, best_d = None, ATTACH + 1
    for i, (s, e, _) in enumerate(mentions):
        d = s - cue_e if s >= cue_e else (cue_s - e if cue_s >= e else 0)
        # prefer the following mention on a tie: "fluent German, English" -> German
        if d < best_d or (d == best_d and s >= cue_e):
            best, best_d = i, d
    return best


def _groups(clause: str, mentions):
    """Union-find over mentions joined by and/und/comma (shared cues) and or/oder (alternatives)."""
    parent = list(range(len(mentions)))

    def find(i):
        while parent[i] != i:
            i = parent[i]
        return i

    either = set()
    for i in range(len(mentions) - 1):
        gap = clause[mentions[i][1]:mentions[i + 1][0]]
        if _OR.match(gap):
            either.add(i)
            either.add(i + 1)
        elif _AND.match(gap) and len(gap) <= 20:
            parent[find(i + 1)] = find(i)
    return find, either


def _level_of(cues) -> str | None:
    explicit = [k for k, w in cues if re.fullmatch(r"(?i)[abc][12]", w.strip())]
    pool = explicit or [k for k, _ in cues if k in RANK]
    return max(pool, key=RANK.get) if pool else None


def assess_clause(clause: str) -> GermanRequirement | None:
    mentions = _mentions(clause)
    if not any(lang == "de" for *_, lang in mentions):
        return None
    if _COURSE.search(clause):
        return None
    own: dict[int, list] = {i: [] for i in range(len(mentions))}
    for s, e, kind, word in _cues(clause):
        if kind == "NEG":
            # a negation only counts right before German: "no German", "keine Deutschkenntnisse"
            owner = next((i for i, (ms, _, lang) in enumerate(mentions)
                          if lang == "de" and 0 <= ms - e <= 15), None)
            if owner is not None:
                own[owner].append((kind, word))
            continue
        owner = _bracket_owner(clause, s, mentions)
        if owner is None:
            owner = _nearest(s, e, mentions)
        if owner is not None:
            own[owner].append((kind, word))
    find, either = _groups(clause, mentions)
    best = None
    for i, (s, e, lang) in enumerate(mentions):
        if lang != "de":
            continue
        cues = list(own[i])
        group = [j for j in range(len(mentions)) if find(j) == find(i) and j != i]
        level = _level_of(cues)
        if level is None:
            shared = [c for j in group for c in own[j] if c[0] in RANK]
            level = _level_of(shared)
        kinds = {k for k, _ in cues} | {k for j in group for k, _ in own[j] if k in ("OPT", "NEG")}
        optional = "OPT" in kinds or "NEG" in kinds
        required = level is not None or "REQ" in {k for k, _ in cues} or \
            re.search(r"kenntnis|sprach|skill", clause[s:e + 15], re.I) is not None
        if not required and not optional:
            continue
        req = GermanRequirement(level or "?", optional, i in either, clause.strip()[:90])
        if best is None or (not req.optional and not req.either_or and
                            (best.optional or best.either_or or req.rank > best.rank)):
            best = req
    return best


def assess(text: str) -> list[GermanRequirement]:
    """Every German requirement the JD states, one per clause that mentions German."""
    out = []
    for c in clauses(text):
        r = assess_clause(c)
        if r:
            out.append(r)
    return out


def strictest(reqs: list[GermanRequirement]) -> GermanRequirement | None:
    """The hardest non-optional, non-alternative requirement; None if German is never required."""
    hard = [r for r in reqs if not r.optional and not r.either_or]
    if not hard:
        return None
    return max(hard, key=lambda r: (r.rank if r.level != "?" else 0.5))

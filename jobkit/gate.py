"""The JD gate: read one job description and answer BLOCK, REVIEW or GENERATE before you spend an
hour on a tailored application.

* BLOCK    - a hard requirement you do not meet (German above your level, a years floor above your
             limit, a lead/principal seat, a required stack you do not have, a student role on the
             wrong track, a company that rejected you inside the cooldown). Exit code 2.
* REVIEW   - something a human should read first (German one level above yours, Senior title with a
             years number inside your longshot limit, years preferred rather than required, an
             agency poster, a high applicant count). Exit code 0.
* GENERATE - nothing fired.

Every threshold comes from `[candidate]` and `[gate]` in the settings, so the same code serves a
B1 German speaker with 2 years of experience and a C1 speaker with 6.

After the gate, `outliers.py` runs a second, data-driven pass of extra patterns (see that module).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import experience, language
from .companies import word_in_list
from .config import TRACK_ALIASES, TRACKS
from .filters import senior_word

Finding = tuple[str, str]  # (reason, evidence)

_NOTES_MARKER = re.compile(r"^\s*-{2,}\s*CANDIDATE[-\s]SIDE\s+NOTES.*$", re.I | re.M)


@dataclass
class GateResult:
    hard: list[Finding] = field(default_factory=list)
    soft: list[Finding] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        return "BLOCK" if self.hard else "REVIEW" if self.soft else "GENERATE"


def prepare(text: str) -> str:
    """Employer text only, lowercased, URLs removed, 'mind.'/'min.' expanded, markdown escapes undone."""
    m = _NOTES_MARKER.search(text or "")
    t = (text or "")[:m.start()] if m else (text or "")
    t = re.sub(r"\\([^\w\s])", r"\1", t)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"\bmind\.\s*|\bmin\.\s*(?=\d)", "mindestens ", t, flags=re.I)
    return t


# --- seniority in the body -----------------------------------------------------------------------
_LEAD_SEAT = re.compile(
    r"(?<!with\sthe\s)(?<!with\sour\s)(?<!mit\sdem\s)(?<!mit\sunserem\s)(?<!to\sthe\s)(?<!to\sour\s)"
    r"(?<!to\sthe\steam\s)(?<!to\sour\steam\s)(?<!to\steam\s)(?<!report\sto\s)"
    r"\b(staff|principal|lead\b|leitende[rn]?|head\s+of)\b[^.\n]{0,30}(engineer|developer|scientist|entwickler)"
    r"(?![^.\n]{0,60}\b(?:als\s+sparring|sparring\s*partner|zur\s+seite|as\s+(?:your\s+)?mentors?|"
    r"mentor(?:s|ing)?\s+you|to\s+support\s+you|unterst\w*\s+dich))|seniority\s*[:=]\s*(staff|lead|principal)",
    re.I)

# --- student-shaped roles (track-scoped) ---------------------------------------------------------
_PRAKTIKUM = re.compile(
    r"\b(praktikum|praktikant\w*|pflichtpraktikum)\b"
    r"|\b(typ|type|position|role|employment\s+type|anstellungsart)\s*[:=]?\s*(internship|intern|praktika)\b"
    r"|\bintern(ship)?\s+(position|role|program(me)?|opportunity|stelle)\b"
    r"|\b(seeking|looking\s+for|hiring)\s+an?\s+intern\b|\bas\s+an?\s+(working\s+)?intern\b", re.I)
_THESIS = re.compile(r"\b(masterarbeit|abschlussarbeit|bachelorarbeit|master'?s?\s+thesis|"
                     r"thesis\s+(position|student|role)|working\s+student\s+thesis)\b", re.I)
_WERKSTUDENT = re.compile(r"\b(werkstudent\w*|working\s+student|studentische[rn]?\s+(hilfskraft|mitarbeiter\w*)|"
                          r"hiwi)\b", re.I)
_PRIOR_EXPERIENCE = re.compile(r"(?:erfahrung\w*|experience|durch|through|gained|gesammelt\w*|z\.?\s*b\.?|"
                               r"e\.?\s*g\.?|such\s+as)[^\n;]{0,45}$", re.I)
_WS_ALT = re.compile(r"(?:werkstudent\w*|working[\s-]student\w*)\s*(?:oder|or|bzw\.?|/|und/oder|and/or)\s*"
                     r"(?:\w+\s+)?$|^\w*\s*(?:oder|or|bzw\.?|/|und/oder|and/or)\s*(?:\w+\s+){0,2}?"
                     r"(?:werkstudent\w*|working[\s-]student\w*)", re.I)

# --- contract type ------------------------------------------------------------------------------
# Hourly pay is NOT here: "16 EUR per hour" is how student jobs state their salary.
_FREELANCE = re.compile(r"\b(freelance\w*|freiberuf\w*|contractor|arbeitnehmer(?:ü|ue)berlassung|zeitarbeit|"
                        r"contract\s+role|b2b\s+contract)\b", re.I)
_EMPLOY = (r"(?:permanent|festanstellung|festangestellt\w*|full[\s-]?time|employ\w*|angestellt\w*|"
           r"unbefristet\w*|vollzeit)")
_FREELANCE_ALT = re.compile(
    rf"{_EMPLOY}(?:\s+\w+)?\s*(?:or|oder|bzw\.?|/)\s*(?:(?:als|as|a|an|in)\s+)?$|"
    rf"^\w*\s*(?:or|oder|bzw\.?|/)\s*(?:(?:als|as|a|an|in|eine?r?)\s+)?{_EMPLOY}|"
    r"^[^.\n;]{0,35}\b(?:also\s+possible|is\s+possible|ebenfalls\s+m(?:ö|oe)glich|auch\s+m(?:ö|oe)glich|optional)\b",
    re.I)

# --- required stack -----------------------------------------------------------------------------
_REQ_ANCHOR = r"(?:required|must[\s-]+have|must|strong|expert\w*|dealbreaker|erforderlich|zwingend|solid|proven)"
_STACK_OPTIONAL_AFTER = re.compile(
    r"^[\s)\]]*(?:\([^()\n]{0,30}\)\s*)?(?:is\s+|are\s+|would\s+be\s+|w(?:ä|ae)re\s+)?(?:an?\s+|ein\s+)?"
    r"(?:(?:big|strong|nice|great)\s+)?(?:plus|bonus|advantage|nice[\s-]to[\s-]have|preferred|optional|"
    r"von\s+vorteil|w(?:ü|ue)nschenswert)\b", re.I)

# --- stated must-have capabilities ---------------------------------------------------------------
_STATED = re.compile(r"\b(?:proven|demonstrated|demonstrable|nachweisbar\w*|nachgewiesen\w*|must\s+have|"
                     r"required:?)\s+((?:[\w+#./-]+\s+){0,6}?[\w+#./-]+?)\s+(?:experience|expertise|skills?|"
                     r"erfahrung|kenntnisse)\b", re.I)
_STATED_STOP = re.compile(r"^(?:work(ing)?|professional|relevant|prior|previous|practical|hands[-\s]?on|"
                          r"track\s+record\s+of|industry)$", re.I)

_APPLICANTS = re.compile(r"\b(over\s+\d{3}|mehr\s+als\s+\d{3}|\d{2,4})\+?\s+(?:applicants|bewerber\w*|bewerbungen)",
                         re.I)


def _stated_requirements(t: str) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for m in _STATED.finditer(t):
        words = [w for w in re.sub(r"\s+", " ", m.group(1)).strip().lower().split() if not _STATED_STOP.match(w)]
        if words:
            k = " ".join(words)
            counts[k] = counts.get(k, 0) + 1
    return sorted(counts.items(), key=lambda kv: -kv[1])


def _stack_findings(t: str, blocked: list[str], held: list[str]) -> tuple[list[Finding], list[Finding]]:
    if not blocked:
        return [], []
    tok = "(?:" + "|".join(re.escape(b).replace(r"\.", r"\.?") for b in blocked) + ")"
    alt = "(?:" + "|".join(re.escape(h).replace(r"\ ", r"[\s-]") for h in held) + ")" if held else None
    disj = r"\s*(?:\(\s*)?(?:and/or|und/oder|oder|or|/)\s*"
    paren = r"(?:\s*\([^()\n]{0,30}\))?"
    either = re.compile(rf"\b{alt}(?![\w#+]){paren}{disj}{tok}\b|\b{tok}\b{paren}{disj}{alt}(?![\w#+])", re.I) \
        if alt else None
    req = re.compile(rf"\b{_REQ_ANCHOR}\b[^.\n]{{0,40}}?\b({tok})\b|\b({tok})\b[^.\n]{{0,25}}\b"
                     r"(?:required|erforderlich|zwingend|must)\b", re.I)
    hard, soft = [], []
    for m in req.finditer(t):
        span_s = m.start(1) if m.group(1) else m.start(2)
        span_e = m.end(1) if m.group(1) else m.end(2)
        if _STACK_OPTIONAL_AFTER.search(t[span_e:span_e + 40]):
            continue
        if either and any(d.start() < span_e + 2 and d.end() > span_s - 2
                          for d in either.finditer(t, max(0, span_s - 80), min(len(t), span_e + 80))):
            continue
        hard.append(("Required stack you do not list as held: " + (m.group(1) or m.group(2)),
                     m.group(0).strip()[:60]))
        break
    m = re.search(rf"\b{tok}\b", t, re.I)
    if m and not hard:
        soft.append(("Blocked-stack word present (fine if it is a plus, not a requirement)", m.group(0)))
    return hard, soft


def _track_findings(t: str, track: str) -> tuple[list[Finding], list[Finding]]:
    hard, soft = [], []
    m = _PRAKTIKUM.search(t)
    if m and not _WS_ALT.search(t[max(0, m.start() - 40):m.start()]) and not _WS_ALT.search(t[m.end():m.end() + 50]):
        hard.append(("Internship / Praktikum role", m.group(0)))
    if track == "fulltime":
        m = _THESIS.search(t)
        if m:
            hard.append(("Thesis role (student track; you search full-time)", m.group(0)))
        for m in _WERKSTUDENT.finditer(t):
            if not _PRIOR_EXPERIENCE.search(t[max(0, m.start() - 60):m.start()]):
                hard.append(("Working-student role (student track; you search full-time)", m.group(0)))
                break
    elif track == "student":
        m = re.search(r"\b(vollzeit|full[-\s]?time|40\s*(?:h|hours|stunden))\b", t, re.I)
        if m:
            soft.append(("Full-time posting on the student track: confirm part-time hours are possible", m.group(0)))
    if re.search(r"\b(internship|intern)\b", t, re.I) and not any("Internship" in h[0] for h in hard):
        soft.append(("The word 'intern' appears: check it describes this role, not a career path", "intern"))
    return hard, soft


def _runway_finding(t: str, available_until: str) -> Finding | None:
    """Student track: a minimum commitment longer than you can stay."""
    if not available_until:
        return None
    from datetime import date
    try:
        y, mo = (int(x) for x in available_until.split("-")[:2])
    except ValueError:
        return None
    today = date.today()
    runway = (y - today.year) * 12 + (mo - today.month)
    rx = re.compile(r"(?:mindestens|at\s+least|minimum(?:\s+of)?|for\s+a\s+minimum\s+of|f(?:ü|ue)r\s+mindestens)\s+"
                    r"(\d{1,2})\s*(monate?n?|months?|jahre?n?|years?)\b(?![^.\n]{0,30}(?:experience|erfahrung))", re.I)
    for m in rx.finditer(t):
        n = int(m.group(1)) * (12 if m.group(2).lower().startswith(("j", "y")) else 1)
        if n > runway:
            return (f"Minimum commitment of {n} months, you are available for {max(runway, 0)}", m.group(0))
    return None


def check(text: str, settings, company: str | None = None, title: str | None = None,
          track: str | None = None, dedup=None) -> GateResult:
    """Run every rule. `dedup` (a dedup.Dedup) adds the ledger check when a company is given."""
    cand, gcfg = settings.candidate, settings.gate
    track = TRACK_ALIASES.get(track or settings.default_track, track or settings.default_track)
    if track not in TRACKS:
        raise ValueError(f"unknown track {track!r}; use one of {TRACKS}")
    raw = prepare(text)
    t = raw.lower()
    res = GateResult()
    hard, soft = res.hard, res.soft

    # 1. ghost employers recognised from the body
    for pat in gcfg["ghost_body_patterns"]:
        m = re.search(pat, raw, re.I)
        if m:
            hard.append(("Ghost employer (body pattern from config)", m.group(0)[:60]))

    # 2. German
    mine = language.RANK.get(cand["german_level"].upper() if cand["german_level"] != "none" else "none", 0)
    req = language.strictest(language.assess(raw))
    if req:
        if req.level == "?":
            soft.append(("German required, level not stated: read the language section", req.evidence[:60]))
        elif req.rank > mine + cand["german_stretch"]:
            hard.append((f"German {req.level} required (yours: {cand['german_level']})", req.evidence[:60]))
        elif req.rank > mine:
            soft.append((f"German {req.level} asked, one step above yours ({cand['german_level']})",
                         req.evidence[:60]))

    # 3. years of experience, with the Senior-title longshot rule
    limit = cand["max_years_experience"]
    floors = experience.floors(raw)
    required = [f for f in floors if f.kind == "required"]
    numbers = [f.years for f in required if f.years is not None]
    vague = [f for f in required if f.years is None]
    years_hard: list[Finding] = []
    if numbers and max(numbers) > limit:
        worst = max((f for f in required if f.years is not None), key=lambda f: f.years)
        years_hard.append((f"Years floor {worst.years:g} > your limit {limit}", worst.evidence))
    elif vague and cand["vague_years"] == "block":
        years_hard.append(("Unquantified 'several years' floor", vague[0].evidence))
    elif vague:
        soft.append(("Unquantified 'several years' floor: read the line", vague[0].evidence))
    for f in floors:
        if f.kind == "preferred" and (f.years is None or f.years > limit):
            soft.append(("Years preferred, not required", f.evidence))
        elif f.kind == "alternative" and (f.years is None or f.years > limit):
            soft.append(("Years floor with an alternative (degree / equivalent): check you hold it", f.evidence))
    sw = senior_word(title or "")
    longshot = cand["senior_longshot_max_years"]
    if sw:
        if numbers and not vague and max(numbers) <= longshot:
            years_hard = []
            soft.append((f"Senior title with {max(numbers):g} years asked: a longshot, your call", sw))
        elif not years_hard:
            years_hard.append(("Senior title without a years number inside your longshot limit", (title or "")[:60]))
    hard.extend(years_hard)

    # 4. lead / principal / staff seat
    m = _LEAD_SEAT.search(t)
    if m:
        hard.append(("Staff / principal / lead seat", m.group(0)[:60]))
    elif re.search(r"\bsenior\b[^.\n]{0,30}(engineer|developer|scientist|entwickler)", t):
        soft.append(("Senior wording in the body", "senior"))

    # 5. required stack
    h, s = _stack_findings(t, gcfg["blocked_required_skills"], cand["held_skills"])
    hard.extend(h)
    soft.extend(s)

    # 6. contract type
    if gcfg["block_freelance"]:
        for m in _FREELANCE.finditer(t):
            if not (_FREELANCE_ALT.search(t[max(0, m.start() - 50):m.start()])
                    or _FREELANCE_ALT.search(t[m.end():m.end() + 50])):
                hard.append(("Freelance / contract / labour leasing", m.group(0)))
                break

    # 7. student-shaped roles, by track
    h, s = _track_findings(t, track)
    hard.extend(h)
    soft.extend(s)
    if track == "student":
        r = _runway_finding(t, cand["available_until"])
        if r:
            soft.append(r)

    # 8. stated must-have capabilities
    for phrase, n in _stated_requirements(t):
        why = (f"Stated requirement repeated x{n}: do not force past it unless you hold it" if n >= 2
               else "Stated requirement (proven / must-have): check you hold it")
        soft.append((why, phrase))

    # 9. applicant count in the text
    m = _APPLICANTS.search(t)
    if m:
        # SOFT here: a number in the body may be stale or quoted. bodyread() blocks on the live
        # top-card count instead.
        n = int(re.sub(r"\D", "", m.group(1)) or 0)
        if n >= 50:
            soft.append(("High applicant count in the text", m.group(0)))

    # 10. company: agency poster and the ledger
    if company:
        a = word_in_list(company, settings.lists["agencies"])
        if a:
            soft.append(("Agency posting: the end client is hidden", a))
        if dedup is not None:
            h, s = dedup.check(company)
            hard.extend(h)
            soft.extend(x for x in s if not x[0].startswith("Agency posting"))

    # 11. off-lane title family
    if title:
        soft.extend(offlane_flags(title, t, settings))
    return res


def offlane_flags(title: str, text: str, settings) -> list[Finding]:
    """SOFT flag when the title's family is marked off_lane in `[lanes]`. An ML title is rescued
    when the body shows at least two LLM-application signals."""
    tl = title.lower()
    fam = next((f for f in settings.lanes["family"] if re.search(f["regex"], tl, re.I)), None)
    if not fam or not fam.get("off_lane"):
        return []
    hits = sum(1 for rx in settings.lanes["llm_rescue"] if re.search(rx, text or "", re.I))
    if hits >= 2:
        return []
    return [(f"Off-lane title family ({fam['name']})", title.strip()[:60])]

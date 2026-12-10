"""Second pass after the gate: extra patterns for postings the gate gets wrong, kept as DATA.

Why a separate pass instead of more gate rules: the gate encodes general rules and has a known-answer
test suite. A miss you find in a single posting ("client-facing German", "member-state nationals
only", a fake employer) is often too specific to generalise safely. Writing it as one entry in
`config/outliers.toml` fixes that posting class today without touching the gate's tested rules.

Each entry:
    id, regex, verdict (REVIEW | BLOCK), reason, scope (body | title | company | any),
    optional musthave_verdict - the verdict to use instead when the hit sits in a must-have block
    ("Requirements:", "Must have:") or on a line that says must / required.

The suggested verdict is the stricter of the gate's verdict and the outlier verdict.
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

RANK = {"GENERATE": 0, "REVIEW": 1, "BLOCK": 2}
SCOPES = ("body", "title", "company", "any")

MUST_START = re.compile(r"^\W*(?:must[- ]?haves?|minimum qualifications?|basic qualifications?|requirements?|"
                        r"required (?:qualifications?|skills)|mandatory|essential (?:skills|requirements)|"
                        r"anforderungen|dein profil|ihr profil|das bringst du mit)\b", re.I)
MUST_END = re.compile(r"^\W*(?:nice[- ]?to[- ]?haves?|preferred|bonus|good to have|desirable|plus\b|"
                      r"what we offer|we offer|benefits|why (?:join|us)|about us|wir bieten|was wir bieten)\b", re.I)
MUST_LINE = re.compile(r"\bmust\b|\brequired\b|\bmandatory\b|\bessential\b|\bzwingend\b|\berforderlich\b", re.I)


class OutlierConfigError(ValueError):
    pass


def load(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    with open(p, "rb") as fh:
        data = tomllib.load(fh)
    pats = data.get("outlier", [])
    for e in pats:
        for key in ("id", "regex", "verdict", "reason"):
            if key not in e:
                raise OutlierConfigError(f"{p}: outlier entry {e.get('id', '?')!r} has no {key!r}")
        e.setdefault("scope", "body")
        if e["scope"] not in SCOPES:
            raise OutlierConfigError(f"{p}: {e['id']}: scope must be one of {SCOPES}")
        if e["verdict"] not in RANK or e.get("musthave_verdict", "REVIEW") not in RANK:
            raise OutlierConfigError(f"{p}: {e['id']}: verdict must be one of {list(RANK)}")
        try:
            e["_re"] = re.compile(e["regex"], re.I)
        except re.error as err:
            raise OutlierConfigError(f"{p}: {e['id']}: bad regex: {err}") from err
    return pats


def musthave_spans(text: str) -> list[tuple[int, int]]:
    spans, start, pos = [], None, 0
    for line in text.splitlines(keepends=True):
        if start is None and MUST_START.match(line):
            start = pos
        elif start is not None and MUST_END.match(line):
            spans.append((start, pos))
            start = None
        pos += len(line)
    if start is not None:
        spans.append((start, pos))
    return spans


def _line_at(text: str, i: int) -> str:
    a = text.rfind("\n", 0, i) + 1
    b = text.find("\n", i)
    return text[a:b if b != -1 else len(text)]


def scan(text: str, patterns: list[dict], company: str = "", title: str = "") -> list[dict]:
    """[{id, verdict, reason, hit}] for every pattern that fires."""
    body = re.sub(r"https?://\S+", " ", re.sub(r"\\([^\w\s])", r"\1", text or ""))
    fields = {"body": body, "company": company or "", "title": title or "",
              "any": "\n".join((company or "", title or "", body))}
    spans = None
    flags = []
    for p in patterns:
        m = p["_re"].search(fields[p["scope"]])
        if not m:
            continue
        verdict = p["verdict"]
        if p.get("musthave_verdict") and p["scope"] == "body":
            spans = musthave_spans(body) if spans is None else spans
            for mm in p["_re"].finditer(body):
                if any(a <= mm.start() < b for a, b in spans) or MUST_LINE.search(_line_at(body, mm.start())):
                    verdict, m = p["musthave_verdict"], mm
                    break
        flags.append({"id": p["id"], "verdict": verdict, "reason": p["reason"],
                      "hit": re.sub(r"\s+", " ", m.group(0)).strip()[:70]})
    return flags


def outlier_verdict(flags: list[dict]) -> str:
    return max((f["verdict"] for f in flags), key=RANK.get, default="")


def suggest(gate_verdict: str, flags: list[dict]) -> str:
    """The stricter of the two verdicts (GENERATE < REVIEW < BLOCK)."""
    ov = outlier_verdict(flags)
    if not ov:
        return gate_verdict or "GENERATE"
    if not gate_verdict:
        return ov
    return max(gate_verdict, ov, key=RANK.get)

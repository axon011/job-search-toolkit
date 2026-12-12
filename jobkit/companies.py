"""The one company-name normaliser. Scanner, triage, dedup and gate all call this module.

Two names are compared in three strengths:

* ``exact``   - the same key after normalising ("Acme GmbH" == "ACME Deutschland GmbH & Co. KG").
* ``partial`` - one name contains the other, a short name is a whole word of the longer one
  ("Acme" in "Acme Robotics"), or two multi-word names open with the same distinctive word.
  Partial matches never block on their own: "Contoso" and "Contoso Energy" are different
  employers, so a partial match is shown to you instead of decided for you.
* ``fuzzy``   - same words, each at most one typo apart ("Medtch"); treated like partial.
* ``None``    - unrelated.
"""
from __future__ import annotations

import re

_SUFFIX = re.compile(
    r"\s+(gmbh(\s*&\s*co\.?\s*kg)?|mbh|ag|se|kg|kgaa|ug|e\.?v\.?|inc\.?|ltd\.?|llc|"
    r"b\.?v\.?|n\.?v\.?|s\.?a\.?|plc|group|gruppe|holding|technologies|technology|"
    r"solutions|systems|software|consulting|deutschland|germany)\b\.?",
    re.I,
)
_ALIAS_LEAD = re.compile(r"^\s*(via|formerly|fka|ex|previously|part of|through|by|for)\b[\s.:,-]*", re.I)

# A key shorter than this only matches as a whole word ("abb" must not match "abbvie").
MIN_CONTAINMENT = 6

# Opening words too common to identify a company on their own.
GENERIC_LEAD = {
    "deutsche", "deutscher", "deutsches", "german", "germany", "european", "europe", "global",
    "international", "digital", "technische", "universitaet", "universitat", "university",
    "hochschule", "institut", "institute", "stiftung", "gesellschaft", "stadtwerke", "software",
    "systems", "system", "technology", "consulting", "services", "service", "capital", "energy",
    "medical", "mobile", "quantum", "future", "smart", "cloud", "cyber", "robotics", "health",
    "berlin", "muenchen", "munich", "hamburg", "frankfurt", "stuttgart", "agency", "unnamed",
    "applied", "advanced", "intelligent", "machine", "project", "product", "people", "talent",
}


def normalize(name: str) -> str:
    """Comparison key: lowercase, no legal form, no markup, no bracketed notes.

    >>> normalize("**Acme Robotics GmbH & Co. KG** (Berlin) [rejected]")
    'acme robotics'
    """
    s = name or ""
    s = re.sub(r"\[.*?\]", " ", s)
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"[*_`]", "", s)
    s = s.split("·")[0].lower().strip()
    s = re.sub(r"(?<=\w)[-–—](?=\w)", " ", s)
    prev = None
    while prev != s:  # "GmbH & Co. KG" needs more than one pass
        prev = s
        s = _SUFFIX.sub("", s).strip(" .,-—–")
    s = re.sub(r"[^a-z0-9+&. äöüß]+", " ", s)
    s = s.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return re.sub(r"\s+", " ", s).strip()


def compact(name: str) -> str:
    """normalize() without spaces or punctuation, for id-like comparisons ("a.c.m.e" == "acme")."""
    return re.sub(r"[^a-z0-9]+", "", normalize(name))


def alias_keys(name: str) -> list[str]:
    """Every identity a name carries: the lead name, then one key per parenthetical.

    >>> alias_keys("Example AG (via Sample Recruiting)")
    ['example', 'sample recruiting']
    """
    keys = [normalize(name)]
    for inner in re.findall(r"\(([^)]*)\)", name or ""):
        k = normalize(_ALIAS_LEAD.sub("", inner))
        if k:
            keys.append(k)
    out: list[str] = []
    for k in keys:
        if k and k not in out:
            out.append(k)
    return out


def _token_hit(a: str, b: str) -> bool:
    short, long_ = sorted((a, b), key=len)
    return bool(short) and short != long_ and short in long_.split()


def _lead_token_hit(a: str, b: str) -> bool:
    x, y = a.split(), b.split()
    if len(x) < 2 or len(y) < 2 or x[0] != y[0]:
        return False
    return len(x[0]) >= 6 and x[0].isalpha() and x[0] not in GENERIC_LEAD


def _edit1(a: str, b: str) -> bool:
    """True when two words differ by one insertion, deletion or substitution."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=True)) == 1
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def _fuzzy_words(a: str, b: str) -> bool:
    """Same number of words; each pair equal, or a typo apart when the word has 6+ letters.

    "Helios Medtech" ~ "Helios Medtch", but "Nordlicht Bahn" is not a typo of "Nordlicht Bank": a
    4-letter word one letter apart is a different word, not a typo.
    """
    x, y = a.split(), b.split()
    if len(x) != len(y) or len(x) < 2:
        return False
    changed = False
    for p, q in zip(x, y, strict=True):
        if p == q:
            continue
        if min(len(p), len(q)) < 6 or not (p.isalpha() and q.isalpha()) or not _edit1(p, q):
            return False
        changed = True
    return changed


def match_kind(key: str, other: str) -> str | None:
    """'exact' | 'partial' | 'fuzzy' | None for two normalised keys."""
    if not key or not other:
        return None
    if key == other:
        return "exact"
    if min(key, other, key=len) in GENERIC_LEAD:
        # "Digital Solutions GmbH" strips down to "digital": one generic word names nobody.
        return None
    if len(key) >= MIN_CONTAINMENT and len(other) >= MIN_CONTAINMENT and (key in other or other in key):
        return "partial"
    if _fuzzy_words(key, other):
        return "fuzzy"
    if _token_hit(key, other) or _lead_token_hit(key, other):
        return "partial"
    return None


def same_company(a: str, b: str) -> str | None:
    """match_kind() over every alias of two raw names; the strongest result wins."""
    best = None
    for x in alias_keys(a):
        for y in alias_keys(b):
            k = match_kind(x, y)
            if k == "exact":
                return "exact"
            best = best or k
    return best


def in_list(name: str, names) -> str:
    """The entry of `names` that `name` matches exactly (by any alias), else ''.

    Used for the ghost-employer and agency lists, where a partial match must not count
    ("Example" must not hit "Example Ventures").
    """
    keys = set(alias_keys(name))
    if not keys:
        return ""
    for entry in names or ():
        if keys & set(alias_keys(entry)):
            return entry
    return ""


def word_in_list(name: str, names) -> str:
    """The entry of `names` that appears as whole words inside `name`, else ''.

    Agencies post under longer names ("Sample Recruiting Partners Berlin"), so this is looser
    than in_list(): the entry's words must appear in order as whole words.
    """
    hay = " " + normalize(name).replace("&", " and ") + " "
    for entry in names or ():
        k = normalize(entry).replace("&", " and ")
        if k and (" " + k + " ") in hay:
            return entry
    return ""

"""Agency postings hide the employer. This finds the end client's name in the text when it is there.

A recruiter posts "Our client, Example Robotics, is hiring ...". The posting company is the agency, so
a ledger check on it says nothing; the check that matters is on the client. `find_client(text)`
returns the first name a client phrase introduces, and `match_ledger(client, records)` says whether
you applied to that client before (exact / partial, the same strengths as companies.same_company).
"""
from __future__ import annotations

import re

from .companies import alias_keys, match_kind, normalize

_NAME = r"([A-Z][\w&.\-]*(?:\s+(?:[A-Z][\w&.\-]*|von|und|of|&)){0,5})"
_PHRASES = [
    r"(?:our|one of our|a|an|my)\s+(?:valued\s+|well[- ]known\s+|international\s+)?client[s]?,?\s+(?:is\s+|are\s+)?",
    r"on behalf of\s+(?:our client\s+)?",
    r"(?:f(?:ü|ue)r|bei)\s+unsere[nmr]?\s+(?:Kunden|Mandanten|Auftraggeber)\s+",
    r"unser(?:e|en|em)?\s+(?:Kunde|Kundin|Mandant|Auftraggeber)\s+",
    r"im\s+Auftrag\s+(?:von|unseres\s+Kunden)\s+",
    r"(?:placing you|placement)\s+(?:at|with)\s+",
]
_RX = [re.compile("(?i:" + p + ")" + _NAME) for p in _PHRASES]
_STOP = {"a", "an", "the", "our", "leading", "global", "growing", "innovative", "well", "international",
         "top", "fast", "german", "european", "ein", "eine", "der", "die", "das", "unser", "unsere"}


def find_client(text: str) -> str:
    """The end client named by a client phrase, or ''. Starts at the first match in the text."""
    best = None
    for rx in _RX:
        for m in rx.finditer(text or ""):
            name = m.group(1).strip(" .,-")
            first = name.split()[0].lower() if name else ""
            if not name or first in _STOP:
                continue
            if best is None or m.start() < best[0]:
                best = (m.start(), name)
            break
    return best[1] if best else ""


def match_ledger(client: str, records) -> list[tuple[object, str]]:
    """[(record, 'exact'|'partial')] for ledger rows whose company matches `client`."""
    out = []
    ck = alias_keys(client)
    for r in records:
        kinds = [match_kind(a, b) for a in ck for b in r.aliases]
        kind = "exact" if "exact" in kinds else ("partial" if any(kinds) else None)
        if kind:
            out.append((r, kind))
    return out


__all__ = ["find_client", "match_ledger", "normalize"]

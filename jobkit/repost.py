"""Repost detection and a posting's true age.

Job boards re-list the same opening under a new date, so "posted 2 days ago" can be a three-month-old
requisition. A new posting is a repost of an earlier one when ALL of these hold:

* same employer (company_match: normalised names equal),
* same title (normalised: case, "(m/w/d)", punctuation and German sharp s / umlauts folded),
* same city (a blank city on either side counts as a match: boards often omit it),
* the earlier posting was last seen at most `MAX_GAP_DAYS` (45) days before,
* the word 3-gram Jaccard similarity of the two descriptions is at least `MIN_JACCARD` (0.8).

Reposts chain: A (day 0), B (day 40, repost of A), C (day 80, repost of B) all share A's date, so
C's true age is measured from day 0 although each hop is under 45 days. The chain's start is stored
as `root_seen`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from .companies import normalize
from .ledger import parse_date
from .store import Store

MAX_GAP_DAYS = 45
MIN_JACCARD = 0.8

_TITLE_NOISE = re.compile(r"\(\s*[mwfdxi][\s/*:|-]*[mwfdxi]?[\s/*:|-]*[mwfdxi]?\s*\)|\b[mwd]/[mwd](/[mwd])?\b", re.I)


def norm_title(title: str) -> str:
    t = _TITLE_NOISE.sub(" ", (title or "").lower())
    t = t.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+#. ]+", " ", t)).strip()


def norm_city(city: str) -> str:
    c = (city or "").lower().split(",")[0]
    c = c.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return re.sub(r"[^a-z]+", "", c)


def shingles(text: str, n: int = 3) -> set[str]:
    words = re.findall(r"[a-z0-9äöüß+#]+", (text or "").lower())
    if len(words) < n:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass
class Observation:
    is_repost: bool
    first_seen: str          # when the chain's first posting was seen (this posting's date if new)
    true_age_days: int       # today - first_seen
    previous_url: str = ""
    similarity: float = 0.0

    def note(self) -> str:
        if not self.is_repost:
            return ""
        return (f"Repost of a posting first seen {self.first_seen} ({self.true_age_days} days ago, "
                f"description {self.similarity:.0%} the same): the opening may be stale")


def observe(store: Store, company: str, title: str, city: str, text: str, today: date,
            url: str = "", record: bool = True) -> Observation:
    """Compare a posting with earlier ones in `store` and (if `record`) remember it.

    Seeing the same url twice is not a repost: it returns the stored chain start.
    """
    ckey, tkey, ykey = normalize(company), norm_title(title), norm_city(city)
    sh = shingles(text)
    best = None
    rows = store.db.execute("SELECT * FROM postings WHERE company=?", (ckey,)).fetchall()
    for r in rows:
        if url and r["url"] == url:
            seen = parse_date(r["root_seen"]) or today
            return Observation(False, r["root_seen"], (today - seen).days)
        last = parse_date(r["first_seen"])
        if not last or norm_title(r["title"]) != tkey:
            continue
        if ykey and r["city"] and r["city"] != ykey:
            continue
        if not (0 <= (today - last).days <= MAX_GAP_DAYS):
            continue
        sim = jaccard(sh, set(filter(None, r["shingles"].split("\x1f"))))
        if sim >= MIN_JACCARD and (best is None or sim > best[1]):
            best = (r, sim)
    if best:
        r, sim = best
        root = parse_date(r["root_seen"]) or today
        obs = Observation(True, r["root_seen"], (today - root).days, r["url"], sim)
        root_seen = r["root_seen"]
    else:
        obs = Observation(False, today.isoformat(), 0)
        root_seen = today.isoformat()
    if record:
        with store.write() as db:
            db.execute("INSERT INTO postings (company,title,city,first_seen,root_seen,url,shingles) "
                       "VALUES (?,?,?,?,?,?,?)",
                       (ckey, title, ykey, today.isoformat(), root_seen, url, "\x1f".join(sorted(sh))))
    return obs

"""Have I applied to this company (or this exact role) before, and does that matter now?

Rules, all read from the ledger (see ledger.py) and the `[dedup]` settings:

* Rejected or interviewed, exact company match, inside the cooldown  -> BLOCK.
  The cooldown is measured from the rejection date when the ledger has one, else from the apply
  date. Bands: `cooldown_days` for a human rejection, `knockout_cooldown_days` for a rejection that
  came within `knockout_latency_days` (an automated screen), `post_interview_cooldown_days` after
  an interview.
* Same rejection but older than the cooldown -> REVIEW (re-applying is allowed, you decide).
* Partial name match (Acme vs Acme Robotics) -> REVIEW, never BLOCK: they may be separate employers.
* Application open, ghosted, drafted, discarded -> REVIEW with what happened.
* Agency posting -> a prior application through the same agency is only context; pass the end
  client with `client=` to run the real check on it.

`rejected_companies` and `applied_companies` in `[lists]` cover companies you never logged.
"""
from __future__ import annotations

import difflib
import re
from datetime import date

from . import ledger as ledger_mod
from .companies import alias_keys, match_kind, normalize, word_in_list


class Dedup:
    def __init__(self, records: list[ledger_mod.Record], settings, today: date | None = None):
        self.records = records
        self.s = settings
        self.cfg = settings.dedup
        self.today = today or date.today()
        self.agencies = settings.lists["agencies"]

    @classmethod
    def from_settings(cls, settings, today: date | None = None, path=None) -> Dedup:
        return cls(ledger_mod.read(path or settings.ledger_path), settings, today)

    # --- lookup -------------------------------------------------------------------------------
    def lookup(self, company: str) -> list[tuple[ledger_mod.Record, str]]:
        """[(record, 'exact'|'partial')], exact first, newest first."""
        q = alias_keys(company)
        if not q:
            return []
        hits = []
        for r in self.records:
            kind = None
            for qi, qk in enumerate(q):
                for rk in r.aliases:
                    k = match_kind(qk, rk)
                    if k == "exact" and qi == 0 and rk in r.exact_keys:
                        kind = "exact"
                        break
                    kind = kind or ("partial" if k else None)
                if kind == "exact":
                    break
            if kind:
                hits.append((r, kind))
        return sorted(hits, key=lambda h: (h[1] == "exact", h[0].date), reverse=True)

    def is_agency(self, company: str) -> bool:
        return bool(word_in_list(company, self.agencies))

    def age_days(self, datestr: str) -> int | None:
        d = ledger_mod.parse_date(datestr)
        return (self.today - d).days if d else None

    def cooldown(self, r: ledger_mod.Record) -> tuple[int, str]:
        if r.status == "interviewed":
            return self.cfg["post_interview_cooldown_days"], "post-interview"
        a, rj = ledger_mod.parse_date(r.date), ledger_mod.parse_date(r.rejected_date)
        if a and rj and 0 <= (rj - a).days <= self.cfg["knockout_latency_days"]:
            return self.cfg["knockout_cooldown_days"], f"automated knockout ({(rj - a).days}d)"
        return self.cfg["cooldown_days"], "human screen"

    # --- check --------------------------------------------------------------------------------
    def check(self, company: str, client: str | None = None) -> tuple[list, list]:
        """(hard, soft) lists of (reason, where) - the same shape as gate.check()."""
        c_hard, c_soft = self._check_one(client) if client and client.strip() else ([], [])
        if not self.is_agency(company):
            hard, soft = self._check_one(company)
            return hard + c_hard, soft + c_soft
        a_hard, a_soft = self._check_one(company)
        soft = [("Agency: a prior application went through this agency; it only matters if it was "
                 "for the same end client (" + why[:80] + ")", where) for why, where in a_hard + a_soft]
        if not (client and client.strip()):
            soft.append(("Agency posting: the end client is hidden. Identify it and re-run with "
                         "--client before trusting a clean result", company))
        return c_hard, soft + c_soft

    def _check_one(self, company: str) -> tuple[list, list]:
        hard, soft = [], []
        for r, kind in self.lookup(company):
            where = f"#{r.id} {r.company} - {r.role[:48]} ({r.date})"
            st = r.status
            if st in ("rejected", "interviewed") and kind == "exact":
                limit, band = self.cooldown(r)
                age = self.age_days(r.rejected_date or r.date)
                anchor = "rejection" if r.rejected_date else "application (no rejection date)"
                if age is not None and age > limit:
                    soft.append((f"{st.capitalize()} {age} days ago (from the {anchor} date), past the "
                                 f"{limit}-day cooldown [{band}]: re-applying is allowed", where))
                else:
                    detail = f"{age} days ago, cooldown {limit} [{band}]" if age is not None else \
                        f"date unreadable, cooldown {limit} [{band}]"
                    hard.append((f"Already {st} by this company, inside the cooldown ({detail})", where))
            elif st in ("rejected", "interviewed"):
                soft.append((f"Name overlap with a company that {st} you: same employer or a "
                             "separate entity?", where))
            elif st == "applied":
                soft.append(("Application already open at this company", where))
            elif st == "drafted":
                soft.append(("Application drafted but not confirmed sent", where))
            elif st == "ghosted":
                soft.append(("Applied before, never heard back (ghosted)", where))
            elif st == "discarded":
                soft.append(("Earlier application discarded or withdrawn (context only)", where))
            else:
                soft.append((f"Earlier application with unknown outcome {r.outcome!r}", where))
        key = normalize(company)
        for name in self.s.lists["rejected_companies"]:
            if key and match_kind(key, normalize(name)) == "exact" and not hard:
                hard.append(("On your rejected_companies list", name))
        for name in self.s.lists["applied_companies"]:
            if key and match_kind(key, normalize(name)):
                soft.append(("On your applied_companies list", name))
        return hard, soft

    # --- per-posting status for triage --------------------------------------------------------
    def posting_status(self, company: str, title: str) -> tuple[str, str]:
        """('drop' | 'flag' | '', note) for one scanned posting.

        drop: a hard dedup BLOCK, or the same role already applied for at this company.
        flag: any other history at this company; the row is kept.
        """
        company = (company or "").strip()
        if not company:
            return "", ""
        hits = self.lookup(company)
        hard, soft = self.check(company)
        if hard:
            m = re.match(r"#(\S+)", hard[0][1])
            rec = next((r for r, _ in hits if m and r.id == m.group(1)), None)
            if rec is None:
                return "drop", "dedup: " + hard[0][0][:60]
            age = self.age_days(rec.rejected_date or rec.date)
            return "drop", f"dedup: {rec.status} {age}d ago, inside cooldown (#{rec.id})"
        if not hits:
            return ("flag", "dedup: " + soft[0][0][:60]) if soft else ("", "")
        if not self.is_agency(company) and title:
            for r, kind in hits:
                if r.status in ("applied", "rejected", "interviewed", "ghosted") and \
                        same_role(title, r.role, company + " " + r.company):
                    if kind == "exact" or len(_role_parts(title)[0].split()) >= 3:
                        return "drop", f"dedup: same role already applied (#{r.id}, {r.status})"
        bits = []
        for r, kind in hits[:3]:
            age = self.age_days(r.rejected_date or r.date)
            ago = f"{age}d ago" if age is not None else "date ?"
            desc = f"name overlap with {r.company[:30]}, {r.status} {ago}" if kind != "exact" else \
                f"{r.status} {ago}"
            bits.append(f"#{r.id} {desc}")
        if len(hits) > 3:
            bits.append(f"+{len(hits) - 3} more")
        return "flag", ("agency, " if self.is_agency(company) else "") + "; ".join(bits).replace("|", "/")

    def applied_url(self, url: str) -> str:
        """'#id' when this exact posting URL is in the ledger's url column, else ''."""
        from .urls import jobid
        j = jobid(url)
        for r in self.records:
            if r.url and jobid(r.url) == j:
                return "#" + r.id
        return ""


# --- role-title comparison -----------------------------------------------------------------------
_ROLE_NOISE = {
    "m", "w", "d", "f", "x", "gn", "div", "all", "gender", "genders", "alle", "geschlechter", "mwd", "fmd",
    "wmd", "hybrid", "remote", "onsite", "on", "site", "office", "home", "homeoffice", "germany",
    "deutschland", "de", "eu", "europe", "or", "and", "und", "oder", "in", "at", "the", "vollzeit",
    "teilzeit", "full", "time", "part", "fulltime", "parttime",
}
_ROLE_ABBREV = [(r"\bgenerative ai\b", "genai"), (r"\bmachine learning\b", "ml"),
                (r"\bartificial intelligence\b", "ai"), (r"\bkünstliche intelligenz\b", "ki"),
                (r"\blarge language models?\b", "llm")]
SAME_ROLE_RATIO = 0.90


def _role_parts(title: str) -> tuple[str, set]:
    t = (title or "").lower()
    inner = " ".join(a or b for a, b in re.findall(r"\(([^)]*)\)|\[([^\]]*)\]", t))
    core = re.sub(r"\(.*?\)|\[.*?\]", " ", t)
    core = re.sub(r"\b[mwdfx]\s*/\s*[mwdfx](\s*/\s*[mwdfx])?\b", " ", core)
    core = re.sub(r"\ball genders?\b|\balle geschlechter\b", " ", core)
    core = re.sub(r"[^a-z0-9äöüß]+", " ", core).strip()
    for long_, short in _ROLE_ABBREV:
        core = re.sub(long_, short, core)
    spec = {w for w in re.sub(r"[^a-z0-9]+", " ", inner).split() if w not in _ROLE_NOISE and len(w) > 1}
    return core, spec


def same_role(a: str, b: str, brand: str = "") -> bool:
    """True when two titles name the same requisition. Errs towards False: a false 'same' drops a
    posting silently, a false 'different' only costs a JD read."""
    ca, sa = _role_parts(a)
    cb, sb = _role_parts(b)
    drop = {w for w in re.sub(r"[^a-z0-9]+", " ", (brand or "").lower()).split() if len(w) > 2}
    if drop:
        ca = " ".join(w for w in ca.split() if w not in drop)
        cb = " ".join(w for w in cb.split() if w not in drop)
    if not ca or not cb:
        return False
    if sa and sb and not (sa & sb):
        return False  # "(NLP)" vs "(Computer Vision)"
    return ca == cb or difflib.SequenceMatcher(None, ca, cb).ratio() >= SAME_ROLE_RATIO


def verdict(hard: list, soft: list) -> str:
    return "BLOCK" if hard else "WARN" if soft else "CLEAR"

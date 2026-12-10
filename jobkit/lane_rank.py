"""Order GENERATE/REVIEW picks by the kinds of roles that turn into interviews in YOUR ledger.

Rates are computed from the ledger at run time, never hard-coded:
  lane    = title family of the role (from `[lanes] family` in the settings, first match wins)
  channel = where the posting came from (linkedin, indeed, telegram, arbeitnow, company site ...)
  rate    = rows that reached an interview / rows actually sent, from `[lanes] since` on
A lane or channel with fewer than `min_n` sent rows is ranked at the overall rate, so one lucky
interview out of three applications cannot outrank a lane measured on a hundred.

Order: lane rate (high first), channel rate, GENERATE before REVIEW, English before German, company.
Paused lanes sort last. Verdicts are never changed; each pick gets a `lane_note`.
"""
from __future__ import annotations

import re

VERDICT_ORDER = {"GENERATE": 0, "REVIEW": 1}
NOT_SENT = {"generated", "generated-unsent", "discarded", "not-applied", "closed", "withdrawn"}
OTHER = "other"
BOARDS = [("telegram", r"telegram|\btg\b"), ("arbeitnow", r"arbeitnow"), ("bundesagentur", r"arbeitsagentur"),
          ("stepstone", r"stepstone"), ("xing", r"xing"), ("indeed", r"indeed"), ("linkedin", r"linkedin")]
CHANNELS = BOARDS + [("cold email", r"e-?mail|initiativ|outreach"), ("referral", r"referral"),
                     ("agency", r"agency"),
                     ("company site", r"\bats\b|ashby|greenhouse|lever|personio|workable|teamtailor|recruitee|"
                                      r"smartrecruiters|workday|careers|company")]


def lane_of(title: str, settings) -> str:
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title or "")
    for fam in settings.lanes["family"]:
        if re.search(fam["regex"], t, re.I):
            return fam["name"]
    return OTHER


def channel_of(text: str) -> str:
    for name, rx in CHANNELS:
        if re.search(rx, text or "", re.I):
            return name
    return OTHER


def pick_channel(url: str, label: str = "") -> str:
    if label and re.search(BOARDS[0][1], label, re.I):
        return "telegram"
    host = re.sub(r"^https?://(?:www\.)?", "", url or "").split("/")[0]
    for name, rx in BOARDS[1:]:
        if re.search(rx, host, re.I):
            return name
    return "company site" if host else OTHER


class Rates:
    def __init__(self, rows: list[tuple[str, str, bool]], min_n: int):
        self.min_n = min_n
        self.n = len(rows)
        self.k = sum(1 for r in rows if r[2])
        self.overall = self.k / self.n if self.n else 0.0
        self.lanes: dict[str, tuple[int, int]] = {}
        self.channels: dict[str, tuple[int, int]] = {}
        for lane, channel, hit in rows:
            for table, key in ((self.lanes, lane), (self.channels, channel)):
                n, k = table.get(key, (0, 0))
                table[key] = (n + 1, k + int(hit))

    def rate(self, table: dict, key: str, kind: str) -> tuple[float, str]:
        n, k = table.get(key, (0, 0))
        if n < self.min_n:
            return self.overall, f"{kind}: {key}, {n} sent (under {self.min_n}), ranked at overall {self.overall:.0%}"
        return k / n, f"{kind}: {key} {k / n:.0%} interviews from {n} sent"

    def table(self) -> str:
        lines = [f"overall: {self.k} reached interview of {self.n} sent = {self.overall:.1%} (min sample {self.min_n})"]
        for kind, table in (("lane", self.lanes), ("channel", self.channels)):
            lines.append(f"-- by {kind} --")
            for key, (n, k) in sorted(table.items(), key=lambda kv: -kv[1][0]):
                small = "" if n >= self.min_n else "   (under min sample)"
                lines.append(f"  {key:32} {k:3} / {n:<4} {k / n:6.1%}{small}")
        return "\n".join(lines)


def load_rates(settings, records) -> Rates:
    """Rates from ledger records sent on or after `[lanes] since`."""
    rows = []
    for r in records:
        if (r.date or "") < settings.lanes["since"]:
            continue
        hit = r.reached_interview
        if not hit and r.outcome.strip().lower() in NOT_SENT:
            continue
        rows.append((lane_of(r.role, settings), channel_of(r.channel), hit))
    return Rates(rows, settings.lanes["min_n"])


def order(results: list[dict], rates: Rates, settings, label: str = "", channel: str = "") -> list[dict]:
    """GENERATE/REVIEW picks first in rate order (stable), every other row after, untouched."""
    paused = set(settings.lanes["paused"])
    picks, rest = [], []
    for r in results:
        if r.get("verdict") not in VERDICT_ORDER:
            rest.append(r)
            continue
        r["lane"] = lane_of(r.get("title", ""), settings)
        r["channel"] = channel or pick_channel(r.get("url", ""), r.get("label") or label)
        lane_rate, note = rates.rate(rates.lanes, r["lane"], "lane")
        if r["lane"] in paused:
            lane_rate, note = -1.0, note + " (paused, ranked last)"
        ch_rate, ch_note = rates.rate(rates.channels, r["channel"], "channel")
        r["lane_note"] = f"{note}; {ch_note}"
        picks.append(((-lane_rate, -ch_rate, VERDICT_ORDER[r["verdict"]], r.get("lang") == "de",
                       (r.get("company") or "").lower()), r))
    picks.sort(key=lambda x: x[0])
    return [r for _, r in picks] + rest

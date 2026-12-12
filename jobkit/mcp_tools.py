"""The tool logic behind `jobkit mcp`: four read-only questions about your ledger and one job ad.

No MCP library is needed to import this module, so the logic is testable on its own and the
server (mcp_server.py) is a thin wrapper. Every answer is a small JSON string, because the point
of the interface is that an agent asks "did I apply to X?" and gets 50 tokens back instead of
reading the whole ledger file into its context.

Read-only on purpose: there is no tool that writes the ledger. Each call appends one line to
`data/mcp_audit.jsonl` with the tool name and a hash of the arguments (never the values).
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path

from . import gate as gate_mod
from . import ledger as ledger_mod
from .dedup import Dedup
from .dedup import verdict as dedup_verdict

MAX_TEXT = 20000
MAX_ROWS = 50


class ToolError(ValueError):
    """A message safe to show the client."""


def dumps(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


class Tools:
    def __init__(self, settings, today: date | None = None, audit: bool = True):
        self.s = settings
        self.today = today or date.today()
        self.audit_path = settings.data_dir / "mcp_audit.jsonl" if audit else None

    # --- data -------------------------------------------------------------------------------
    def records(self):
        return ledger_mod.read(self.s.ledger_path)

    def ads_dir(self) -> Path:
        own = self.s.data_dir / "ads"
        return own if own.is_dir() else Path(__file__).resolve().parent.parent / "examples" / "jds"

    def _audit(self, tool: str, args: dict, outcome: str) -> None:
        if not self.audit_path:
            return
        h = hashlib.sha256(dumps(args).encode()).hexdigest()[:16]
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(dumps({"t": date.today().isoformat(), "tool": tool, "args_sha": h, "outcome": outcome}) + "\n")

    def call(self, tool: str, **args) -> str:
        """Run one tool, audit it, and return compact JSON. Errors become {"error": ...}."""
        try:
            out = getattr(self, tool)(**args)
            self._audit(tool, args, "ok")
        except ToolError as e:
            self._audit(tool, args, "error")
            out = {"error": str(e)}
        except Exception:  # never leak internals (paths, tracebacks) to a client
            self._audit(tool, args, "error")
            out = {"error": "internal error"}
        return dumps(out)

    # --- tools ------------------------------------------------------------------------------
    def dedup_check(self, company: str, title: str = "", client: str = "") -> dict:
        """CLEAR / WARN / BLOCK for a company (and optionally a role title and an agency's end client)."""
        if not (company or "").strip():
            raise ToolError("company is required")
        d = Dedup(self.records(), self.s, today=self.today)
        hard, soft = d.check(company, client=client or None)
        out = {"verdict": dedup_verdict(hard, soft),
               "reasons": [{"why": w[:120], "where": wh[:80]} for w, wh in (hard + soft)[:5]]}
        if title:
            st, note = d.posting_status(company, title)
            out["posting"] = st or "new"
            if note:
                out["note"] = note[:120]
        return out

    def ledger_query(self, outcome: str | None = None, channel: str | None = None,
                     company_contains: str | None = None, role_contains: str | None = None,
                     since: str | None = None, until: str | None = None, group_by: str | None = None,
                     limit: int = 10) -> dict:
        """Count and list ledger rows. group_by: outcome | channel | month."""
        if group_by not in (None, "outcome", "channel", "month"):
            raise ToolError("group_by must be outcome, channel or month")
        lo, hi = ledger_mod.parse_date(since or ""), ledger_mod.parse_date(until or "")
        if (since and not lo) or (until and not hi):
            raise ToolError("since and until must be YYYY-MM-DD")
        rows = []
        for r in self.records():
            d = ledger_mod.parse_date(r.date)
            if outcome and r.outcome.lower() != outcome.lower():
                continue
            if channel and r.channel.lower() != channel.lower():
                continue
            if company_contains and company_contains.lower() not in r.company.lower():
                continue
            if role_contains and role_contains.lower() not in r.role.lower():
                continue
            if (lo and (not d or d < lo)) or (hi and (not d or d > hi)):
                continue
            rows.append(r)
        out: dict = {"count": len(rows)}
        if group_by:
            key = {"outcome": lambda r: r.outcome or "?", "channel": lambda r: r.channel or "?",
                   "month": lambda r: r.date[:7] or "?"}[group_by]
            out["groups"] = dict(sorted(Counter(key(r) for r in rows).items()))
        else:
            n = max(0, min(int(limit), MAX_ROWS))
            out["rows"] = [{"id": r.id, "date": r.date, "company": r.company, "role": r.role,
                            "outcome": r.outcome, "channel": r.channel} for r in rows[:n]]
            out["truncated"] = len(rows) > n
        return out

    def gate_jd(self, text: str | None = None, ad: str | None = None, company: str = "", title: str = "",
                track: str = "") -> dict:
        """BLOCK / REVIEW / GENERATE for ad text, or for a file name inside the ads directory."""
        if ad:
            if text:
                raise ToolError("give text or ad, not both")
            base = self.ads_dir().resolve()
            target = (base / ad).resolve()
            if base not in target.parents or not target.is_file():  # blocks ../ and absolute paths
                raise ToolError("unknown ad")
            text = target.read_text(encoding="utf-8", errors="replace")
        if not text or not text.strip():
            raise ToolError("text is empty")
        if len(text) > MAX_TEXT:
            raise ToolError(f"text over {MAX_TEXT} characters")
        d = Dedup(self.records(), self.s, today=self.today) if company else None
        try:
            g = gate_mod.check(text, self.s, company=company or None, title=title or None,
                               track=track or None, dedup=d)
        except ValueError as e:
            raise ToolError(str(e)) from e
        return {"verdict": g.verdict,
                "hard": [{"why": w[:100], "quote": q[:80]} for w, q in g.hard[:4]],
                "soft": [{"why": w[:100], "quote": q[:80]} for w, q in g.soft[:4]]}

    def source_stats(self, top: int = 15) -> dict:
        """Applications and interview rate per channel; channels past `top` are summed as '(other)'."""
        stats: dict[str, list[int]] = {}
        recs = self.records()
        for r in recs:
            s = stats.setdefault(r.channel or "unknown", [0, 0])
            s[0] += 1
            s[1] += r.reached_interview
        ordered = sorted(stats.items(), key=lambda kv: -kv[1][0])
        top = max(1, min(int(top), 100))
        pack = lambda v: {"applied": v[0], "interviews": v[1], "pct": round(100 * v[1] / v[0], 1)}  # noqa: E731
        out = {k: pack(v) for k, v in ordered[:top]}
        rest = ordered[top:]
        if rest:
            out["(other)"] = {**pack([sum(v[0] for _, v in rest), sum(v[1] for _, v in rest)]),
                              "channels": len(rest)}
        return {"total": len(recs), "channels": out}

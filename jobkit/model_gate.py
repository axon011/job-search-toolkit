"""Optional second opinion on the regex gate from a language model. Off by default.

    [model_gate]
    enabled = true
    cheap_model = "claude-haiku-5-5"
    strong_model = "claude-sonnet-5-5"

How it runs (only when `enabled` and an API key is in the environment):

1. The regex gate runs first. A BLOCK stays a BLOCK: no model call, no cost.
2. For a GENERATE or REVIEW the cheap model reads the description and the candidate profile.
3. If the cheap model disagrees with the regex verdict or says REVIEW, the strong model reads it again
   and its answer is final. Two models agreeing on GENERATE ends the check.
4. A model can raise a verdict (GENERATE -> REVIEW or BLOCK) but a BLOCK needs a quote that really occurs in
   the text; otherwise it is downgraded to REVIEW. A model never lowers a regex BLOCK or REVIEW.

The prompt is `prompts/gate_prompt.md`. No key is stored here: set `ANTHROPIC_API_KEY` (or pass any
`complete(model, system, user) -> str` function, which is how the tests run it offline).
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path

ORDER = {"GENERATE": 0, "REVIEW": 1, "BLOCK": 2}
PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "gate_prompt.md"
API_URL = "https://api.anthropic.com/v1/messages"


def load_prompt(path: Path | None = None) -> str:
    return (path or PROMPT_PATH).read_text(encoding="utf-8")


def anthropic_complete(model: str, system: str, user: str, timeout: float = 60.0) -> str:
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    body = json.dumps({"model": model, "max_tokens": 300, "system": system,
                       "messages": [{"role": "user", "content": user}]}).encode()
    req = urllib.request.Request(API_URL, body, {"content-type": "application/json", "x-api-key": key,
                                                 "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https URL
        data = json.load(r)
    return "".join(b.get("text", "") for b in data.get("content", []))


def parse_answer(raw: str) -> dict | None:
    """The first JSON object in the model's reply, validated; None when unusable."""
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group())
    except ValueError:
        return None
    if d.get("verdict") not in ORDER:
        return None
    return {"verdict": d["verdict"], "reason": str(d.get("reason", ""))[:200],
            "evidence": str(d.get("evidence", ""))[:200]}


def _profile(settings, track: str) -> str:
    c = settings.candidate
    return json.dumps({"german_level": c["german_level"], "max_years_experience": c["max_years_experience"],
                       "missing_skills": settings.gate["blocked_required_skills"], "track": track})


def _ask(model: str, text: str, settings, track: str, complete, system: str) -> dict | None:
    user = f"CANDIDATE PROFILE: {_profile(settings, track)}\n\nJOB DESCRIPTION:\n{text[:12000]}"
    return parse_answer(complete(model, system, user))


def _grounded(ans: dict, text: str) -> dict:
    """A BLOCK must quote the text; an invented quote becomes REVIEW."""
    ev = re.sub(r"\s+", " ", ans["evidence"]).strip().lower()
    if ans["verdict"] == "BLOCK" and (not ev or ev not in re.sub(r"\s+", " ", text).lower()):
        return {**ans, "verdict": "REVIEW", "reason": "model said BLOCK without a quotable requirement: " + ans["reason"]}
    return ans


def second_opinion(text: str, regex_verdict: str, settings, track: str = "fulltime", complete=None,
                   system: str | None = None) -> dict:
    """{'verdict', 'reason', 'evidence', 'calls', 'models'} - the model layer's verdict and what it cost.

    Never lowers `regex_verdict`. Returns the regex verdict unchanged (calls 0) when disabled,
    on BLOCK, or when the model's reply cannot be parsed.
    """
    cfg = settings.model_gate
    out = {"verdict": regex_verdict, "reason": "", "evidence": "", "calls": 0, "models": []}
    if not cfg["enabled"] or regex_verdict == "BLOCK":
        return out
    complete = complete or anthropic_complete
    system = system or load_prompt()
    ans = None
    for model in (cfg["cheap_model"], cfg["strong_model"]):
        try:
            got = _ask(model, text, settings, track, complete, system)
        except Exception as e:  # a failed call must never change a verdict
            out["reason"] = f"model gate unavailable: {type(e).__name__}"
            return out
        out["calls"] += 1
        out["models"].append(model)
        if got is None:
            return out
        ans = _grounded(got, text)
        # stop at the cheap model only when it agrees with a clean regex GENERATE
        if model == cfg["cheap_model"] and ans["verdict"] == "GENERATE" == regex_verdict:
            break
    if ans and ORDER[ans["verdict"]] > ORDER[regex_verdict]:
        out.update(verdict=ans["verdict"], reason=ans["reason"], evidence=ans["evidence"])
    return out

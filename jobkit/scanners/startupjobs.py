"""startup.jobs through its official MCP server -> shared rows.

startup.jobs publishes a free, read-only MCP server for job search (linked from https://startup.jobs/llms.txt
and documented at https://startup.jobs/mcp). No account is needed for the free tier, which covers jobs
published in the last 14 days. The API page asks for at most 20 requests a minute and for job titles to
link back to startup.jobs; the row url here is that startup.jobs page.

    POST https://api.startup.jobs/mcp   (JSON-RPC 2.0, Streamable HTTP)
      {"method": "tools/call", "params": {"name": "search_jobs", "arguments": {
          "q": "<keywords>" | "role": "<slug>", "country": "DE", "employment_type": "full-time",
          "posted_after": "2026-01-01", "limit": 50, "cursor": "..."}}}
    -> result.content[0].text is a JSON string: {"jobs": [...], "has_more": bool, "next_cursor": "..."}
       job: id, title, url, published_at, employment_type, workplace_type, location{city, country},
            salary, company{name, slug, website_url}

The answer may come as plain JSON or as one server-sent event line ("data: {...}"); both are handled.
Search results carry no description: bodyread fetches the page later, or you read it by hand.
An optional API key (STARTUPJOBS_API_KEY in .env) is sent as a Bearer token for a higher limit.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone

from .common import ScanContext, SourceInfo, check_response

ENDPOINT = "https://api.startup.jobs/mcp"
INFO = SourceInfo("startupjobs", "startup.jobs official MCP server (free tier: last 14 days)",
                  needs="none (API key optional)",
                  terms_note="official free read-only MCP/API; 20 requests a minute; link back to the job")
# The employment_type values the server accepts, per scan employment mode.
EMPLOYMENT_TYPES = {"fulltime": ["full-time"], "student": ["part-time", "internship"], "any": [None]}
_TYPE_TO_ROW = {"full-time": "fulltime", "part-time": "parttime", "internship": "internship",
                "contractor": "contract"}
_SSE_DATA = re.compile(r"^data: (.*)$", re.M)


def rpc_body(name: str, arguments: dict, rid: int = 1) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": name, "arguments": arguments}}


def parse_rpc(raw: str) -> dict:
    """The tool result of one JSON-RPC answer (plain JSON or an SSE data line). Raises RuntimeError on
    a JSON-RPC error or a tool error, so the scan reports it."""
    m = _SSE_DATA.search(raw or "")
    try:
        d = json.loads(m.group(1) if m else raw)
    except ValueError as e:
        raise RuntimeError(f"startup.jobs answered something that is not JSON: {raw[:80]!r}") from e
    if "error" in d:
        raise RuntimeError(f"startup.jobs error: {d['error']}")
    res = d.get("result") or {}
    text = ((res.get("content") or [{}])[0] or {}).get("text") or "{}"
    if res.get("isError"):
        raise RuntimeError(f"startup.jobs tool error: {text[:160]}")
    return json.loads(text)


def to_row(job: dict, term: str) -> dict:
    loc = job.get("location") or {}
    place = ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)
    wt = job.get("workplace_type") or ""
    if wt == "remote" and "remote" not in place.lower():
        place = (place + " (remote)").strip()
    url = (job.get("url") or "").split("?")[0]
    return {"url": url, "title": (job.get("title") or "").strip(),
            "company": ((job.get("company") or {}).get("name") or "").strip(), "location": place,
            "description": "", "refnr": str(job.get("id") or ""), "posted": (job.get("published_at") or "")[:10],
            "term": term, "source": "startupjobs",
            "employment": _TYPE_TO_ROW.get(job.get("employment_type") or "", ""), "company_size": ""}


def queries(ctx: ScanContext) -> list[tuple[str, dict]]:
    """(label, search_jobs arguments) per request page 1. Roles from config win over search terms."""
    cfg = ctx.source_cfg("startupjobs")
    since = (datetime.now(timezone.utc) - timedelta(days=min(ctx.since_days, 14))).date().isoformat()
    base = {"posted_after": since, "limit": 50}
    if cfg.get("country"):
        base["country"] = cfg["country"]
    keys = [("role", r) for r in cfg.get("roles") or []] or [("q", t) for t in ctx.terms]
    out = []
    for kind, value in keys:
        for et in EMPLOYMENT_TYPES.get(ctx.employment, [None]):
            args = dict(base, **{kind: value})
            if et:
                args["employment_type"] = et
            out.append((value, args))
    return out


def _post(ctx: ScanContext, body: dict):
    if ctx.post is not None:
        return ctx.post(ENDPOINT, body)
    import time

    from ..fetch import UA, _requests
    requests, _ = _requests()
    headers = {**UA, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    key = os.environ.get("STARTUPJOBS_API_KEY")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    r = requests.post(ENDPOINT, json=body, headers=headers, timeout=60)
    # The free tier allows 20 requests a minute: never go faster than one every 3 s.
    time.sleep(max(ctx.delay, 3.0))
    return r


def collect(ctx: ScanContext) -> list[dict]:
    cfg = ctx.source_cfg("startupjobs")
    rows, seen, rid = [], set(), 0
    for label, args in queries(ctx):
        cursor = None
        for _ in range(max(1, int(cfg.get("max_pages") or 1))):
            rid += 1
            a = dict(args, cursor=cursor) if cursor else args
            r = _post(ctx, rpc_body("search_jobs", a, rid))
            check_response(r, ENDPOINT)                 # 429 / 403 -> SourceBlocked, no retry
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code} from api.startup.jobs")
            res = parse_rpc(r.text)
            for job in res.get("jobs") or []:
                if job.get("id") not in seen:
                    seen.add(job.get("id"))
                    rows.append(to_row(job, label))
            cursor = res.get("next_cursor")
            if not (res.get("has_more") and cursor):
                break
    return rows


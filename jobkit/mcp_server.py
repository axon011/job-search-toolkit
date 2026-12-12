"""`jobkit mcp`: serve the read-only tools in mcp_tools.py over stdio for an MCP client.

Needs the optional extra:  pip install -e ".[mcp]"

Client config (Claude Desktop, Claude Code, any MCP client), run from your checkout:

    {"mcpServers": {"jobkit": {"command": "jobkit", "args": ["mcp"]}}}

stdio only: the client starts the process on your machine, so there is no network port and no
login to get wrong. A remote server with bearer auth, rate limits and redaction is a different
program and is not included here.
"""
from __future__ import annotations

from .mcp_tools import Tools

INSTRUCTIONS = ("Read-only job-search helper. Call dedup_check before applying anywhere, gate_jd to screen "
                "an ad, ledger_query for counts and filters, source_stats for interview rate per channel.")


def build(settings, today=None, audit: bool = True):
    from mcp.server.fastmcp import FastMCP  # optional dependency, imported only here

    tools = Tools(settings, today, audit)
    mcp = FastMCP("jobkit", instructions=INSTRUCTIONS)

    @mcp.tool()
    def dedup_check(company: str, title: str = "", client: str = "") -> str:
        """Have I applied to this company (or this role)? CLEAR, WARN or BLOCK with reasons. Pass `client`
        for an agency posting's end client."""
        return tools.call("dedup_check", company=company, title=title, client=client)

    @mcp.tool()
    def ledger_query(outcome: str | None = None, channel: str | None = None, company_contains: str | None = None,
                     role_contains: str | None = None, since: str | None = None, until: str | None = None,
                     group_by: str | None = None, limit: int = 10) -> str:
        """Count and list ledger rows by outcome, channel, name substring or YYYY-MM-DD range.
        group_by: outcome | channel | month. At most 50 rows."""
        return tools.call("ledger_query", outcome=outcome, channel=channel, company_contains=company_contains,
                          role_contains=role_contains, since=since, until=until, group_by=group_by, limit=limit)

    @mcp.tool()
    def gate_jd(text: str | None = None, ad: str | None = None, company: str = "", title: str = "",
                track: str = "") -> str:
        """Screen a job ad: BLOCK, REVIEW or GENERATE with quoted evidence. Pass the ad `text`, or `ad` = a file
        name in the ads directory (saves sending the text)."""
        return tools.call("gate_jd", text=text, ad=ad, company=company, title=title, track=track)

    @mcp.tool()
    def source_stats(top: int = 15) -> str:
        """Applications and interview rate per channel."""
        return tools.call("source_stats", top=top)

    return mcp, tools


def serve(settings) -> int:
    mcp, _ = build(settings)
    mcp.run()  # stdio
    return 0

"""The MCP tools: answers agree with the ledger, the gate matches the CLI gate, read-only, no path escape."""
import asyncio
import json

import pytest
from conftest import FIXTURES, TODAY, make_settings

from jobkit import gate, ledger
from jobkit.mcp_tools import Tools
from jobkit.store import Store


@pytest.fixture
def tools(tmp_path):
    s = make_settings(tmp_path)
    s.data_dir.mkdir(parents=True, exist_ok=True)
    (s.data_dir / "ledger.csv").write_text((FIXTURES / "ledger.csv").read_text(encoding="utf-8"), encoding="utf-8")
    return Tools(s, today=TODAY)


def call(t, tool, **kw):
    return json.loads(t.call(tool, **kw))


def test_dedup_matches_the_cli_logic(tools):
    recs = ledger.read(FIXTURES / "ledger.csv")
    rejected = next(r for r in recs if r.status == "rejected")
    out = call(tools, "dedup_check", company=rejected.company)
    assert out["verdict"] in ("BLOCK", "WARN") and out["reasons"]
    assert call(tools, "dedup_check", company="Completely Unknown Ltd")["verdict"] == "CLEAR"


def test_dedup_needs_a_company(tools):
    assert "error" in call(tools, "dedup_check", company=" ")


def test_ledger_query_counts_equal_the_file(tools):
    recs = ledger.read(FIXTURES / "ledger.csv")
    assert call(tools, "ledger_query", limit=0)["count"] == len(recs)
    by = call(tools, "ledger_query", group_by="outcome")["groups"]
    assert sum(by.values()) == len(recs)
    assert by.get("rejected", 0) == sum(r.outcome == "rejected" for r in recs)
    rows = call(tools, "ledger_query", outcome="rejected", limit=2)
    assert len(rows["rows"]) <= 2 and rows["count"] == by.get("rejected", 0)


def test_ledger_query_validates(tools):
    assert "error" in call(tools, "ledger_query", group_by="company")
    assert "error" in call(tools, "ledger_query", since="01.02.2026")


def test_gate_tool_equals_the_gate(tools):
    for txt in ("Sehr gutes Deutsch in Wort und Schrift.", "German is not required, fluent English is enough."):
        want = gate.check(txt, tools.s).verdict
        assert call(tools, "gate_jd", text=txt)["verdict"] == want
    blocked = call(tools, "gate_jd", text="Sehr gutes Deutsch in Wort und Schrift.")
    assert blocked["hard"] and blocked["hard"][0]["quote"]


def test_gate_ad_by_name_and_no_path_escape(tools):
    assert call(tools, "gate_jd", ad="german_c1.txt")["verdict"] == "BLOCK"
    for bad in ("../ledger.csv", "../../x", "/etc/passwd", "nope.txt", "C:/Windows/win.ini"):
        assert call(tools, "gate_jd", ad=bad) == {"error": "unknown ad"}
    assert "error" in call(tools, "gate_jd", ad="clean.txt", text="x")
    assert "error" in call(tools, "gate_jd", text="x" * 20001)


def test_source_stats_totals(tools):
    out = call(tools, "source_stats", top=2)
    assert out["total"] == len(ledger.read(FIXTURES / "ledger.csv"))
    assert sum(v["applied"] for v in out["channels"].values()) == out["total"]


def test_audit_log_has_hashes_not_values(tools):
    tools.call("dedup_check", company="Secret Employer GmbH")
    log = tools.audit_path.read_text(encoding="utf-8")
    assert "dedup_check" in log and "Secret Employer" not in log


def test_reads_the_sqlite_ledger_and_cannot_write(tmp_path):
    s = make_settings(tmp_path)
    with Store(s.store_path) as st:
        st.add("Acme Robotics GmbH", "AI Engineer", "2026-01-05", "rejected", rejected_date="2026-01-10")
    t = Tools(s, today=TODAY)
    assert call(t, "dedup_check", company="Acme Robotics")["verdict"] == "BLOCK"
    assert not [n for n in dir(t) if "add" in n or "update" in n or "write" in n]


def test_server_lists_exactly_the_four_read_tools_and_answers(tmp_path):
    pytest.importorskip("mcp")
    from mcp.shared.memory import create_connected_server_and_client_session as connect

    from jobkit.mcp_server import build
    s = make_settings(tmp_path)
    s.data_dir.mkdir(parents=True, exist_ok=True)
    (s.data_dir / "ledger.csv").write_text((FIXTURES / "ledger.csv").read_text(encoding="utf-8"), encoding="utf-8")
    mcp, _ = build(s, today=TODAY)

    async def go():
        async with connect(mcp._mcp_server) as client:
            names = sorted(t.name for t in (await client.list_tools()).tools)
            res = await client.call_tool("gate_jd", {"ad": "german_c1.txt"})
            return names, json.loads(res.content[0].text)

    names, out = asyncio.run(go())
    assert names == ["dedup_check", "gate_jd", "ledger_query", "source_stats"]
    assert out["verdict"] == "BLOCK"

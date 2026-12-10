"""Config, lane ranking, audit, offline scanners, healthcheck and a CLI smoke run of the example flow."""
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import FIXTURES, TODAY, make_settings

from jobkit import audit, cli, config, healthcheck, lane_rank, ledger
from jobkit.scanners import arbeitnow, bundesagentur, telegram

ROOT = Path(__file__).parent.parent


# --- config ----------------------------------------------------------------------------------------
def test_example_settings_equal_the_defaults():
    with open(ROOT / "config" / "settings.example.toml", "rb") as fh:
        assert tomllib.load(fh) == config.DEFAULTS


def test_unknown_keys_are_reported(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("JOBKIT_CONFIG", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.toml").write_text('[candidate]\ngerman_levl = "B2"\n', encoding="utf-8")
    s = config.load(cwd=tmp_path)
    assert s.unknown_keys == ["candidate.german_levl"] and "typo" in capsys.readouterr().err


def test_data_dir_env_beats_settings(tmp_path, monkeypatch):
    s = make_settings(tmp_path)
    assert s.data_dir == tmp_path / "data"
    monkeypatch.setenv("JOBKIT_DATA_DIR", str(tmp_path / "elsewhere"))
    assert s.ledger_path == tmp_path / "elsewhere" / "ledger.csv"


def test_bad_track_is_a_config_error(tmp_path):
    with pytest.raises(config.ConfigError):
        make_settings(tmp_path, candidate__tracks=["parttime"])
    assert make_settings(tmp_path, candidate__tracks=["werkstudent"]).default_track == "student"


def test_dotenv_does_not_override(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_API_ID", "1")
    monkeypatch.delenv("TELEGRAM_API_HASH", raising=False)
    env = tmp_path / ".env"
    env.write_text('TELEGRAM_API_ID=2\nTELEGRAM_API_HASH="abc"  # comment\n', encoding="utf-8")
    config.load_dotenv(env)
    import os
    assert os.environ["TELEGRAM_API_ID"] == "1" and os.environ["TELEGRAM_API_HASH"] == "abc"


# --- lane ranking ----------------------------------------------------------------------------------
def test_lane_of(settings):
    assert lane_rank.lane_of("Werkstudent KI (m/w/d)", settings) == "student"
    assert lane_rank.lane_of("Forward Deployed Engineer", settings) == "forward deployed / solutions"
    assert lane_rank.lane_of("Junior AI Engineer", settings) == "ai engineer"


def test_pick_channel():
    assert lane_rank.pick_channel("https://de.linkedin.com/jobs/view/1") == "linkedin"
    assert lane_rank.pick_channel("https://jobs.example.com/1", label="tg-morning") == "telegram"
    assert lane_rank.pick_channel("https://acme.example.com/careers/1") == "company site"


def test_order_ranks_by_interview_rate_and_keeps_blocks_last(tmp_path):
    s = make_settings(tmp_path, lanes__min_n=2, lanes__paused=[])
    rows = [("ai engineer", "linkedin", True), ("ai engineer", "linkedin", True),
            ("backend / software", "linkedin", False), ("backend / software", "linkedin", False)]
    rates = lane_rank.Rates(rows, 2)
    results = [{"verdict": "GENERATE", "title": "Backend Engineer", "url": "https://de.linkedin.com/jobs/view/1"},
               {"verdict": "BLOCK", "title": "AI Engineer", "url": "https://de.linkedin.com/jobs/view/2"},
               {"verdict": "REVIEW", "title": "AI Engineer", "url": "https://de.linkedin.com/jobs/view/3"}]
    got = [r["url"][-1] for r in lane_rank.order(results, rates, s)]
    assert got == ["3", "1", "2"]


def test_small_samples_fall_back_to_overall(settings):
    rates = lane_rank.Rates([("ai engineer", "linkedin", True)], 30)
    rate, note = rates.rate(rates.lanes, "ai engineer", "lane")
    assert rate == rates.overall and "under 30" in note


def test_load_rates_skips_unsent_rows(settings):
    rates = lane_rank.load_rates(settings, ledger.read(FIXTURES / "ledger.csv"))
    assert rates.n < 10 and rates.k >= 1


# --- audit -----------------------------------------------------------------------------------------
def test_audit_buckets(settings, dedup):
    rows = [{"url": "https://jobs.example.com/a/1", "title": "AI Engineer", "company": "Demo"},
            {"url": "https://jobs.example.com/b/2", "title": "Data Engineer", "company": "Acme Robotics"},
            {"url": "https://jobs.example.com/c/3", "title": "Head of AI", "company": "Demo"},
            {"url": "https://jobs.example.com/d/4", "title": "Platform Engineer", "company": "Example AG"},
            {"url": "https://jobs.example.com/e/5", "title": "AI Engineer", "company": "New Co"}]
    res = audit.audit(rows, settings, dedup, {"jobs-example-com-a-1"})
    assert {b: len(v) for b, v in res.items()} == {"logged": 1, "dedup_blocked": 1, "title_dropped": 1,
                                                    "applied_flagged": 1, "UNPROCESSED": 1}


# --- scanners (offline: saved payloads only) -------------------------------------------------------
NOW = datetime(2026, 2, 1, 12, tzinfo=timezone.utc)
TS = int(NOW.timestamp())


def an_job(title, location="Berlin", url="https://www.arbeitnow.com/jobs/x", ts=TS, **kw):
    return {"title": title, "location": location, "url": url, "created_at": ts, "company_name": "Demo",
            "description": "<p>Python &amp; LLMs</p>", "slug": "x", **kw}


def test_arbeitnow_filter(settings):
    jobs = [an_job("Junior AI Engineer"),
            an_job("AI Engineer", ts=TS - 10 * 86400),                       # too old
            an_job("AI Engineer", location="London, United Kingdom"),        # abroad
            an_job("AI Engineer", url="https://example.com/jobs/1"),         # not the German board
            an_job("Head of AI")]                                            # senior title
    stats = {}
    rows = arbeitnow.filter_jobs(jobs, NOW - timedelta(days=1), settings, stats=stats)
    assert [r["title"] for r in rows] == ["Junior AI Engineer"]
    assert rows[0]["description"] == "Python & LLMs" and rows[0]["posted"] == "2026-02-01"
    assert stats["old"] == 1 and stats["not_germany"] == 2


def test_arbeitnow_paging_stops_on_old_page():
    class R:
        status_code = 200

        def __init__(self, data):
            self._d = data

        def json(self):
            return {"data": self._d}

    pages = {1: [an_job("a")], 2: [an_job("b", ts=0)], 3: [an_job("c")]}
    got = list(arbeitnow.fetch_pages(NOW.replace(hour=0), delay=0, get=lambda p: R(pages[p])))
    assert [j["title"] for j in got] == ["a", "b"]


def test_bundesagentur_rows():
    payload = {"stellenangebote": [{"refnr": "10000-1234-S", "titel": "KI-Entwickler (m/w/d)",
                                    "arbeitgeber": "Demo Labs GmbH",
                                    "arbeitsort": {"ort": "Musterstadt"},
                                    "aktuelleVeroeffentlichungsdatum": "2026-01-30T00:00:00"}]}
    row = bundesagentur.to_row(bundesagentur.results_of(payload)[0], "KI")
    assert row["url"].endswith("/jobdetail/10000-1234-S") and row["location"] == "Musterstadt"
    assert row["posted"] == "2026-01-30" and row["company"] == "Demo Labs GmbH"
    assert bundesagentur.results_of({"ergebnisliste": [1]}) == [1]
    assert bundesagentur.encode_ref("10000-1234-S") == "MTAwMDAtMTIzNC1T"


def test_telegram_message_lines(settings):
    text = "New job alert\n**Junior AI Engineer**\nCompany: Demo Labs\nhttps://jobs.example.com/demo/1."
    lines = telegram.message_lines(NOW, text, settings, ["https://jobs.example.com/demo/1?x=1"])
    assert lines == ["[2026-02-01 12:00] GOOD https://jobs.example.com/demo/1 | Junior AI Engineer"]
    senior = telegram.message_lines(NOW, "Head of AI\nhttps://jobs.example.com/demo/2", settings)
    assert senior[0].split()[2] == "SKIP"
    s = make_settings(settings.root, lists__ghost_employers=["Demo Labs"])
    assert telegram.message_lines(NOW, text, s) == []


# --- healthcheck and CLI ---------------------------------------------------------------------------
def test_healthcheck_passes_on_a_fresh_setup(settings):
    lines = []
    assert healthcheck.run(settings, out=lines.append) == 0
    assert not any(line.startswith("[FAIL]") for line in lines)


def test_healthcheck_fails_on_a_broken_ledger(settings):
    settings.data_dir.mkdir(parents=True)
    settings.ledger_path.write_text((FIXTURES / "ledger.csv").read_text(encoding="utf-8"), encoding="utf-8")
    lines = []
    assert healthcheck.run(settings, out=lines.append) == 1
    assert any(line.startswith("[FAIL]") and "ledger" in line for line in lines)


def test_cli_example_flow(tmp_path, monkeypatch, capsys):
    """init --example, triage, bodyread --offline and audit, end to end, in a temp project."""
    monkeypatch.delenv("JOBKIT_CONFIG", raising=False)
    monkeypatch.delenv("JOBKIT_DATA_DIR", raising=False)
    (tmp_path / "config").mkdir()
    for name in ("settings.example.toml", "outliers.example.toml"):
        (tmp_path / "config" / name).write_bytes((ROOT / "config" / name).read_bytes())
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init", "--example"]) == 0
    scan = tmp_path / "data" / "scans" / "scan_example.csv"
    assert scan.exists() and (tmp_path / "data" / "ledger.csv").exists()
    capsys.readouterr()
    assert cli.main(["triage", "--files", str(scan), "--label", "smoke"]) == 0
    out = capsys.readouterr().out
    (tmp_path / "data" / "triage.out").write_text(out, encoding="utf-8")
    assert "SURVIVORS" in out
    assert cli.main(["bodyread", "--triage-output", str(tmp_path / "data" / "triage.out"),
                     "--scan-csv", str(scan), "--offline"]) == 0
    log = (tmp_path / "data" / "evaluated_urls.md").read_text(encoding="utf-8")
    assert "- GENERATE" in log and "- BLOCK" in log
    assert cli.main(["dedup", "Acme Robotics"]) == 2


def test_today_constant_is_used(dedup):
    # Guard: the fixture ledger is dated relative to TODAY; a moved TODAY breaks the cooldown tests.
    assert dedup.today == TODAY

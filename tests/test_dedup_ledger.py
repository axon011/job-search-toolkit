from datetime import date

import pytest
from conftest import FIXTURES, TODAY, make_settings

from jobkit import ledger
from jobkit.dedup import Dedup, same_role, verdict


def test_ledger_reads_and_skips_nothing_silently():
    recs = ledger.read(FIXTURES / "ledger.csv")
    assert len(recs) == 10
    assert recs[3].status == "interviewed"          # rejected after an interview stage
    assert recs[8].status == "drafted"


def test_strict_read_rejects_a_bad_date():
    with pytest.raises(ledger.LedgerError, match="date_applied"):
        ledger.read(FIXTURES / "ledger.csv", strict=True)


def test_missing_header_column(tmp_path):
    p = tmp_path / "l.csv"
    p.write_text("id,company\n1,Acme\n", encoding="utf-8")
    with pytest.raises(ledger.LedgerError, match="missing"):
        ledger.read(p)


def test_missing_file_is_empty(tmp_path):
    assert ledger.read(tmp_path / "none.csv") == []


@pytest.mark.parametrize("company,want", [
    ("Acme Robotics", "BLOCK"),               # rejected 12 days ago, 90-day cooldown
    ("Beispiel Logistics AG", "WARN"),        # rejected 210 days ago: past the cooldown
    ("Muster Software GmbH", "BLOCK"),        # post-interview, 180-day cooldown
    ("Knockout Labs", "BLOCK"),               # automated knockout band still inside 90 days
    ("Acme", "WARN"),                         # partial name: shown, never blocked
    ("Example AG", "WARN"),                   # open application
    ("Sample Data", "WARN"),                  # ghosted
    ("Fictional Health GmbH", "WARN"),        # 'X - team' head key: exact, drafted
    ("Unrelated Corp", "CLEAR"),
])
def test_company_verdicts(dedup, company, want):
    assert verdict(*dedup.check(company)) == want


def test_cooldown_bands(dedup):
    recs = {r.id: r for r in dedup.records}
    assert dedup.cooldown(recs["4"])[1] == "post-interview"
    assert dedup.cooldown(recs["7"])[1].startswith("automated knockout")
    assert dedup.cooldown(recs["1"])[1] == "human screen"


def test_cooldown_lengths_come_from_settings(tmp_path):
    s = make_settings(tmp_path, dedup__cooldown_days=10)
    d = Dedup(ledger.read(FIXTURES / "ledger.csv"), s, today=TODAY)
    assert verdict(*d.check("Acme Robotics")) == "WARN"


def test_agency_prior_application_is_only_context(tmp_path):
    s = make_settings(tmp_path, lists__agencies=["Sample Recruiting"])
    d = Dedup(ledger.read(FIXTURES / "ledger.csv"), s, today=TODAY)
    hard, soft = d.check("Sample Recruiting GmbH")
    assert not hard and any("end client is hidden" in w for w, _ in soft)
    hard, _ = d.check("Sample Recruiting GmbH", client="Acme Robotics GmbH")
    assert hard                                  # the client check blocks like a direct application


def test_rejected_companies_list_blocks_without_a_ledger(tmp_path):
    s = make_settings(tmp_path, lists__rejected_companies=["Nolog GmbH"])
    assert verdict(*Dedup([], s, today=TODAY).check("Nolog")) == "BLOCK"


def test_posting_status(dedup):
    assert dedup.posting_status("Example AG", "AI Engineer (f/m/d)")[0] == "drop"      # same role, open
    assert dedup.posting_status("Example AG", "Data Platform Engineer")[0] == "flag"   # other role
    st, note = dedup.posting_status("Acme Robotics GmbH", "Anything")
    assert st == "drop" and "#1" in note
    assert dedup.posting_status("", "AI Engineer") == ("", "")


def test_applied_url(dedup):
    assert dedup.applied_url("https://jobs.example.com/demo-insurance/llm-engineer-2001?ref=x") == "#6"
    assert dedup.applied_url("https://jobs.example.com/other/1") == ""


@pytest.mark.parametrize("a,b,same", [
    ("AI Engineer (m/w/d)", "AI Engineer (f/m/d)", True),
    ("Machine Learning Engineer", "ML Engineer", True),
    ("AI Engineer (NLP)", "AI Engineer (Computer Vision)", False),
    ("AI Engineer", "Data Engineer", False),
])
def test_same_role(a, b, same):
    assert same_role(a, b) is same


def test_shift_dates_moves_newest_to_target():
    text = (FIXTURES / "ledger.csv").read_text(encoding="utf-8").replace("not-a-date", "2026-01-01")
    out = ledger.shift_dates(text, date(2030, 1, 26))
    assert "2030-01-26,Example AG" in out and out.startswith("# Test ledger")


def test_rejection_with_unreadable_date_fails_closed(dedup):
    # docs/LEDGER.md promises this: no readable date means "recent", so it blocks.
    assert verdict(*dedup.check("Broken Row GmbH")) == "BLOCK"

"""Repost rule, agency-client matcher, SQLite ledger with a locked write path, model gate."""
import threading
from datetime import date, timedelta

import pytest
from conftest import FIXTURES, TODAY, make_settings

from jobkit import agency, bodyread, companies, ledger, model_gate, repost
from jobkit.dedup import Dedup
from jobkit.store import Store

AD = ("About the role: you will build and ship LLM based features for customers, own services end to end "
      "in Python, write tests and work with product and design. Requirements: 1-2 years of experience "
      "with Python and APIs. We offer a permanent contract, hybrid work and a learning budget.")


# --- repost ----------------------------------------------------------------------------------
@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "l.sqlite") as s:
        yield s


def obs(store, day, company="Acme Robotics GmbH", title="AI Engineer", city="Berlin", text=AD, url=""):
    return repost.observe(store, company, title, city, text, day, url=url)


D0 = date(2026, 1, 1)


def test_first_sighting_is_not_a_repost(store):
    o = obs(store, D0)
    assert not o.is_repost and o.true_age_days == 0


def test_same_ad_within_45_days_is_a_repost_with_true_age(store):
    obs(store, D0)
    o = obs(store, D0 + timedelta(days=40), title="AI Engineer (m/w/d)")
    assert o.is_repost and o.true_age_days == 40 and o.similarity == 1.0


def test_gap_of_46_days_is_not_a_repost(store):
    obs(store, D0)
    assert not obs(store, D0 + timedelta(days=46)).is_repost


def test_chain_keeps_the_first_date(store):
    obs(store, D0)
    obs(store, D0 + timedelta(days=40))
    o = obs(store, D0 + timedelta(days=80))
    assert o.is_repost and o.true_age_days == 80 and o.first_seen == D0.isoformat()


def test_rewritten_ad_is_not_a_repost(store):
    obs(store, D0)
    other = "We are hiring a nurse for the night shift at our clinic. Experience in care and empathy matter most to us."
    assert not obs(store, D0 + timedelta(days=5), text=other).is_repost


def test_other_city_other_title_or_other_company_is_not_a_repost(store):
    obs(store, D0)
    day = D0 + timedelta(days=5)
    assert not obs(store, day, city="Hamburg").is_repost
    assert not obs(store, day, title="Data Engineer").is_repost
    assert not obs(store, day, company="Example AG").is_repost


def test_blank_city_matches_and_same_url_is_not_a_repost(store):
    obs(store, D0, url="https://x.example/1")
    assert obs(store, D0 + timedelta(days=3), city="").is_repost
    assert not obs(store, D0 + timedelta(days=4), url="https://x.example/1").is_repost


def test_jaccard_threshold_is_080():
    a = repost.shingles(" ".join(f"w{i}" for i in range(30)))
    b = repost.shingles(" ".join(f"w{i}" for i in range(26)) + " x y z q")
    assert repost.jaccard(a, a) == 1.0 and repost.jaccard(a, b) < 0.8


# --- agency client ---------------------------------------------------------------------------
@pytest.mark.parametrize("text,want", [
    ("Our client, Example Robotics GmbH, is looking for an engineer.", "Example Robotics GmbH"),
    ("On behalf of our client Muster Software we search a developer.", "Muster Software"),
    ("Für unseren Kunden Beispiel Logistics AG suchen wir Verstärkung.", "Beispiel Logistics AG"),
    ("Im Auftrag von Demo Insurance SE besetzen wir eine Stelle.", "Demo Insurance SE"),
    ("Our client is a leading provider of software.", ""),
    ("We are a recruiting firm with many roles.", ""),
])
def test_find_client(text, want):
    assert agency.find_client(text) == want


def test_agency_client_is_checked_against_ledger(tmp_path):
    s = make_settings(tmp_path, lists__agencies=["Sample Recruiting"])
    d = Dedup(ledger.read(FIXTURES / "ledger.csv"), s, today=TODAY)
    ledger_company = next(r.company for r in d.records if r.status == "rejected")
    text = f"Our client, {ledger_company}, is hiring. " + AD
    r = bodyread.read_one("https://x.example/a1", s, d, [], company="Sample Recruiting GmbH", title="AI Engineer",
                          body=text * 2, offline=True)
    assert r.get("client") == ledger_company
    assert any("end client" in w for w, _ in r["soft"] + r["hard"])


# --- SQLite ledger -------------------------------------------------------------------------------
def test_import_round_trip_gives_the_same_dedup_answers(tmp_path):
    with Store(tmp_path / "l.sqlite") as st:
        n = st.import_csv(FIXTURES / "ledger.csv")
        recs = st.records()
    csv_recs = ledger.read(FIXTURES / "ledger.csv")
    assert n == len(recs) == len(csv_recs)
    s = make_settings(tmp_path)
    a, b = Dedup(recs, s, today=TODAY), Dedup(csv_recs, s, today=TODAY)
    for r in csv_recs:
        assert a.check(r.company) == b.check(r.company)


def test_ledger_read_dispatches_on_extension(tmp_path):
    with Store(tmp_path / "l.sqlite") as st:
        st.add("Acme Robotics GmbH", "AI Engineer", "2026-01-05", "rejected", rejected_date="2026-01-10")
    assert ledger.read(tmp_path / "l.sqlite")[0].status == "rejected"


def test_update_and_validation(store):
    i = store.add("Acme", "AI Engineer", "2026-01-05")
    store.update(i, outcome="rejected", rejected_date="2026-01-09")
    assert store.records()[0].outcome == "rejected"
    with pytest.raises(KeyError):
        store.update(999, outcome="rejected")
    with pytest.raises(ValueError):
        store.add("Acme", "x", "05.01.2026")


def test_concurrent_writers_lose_no_rows(tmp_path):
    path = tmp_path / "l.sqlite"
    Store(path).close()
    errors = []

    def worker(k):
        try:
            with Store(path) as st:
                for j in range(25):
                    st.add(f"Company {k}-{j}", "Role", "2026-01-05")
        except Exception as e:  # pragma: no cover
            errors.append(e)

    ts = [threading.Thread(target=worker, args=(k,)) for k in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    with Store(path) as st:
        recs = st.records()
    assert not errors and len(recs) == 150 and len({r.id for r in recs}) == 150


def test_failed_write_rolls_back(store):
    with pytest.raises(RuntimeError), store.write() as db:
        db.execute("INSERT INTO applications (date_applied, company) VALUES ('2026-01-01','Ghost')")
        raise RuntimeError("boom")
    assert store.records() == []


# --- one company normaliser ----------------------------------------------------------------
@pytest.mark.parametrize("a,b,want", [
    ("Nordlicht Bahn AG", "Nordlicht Bank AG", "partial"),  # same lead name: shown, never fuzzy or exact
    ("Nordlicht Bahn", "Nordlicht Bahn Fernverkehr", "partial"),
    ("Straße Werke GmbH", "Strasse Werke", "exact"),
    ("Müller Maschinenbau GmbH", "Mueller Maschinenbau", "exact"),
    ("Größe Systeme AG", "Groesse Systeme", "exact"),
    ("Helios Medtech", "Helios Medtch", "fuzzy"),
    ("Helios Medtech", "Helios Medtceh", "partial"),  # two letters swapped is not one typo
    ("Synth001 Labs", "Synth002 Labs", None),  # a digit is not a typo
])
def test_company_matching(a, b, want):
    assert companies.same_company(a, b) == want


# --- model gate ------------------------------------------------------------------------------
class Fake:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, model, system, user):
        self.calls.append(model)
        return self.answers.pop(0)


def on(tmp_path):
    return make_settings(tmp_path, model_gate__enabled=True)


def ans(v, ev=""):
    return '{"verdict": "%s", "reason": "r", "evidence": "%s"}' % (v, ev)


def test_disabled_gate_makes_no_calls(settings):
    f = Fake()
    assert model_gate.second_opinion(AD, "GENERATE", settings, complete=f)["calls"] == 0 and not f.calls


def test_regex_block_is_never_sent_to_a_model(tmp_path):
    f = Fake()
    assert model_gate.second_opinion(AD, "BLOCK", on(tmp_path), complete=f)["calls"] == 0


def test_cheap_agreement_stops_at_one_call(tmp_path):
    f = Fake(ans("GENERATE"))
    r = model_gate.second_opinion(AD, "GENERATE", on(tmp_path), complete=f)
    assert r["calls"] == 1 and r["verdict"] == "GENERATE"


def test_disagreement_goes_to_the_strong_model(tmp_path):
    f = Fake(ans("REVIEW"), ans("GENERATE"))
    r = model_gate.second_opinion(AD, "GENERATE", on(tmp_path), complete=f)
    assert r["calls"] == 2 and f.calls[0] != f.calls[1] and r["verdict"] == "GENERATE"


def test_model_block_needs_a_real_quote(tmp_path):
    f = Fake(ans("BLOCK", "ten years of Rust"), ans("BLOCK", "ten years of Rust"))
    assert model_gate.second_opinion(AD, "GENERATE", on(tmp_path), complete=f)["verdict"] == "REVIEW"
    f = Fake(ans("BLOCK", "1-2 years of experience"), ans("BLOCK", "1-2 years of experience"))
    assert model_gate.second_opinion(AD, "GENERATE", on(tmp_path), complete=f)["verdict"] == "BLOCK"


def test_model_never_lowers_regex_review(tmp_path):
    f = Fake(ans("GENERATE"))
    assert model_gate.second_opinion(AD, "REVIEW", on(tmp_path), complete=f)["verdict"] in ("REVIEW",)


def test_bad_reply_and_api_error_keep_the_regex_verdict(tmp_path):
    assert model_gate.second_opinion(AD, "GENERATE", on(tmp_path), complete=Fake("not json"))["verdict"] == "GENERATE"

    def boom(*a):
        raise OSError("down")
    assert model_gate.second_opinion(AD, "GENERATE", on(tmp_path), complete=boom)["verdict"] == "GENERATE"


def test_prompt_file_exists_and_has_no_key():
    p = model_gate.load_prompt()
    assert "BLOCK" in p and "sk-" not in p

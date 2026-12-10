"""Triage, body-read parsing, outliers and the evaluated-URL log, on synthetic input only."""
from pathlib import Path

import pytest
from conftest import TODAY

from jobkit import bodyread, evallog, outliers, triage

EXAMPLES = Path(__file__).parent.parent / "examples"
EXAMPLE_OUTLIERS = Path(__file__).parent.parent / "config" / "outliers.example.toml"

FILLER = (" You will build retrieval pipelines in Python, write evaluations, ship small services and "
          "work with product on what to measure. We use Python, FastAPI, PostgreSQL and Docker.") * 6
CLEAN_JD = "About the role\nJunior AI Engineer at Demo Labs GmbH.\nRequirements\n- Python\n- English" + FILLER


def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


# --- triage ----------------------------------------------------------------------------------------
def test_load_feed_reads_csv_and_telegram_lines():
    rows = triage.load_feed(EXAMPLES / "scan_example.csv")
    assert len(rows) == 12 and all(r["url"].startswith("https://jobs.example.com/") for r in rows)
    tg = triage.load_feed(EXAMPLES / "telegram_feed.txt")
    assert [r["title"] for r in tg][:2] == ["Junior AI Engineer", "AI Builder (m/w/d)"]
    assert all(r["term"] == "telegram" for r in tg)


def test_load_feed_accepts_jobspy_column_names(tmp_path):
    p = write(tmp_path, "j.csv", "job_url,title,company\nhttps://x.example.com/1,AI Engineer,Acme\n")
    assert triage.load_feed(p)[0]["url"] == "https://x.example.com/1"


def test_triage_drops_and_flags(settings, dedup):
    rows = [
        {"url": "https://jobs.example.com/a/1", "title": "Junior AI Engineer", "company": "Demo Labs"},
        {"url": "https://jobs.example.com/a/1?ref=dup", "title": "Junior AI Engineer", "company": "Demo Labs"},
        {"url": "https://jobs.example.com/b/2", "title": "Head of AI", "company": "Demo Labs"},
        {"url": "https://jobs.example.com/c/3", "title": "Data Engineer", "company": "Acme Robotics GmbH"},
        {"url": "https://jobs.example.com/d/4", "title": "Platform Engineer", "company": "Example AG"},
        {"url": "https://uk.linkedin.com/jobs/view/9999999", "title": "AI Engineer", "company": "X"},
        {"url": "https://jobs.example.com/e/5", "title": "AI Engineer", "company": "Seen Before"},
        {"url": "", "title": "no url", "company": "Y"},
    ]
    evaluated = {"jobs-example-com-e-5"}
    kept, dropped = triage.triage(rows, settings, dedup, evaluated)
    assert [r.title for r in kept] == ["Junior AI Engineer", "Platform Engineer"]
    assert kept[1].applied_note                                   # other role at an open application
    reasons = {r.title: r.drop for r in dropped}
    assert reasons["Head of AI"] == ["senior-title"]
    assert reasons["Data Engineer"][0].startswith("dedup: rejected")
    assert reasons["AI Engineer"] in (["foreign-board:uk"], ["already-evaluated"])
    assert len(dropped) == 4                                      # the duplicate URL is not counted twice


def test_run_writes_the_log_before_printing(settings, dedup):
    printed = []

    def out(line):
        # The URL index must already be on disk when the first survivor is shown.
        if line.startswith("- "):
            assert settings.evaluated_log.exists()
        printed.append(line)

    rc = triage.run([str(EXAMPLES / "scan_example.csv")], "unit", settings, dedup, today=TODAY, out=out)
    assert rc == 0
    log = settings.evaluated_log.read_text(encoding="utf-8")
    assert "## 2026-02-01 - unit" in log and "URL index (12)" in log
    assert any(line.startswith("- ") for line in printed)


def test_run_aborts_on_a_file_without_urls(settings, dedup, tmp_path):
    p = write(tmp_path, "broken.csv", "title,company\nAI Engineer,Acme\n")
    msgs = []
    assert triage.run([str(p)], "x", settings, dedup, out=msgs.append) == 2
    assert msgs[0].startswith("ABORT") and not settings.evaluated_log.exists()


def test_dry_run_writes_nothing(settings, dedup):
    msgs = []
    triage.run([str(EXAMPLES / "scan_example.csv")], "x", settings, dedup, dry_run=True, out=msgs.append)
    assert not settings.evaluated_log.exists() and not any(m.startswith("- ") for m in msgs)


# --- bodyread parsing ------------------------------------------------------------------------------
def test_parse_triage_output_round_trips_survivor_block():
    rows = [triage.Row("https://jobs.example.com/a/1", "Junior AI Engineer", "Demo Labs", "Remote", "2026-01-30",
                       flags=["student-title"]),
            triage.Row("https://jobs.example.com/b/2", "LLM Engineer | Agents", "Testco", "", "")]
    text = "header line\n" + "\n".join(triage.survivor_block(rows)) + "\nnext: ..."
    got = bodyread.parse_triage_output(text)
    assert got == [("https://jobs.example.com/a/1", "Demo Labs", "Junior AI Engineer"),
                   ("https://jobs.example.com/b/2", "Testco", "LLM Engineer | Agents")]


def test_parse_csv_skips_rows_without_http(tmp_path):
    p = write(tmp_path, "s.csv", "url,company,title,description\nhttps://a.example.com/1,A,T,body\nnot-a-url,B,T,x\n")
    assert [r["company"] for r in bodyread.parse_csv(p)] == ["A"]


@pytest.mark.parametrize("text,want", [
    ("We are hiring and you will work with our team. Over 200 applicants. 3 days ago", ("en", 200, "3d")),
    ("Wir suchen dich für unser Team und die Arbeit mit Daten. 45 Bewerbungen, vor 2 Wochen", ("de", 45, "2w")),
    ("You and the team", ("en", None, "")),
])
def test_signals(text, want):
    assert bodyread.signals(text) == want


@pytest.mark.parametrize("text,want", [
    ("Company: Demo Labs GmbH\nWe build things.", "Demo Labs GmbH"),
    ("About Testco Analytics\nWe are a small team.", "Testco Analytics"),
    ("Join Muster Software GmbH in Berlin. Muster Software GmbH is great.", "Muster Software GmbH"),
    ("At Example Ventures, we ship agents.", "Example Ventures"),
    ("About the role\nYou will build things.", ""),
])
def test_company_from_text(text, want):
    assert bodyread.company_from_text(text) == want


def test_read_one_offline_uses_scan_body_and_gates(settings, dedup):
    r = bodyread.read_one("https://jobs.example.com/demo/1", settings, dedup, company="Demo Labs GmbH",
                          title="Junior AI Engineer", body=CLEAN_JD, offline=True)
    assert r["verdict"] == "GENERATE", r
    assert Path(r["cache"]).exists()                                   # cached for the next run


def test_read_one_offline_without_body_is_fetch_failed(settings):
    r = bodyread.read_one("https://jobs.example.com/demo/2", settings, offline=True)
    assert r["verdict"] == "FETCH-FAILED"


def test_read_one_with_injected_fetcher(settings, dedup):
    calls = []

    def fetcher(url, delay):
        calls.append(url)
        top = "Junior AI Engineer · 312 applicants · 1 day ago"
        return CLEAN_JD + "\nGerman C1 required.", {"url": url, "title": "Junior AI Engineer", "top": top}

    r = bodyread.read_one("https://jobs.example.com/demo/3", settings, dedup, company="Demo Labs",
                          fetcher=fetcher)
    assert calls and r["verdict"] == "BLOCK" and r["applicants"] == 312
    assert r["hard"][0][0].startswith("312+ applicants")


def test_read_one_fetch_error_is_a_verdict(settings):
    def boom(url, delay):
        raise ConnectionError("refused")

    r = bodyread.read_one("https://jobs.example.com/demo/4", settings, fetcher=boom)
    assert r["verdict"] == "FETCH-FAILED" and "ConnectionError" in r["reason"]


def test_read_one_closed_posting(settings):
    p = bodyread.cache_path(settings, "https://jobs.example.com/demo/5")
    bodyread.write_cache(p, "No longer accepting applications. " + FILLER, {"closed": "1"})
    assert bodyread.read_one("https://jobs.example.com/demo/5", settings, offline=True)["verdict"] == "CLOSED"


def test_read_one_already_applied_url(settings, dedup):
    r = bodyread.read_one("https://jobs.example.com/demo-insurance/llm-engineer-2001", settings, dedup,
                          company="Demo Insurance", title="LLM Engineer", body=CLEAN_JD, offline=True)
    assert r["verdict"] == "BLOCK" and r["hard"][0][0] == "Already applied to this exact posting"


def test_read_one_unknown_company_is_review(settings, dedup):
    body = "About the role\nYou build retrieval pipelines.\n" + FILLER
    r = bodyread.read_one("https://jobs.example.com/demo/6", settings, dedup, title="AI Engineer", body=body,
                          offline=True)
    assert r["verdict"] == "REVIEW" and r["company_src"] == "unknown"


def test_student_posting_on_fulltime_search_blocks(settings):
    r = bodyread.read_one("https://jobs.example.com/demo/7", settings, company="Demo Labs",
                          title="Werkstudent AI (m/w/d)", body=CLEAN_JD, offline=True)
    assert r["track"] == "student" and r["verdict"] == "BLOCK"


# --- outliers ------------------------------------------------------------------------------------
def test_example_outliers_load():
    pats = outliers.load(EXAMPLE_OUTLIERS)
    assert {p["id"] for p in pats} >= {"no-sponsorship", "c-cpp-required"}


@pytest.mark.parametrize("toml,msg", [
    ('[[outlier]]\nid="x"\nregex="a"\nverdict="BLOCK"\n', "reason"),
    ('[[outlier]]\nid="x"\nregex="a"\nverdict="MAYBE"\nreason="r"\n', "verdict"),
    ('[[outlier]]\nid="x"\nregex="("\nverdict="BLOCK"\nreason="r"\n', "bad regex"),
    ('[[outlier]]\nid="x"\nregex="a"\nverdict="BLOCK"\nreason="r"\nscope="everywhere"\n', "scope"),
])
def test_outlier_validation(tmp_path, toml, msg):
    with pytest.raises(outliers.OutlierConfigError, match=msg):
        outliers.load(write(tmp_path, "o.toml", toml))


def test_c_cpp_is_stricter_inside_a_must_have_list():
    pats = outliers.load(EXAMPLE_OUTLIERS)
    nice = "Nice to have\n- C++ experience\n" + FILLER
    must = "Requirements\n- Strong C++ experience\n" + FILLER
    v_nice = outliers.outlier_verdict(outliers.scan(nice, pats))
    v_must = outliers.outlier_verdict(outliers.scan(must, pats))
    assert outliers.RANK[v_must] > outliers.RANK[v_nice]


def test_suggest_takes_the_stricter():
    assert outliers.suggest("GENERATE", [{"verdict": "REVIEW"}]) == "REVIEW"
    assert outliers.suggest("BLOCK", [{"verdict": "REVIEW"}]) == "BLOCK"
    assert outliers.suggest("", []) == "GENERATE"


# --- evaluated-URL log ---------------------------------------------------------------------------
def test_evaluated_ids_ignore_fetch_failed(tmp_path):
    log = write(tmp_path, "log.md", "\n".join([
        "## 2026-02-01 - run",
        "- GENERATE (no gate fired) Demo Labs | AI Engineer | https://jobs.example.com/a/1 | en | fulltime",
        "- FETCH-FAILED (timeout) ? | X | https://jobs.example.com/b/2 |  | ",
        "- SKIP (senior-title) Demo | Head of AI | https://jobs.example.com/c/3",
    ]))
    assert evallog.evaluated_ids(log) == {"jobs-example-com-a-1", "jobs-example-com-c-3"}


def test_verdict_line_round_trip(settings):
    r = bodyread.read_one("https://jobs.example.com/demo/8", settings, company="Demo Labs",
                          title="Junior AI Engineer", body=CLEAN_JD, offline=True)
    parsed = evallog.parse_verdict_line(bodyread.fmt_line(r))
    assert parsed["verdict"] == "GENERATE" and parsed["company"] == "Demo Labs"
    assert parsed["title"] == "Junior AI Engineer" and parsed["track"] == "fulltime"

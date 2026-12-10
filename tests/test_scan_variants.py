"""The scanner interface helpers, the scan orchestrator and the startup / student variant filter. Offline."""
import json
from pathlib import Path

import pytest
from conftest import make_settings

from jobkit import scan
from jobkit.scanners.common import (
    ScanContext,
    SourceBlocked,
    abroad,
    check_response,
    employment_of,
    write_csv,
)
from jobkit.urls import jobid
from jobkit.variants import Variant, VariantError, decide, order, size_upper

SRC = Path(__file__).parent / "fixtures" / "sources"


def fx(name):
    return (SRC / name).read_text(encoding="utf-8")


class Resp:
    def __init__(self, text="", status=200):
        self.text, self.status_code = text, status

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def ctx_for(settings, **kw):
    return ScanContext(settings=settings, terms=kw.pop("terms", ["AI Engineer"]), delay=0, echo=lambda *_: None, **kw)


# --- shared helpers --------------------------------------------------------------------------------
@pytest.mark.parametrize("label,want", [
    ("Werkstudent", "student"), ("Working Student (m/w/d)", "student"), ("Praktikum", "internship"),
    ("Pflichtpraktikum", "internship"), ("Vollzeit", "fulltime"), ("Unbefristeter Vertrag", "fulltime"),
    ("part-time", "parttime"), ("Teilzeit", "parttime"), ("Freie Mitarbeit", "freelance"),
    ("contractor", "freelance"), ("full-time", "fulltime"), ("Berufseinsteiger", ""), ("", ""),
])
def test_employment_of(label, want):
    assert employment_of(label) == want


def test_check_response_stops_on_refusals_and_challenge_pages():
    check_response(Resp("<rss/>"), "https://example.com/feed")
    for r in (Resp("", 429), Resp("", 403), Resp(fx("challenge.html"), 200), Resp(fx("challenge.html"), 503)):
        with pytest.raises(SourceBlocked):
            check_response(r, "https://example.com/feed")


def test_abroad_uses_settings_regexes(settings):
    assert abroad({"location": "London, United Kingdom"}, settings)
    assert not abroad({"location": "Berlin or London"}, settings)          # a home place wins
    s = make_settings(settings.root, search__abroad_regex="")               # "" = keep everything
    assert not abroad({"location": "London"}, s)


def test_write_csv_has_the_new_columns(tmp_path):
    p = tmp_path / "x.csv"
    write_csv([{"url": "https://a.example/1", "title": "T", "source": "demo", "employment": "fulltime",
                "company_size": "11-50", "flag": "applied before"}], p)
    head, row = p.read_text(encoding="utf-8").splitlines()
    assert head.endswith("term,source,employment,company_size,flag") and row.endswith("demo,fulltime,11-50,applied before")


# --- variants: the startup and student filter -------------------------------------------------------
@pytest.mark.parametrize("text,want", [
    ("11-50", 50), ("51 to 200 employees", 200), ("1 to 10", 10), ("10,000+", 10000), ("1.001-5.000", 5000),
    ("201 - 500", 500), ("", None), ("unknown", None), ("nan", None),
])
def test_size_upper(text, want):
    assert size_upper(text) == want


def row(title, **kw):
    return {"url": "https://jobs.example.com/" + title.replace(" ", "-"), "title": title, "company": "New Startup",
            "location": "Berlin", **kw}


@pytest.mark.parametrize("r,reason", [
    (row("Founding AI Engineer"), ""),
    (row("AI Engineer", company_size="11-50"), ""),
    (row("AI Engineer", company_size=""), ""),                            # unknown size is kept
    (row("AI Engineer", company_size="1,001-5,000"), "company-too-big"),
    (row("Werkstudent AI Engineering"), "not-fulltime"),
    (row("AI Engineer", employment="internship"), "not-fulltime"),
    (row("AI Engineer", employment="freelance"), "not-fulltime"),
    (row("Senior AI Engineer"), "skip-title"),                            # the startup variant's own list
    (row("Lead Machine Learning Engineer"), "senior-title"),
    (row("Head of AI"), "senior-title"),
    (row("Account Executive"), "off-lane"),
    (row("AI Engineer", location="London, United Kingdom"), "abroad"),
])
def test_startup_variant_decide(settings, r, reason):
    d = decide(r, Variant.from_settings(settings, "startup"), settings)
    assert (d.keep, d.reason) == (not reason, reason)


@pytest.mark.parametrize("r,keep", [
    (row("Working Student Software Engineering"), True),
    (row("Software Engineer", employment="parttime"), True),
    (row("Praktikum Data Science"), True),
    (row("Software Engineer", employment="fulltime"), False),
    (row("Werkstudent Marketing"), False),                                # student, but off-lane
])
def test_student_variant_decide(settings, r, keep):
    assert decide(r, Variant.from_settings(settings, "student"), settings).keep is keep


def test_applied_companies_are_flagged_not_dropped(settings, dedup):
    v = Variant.from_settings(settings, "startup")
    open_app = decide(row("Platform Engineer", company="Example AG"), v, settings, dedup)
    assert open_app.keep and open_app.flag.startswith("applied before:")
    rejected = decide(row("Platform Engineer", company="Acme Robotics GmbH"), v, settings, dedup)
    assert not rejected.keep and "cooldown" in rejected.reason


def test_order_puts_known_small_companies_first(settings):
    v = Variant.from_settings(settings, "startup")
    rows = [row("a", posted="2026-01-31"), row("b", company_size="11-50", posted="2026-01-01"),
            row("c", posted="2026-01-30")]
    assert [r["title"] for r in order(rows, v)] == ["b", "a", "c"]


def test_variant_errors(settings):
    with pytest.raises(VariantError, match="known: startup, student"):
        Variant.from_settings(settings, "nope")
    s = make_settings(settings.root, variants__bad={"employment": "weekends"})
    with pytest.raises(VariantError, match="employment"):
        Variant.from_settings(s, "bad")


def test_own_variant_table_is_not_an_unknown_key(tmp_path):
    from jobkit import config
    p = tmp_path / "config" / "settings.toml"
    p.parent.mkdir()
    p.write_text('[variants.remote]\nterms = ["Remote Python"]\nemployment = "fulltime"\n', encoding="utf-8")
    s = config.load(p)
    assert s.unknown_keys == [] and Variant.from_settings(s, "remote").terms == ["Remote Python"]


# --- the scan orchestrator -------------------------------------------------------------------------
def boom(ctx):
    raise ConnectionError("network down")


def blocked(ctx):
    raise SourceBlocked("HTTP 429 from example.com")


def test_run_sources_fails_soft_and_counts(settings):
    good = [row("Founding AI Engineer"), row("Founding AI Engineer"),          # same URL twice
            row("Senior AI Engineer"), row("Old Find")]
    other = [row("Founding AI Engineer", company="Copy Co")]                   # seen from the first source
    evaluated = {jobid(row("Old Find")["url"])}
    kept, reps = scan.run_sources(["a", "b", "c", "d"], ctx_for(settings), Variant.from_settings(settings, "startup"),
                                  evaluated=evaluated, collectors={"a": lambda c: good, "b": boom, "c": blocked,
                                                                   "d": lambda c: other})
    by = {r.source: r for r in reps}
    assert (by["a"].fetched, by["a"].new, by["a"].passed) == (4, 2, 1)
    assert by["a"].drops == {"skip-title": 1}
    assert by["b"].error.startswith("ConnectionError") and "not retried" in by["c"].error
    assert (by["d"].fetched, by["d"].new) == (1, 0)
    assert [r["title"] for r in kept] == ["Founding AI Engineer"] and kept[0]["source"] == "a"
    lines = scan.summary(reps)
    assert lines[0].split() == ["source", "fetched", "new", "passed", "seconds", "error"]
    assert any(line.startswith("total") for line in lines) and "skip-title 1" in lines[-1]


def test_scan_run_writes_csv_and_exit_code(settings, monkeypatch):
    monkeypatch.setattr(scan, "load", lambda name: type("M", (), {"collect": staticmethod(
        (lambda c: [row("Founding AI Engineer", company_size="2-10")]) if name == "startupjobs" else boom)}))
    out = settings.root / "out.csv"
    lines = []
    assert scan.run(settings, ["startupjobs", "hn_hiring"], "startup", out=out, use_ledger=False,
                    echo=lines.append) == 0
    assert "Founding AI Engineer" in out.read_text(encoding="utf-8")
    assert any("ConnectionError" in ln for ln in lines)
    assert scan.run(settings, ["hn_hiring"], None, out=out, echo=lines.append) == 1     # every source failed



"""The newer scanners (startup.jobs, HN, Berlin Startup Jobs, munich-startup) and the source registry. Offline: every
HTTP answer is a synthetic fixture in tests/fixtures/sources/."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from conftest import make_settings

from jobkit import cli, scan
from jobkit.scanners import REGISTRY, berlin_startup_jobs, hn_hiring, load, munich_startup, startupjobs
from jobkit.scanners.common import (
    ScanContext,
    SourceBlocked,
)
from jobkit.variants import Variant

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


def days_since(iso_day: str) -> float:
    """A window that reaches back to `iso_day` from now (fixtures are dated early 2026)."""
    d = datetime.fromisoformat(iso_day).replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - d).total_seconds() / 86400


def ctx_for(settings, **kw):
    return ScanContext(settings=settings, terms=kw.pop("terms", ["AI Engineer"]), delay=0, echo=lambda *_: None, **kw)


# --- startup.jobs ----------------------------------------------------------------------------------
def test_startupjobs_parses_sse_and_plain_json():
    res = startupjobs.parse_rpc(fx("startupjobs_search.txt"))
    assert [j["id"] for j in res["jobs"]] == [9000001, 9000002] and res["next_cursor"] == "c2"
    assert startupjobs.parse_rpc(fx("startupjobs_page2.json"))["has_more"] is False
    with pytest.raises(RuntimeError, match="error"):
        startupjobs.parse_rpc('{"jsonrpc":"2.0","id":1,"error":{"code":-32602,"message":"bad"}}')
    with pytest.raises(RuntimeError, match="tool error"):
        startupjobs.parse_rpc('{"result":{"isError":true,"content":[{"text":"rate limited"}]}}')


def test_startupjobs_row_shape():
    jobs = startupjobs.parse_rpc(fx("startupjobs_search.txt"))["jobs"]
    a, b = (startupjobs.to_row(j, "Founding Engineer") for j in jobs)
    assert a["url"] == "https://startup.jobs/founding-ai-engineer-demo-labs-9000001"       # tracking query cut
    assert (a["company"], a["location"], a["posted"], a["employment"]) == \
        ("Demo Labs", "Berlin, Germany", "2026-01-31", "fulltime")
    assert b["location"] == "Germany (remote)" and b["employment"] == "internship" and b["source"] == "startupjobs"


def test_startupjobs_queries_follow_mode_and_roles(settings):
    q = startupjobs.queries(ctx_for(settings, terms=["AI Engineer", "ML Engineer"], employment="student"))
    assert [(label, a.get("employment_type")) for label, a in q] == [
        ("AI Engineer", "part-time"), ("AI Engineer", "internship"),
        ("ML Engineer", "part-time"), ("ML Engineer", "internship")]
    assert all(a["country"] == "DE" and a["limit"] == 50 and a["q"] for _, a in q)
    s = make_settings(settings.root, sources__startupjobs={"country": "", "roles": ["ml-engineer"], "max_pages": 1})
    q = startupjobs.queries(ctx_for(s, employment="fulltime"))
    assert q == [("ml-engineer", {"posted_after": q[0][1]["posted_after"], "limit": 50, "role": "ml-engineer",
                                  "employment_type": "full-time"})]


def test_startupjobs_collect_pages_with_the_cursor(settings):
    sent = []
    answers = [Resp(fx("startupjobs_search.txt")), Resp(fx("startupjobs_page2.json"))]

    def post(url, body):
        sent.append(body["params"]["arguments"])
        return answers[len(sent) - 1]
    rows = startupjobs.collect(ctx_for(settings, post=post))
    assert [r["refnr"] for r in rows] == ["9000001", "9000002", "9000003"]
    assert "cursor" not in sent[0] and sent[1]["cursor"] == "c2"


def test_startupjobs_429_is_a_stop(settings):
    with pytest.raises(SourceBlocked):
        startupjobs.collect(ctx_for(settings, post=lambda url, body: Resp("slow down", 429)))


# --- Hacker News -----------------------------------------------------------------------------------
def test_hn_picks_the_hiring_thread():
    t = hn_hiring.latest_thread(json.loads(fx("hn_search.json")))
    assert t["objectID"] == "70000001"
    assert hn_hiring.latest_thread({"hits": [{"title": "Ask HN: Who wants to be hired?"}]}) is None


@pytest.mark.parametrize("line,want", [
    ("Demo Labs | Founding AI Engineer | Berlin, Germany | ONSITE", ("Demo Labs", "Founding AI Engineer",
                                                                    "Berlin, Germany")),
    ("Example Robotics (Series A) | Backend Engineer | REMOTE (EU)", ("Example Robotics", "Backend Engineer",
                                                                     "REMOTE (EU)")),
    ("Sample Co | Berlin | Data Engineer", ("Sample Co", "Data Engineer", "Berlin")),
    # Shapes seen in the live run on 2026-12-10 (synthetic names):
    ("Demo Labs (YC X99) | Founding Engineer | Berlin | ONSITE | VISA | €90k", ("Demo Labs", "Founding Engineer",
                                                                              "Berlin")),
    ("Example Space | Full-time | Remote (EU time zone) | https://example.com/jobs",
     ("Example Space", "Example Space | Full-time | Remote (EU time zone) | https://example.com/jobs",
      "Remote (EU time zone)")),
    ("We are hiring in Munich!", ("We are hiring in Munich!", "We are hiring in Munich!", "")),
    ("", ("", "", "")),
])
def test_hn_split_header(line, want):
    assert hn_hiring.split_header(line) == want


def test_hn_filter_comments(settings):
    tree = json.loads(fx("hn_item.json"))
    regex = settings.sources["hn_hiring"]["location_regex"]
    kept = hn_hiring.filter_comments(tree["children"], regex, datetime(2026, 1, 1, tzinfo=timezone.utc))
    # Berlin, REMOTE (EU) and the free-text Munich post; not San Francisco, the deleted one or the old one.
    assert [c["id"] for c in kept] == [70000101, 70000102, 70000105]


def test_hn_collect_two_requests(settings):
    calls = []

    def get(url, **kw):
        calls.append(url)
        return Resp(fx("hn_search.json") if "search_by_date" in url else fx("hn_item.json"))
    s = make_settings(settings.root, sources__hn_hiring={"location_regex": "berlin", "max_age_days": 100000})
    rows = hn_hiring.collect(ctx_for(s, get=get))
    assert len(calls) == 2 and calls[1].endswith("/items/70000001")
    assert [(r["company"], r["title"]) for r in rows] == [("Demo Labs", "Founding AI Engineer"), ("Old Co", "ML Engineer")]
    assert rows[0]["url"] == "https://news.ycombinator.com/item?id=70000101" and rows[0]["employment"] == "fulltime"
    assert "retrieval tools" in rows[0]["description"]


# --- Berlin Startup Jobs ---------------------------------------------------------------------------
def test_bsj_parse_feed():
    rows = berlin_startup_jobs.parse_feed(fx("bsj_feed.xml"))
    assert [(r["title"], r["company"]) for r in rows] == [
        ("Junior Python Developer", "Demo Labs"), ("Working Student Software Engineering", "Example Robotics"),
        ("Head of Engineering", "Sample Data GmbH")]
    assert rows[0]["posted"] == "2026-01-31" and "Read more" not in rows[0]["description"]
    assert "Tags: IT / Software Development, Python" in rows[0]["description"]
    assert rows[1]["employment"] == "student"
    with pytest.raises(RuntimeError, match="not XML"):
        berlin_startup_jobs.parse_feed("<html><body>oops")


def test_bsj_collect_window_and_block(settings):
    rows = berlin_startup_jobs.collect(ctx_for(settings, since_days=days_since("2026-01-15"),
                                               get=lambda url, **kw: Resp(fx("bsj_feed.xml"))))
    assert len(rows) == 2 and "_when" not in rows[0]                      # the December ad is outside
    with pytest.raises(SourceBlocked):
        berlin_startup_jobs.collect(ctx_for(settings, get=lambda url, **kw: Resp(fx("challenge.html"))))


# --- munich-startup --------------------------------------------------------------------------------
def test_munich_parse_cards():
    rows = munich_startup.parse_cards(fx("munich_list.html"))
    assert [(r["company"], r["employment"]) for r in rows] == [
        ("Demo Labs", "fulltime"), ("Example Robotics", "student"), ("Fictional Analytics", "internship")]
    assert rows[0]["url"] == "https://www.munich-startup.de/jobs/anzeige/101" and rows[2]["title"] == \
        "Founder's Associate - Praktikum"
    with pytest.raises(RuntimeError, match="no job cards"):
        munich_startup.parse_cards("<html><body>maintenance</body></html>")


def test_resolve_sources(settings):
    assert scan.resolve_sources(settings, None, None) == ["startupjobs", "hn_hiring"]
    assert scan.resolve_sources(settings, None, Variant.from_settings(settings, "student")) == ["jobspy", "startupjobs"]
    assert scan.resolve_sources(settings, ["munich_startup"], None) == ["munich_startup"]
    with pytest.raises(KeyError, match="unknown source"):
        scan.resolve_sources(settings, ["hiringcafe"], None)


def test_every_registered_source_has_info():
    for name in REGISTRY:
        m = load(name)
        assert m.INFO.name == name and callable(m.collect)


def test_cli_sources_and_bad_variant(capsys):
    assert cli.main(["sources"]) == 0
    out = capsys.readouterr().out
    assert "startupjobs" in out and "DE (Berlin)" in out and "Telegram login" in out
    assert cli.main(["scan", "--variant", "nope"]) == 2


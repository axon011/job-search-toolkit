import pytest

from jobkit import companies, filters, urls


@pytest.mark.parametrize("raw,key", [
    ("Acme Robotics GmbH", "acme robotics"),
    ("ACME Robotics GmbH & Co. KG", "acme robotics"),
    ("**Acme Robotics** (Berlin) [rejected]", "acme robotics"),
    ("Example Deutschland GmbH", "example"),
    ("Müller-Lüdenscheid AG", "mueller luedenscheid"),
])
def test_normalize(raw, key):
    assert companies.normalize(raw) == key


@pytest.mark.parametrize("a,b,kind", [
    ("Acme Robotics GmbH", "acme robotics", "exact"),
    ("Acme", "Acme Robotics GmbH", "partial"),            # short brand is a whole word of the legal name
    ("Contoso", "Contoso Energy AG", "partial"),            # partial: never blocks on its own
    ("Abb", "Abbvie GmbH", None),                           # substring, not a word, and too short
    ("Quellwerk Communications GmbH", "Quellwerk EuroTrade AG", "partial"),  # same distinctive lead word
    ("Digital Solutions GmbH", "Digital Works GmbH", None),  # generic lead word
    ("Example AG (via Sample Recruiting)", "Sample Recruiting", "exact"),
])
def test_same_company(a, b, kind):
    assert companies.same_company(a, b) == kind


def test_in_list_is_exact_and_word_in_list_is_by_words():
    assert companies.in_list("Example Ventures GmbH", ["example ventures"]) == "example ventures"
    assert companies.in_list("Example", ["example ventures"]) == ""
    assert companies.word_in_list("Sample Recruiting Partners Berlin", ["Sample Recruiting"]) == "Sample Recruiting"
    assert companies.word_in_list("Samples Recruitingx", ["Sample Recruiting"]) == ""


# (title, dropped?, senior_word)
TITLES = [
    ("Senior AI Engineer (m/f/d)", False, "Senior"),         # bare Senior: kept, the gate decides
    ("(Senior) AI Engineer", False, ""),                     # optional seniority
    ("Junior/Senior Data Engineer", False, ""),
    ("Mid-Level / Senior Backend Developer", False, ""),
    ("AI Engineer (Senior/Lead)", False, ""),                # bracket listing levels is optional
    ("Lead AI Engineer / Senior AI Engineer", True, "Senior"),
    ("Head of AI & Automations", True, ""),
    ("Principal ML Engineer", True, ""),
    ("ML Engineer - leading the data platform", False, ""),  # 'lead' inside a word
    ("AI Engineer, Staffing Solutions GmbH", False, ""),     # 'staff' inside a word
    ("Koch (m/w/d)", True, ""),                               # off-lane, nothing technical
    ("AI Recruiting Engineer", False, ""),                    # off-lane word but technical: flag only
    ("Masterarbeit Machine Learning", True, ""),              # thesis on a full-time search
    ("Junior AI Engineer", False, ""),
]


@pytest.mark.parametrize("title,dropped,senior", TITLES, ids=[t[0] for t in TITLES])
def test_title_filter(settings, title, dropped, senior):
    v = filters.TitleFilter.from_settings(settings).check(title)
    assert (not v.keep) is dropped, v
    assert filters.senior_word(title) == senior


def test_offlane_word_with_tech_is_flag_not_drop(settings):
    v = filters.TitleFilter.from_settings(settings).check("AI Recruiting Engineer")
    assert v.keep and "offlane-word" in v.flags


def test_student_track_keeps_thesis(tmp_path):
    from conftest import make_settings
    s = make_settings(tmp_path, candidate__tracks=["fulltime", "student"])
    assert filters.TitleFilter.from_settings(s).check("Masterarbeit Machine Learning").keep


@pytest.mark.parametrize("url,key", [
    ("https://de.linkedin.com/jobs/view/ai-engineer-at-acme-4012345678?trk=x", "li4012345678"),
    ("https://www.linkedin.com/jobs/view/4012345678/", "li4012345678"),
    ("https://de.indeed.com/viewjob?jk=0123456789abcdef&from=x", "in0123456789abcdef"),
    ("https://jobs.example.com/acme/ai-1001?utm=1", "jobs-example-com-acme-ai-1001"),
    # Bug found in the first live startup.jobs run: the id is in the query or past the 80-char cut.
    ("https://news.ycombinator.com/item?id=70000101", "hn70000101"),
    ("https://startup.jobs/senior-software-engineer-backend-platform-team-example-robotics-europe-gmbh-11000001",
     "sj11000001"),
])
def test_jobid(url, key):
    assert urls.jobid(url) == key


def test_jobid_keeps_distinct_hn_and_long_startupjobs_urls_apart():
    long = "https://startup.jobs/senior-software-engineer-backend-platform-team-example-robotics-europe-gmbh-"
    assert urls.jobid(long + "11000001") != urls.jobid(long + "11000002")
    assert urls.jobid("https://news.ycombinator.com/item?id=1") != urls.jobid("https://news.ycombinator.com/item?id=2")


def test_foreign_board():
    assert urls.foreign_board("https://uk.linkedin.com/jobs/view/1234567") == "uk"
    assert urls.foreign_board("https://de.linkedin.com/jobs/view/1234567") == ""

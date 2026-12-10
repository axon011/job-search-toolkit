"""Known-answer tests for the JD gate with the example settings (German B1, stretch 1, max 2 years).

Each case is (JD text, expected verdict, title or None). The phrasings are the ones that broke
earlier versions of the gate: false BLOCKs on optional German, company age and hourly pay; false
passes on German noun-first and native-level phrasings and on word-form years. A case the gate still
gets wrong stays here as an expected failure with a one-line reason, so the gap stays visible.
"""
import pytest

from jobkit import gate

B, R, G = "BLOCK", "REVIEW", "GENERATE"

GERMAN = [
    # --- false blocks in the old gate: German optional or an alternative ---
    ("German is not required, fluent English is enough.", G),
    ("Fluent English is a must; German is a plus.", G),
    ("Fluent in English; German language skills are an advantage.", G),
    ("German fluency is a strong plus.", G),
    ("Additional fluent languages (German, French) are a plus.", G),
    ("Deutsch oder Englisch auf muttersprachlichem Niveau.", G),
    ("Sehr gute Deutsch- oder Englischkenntnisse.", G),
    ("English (C1) required, German nice to have.", G),
    ("Keine Deutschkenntnisse erforderlich, Englisch reicht.", G),
    ("We offer free German courses so you can become fluent over time.", G),
    ("You will help us expand into the German market.", G),
    # --- false passes in the old gate: real German walls ---
    ("Sehr gutes Deutsch in Wort und Schrift.", B),
    ("Deutschkenntnisse auf muttersprachlichem Niveau.", B),
    ("Deutsch fließend als Kommunikationssprache.", B),
    ("Deutsch und Englisch sehr gut in Wort und Schrift.", B),
    ("Fluent German and English are required.", B),
    ("Fluency in German and English.", B),
    ("Volle Sprachgewandtheit in Deutsch und Englisch ist verbindlich.", B),
    ("German and English (C1).", B),
    ("Deutsch auf mindestens C1-Niveau.", B),
    ("You are a native speaker of German.", B),
    ("Verhandlungssichere Deutschkenntnisse.", B),
    ("Very good German and English skills.", B),
    # --- one level above B1: a stretch, REVIEW ---
    ("Gute Deutschkenntnisse (B2).", R),
    ("Good German skills (B2) and fluent English (C1).", R),
    ("English (C1) and German (B2).", R),
    ("Deutsch mindestens auf B2-Niveau.", R),
    ("German at a professional working level.", R),
    # --- German asked with no level ---
    ("Deutsch (Erforderlich)", R),
    # --- at or below your level ---
    ("Basic German (B1) is enough for the team lunch.", G),
]

YEARS = [
    ("Drei Jahre Berufserfahrung in der Softwareentwicklung.", B),
    ("At least 36 months of professional experience with Python.", B),
    ("3+ years of experience building ML systems.", B),
    ("Four or more years of experience with APIs.", B),
    ("Minimum of five years of hands-on experience.", B),
    ("mind. 3 Jahre Erfahrung mit Python.", B),
    ("Mehrjährige Berufserfahrung im Bereich Data Engineering.", B),
    ("3-5 years of experience in a similar role.", B),
    # not a floor, or a floor inside the limit
    ("Our company was founded 5 years ago.", G),
    ("Werkstudent pay is 16 EUR per hour.", G),  # (fulltime track blocks it as a student role: see below)
    ("1-3 years of experience with Python.", G),
    ("Zwei bis fünf Jahre Berufserfahrung.", G),
    ("Du brauchst bei uns keine zehn Jahre Berufserfahrung.", G),
    ("Initial contract for 2 years with an option to extend.", G),
    ("We have been growing for 8 years in a row.", G),
    ("Up to 3 years of experience.", G),
    ("You have 2+ years of experience with Python.", G),
    ("Our team brings 15 years of experience in AI.", G),
    # soft floors
    ("Ideally 5 years of experience with Kubernetes.", R),
    ("5 years of experience or a PhD in a relevant field.", R),
]

OTHER = [
    ("Strong skills in Python (FastAPI) and/or TypeScript (Node.js).", R, None),
    ("TypeScript is required.", B, None),
    ("Strong TypeScript or Go skills.", R, None),
    ("Permanent employment preferred; freelance collaboration is also possible.", G, None),
    ("This is a freelance project for 6 months.", B, None),
    ("You will report to the Team Lead AI Engineering.", G, None),
    ("We are hiring a Lead ML Engineer to own our platform.", B, None),
    ("3 years of experience with Python.", R, "Senior AI Engineer"),
    ("5 years of experience with Python.", B, "Senior AI Engineer"),
    ("Experience with Python.", B, "Senior AI Engineer"),
    ("3 years of experience with Python.", B, "(Senior) AI Engineer"),  # optional Senior: plain floor
    ("Erfahrung als Werkstudent oder Research Engineer.", G, None),
]

# The gate gets these wrong today. Kept so the gap is visible; each has its reason.
XFAIL = [
    pytest.param("Gute Englisch- und Deutschkenntnisse in Wort und Schrift.", R,
                 marks=pytest.mark.xfail(reason="'in Wort und Schrift' counts as C1, so 'gute' (B2) plus it "
                                                "reads as C1 and blocks; a human reads this as B2", strict=True)),
    pytest.param("You bring several years of experience, ideally 2.", G,
                 marks=pytest.mark.xfail(reason="the vague 'several years' and the number are separate floors; "
                                                "'ideally 2' does not soften the vague one", strict=True)),
]


def _ids(cases):
    return [c[0][:50] for c in cases]


@pytest.mark.parametrize("text,want", GERMAN, ids=_ids(GERMAN))
def test_german(settings, text, want):
    assert gate.check(text, settings).verdict == want, gate.check(text, settings)


@pytest.mark.parametrize("text,want", YEARS, ids=_ids(YEARS))
def test_years(settings, text, want):
    assert gate.check(text, settings, track="student").verdict == want, gate.check(text, settings, track="student")


@pytest.mark.parametrize("text,want,title", OTHER, ids=_ids(OTHER))
def test_other_rules(settings, text, want, title):
    assert gate.check(text, settings, title=title).verdict == want, gate.check(text, settings, title=title)


@pytest.mark.parametrize("text,want", XFAIL)
def test_known_gaps(settings, text, want):
    assert gate.check(text, settings).verdict == want


def test_student_role_blocks_on_fulltime_track_and_passes_on_student(settings):
    text = "Werkstudent position, 16 EUR per hour, 20 hours per week."
    assert gate.check(text, settings, track="fulltime").verdict == B
    assert gate.check(text, settings, track="student").verdict == G


def test_thresholds_come_from_settings(tmp_path):
    from conftest import make_settings
    c1 = make_settings(tmp_path, candidate__german_level="C1", candidate__max_years_experience=5)
    assert gate.check("Sehr gutes Deutsch in Wort und Schrift.", c1).verdict == G
    assert gate.check("3+ years of experience with Python.", c1).verdict == G
    assert gate.check("Deutschkenntnisse auf muttersprachlichem Niveau.", c1).verdict == R


def test_ghost_body_pattern_blocks(tmp_path):
    from conftest import make_settings
    s = make_settings(tmp_path, gate__ghost_body_patterns=[r"example ventures is launching"])
    assert gate.check("Example Ventures is launching new initiatives.", s).verdict == B


def test_candidate_notes_are_ignored(settings):
    text = "Python role.\n--- CANDIDATE-SIDE NOTES ---\nDo not claim fluent German."
    assert gate.check(text, settings).verdict == G


def test_count_of_cases():
    assert len(GERMAN) + len(YEARS) + len(OTHER) >= 30

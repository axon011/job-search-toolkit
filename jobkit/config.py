"""Settings and the data directory.

Every script reads two things from here:

* **Settings** - your personal search setup (German level, years-of-experience limit, search terms,
  company lists, Telegram channel). They live in `config/settings.toml`, which is gitignored. The
  committed `config/settings.example.toml` documents every key. When you have no settings file the
  example is used, so a fresh clone runs.
* **The data directory** - where the ledger, the evaluated-URL log, the JD cache and scan CSVs live.
  One setting for every script: `JOBKIT_DATA_DIR` in the environment, else `data_dir` in the
  settings file, else `./data`. A relative path is resolved against the folder holding `config/`.

Lookup order for the settings file: `--config` / `JOBKIT_CONFIG`, then `config/settings.toml`, then
`config/settings.example.toml` (searched from the current directory upwards), then the built-in
defaults below. The defaults and the example file are kept identical by a test.
"""
from __future__ import annotations

import copy
import os
import sys
import tomllib
from pathlib import Path

# Example market: Germany. Change [search] home_regex / abroad_regex for another country.
HOME_REGEX = (
    r"\b(germany|deutschland|bundesweit|deutschlandweit)\b|(?-i:\bDE\b)"
    r"|\b(berlin|hamburg|m(?:ue|ü|u)nchen|munich|k(?:oe|ö)ln|cologne|frankfurt|stuttgart|d(?:ue|ü)sseldorf"
    r"|leipzig|dresden|hannover|hanover|bremen|n(?:ue|ü)rnberg|nuremberg|heidelberg|karlsruhe|mannheim"
    r"|bonn|essen|dortmund|aachen|freiburg|m(?:ue|ü)nster|kiel|rostock)\b")
ABROAD_REGEX = (
    r"\b(united kingdom|uk|england|london|manchester|ireland|dublin|france|paris|lyon|netherlands|amsterdam"
    r"|rotterdam|belgium|brussels|switzerland|schweiz|z(?:ue|ü|u)rich|geneva|basel|austria|(?:ö|oe)sterreich"
    r"|wien|vienna|poland|warsaw|krak[oó]w|spain|madrid|barcelona|portugal|lisbon|italy|milan|czech|prague"
    r"|denmark|copenhagen|sweden|stockholm|norway|oslo|finland|helsinki|usa|united states|new york"
    r"|san francisco|canada|toronto)\b")

DEFAULTS: dict = {
    "data_dir": "data",
    "candidate": {
        "german_level": "B1",
        "german_stretch": 1,
        "max_years_experience": 2,
        "vague_years": "block",
        "senior_longshot_max_years": 3,
        "held_skills": ["python", "go", "golang", "java", "rust", "kotlin", "scala", "c#", "c++",
                        "strongly typed languages", "typed languages"],
        "tracks": ["fulltime"],
        "available_until": "",
    },
    "gate": {
        "blocked_required_skills": ["typescript", "react", "next.js"],
        "block_freelance": True,
        "lottery_applicants": 200,
        "ghost_body_patterns": [],
    },
    "lists": {
        "ghost_employers": [],
        "agencies": [],
        "rejected_companies": [],
        "applied_companies": [],
    },
    "model_gate": {
        "enabled": False,
        "cheap_model": "claude-haiku-5-5",
        "strong_model": "claude-sonnet-5-5",
    },
    "dedup": {
        "cooldown_days": 90,
        "post_interview_cooldown_days": 180,
        "knockout_latency_days": 3,
        "knockout_cooldown_days": 90,
        "mention_max_age_days": 180,
    },
    "search": {
        "terms": ["AI Engineer", "Machine Learning Engineer", "Python Developer"],
        "location": "Germany",
        "radius_km": 50,
        "sites": ["linkedin", "indeed"],
        "hours": 24,
        "results_per_term": 50,
        "local_regex": "remote|homeoffice|home office|deutschlandweit|bundesweit",
        # Where you can work, and places that mean "somewhere else". Scanners drop a row whose
        # location names an abroad place and no home place. Empty abroad_regex = keep every row.
        "home_regex": HOME_REGEX,
        "abroad_regex": ABROAD_REGEX,
    },
    "filters": {
        "lane_regex": (r"\bai\b|\bki\b|artificial|machine learning|\bml\b|\bllm|\bnlp\b|genai|generative|"
                       r"data scien|data engineer|python|backend|back-end|software engineer|"
                       r"softwareentwickl|developer|entwickler|platform|devops|mlops|cloud|"
                       r"automat|deep learning|computer vision|forward deployed|solutions? engineer"),
        "offlane_regex": (r"pflege|erzieh|lehrer|fahrer|koch|kellner|verkauf|reinig|buchhalt|"
                          r"marketing|vertrieb|\bsales\b|recruit|redakt|social media|grafik|"
                          r"controlling|einkauf|logistik|lager|produktion|montage|\bsap\b|abap"),
        "extra_skip_titles": [],
    },
    "lanes": {
        "since": "2000-01-01",
        "min_n": 30,
        "paused": ["student"],
        "family": [
            {"name": "student", "regex": r"werkstudent|working student|studentische|\bhiwi\b|praktik|"
                                         r"\bintern(?:ship)?\b|masterarbeit|abschlussarbeit|\bthesis\b",
             "off_lane": False},
            {"name": "forward deployed / solutions",
             "regex": r"forward[- ]deploy|\bfde\b|solutions? (?:engineer|architect)|customer engineer",
             "off_lane": False},
            {"name": "data science / research", "regex": r"scientist|\bresearch(?:er)?\b|\banalyst\b",
             "off_lane": True},
            {"name": "ml / mlops", "regex": r"machine learning|\bml\b|mlops|deep learning|computer vision",
             "off_lane": True},
            {"name": "devops / cloud", "regex": r"devops|\bsre\b|site reliability|cloud|platform engineer|"
                                                r"infrastructure",
             "off_lane": True},
            {"name": "backend / software", "regex": r"back[- ]?end|software|python|\bgolang\b|\bapi\b",
             "off_lane": False},
            {"name": "ai engineer", "regex": r"\bai\b|\bki\b|gen ?ai|generative|\bllm|\brag\b|artificial",
             "off_lane": False},
        ],
        "llm_rescue": [r"\bllms?\b|large language models?", r"\brag\b|retrieval[\s-]augmented",
                       r"\bagentic\b|\bai[\s-]agents?\b|multi[\s-]agent", r"\bgenai\b|generative ai",
                       r"langchain|langgraph|llamaindex"],
    },
    "telegram": {
        "channel": "",
        "session_file": "telegram.session",
    },
    "sources": {
        "enabled": ["startupjobs", "hn_hiring"],
        "delay_seconds": 2.0,
        "startupjobs": {"country": "DE", "roles": [], "max_pages": 2},
        "hn_hiring": {"location_regex": r"germany|berlin|munich|m(?:ue|ü)nchen|hamburg|cologne|k(?:oe|ö)ln|"
                                        r"frankfurt|remote[^|]{0,20}\b(?:eu|europe|emea|cet)\b",
                      "max_age_days": 31},
        "berlin_startup_jobs": {"feeds": ["https://berlinstartupjobs.com/engineering/feed/"]},
        "munich_startup": {"pages": ["https://www.munich-startup.de/jobs/stellenangebote"]},
    },
    "variants": {
        "startup": {
            "terms": ["Founding Engineer", "Founding AI Engineer", "AI Engineer Startup", "Early Stage Engineer"],
            "sources": ["jobspy", "startupjobs", "hn_hiring"],
            "employment": "fulltime",
            "max_company_size": 200,
            "skip_titles": [r"\bsenior\b", r"\bsr\b\.?", r"\bstaff\b"],
            "title_regex": "",
            "since_days": 2,
        },
        "student": {
            "terms": ["Working Student Software", "Werkstudent Software", "Working Student AI",
                      "Werkstudent KI", "Internship Machine Learning", "Praktikum Data Science"],
            "sources": ["jobspy", "startupjobs"],
            "employment": "student",
            "max_company_size": 0,
            "skip_titles": [],
            "title_regex": "",
            "since_days": 7,
        },
    },
}

# Tables whose keys you name yourself: a new [variants.<name>] is not a typo.
OPEN_TABLES = ("variants.",)

TRACKS = ("fulltime", "student", "any")
TRACK_ALIASES = {"werkstudent": "student", "full-time": "fulltime"}


class ConfigError(ValueError):
    pass


def _find_up(start: Path, rel: str) -> Path | None:
    for d in (start, *start.parents):
        p = d / rel
        if p.exists():
            return p
    return None


def _merge(base: dict, over: dict, where: str, unknown: list) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if k not in base:
            if not where.startswith(OPEN_TABLES):
                unknown.append(f"{where}{k}")
            out[k] = v
        elif isinstance(base[k], dict) and isinstance(v, dict):
            out[k] = _merge(base[k], v, f"{where}{k}.", unknown)
        else:
            out[k] = v
    return out


class Settings:
    """Merged settings plus the resolved data paths."""

    def __init__(self, data: dict, source: str, root: Path, unknown: list | None = None):
        self.data = data
        self.source = source
        self.root = root
        self.unknown_keys = unknown or []
        tracks = [TRACK_ALIASES.get(t, t) for t in self.candidate["tracks"]]
        bad = [t for t in tracks if t not in TRACKS or t == "any"]
        if bad or not tracks:
            raise ConfigError(f"candidate.tracks must list 'fulltime' and/or 'student', got {tracks!r}")
        self.candidate["tracks"] = tracks

    @property
    def default_track(self) -> str:
        return self.candidate["tracks"][0]

    def __getattr__(self, name):
        try:
            return self.__dict__["data"][name]
        except KeyError:
            raise AttributeError(name) from None

    @property
    def data_dir(self) -> Path:
        raw = os.environ.get("JOBKIT_DATA_DIR") or self.data["data_dir"]
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (self.root / p)

    @property
    def ledger_path(self) -> Path:
        """ledger.sqlite when it exists (see store.py), else ledger.csv."""
        db = self.data_dir / "ledger.sqlite"
        return db if db.exists() else self.data_dir / "ledger.csv"

    @property
    def store_path(self) -> Path:
        """The SQLite file for the ledger and the postings table."""
        return self.data_dir / "ledger.sqlite"

    @property
    def evaluated_log(self) -> Path:
        return self.data_dir / "evaluated_urls.md"

    @property
    def jd_cache(self) -> Path:
        return self.data_dir / "jd-cache"

    @property
    def scans_dir(self) -> Path:
        return self.data_dir / "scans"

    @property
    def outliers_path(self) -> Path:
        own = self.root / "config" / "outliers.toml"
        return own if own.exists() else self.root / "config" / "outliers.example.toml"


def load_dotenv(path: Path) -> None:
    """KEY=VALUE lines from a .env file into os.environ (existing variables win). No quoting rules
    beyond stripping one pair of surrounding quotes; enough for API ids and hashes."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = (x.strip() for x in line.split("=", 1))
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ.setdefault(k, v)


def load(path: str | os.PathLike | None = None, cwd: Path | None = None) -> Settings:
    """Load settings. `path` beats JOBKIT_CONFIG beats config/settings.toml beats the example."""
    cwd = Path(cwd or Path.cwd())
    explicit = path or os.environ.get("JOBKIT_CONFIG")
    if explicit:
        p = Path(explicit)
        if not p.exists():
            raise ConfigError(f"settings file not found: {p}")
    else:
        p = _find_up(cwd, "config/settings.toml") or _find_up(cwd, "config/settings.example.toml")
    if p is None:
        return Settings(copy.deepcopy(DEFAULTS), "built-in defaults", cwd)
    with open(p, "rb") as fh:
        try:
            user = tomllib.load(fh)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{p}: {e}") from e
    unknown: list = []
    data = _merge(DEFAULTS, user, "", unknown)
    root = p.resolve().parent.parent if p.parent.name == "config" else p.resolve().parent
    s = Settings(data, str(p), root, unknown)
    load_dotenv(root / ".env")
    if unknown:
        print(f"[config] unknown key(s) in {p}: {', '.join(unknown)} (typo?)", file=sys.stderr)
    return s


_CACHED: Settings | None = None


def get() -> Settings:
    """Process-wide settings, loaded once. Tests pass Settings explicitly instead."""
    global _CACHED
    if _CACHED is None:
        _CACHED = load()
    return _CACHED


def reset() -> None:
    global _CACHED
    _CACHED = None

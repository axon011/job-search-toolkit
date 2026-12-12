# job-search-toolkit

A command-line tool for one person's job search. It reads job postings from job boards, a
startup job API, the Hacker News hiring thread and a Telegram channel, drops the ones you cannot
get, and tells you which of the rest are worth an application. Every search term, place, source
and threshold is a setting, so it works for your search in your country. The example settings
describe one search (an entry-level AI engineer in Germany) to show what the settings look like.

It does not apply for you, write your CV or rank companies by how much you will like them. It
says no to postings early so you spend your evenings on the few that fit.

## What it does

```
scan (boards, Telegram)  ->  triage  ->  bodyread  ->  GENERATE / REVIEW / BLOCK per posting
                              |            |
                    title + dedup     reads the job description and runs the gate
```

1. `jobkit scan` runs the sources you enabled (or `--variant startup` / `--variant student`),
   filters them and writes one CSV to `data/scans/`, with a per-source summary.
2. `jobkit triage` drops senior titles, off-lane titles, foreign boards, postings you already
   judged and companies inside a cooldown. It writes every URL to `data/evaluated_urls.md`
   before it prints the survivors. A crash halfway through cannot lose a posting.
3. `jobkit bodyread` reads each survivor's description and runs the gate. One verdict line per
   URL goes to the same log. GENERATE and REVIEW lines come first, ordered by your own interview
   rate per role family once the ledger has enough rows.
4. `jobkit audit` checks that every URL in a scan file has a verdict. Exit code 1 means
   something slipped through.

The gate is the part with the most rules. It blocks a posting when the description asks for
more German than you have, more years than you have, a lead seat, a stack you listed as
missing, a freelance contract, a student role on a full-time search, or a company you were
rejected by recently. It reads requirements clause by clause, so "German is a plus" and
"fluent German required" get different answers. `tests/test_gate_known_answers.py` lists 60+
phrasings with the expected verdict, plus two it still gets wrong.

## Quickstart (5 minutes, offline)

Needs Python 3.11 or newer. Nothing below touches the network.

```bash
git clone https://github.com/axon011/job-search-toolkit
cd job-search-toolkit
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e .

jobkit init --example     # copies config/*.example.toml and synthetic data into data/
jobkit healthcheck        # PASS/WARN/FAIL per check; WARN on missing optional extras is fine

jobkit triage --files data/scans/scan_example.csv data/scans/tg_example.txt --label example > data/triage.out
jobkit bodyread --triage-output data/triage.out --scan-csv data/scans/scan_example.csv --offline
jobkit audit data/scans/scan_example.csv data/scans/tg_example.txt
```

With the example data, triage keeps 10 of 15 URLs and bodyread gives 1 GENERATE, 2 REVIEW,
4 BLOCK and 3 FETCH-FAILED. Two Telegram lines and one CSV row carry no description, and
`--offline` forbids a fetch, so those three fail on purpose. The audit then reports 3 unaccounted URLs and exits 1.
That is the audit working.

Scanning needs the network and the `web` extra (`pip install -e ".[web]"`):

```bash
jobkit sources                        # every scanner: on/off, country, what it needs
jobkit scan                           # the sources in [sources] enabled
jobkit scan --variant startup         # full-time roles at small companies
jobkit scan --variant student         # working-student, internship and part-time roles
jobkit scan munich_startup --since 3  # one source by name
```

Each scan ends with a table like this (numbers from a live run on 2026-12-10):

```
source               fetched    new  passed  seconds  error
-------------------  -------  -----  ------  -------  -----
startupjobs                1      1       0     14.6
hn_hiring                 25     25       3      6.2
berlin_startup_jobs        1      1       0      2.8
munich_startup            15     15       1      2.6
total                     42     42       4
dropped: off-lane 15, not-fulltime 12, skip-title 6, senior-title 5
```

`fetched` is what the source returned, `new` the URLs you have not evaluated before, `passed` the
rows that passed the filter. A source that fails shows its error in the last column and the
others still run. Then feed the CSV to `jobkit triage` as above.

A few single commands to try next:

```bash
jobkit gate examples/jds/german_c1.txt     # BLOCK, exit 2
jobkit gate examples/jds/clean.txt         # GENERATE
jobkit dedup "Acme Robotics"               # BLOCK: rejected inside the cooldown
jobkit rank                                # interview rate by role family and channel
```

## Efficiency features

- **Repost flag and true age.** A posting is a repost when employer, title (case, "(m/w/d)" and
  umlauts folded) and city match an earlier one, the earlier one was seen 45 days ago or less, and
  the word 3-gram Jaccard similarity of the two descriptions is 0.8 or more. Reposts chain, so a
  third listing 80 days after the first reports 80 days, not 40. Bodyread adds a REVIEW flag.
  Postings are remembered in `data/ledger.sqlite` (table `postings`). Code: `jobkit/repost.py`.
- **Agency-client matcher.** An agency posting hides the employer. Bodyread reads phrases like
  "Our client, X", "on behalf of X", "Für unseren Kunden X" and "Im Auftrag von X", then runs the
  ledger check on X. Without such a phrase it still warns that the end client is hidden.
  Code: `jobkit/agency.py`.
- **SQLite ledger with a locked write path.** `jobkit ledger import data/ledger.csv` once, then
  `jobkit ledger add|update|export`. Every write runs in `BEGIN IMMEDIATE` (one writer at a time,
  the others wait up to 30 s), so a scheduled scan and a manual edit cannot interleave. The CSV
  stays the default; `ledger.sqlite` is used when it exists. Code: `jobkit/store.py`.
- **Optional model gate.** Off by default. With `[model_gate] enabled = true` and `ANTHROPIC_API_KEY`
  set, a cheap model re-reads GENERATE and REVIEW postings, and a stronger model re-reads when the
  two disagree. It can raise a verdict, never lower one, and a BLOCK needs a quote that occurs in the
  text. The prompt is `prompts/gate_prompt.md`; no key is stored anywhere. Code: `jobkit/model_gate.py`.
- **One name matcher.** `jobkit/companies.py` folds ß and umlauts, strips legal forms and compares
  word by word: "Nordlicht Bahn" is never a typo of "Nordlicht Bank" (a 4-letter word one letter apart is a
  different word), while "Helios Medtech" matches "Helios Medtch" (a typo in a 6+ letter word).

## MCP interface (`jobkit mcp`)

An agent can ask the toolkit instead of reading your files. Four read-only tools run over stdio:
`dedup_check` (have I applied here, with the agency end client), `ledger_query` (counts, filters,
group by outcome, channel or month), `gate_jd` (screen ad text or a named ad file) and
`source_stats` (interview rate per channel). They read the same ledger (CSV or SQLite) and call
the same gate and dedup code as the CLI. There is no write tool. Each call appends the tool name
and a hash of the arguments, never the values, to `data/mcp_audit.jsonl`.

```bash
pip install -e ".[mcp]"
# MCP client config:  {"mcpServers": {"jobkit": {"command": "jobkit", "args": ["mcp"]}}}
```

It is vendored here, not a dependency: the fuller server (HTTP with bearer auth, rate limits,
name redaction, plugin API) lives in a private repo, and a public clone has to work without it.
This one is stdio only, so the client starts it on your machine and there is no port to protect.
Your ledger holds your own employers: it stays in your `data/` folder, which is gitignored.

## Numbers

From `python scripts/bench.py` on the synthetic data in this repo, Windows laptop, Python 3.13
(your times will differ):

| Measure | Result |
|---|---|
| Triage of the 15 example URLs, including the URL log | 29 ms |
| Bodyread of the 12 example rows, offline | 32 ms |
| Gate on the labelled cases in `tests/test_gate_known_answers.py` | 62 of 62 right, plus 2 known gaps: 62 of 64 (96.9%) |
| Tokens to answer "did I apply to Acme Robotics?" by reading `ledger.csv` (48 rows) | about 1,500 |
| Tokens for the same answer from `jobkit dedup "Acme Robotics"` | about 47 |

Tokens are characters / 4, a rule of thumb. The labelled cases were written to cover the phrasings
that broke earlier versions, so 62 of 62 is a regression check, not a measured error rate on real
postings. The model gate is not scored: running it needs a paid key and the tests use a fake client.


### Tokens: MCP vs reading the files

`python scripts/measure_tokens.py` answers ten questions two ways: the agent reads the whole ledger
or ad file, or it calls a tool (the call it writes plus the text it gets back). Every tool answer is
checked against a value computed straight from the CSV. Tokenizer: tiktoken `cl100k_base`, a stand-in
for a Claude tokenizer, so read the ratios.

| Ledger | Read files | MCP calls | Tool schemas (once per session) | Ratio, calls only | Ratio with schemas |
|---|---:|---:|---:|---:|---:|
| 48 rows (1,993 tokens) | 16,095 | 590 | 645 | 27x | 13x |
| 220 rows (8,432 tokens) | 67,607 | 615 | 645 | 110x | 54x |

The file cost grows with the ledger; the tool cost barely moves. The baseline reads the whole file for
every question. An agent that greps or slices the CSV spends less, so the real saving against it is
smaller; that agent is not measured. Quality, latency and the model's own reasoning are not measured.
The 220-row ledger is generated by the script (seeded), not committed.

## Configuration

`config/settings.toml` holds everything personal. `jobkit init` copies it from
`config/settings.example.toml`, which documents every key. The file is gitignored.

| Section | What it controls |
|---|---|
| `[candidate]` | your German level, years of experience, skills you hold, tracks you search |
| `[gate]` | stacks you do not have, freelance blocking, the applicant count that counts as a lottery |
| `[lists]` | companies to never show, agencies, companies you were rejected by or applied to |
| `[dedup]` | cooldown days after a rejection, an interview and an automated knockout |
| `[search]`, `[filters]` | search terms, location, where you can work (`home_regex`, `abroad_regex`), title regexes for your lane |
| `[sources]` | which scanners run by default, the delay between requests, per-source settings |
| `[variants.<name>]` | scan presets: terms, sources, full-time or student, company-size bracket, title skips |
| `[lanes]` | role families for ranking, and families you have paused |
| `[telegram]` | channel name; the API id and hash go in `.env` |

`config/outliers.toml` holds extra regex rules for patterns the gate does not know, such as
"no visa sponsorship". Each rule names its verdict and the reason it prints.

Data goes to `data/` next to `config/`. Set `data_dir` in the settings or `JOBKIT_DATA_DIR` in
the environment to put it elsewhere.

The ledger is a CSV of your applications. Dedup and ranking read it. The columns are in
[docs/LEDGER.md](docs/LEDGER.md), and `examples/ledger.csv` has 48 made-up rows.

## Sources

The core needs only the standard library. Scanners need extras:

```bash
pip install -e ".[web]"       # every scanner below except jobspy and telegram
pip install -e ".[jobspy]"    # LinkedIn, Indeed, Glassdoor, Google via the JobSpy library
pip install -e ".[telegram]"  # one Telegram channel via Telethon; needs your own API id
```

`jobkit sources` prints this list with the on/off state from your settings. Country-specific
sources are off unless you add them to `[sources] enabled` or a variant's `sources`.

| Source | Covers | Needs | How it reads |
|---|---|---|---|
| `startupjobs` | any country (`country` setting) | nothing; API key optional | startup.jobs official MCP server, free tier (last 14 days) |
| `hn_hiring` | any (`location_regex` setting) | nothing | Hacker News "Who is hiring?" thread, HN search API, 2 requests |
| `jobspy` | any (`[search] location`) | `jobspy` extra | LinkedIn, Indeed, Glassdoor, Google search pages via JobSpy |
| `telegram` | any | Telegram login | one channel you joined, via your own API id |
| `arbeitnow` | Germany | nothing | Arbeitnow public job-board API |
| `bundesagentur` | Germany | nothing | Bundesagentur fuer Arbeit Jobsuche API, with full ad text |
| `berlin_startup_jobs` | Germany (Berlin) | nothing | berlinstartupjobs.com category RSS feeds |
| `munich_startup` | Germany (Munich) | nothing | munich-startup.de job list page |

### Variants

`jobkit scan --variant <name>` runs a preset from `[variants.<name>]`. The example settings have two.

- **startup**: startup-shaped search terms ("Founding Engineer") on JobSpy, startup.jobs and HN;
  full-time only; drops rows whose stated company size is above `max_company_size` (unknown
  size is kept, small companies are listed first); drops senior and staff titles.
- **student**: working-student, internship and part-time roles. startup.jobs is asked for
  part-time and internship postings only.

In both, a company you applied to before is flagged in the row's `flag` column, not dropped. A
rejection inside your cooldown, or the same role already applied for, still drops the row.
[docs/LEARNING.md](docs/LEARNING.md) section 11 lists the rules in order.

### Live check (2026-12-10)

Each scanner was run once against the live site with a tiny query, one request at a time.

| Source | Query | Result |
|---|---|---|
| `startupjobs` | keywords "Python Developer", DE, 2 days | answered, 0 rows |
| `startupjobs` | keywords "Engineer", DE, 7 days, 1 page | 50 rows |
| `hn_hiring` | December 2026 thread, example Germany / remote-EU regex | 25 posts matched |
| `berlin_startup_jobs` | engineering feed, 7 days | 1 row (the feed answered a plain request; see below) |
| `munich_startup` | the list page | 15 rows |
| `arbeitnow` | 1 day | 254 rows |
| `bundesagentur` | 1 term, 5 results, with descriptions | 5 rows, all with ad text |
| `jobspy` | not run for this release | LinkedIn and Indeed restrict automated access |
| `telegram` | not run for this release | needs a Telegram login |

A source can stop working any day. The offline tests prove the parsers read the shapes above,
not that the sites still send them. Berlin Startup Jobs, for one, answered some scripts with a
bot-protection page in December 2026; the scanner then reports `blocked` and stops.

### Sources not included and why

These were checked and left out. No code here logs in, reuses browser cookies, or gets around
bot protection.

| Source | Why not |
|---|---|
| StepStone | Its terms of use (section 4.3.4, version of 06.11.2025) forbid scraping. No public job API (`/public-api/` is disallowed in robots.txt). |
| XING | Its terms forbid "mechanisms, software or scripts" on XING websites unless XING authorised them (section 4.2(a) in the terms we could read). |
| Wellfound | Its terms forbid automated harvesting and robots; it also blocks many scripted requests. |
| englishjobsingermany.com | Its terms forbid scraping or bots "without our permission". Ask them if you want a feed. |
| Getro job boards (VC portfolio boards) | The search API host's robots.txt disallows everything (`api.getro.com`). Read the boards in a browser. |
| HiringCafe | No documented public API; the search runs only in a browser session. |
| startup.jobs RSS and pages | The RSS feed and pages sit behind bot protection for scripts; the official MCP server above is the supported route. |

If a site's terms change, re-check them before adding a scanner. `docs/EXERCISES.md` exercise 7
walks through adding one.

## Scraping etiquette

Fetching is slow on purpose. Every request sends a User-Agent that names this project and waits
between requests (`[sources] delay_seconds` for scans, `--delay` for bodyread, default 2 seconds).
HTTP 401, 403, 407 or 429, or a bot-protection page, stops that source instead of retrying. Descriptions are cached in `data/jd-cache/`, so a page is fetched once.

Check each site's terms before you scan it. Your account and IP address are the ones at risk.

- LinkedIn's user agreement forbids scraping. JobSpy does it anyway. Keep volumes small or skip it.
- Indeed and Glassdoor restrict automated access in their terms. Same advice.
- StepStone and XING forbid scripts in their terms. There are no scanners for them here.
- startup.jobs offers a free MCP server and API. Its rules: at most 20 requests a minute, and link
  job titles back to startup.jobs. The scanner waits at least 3 seconds between calls.
- Hacker News: two requests per run to the public search API.
- Berlin Startup Jobs and munich-startup allow these pages in robots.txt. One request per page.
- Arbeitnow offers a free public API for its board. Use it at the rate it documents.
- The Bundesagentur API is public and used by many open-source clients. Its terms still apply.
- Telegram limits how fast a user account can read. Read only channels you joined, with your own API id.

## Limits

- One user, one machine. The ledger can live in SQLite with locked writes, but the URL log
  (`evaluated_urls.md`) is a plain file: two runs appending at once can interleave lines.
- Repost detection only knows postings this install has seen. A repost of an ad you never saw before
  looks new. The agency matcher finds a client only when the text names one in a known phrase.
- The gate is regular expressions. It misses phrasings it has not seen. The xfail tests list
  two it gets wrong today.
- Company matching is by name. "Acme" and "Acme Robotics" match only as partial, which warns
  but never blocks. A company that renames itself will not match.
- The German detection knows English and German postings. Other languages pass through.
- Body-read sees what the page serves to a logged-out visitor. Some boards hide the description
  or the applicant count without a login.
- Live scans are untested in CI. A board that changes its markup or API breaks its scanner.
  The HTML scanners raise when a page has no postings at all, so the scan summary shows an
  error, but a partial change can still lose rows quietly. Triage refuses a file with zero URLs.
- The HN parser guesses the role and the place from the post's first line. Posts that do not use
  the "Company | Role | Place" convention keep the whole line as the title.
- Company size is known only when a source states it (some JobSpy rows). Everything else counts
  as unknown and passes the startup bracket.

## Pairs with resume-tailor-public

This toolkit decides which postings deserve an application.
[resume-tailor-public](https://github.com/axon011/resume-tailor-public) writes the application
and refuses to compile a claim it cannot trace back to your base CV.

For every GENERATE or REVIEW verdict, bodyread prints a `jd file:` line. That file is the
cached description the gate read. Pass it to the tailor as `--jd-file`, so both tools judge
the same text. After you send, add a row to `data/ledger.csv`. The next triage run then
applies the cooldown to that company.

## Development

```bash
pip install -e ".[dev]"
ruff check .
pytest
python scripts/bench.py   # the numbers above
```

The tests use synthetic data only and never touch the network. CI runs both commands on
Python 3.11 and 3.12. [docs/LEARNING.md](docs/LEARNING.md) walks through the code, and
[docs/EXERCISES.md](docs/EXERCISES.md) has small tasks to learn it by changing it.

## Next

- A `triage` tool for the MCP server (today: dedup, query, gate, stats), and an HTTP mode with auth.
- A small dashboard over the ledger and the verdict log. The old one was removed in this rewrite.
- A cloud deploy for the scheduled scan, with the data dir on a mounted volume.

## License

MIT. See [LICENSE](LICENSE).

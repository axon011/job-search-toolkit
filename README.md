# job-search-toolkit

A command-line tool for one person's job search. It reads job postings from a few boards and a
Telegram channel, drops the ones you cannot get, and tells you which of the rest are worth an
application. It was built for AI and software roles in Germany. Every threshold is a setting, so
you can point it at another market.

It does not apply for you, write your CV or rank companies by how much you will like them. It
says no to postings early so you spend your evenings on the few that fit.

## What it does

```
scan (boards, Telegram)  ->  triage  ->  bodyread  ->  GENERATE / REVIEW / BLOCK per posting
                              |            |
                    title + dedup     reads the job description and runs the gate
```

1. `jobkit scan <board>` writes raw postings to a CSV in `data/scans/`.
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

A few single commands to try next:

```bash
jobkit gate examples/jds/german_c1.txt     # BLOCK, exit 2
jobkit gate examples/jds/clean.txt         # GENERATE
jobkit dedup "Acme Robotics"               # BLOCK: rejected inside the cooldown
jobkit rank                                # interview rate by role family and channel
```

## Configuration

`config/settings.toml` holds everything personal. `jobkit init` copies it from
`config/settings.example.toml`, which documents every key. The file is gitignored.

| Section | What it controls |
|---|---|
| `[candidate]` | your German level, years of experience, skills you hold, tracks you search |
| `[gate]` | stacks you do not have, freelance blocking, the applicant count that counts as a lottery |
| `[lists]` | companies to never show, agencies, companies you were rejected by or applied to |
| `[dedup]` | cooldown days after a rejection, an interview and an automated knockout |
| `[search]`, `[filters]` | search terms, location, title regexes for your lane |
| `[lanes]` | role families for ranking, and families you have paused |
| `[telegram]` | channel name; the API id and hash go in `.env` |

`config/outliers.toml` holds extra regex rules for patterns the gate does not know, such as
"no visa sponsorship". Each rule names its verdict and the reason it prints.

Data goes to `data/` next to `config/`. Set `data_dir` in the settings or `JOBKIT_DATA_DIR` in
the environment to put it elsewhere.

The ledger is a CSV of your applications. Dedup and ranking read it. The columns are in
[docs/LEDGER.md](docs/LEDGER.md), and `examples/ledger.csv` has 48 made-up rows.

## Scanners

The core needs only the standard library. Scanners need extras:

```bash
pip install -e ".[web]"       # arbeitnow, bundesagentur, and fetching descriptions in bodyread
pip install -e ".[jobspy]"    # LinkedIn, Indeed, Glassdoor, Google via the JobSpy library
pip install -e ".[telegram]"  # one Telegram channel via Telethon; needs your own API id
```

| Command | Source |
|---|---|
| `jobkit scan arbeitnow` | the public Arbeitnow job board API |
| `jobkit scan bundesagentur` | the Bundesagentur fuer Arbeit job search API |
| `jobkit scan jobspy` | JobSpy, run in a subprocess |
| `jobkit scan telegram` | one channel you are a member of |

The offline tests cover how each scanner parses a saved response. None of them was run
against the live site for this release.

## Scraping etiquette

Fetching is slow on purpose. `jobkit.fetch` sends a User-Agent that names this project, waits
between requests (`--delay`, default 2 seconds) and stops the whole run on HTTP 401, 403, 407 or
429 instead of retrying. Descriptions are cached in `data/jd-cache/`, so a page is fetched once.

Check each site's terms before you scan it. Your account and IP address are the ones at risk.

- LinkedIn's user agreement forbids scraping. JobSpy does it anyway. Keep volumes small or skip it.
- Indeed and Glassdoor restrict automated access in their terms. Same advice.
- StepStone and XING have no public job API and forbid scraping. There are no scanners for them here.
- Arbeitnow offers a free public API for its board. Use it at the rate it documents.
- The Bundesagentur API is public and used by many open-source clients. Its terms still apply.
- Telegram limits how fast a user account can read. Read only channels you joined, with your own API id.

## Limits

- One user, one machine, files on disk. There is no database, no server and no locking. Two
  runs writing the same log at once can interleave lines.
- The gate is regular expressions. It misses phrasings it has not seen. The xfail tests list
  two it gets wrong today.
- Company matching is by name. "Acme" and "Acme Robotics" match only as partial, which warns
  but never blocks. A company that renames itself will not match.
- The German detection knows English and German postings. Other languages pass through.
- Body-read sees what the page serves to a logged-out visitor. Some boards hide the description
  or the applicant count without a login.
- Live scans are untested in CI. A board that changes its markup or API breaks its scanner
  silently until you notice an empty CSV. Triage refuses a file with zero URLs for this reason.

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
```

The tests use synthetic data only and never touch the network. CI runs both commands on
Python 3.11 and 3.12. [docs/LEARNING.md](docs/LEARNING.md) walks through the code, and
[docs/EXERCISES.md](docs/EXERCISES.md) has small tasks to learn it by changing it.

## Next

- An MCP server, so an agent can call `gate`, `dedup` and `triage` as tools.
- The ledger in SQLite instead of a CSV, with the same columns.
- A small dashboard over the ledger and the verdict log. The old one was removed in this rewrite.
- A cloud deploy for the scheduled scan, with the data dir on a mounted volume.

## License

MIT. See [LICENSE](LICENSE).

# Exercises

Small changes for learning the code by changing it. Each one names the files to read, what to
build and how to know you are done. Run `pytest` and `ruff check .` after each.

They go roughly from easy to hard. None needs the network.

## 1. A new seniority word

Titles that open with "Distinguished" should be dropped like "Principal".

- Read `jobkit/filters.py`, `HARD_SENIOR`.
- Add a row to `TITLES` in `tests/test_companies_filters.py` first and watch it fail.
- Done when "Distinguished Engineer, AI" drops and "AI Engineer, distinguished team" does not.

## 2. A new outlier rule

Some postings say "security clearance required". Add a REVIEW rule for it.

- Read `config/outliers.example.toml` and `jobkit/outliers.py`.
- Add the rule to the example file. Do not touch Python.
- Done when `jobkit gate` on a file with that sentence prints REVIEW and names your rule's reason.

## 3. A per-company cooldown override

You want 30 days for one company that reposts the same role every month.

- Read `jobkit/dedup.py`, `cooldown()`, and the `[dedup]` section in `jobkit/config.py`.
- Add a `[dedup] overrides` table mapping a company name to days. Match names with
  `companies.same_company(...) == "exact"`. Update `DEFAULTS` and the example TOML together.
- Done when a test with a 40-day-old rejection at that company returns WARN while another
  company with the same dates returns BLOCK.

## 4. "A decade of experience"

`experience.floors("a decade of experience")` returns nothing today, so the posting passes the
years rule. It should be a 10-year floor.

- Read `jobkit/experience.py`, `NUM_WORDS`, `_RANGE` and `_SINGLE`.
- Write a test in `tests/test_gate_known_answers.py` under `YEARS` before you change anything.
  Add "über ein Jahrzehnt Erfahrung" too.
- Done when both block and no other gate case changes its verdict.

## 5. Fix a known gap

`test_known_gaps` has two `xfail` cases. Pick one.

- "Gute Englisch- und Deutschkenntnisse" reads as C1 German. "Gute" is closer to B2.
- "several years, ideally 2" should not count as a vague floor when a number follows.
- Done when you remove the `xfail` mark and the whole suite still passes. If the fix breaks
  another case, that is the lesson. Decide which phrasing matters more and write down why.

## 6. A JSON verdict output

Other tools may want verdicts as data.

- Read `jobkit/bodyread.py`, `run()` and `fmt_line()`, and `cmd_bodyread` in `jobkit/cli.py`.
- Add a `--json PATH` option that writes the result dicts. Keep the log line format unchanged,
  because `evallog.parse_verdict_line` and `jobkit audit` depend on it.
- Done when a test runs `read_one` on two synthetic bodies and loads the JSON back.

## 7. A scanner for a new board

Pick a board with a public API and terms that allow it.

- Read `jobkit/scanners/arbeitnow.py`. Copy its shape: a pure `to_row`, a pure `filter_jobs`,
  a `run()` that does the network part through `fetch.polite_get`.
- Save one real response as a test fixture, after replacing company names and anything else
  that identifies a person.
- Done when the offline test passes and `jobkit scan <name> --since 1` writes a CSV that
  `jobkit triage` accepts.

## 8. The ledger in SQLite

The README lists this under "Next".

- Read `jobkit/ledger.py`. Every caller uses `ledger.read()` and the `Record` fields.
- Add `ledger.read_sqlite(path)` returning the same `Record` list, and a `jobkit ledger import`
  command that loads the CSV into a table with the same columns.
- Done when `tests/test_dedup_ledger.py` passes with records read from SQLite. Parametrize the
  `dedup` fixture over both readers.

## 9. An MCP server

Also on the "Next" list.

- Read `jobkit/gate.py` and `jobkit/dedup.py`. Both return plain `(hard, soft)` data.
- Expose `gate` and `dedup` as two tools on a small MCP server in a new `jobkit/mcp.py`, behind
  an optional `mcp` extra so the core stays standard-library only.
- Done when a test calls the tool functions directly, without the transport, and gets the same
  verdicts as the CLI.

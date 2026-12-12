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

## 7. A scanner for a new source

Pick a board with an official API, an RSS feed, or public pages that its robots.txt and terms
allow. Read the terms first; if they forbid scripts, stop there (see the README's "Sources not
included and why").

- Read `jobkit/scanners/munich_startup.py` and `docs/LEARNING.md` section 9.
- Write a module with `INFO` and `collect(ctx)`, a pure parser, and `http_get` for the network.
  Add it to `REGISTRY` in `jobkit/scanners/__init__.py` and, if it has settings, a table under
  `[sources]` in both `config.DEFAULTS` and `config/settings.example.toml`.
- Make a fixture in `tests/fixtures/sources/` in the shape of one real answer, with invented
  companies and texts. Write the parser test first.
- Done when `jobkit sources` lists it, the offline test passes, and one live
  `jobkit scan <name> --since 1` prints a summary row without an error.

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

## 10. A remote-only variant

You want a third preset: full-time roles that say remote, from any source.

- Read `jobkit/variants.py` and the `[variants.*]` tables in `config/settings.example.toml`.
- Add `[variants.remote]` to your own `config/settings.toml`. No Python change is needed for the
  table itself: variant tables are open, so a new name is not reported as a typo.
- Then add one rule in code: a variant key `require_location` (a regex) that drops a row whose
  location does not match, with the reason `not-remote`. Add the key to `VARIANT_DEFAULTS`.
- Done when a parametrized case in `tests/test_scan_variants.py` keeps "Berlin (remote)" and
  drops "Berlin", and `jobkit scan --variant remote` runs.

## 11. Say how long a rate limit lasts

startup.jobs answers HTTP 429 with a `Retry-After` header when you go too fast. Today the scan
summary says only "blocked: HTTP 429".

- Read `common.check_response` and `SourceBlocked` in `jobkit/fetch.py`.
- Put the `Retry-After` value into the message when the header is there, so the summary reads
  "blocked: HTTP 429 from api.startup.jobs, retry after 60 s (stopped, not retried)".
- Do not add a retry. The point is to tell you when to run again, not to wait inside the scan.
- Done when a test with a fake 429 response that carries the header sees the seconds in
  `SourceReport.error`.

## 12. Repost by location, not just city

The repost rule treats a blank city as a match. Boards also write "Berlin, Germany" or "Remote".

- Read `repost.norm_city` and `repost.observe`.
- Make "Remote" and "Hybrid" count as blank, so a remote repost is not missed because one listing said
  "Remote" and the next said "Berlin".
- Done when a test in `tests/test_efficiency.py` observes the same ad as "Remote", then as "Berlin"
  10 days later, and expects a repost; and "Berlin" then "Hamburg" still is not one.

## 13. A client phrase in another language

`agency.find_client` knows English and German phrases.

- Add one more phrase (French "pour notre client", or one from your own country).
- Done when a parametrized case in `test_find_client` passes and "Our client is a leading provider"
  still returns an empty string.

## 14. A second typo rule

"Medtch" is one letter missing. "Medtceh" is two letters swapped, which `_edit1` rejects.

- Read `companies._edit1`. Allow one adjacent swap too.
- Keep "Bahn" and "Bank" apart: the 6-letter minimum must still apply.
- Done when "Helios Medtceh" matches "Helios Medtech" as fuzzy and "Nordlicht Bahn" vs "Nordlicht Bank"
  still returns None.

## 15. A budget for the model gate

`model_gate.second_opinion` returns the number of calls.

- Add `[model_gate] max_calls_per_run` and stop asking once a run has used it; later postings keep
  their regex verdict.
- Done when a test with a fake client and a budget of 3 sees exactly 3 calls across 5 postings.

## 16. A triage tool

The MCP server has no way to ask "which of these URLs are worth reading?".

- Read `triage.py` and `mcp_tools.Tools`. Add `triage_urls(urls: list[str])` that returns, per URL,
  the dedup status for its company and title, without writing the URL log.
- Keep it read-only and cap the list at 50 URLs.
- Done when a test in `tests/test_mcp.py` passes three URLs (one already applied, one new, one
  malformed) and the server test lists five tools.

## 17. Measure your own question

- Add an eleventh question to `scripts/measure_tokens.py` that a grep-first agent would also ask
  ("which companies did I apply to twice?"). Add a `ledger_query` option or a new tool for it.
- Done when the script prints the question with `answer ok = yes` and the ratio table still adds up.


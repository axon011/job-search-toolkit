# Reading the code

This is a guided path through `jobkit`, in the order the data flows. It takes about an hour.
Run the quickstart in the README first, so you have a `data/` folder to look at while you read.

## 1. Settings: `jobkit/config.py`

Every other module gets a `Settings` object and reads its numbers from it. Nothing personal is
hard-coded anywhere else.

- `DEFAULTS` is the full settings tree. `config/settings.example.toml` must equal it, and
  `tests/test_support.py` checks that, so the documented file and the code cannot drift.
- `load()` looks for `--config`, then `JOBKIT_CONFIG`, then `config/settings.toml`, then the
  example. It merges your file over the defaults and reports unknown keys, which are usually typos.
- `Settings.data_dir` resolves `JOBKIT_DATA_DIR`, then `data_dir`, relative to the folder that
  holds `config/`. All paths in the toolkit come from the properties below it.

Try it: `python -c "from jobkit import config; print(config.load().data_dir)"`.

## 2. Names and URLs: `companies.py`, `urls.py`

Two small modules that everything else trusts.

- `companies.normalize` turns a company name into a comparison key. `same_company` compares two
  names and answers `exact`, `partial` or `None`. Only `exact` may block anything. Read the
  module docstring for why "Contoso" and "Contoso Energy" are kept apart.
- `urls.jobid` turns a posting URL into a stable id, `li4012345678` for LinkedIn or a slug for
  other sites. The evaluated log, the JD cache and dedup all key on it.

## 3. Titles: `filters.py`

`TitleFilter.check(title)` returns a `TitleVerdict` with `drop` reasons and softer `flags`.
The interesting part is seniority. "Senior" alone is kept, because some postings say Senior
and ask for two years. "(Senior)" and "Junior/Senior" are optional and also kept. "Head of",
"Principal" and "Lead ... / Senior ..." are dropped. The test table in
`tests/test_companies_filters.py` shows each case.

## 4. The ledger and dedup: `ledger.py`, `dedup.py`

`ledger.read` turns the CSV into `Record` objects. `Record.status` folds the many outcome words
into a handful of states. `docs/LEDGER.md` has the table.

`Dedup.check(company)` returns `(hard, soft)`, two lists of `(reason, evidence)`. Hard means
block. The gate uses the same shape, so the two can be merged. Read `cooldown()` to see the
three bands: a normal rejection, an automated knockout that came back within days, and a
rejection after an interview.

## 5. Triage: `triage.py`

`triage()` is pure. It takes rows and returns `(kept, dropped)` without touching a file. `run()`
does the I/O in a fixed order. It refuses input files that produced zero URLs, writes the URL
index to the log, and only then prints survivors. That order is the point of the module. If the
print is lost, the log still knows the URLs were seen, and `jobkit audit` can find any that never
got a verdict.

## 6. The gate: `language.py`, `experience.py`, `gate.py`

This is the hardest part, and the place where most of the tests live.

- `language.clauses` splits a description into clauses. `assess_clause` finds a German mention
  and the cue words around it, such as "fluent", "C1" or "a plus", and decides which mention
  each cue belongs to. "Fluent English and basic German" must not read as fluent German. That
  is what the bracket binding and the nearest-mention rule are for.
- `experience.floors` finds years requirements: ranges take the low end, months become years,
  and "several years" counts as a vague floor. Each floor carries a `kind`, and excuses such as
  "contract duration: 2 years" or "we have 10 years of history" are thrown out.
- `gate.check` runs the rules in order and returns a `GateResult`. Each rule appends to `hard`
  or `soft` with the text that triggered it, so a verdict always shows its evidence.

Read `tests/test_gate_known_answers.py` next to `gate.py`. Each case is a short phrasing and
the verdict it should get. The two `xfail` cases are known gaps.

## 7. Body-read: `bodyread.py`, `fetch.py`, `outliers.py`

`read_one` gets the text from the cache, from the scan row or from the network, runs the gate,
adds the checks that need the URL (already applied, applicant count, track), then applies the
outlier patterns from `config/outliers.toml`. The stricter of the gate and outlier verdicts wins.

`fetch.polite_get` is the only function that talks to job sites. It stops the run on 401, 403,
407 or 429 instead of retrying. `read_one` takes a `fetcher` argument, so tests can hand it a
fake one.

## 8. Ranking and audit: `lane_rank.py`, `audit.py`

`lane_rank` groups ledger rows by role family and channel, computes the share that reached an
interview, and sorts GENERATE and REVIEW picks by those rates. Under `min_n` rows a family is
ranked at the overall rate, because three applications prove nothing.

`audit` sorts every URL in a set of scan files into buckets. Anything in `UNPROCESSED` never got
a verdict.

## 9. How a scanner is built: `jobkit/scanners/`

Every source is one module with two public names:

```python
INFO = SourceInfo("munich_startup", "munich-startup.de job board", region="DE (Munich)",
                  terms_note="robots.txt allows /jobs")

def collect(ctx: ScanContext) -> list[dict]:
    ...
```

`INFO` is what `jobkit sources` prints: the name, what the source needs (nothing, an optional
API key, a Telegram login), which country it covers and which pip extra installs its imports.
`collect` returns rows in the one shape every scanner shares (`common.FIELDS`):
`url, title, company, location, description, refnr, posted, term, source, employment,
company_size, flag`. It does no title or company filtering. That happens later, in one place,
for every source alike.

Open `jobkit/scanners/munich_startup.py` and read it top to bottom. It is the smallest one and
has the three parts every scanner has:

1. **A pure parser.** `parse_cards(html)` turns one page into rows. It never touches the
   network, so `tests/test_sources.py` drives it with a synthetic page from
   `tests/fixtures/sources/`. It raises when the page has no cards at all. A changed layout
   then shows up as an error in the scan summary instead of a quiet day with zero rows.
2. **Normalising.** The board's own labels ("Vollzeit", "Werkstudent", "Praktikum") go through
   `common.employment_of`, which maps them to one word from `EMPLOYMENT`. The variant filter
   reads that word, so it never needs to know any board's vocabulary.
3. **A thin `collect`.** It reads its settings with `ctx.source_cfg(name)`, fetches with
   `common.http_get(ctx, url)` and hands the text to the parser. `http_get` sends the project's
   User-Agent, waits `[sources] delay_seconds`, and calls `check_response`, which raises
   `SourceBlocked` on HTTP 401/403/407/429 or a bot-protection page. Nothing catches that inside
   the scanner. The scan stops that source and reports it.

Tests never hit the network: `ScanContext` has `get` and `post` slots, and the tests put a
function there that returns a fixture. Compare `startupjobs.py` (JSON-RPC to an MCP server,
paging with a cursor), `hn_hiring.py` (two requests for a whole month) and
`berlin_startup_jobs.py` (RSS with the standard library's XML parser) to see the same three
parts in other shapes.

`jobkit/scanners/__init__.py` holds `REGISTRY`, the one list of source names. Modules are
imported only when a scan uses them, so a missing optional package breaks only its own source.

## 10. The scan run: `jobkit/scan.py`

`run_sources` loops over the chosen sources. Each one runs inside its own `try`. A source that
raises gets its error recorded and the loop moves on: a network failure in one board never
costs you the rows from the others. For each row it then asks two questions in order:

- **Is it new?** The job id (`urls.jobid`) is not in your evaluated log and no earlier source
  returned it in this run.
- **Does it pass?** Without a variant, `common.keep_row` (ghost employers, abroad, the title
  filter). With a variant, `variants.decide`.

The four counters per source are a funnel: fetched, then new, then passed. A source with many
fetched and few new is repeating itself; many new and few passed means its search terms are too
broad for your filter. The `dropped:` line under the table counts the reasons.

## 11. How the startup filter decides: `jobkit/variants.py`

A variant is a settings table, `[variants.startup]` or `[variants.student]` or one you add.
`Variant.from_settings` checks it (employment mode, regexes compile) so a typo fails at the start
and not in the middle of a scan. `decide(row, variant, settings, dedup)` applies the rules in
this order and stops at the first that fires:

| # | Rule | Drop reason |
|---|---|---|
| 1 | company on your ghost list | `ghost-employer` |
| 2 | location names an abroad place and no home place | `abroad` |
| 3 | employment does not fit: full-time drops student, intern, part-time, contract and freelance rows and student titles; student keeps only those | `not-fulltime` / `not-student` |
| 4 | lead, principal, head of ... (always), or one of the variant's `skip_titles` | `senior-title` / `skip-title` |
| 5 | title outside the lane (`title_regex`, else `[filters] lane_regex`) | `off-lane` |
| 6 | stated company size above `max_company_size` | `company-too-big` |
| 7 | dedup says drop: rejected there inside the cooldown, or the same role already applied | the dedup note |

Two choices are worth noticing.

- **Unknown size is kept.** `size_upper("11-50")` is 50 and `size_upper("10,000+")` is 10000,
  but most sources state no size at all. Dropping unknown sizes would drop almost everything, so
  the bracket only removes companies that say they are big. `order()` then lists the rows with a
  known small size first.
- **An earlier application flags, it does not drop.** `Dedup.posting_status` returns `flag` for
  an open application or an old rejection at the company. The row is kept and its `flag` column
  says what happened, because a company you applied to a year ago for another role may be the
  right one now. Only rule 7's hard cases drop.

The tests for each rule are in `tests/test_scan_variants.py`, one parametrized row per rule.

## 12. Reposts, agencies, SQLite and the model gate: `repost.py`, `agency.py`, `store.py`, `model_gate.py`

Read `tests/test_efficiency.py` first; each test states one rule.

1. **Repost** (`repost.observe`). One function does the whole rule: look up earlier postings of
   the same normalised company, compare title, city, gap (45 days) and word 3-gram Jaccard (0.8),
   then store this posting with the chain's first date (`root_seen`). The chain is why a third
   listing reports 80 days. Note it compares against the previous *sighting*, not the root, so a
   steady re-list every 40 days never breaks the chain.
2. **Agency client** (`agency.find_client`). Four phrase patterns, English and German, each followed
   by a capitalised name. `bodyread.read_one` runs `dedup._check_one(client)` on the result, so the
   real employer gets the cooldown rules.
3. **Store** (`store.Store.write`). The one write path: `BEGIN IMMEDIATE`, then commit or roll back.
   `test_concurrent_writers_lose_no_rows` starts six threads that insert 25 rows each and expects 150
   distinct ids. `ledger.read` hands `.sqlite` paths to the store, so nothing else changed.
4. **Model gate** (`model_gate.second_opinion`). Read the docstring for the four rules. The model
   call is the injected function `complete`, so every test runs offline with a fake.
5. **Fuzzy names** (`companies._fuzzy_words`). Same word count, each word equal or one typo apart,
   but only words of 6+ letters may differ. That one length rule is what keeps "Bahn" and "Bank" apart.

## 13. The MCP interface: `mcp_tools.py`, `mcp_server.py`

Two files on purpose. `mcp_tools.Tools` holds the logic and imports nothing from the MCP library, so
`tests/test_mcp.py` can call it directly. `mcp_server.build` only registers four functions with
FastMCP and forwards to `Tools.call`.

1. `Tools.call` is the one guard: run the tool, write an audit line (tool name and an argument hash),
   turn a `ToolError` into `{"error": ...}` and any other exception into "internal error", so a client
   never sees a path or a traceback.
2. `gate_jd(ad=...)` resolves the name inside the ads directory and refuses anything that resolves
   outside it (`../`, absolute paths). The test tries five escapes.
3. There is no write tool, and a test asserts the class has no method with add, update or write in it.
4. `test_server_lists_exactly_the_four_read_tools_and_answers` talks to the server through a real
   in-memory MCP client session, so a schema or registration mistake fails the suite.
5. Read `scripts/measure_tokens.py` for how the savings are counted and why every answer is
   cross-checked against the CSV: a cheap wrong answer must fail.

## Where to go next

`docs/EXERCISES.md` has small changes that touch each of these layers.

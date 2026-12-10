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

## 9. Scanners: `jobkit/scanners/`

Each scanner has a pure function that turns one API row into a CSV row, and a thin `run()` that
does the network part. Tests cover the pure part with saved payloads. `common.keep_row` applies
the shared title filter, so every board drops the same titles.

## Where to go next

`docs/EXERCISES.md` has small changes that touch each of these layers.

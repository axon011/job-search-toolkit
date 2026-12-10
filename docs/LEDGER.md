# The ledger

`data/ledger.csv` has one row per application you sent or prepared. Dedup, triage, body-read and
`jobkit rank` all read it. Nothing in the toolkit writes to it. You add rows by hand or from
your own scripts.

The file needs a header row. Lines starting with `#` are comments. Extra columns are ignored, so
you can keep your own notes next to these.

```
id,date_applied,company,role,track,channel,outcome,stage,notes,rejected_date,url
```

| Column | Required | Format | Used for |
|---|---|---|---|
| `id` | yes | any unique string | printed in verdicts as `#id` so you can find the row |
| `date_applied` | yes | `YYYY-MM-DD` | cooldown start when there is no `rejected_date`; `[lanes] since` filter |
| `company` | yes | free text | dedup key; see "Company names" below |
| `role` | yes | the posting title | same-role check, and the role family for ranking |
| `track` | no | `fulltime` or `student` | which search the row belongs to |
| `channel` | no | free text, e.g. `board-linkedin`, `company-site`, `referral` | interview rate by channel |
| `outcome` | yes | see the table below | dedup status |
| `stage` | no | `generated`, `applied`, `assessment`, `interview-r1`, `interview-r2`, `offer` | how far it got |
| `notes` | no | free text | ignored by the code |
| `rejected_date` | no | `YYYY-MM-DD` | cooldown start; also detects automated knockouts |
| `url` | no | the posting URL | blocks the exact same posting forever |

## Outcomes

| `outcome` values | Dedup status | What dedup does |
|---|---|---|
| `applied`, `pending`, `assessment`, `interview`, `offer`, `hired`, `on-hold` | applied | warns; blocks the same role at the same company |
| `rejected` | rejected | blocks inside the cooldown, warns after it |
| `rejected` with `stage` containing `interview` | interviewed | longer cooldown |
| `ghosted`, `stale` | ghosted | warns |
| `discarded`, `withdrawn`, `closed` | discarded | warns |
| `generated`, `generated-unsent` | drafted | warns; not counted as sent for ranking |

Any other value counts as `other` and only warns. `jobkit healthcheck` fails on it, so a typo
like `rejectd` gets noticed.

## Cooldowns

The cooldown starts at `rejected_date`, or at `date_applied` when that is empty. Lengths come
from `[dedup]` in the settings:

- `cooldown_days` (90) after a normal rejection.
- `knockout_cooldown_days` (90) when the rejection came within `knockout_latency_days` (3) of
  applying. That is almost always an automated screen, so you may want it shorter.
- `post_interview_cooldown_days` (180) after a rejection that followed an interview.

## Company names

Names are compared after `jobkit.companies.normalize`, which drops the legal form, brackets,
markup and words like "Deutschland". `Acme Robotics GmbH & Co. KG` and `ACME Robotics` are the
same company.

- Put an alias in brackets: `Example AG (via Sample Recruiting)`. Both names then match.
- Text after ` - ` is a note: `Acme Robotics - platform team` matches `Acme Robotics`.
- A partial match, such as `Acme` against `Acme Robotics`, warns but never blocks.

## Bad rows

`jobkit healthcheck` reads the ledger in strict mode. It fails on a bad `date_applied` or an
unknown `outcome` and names the row. The other commands keep going. A rejection with an unreadable
date counts as inside the cooldown and blocks, because the safe guess is "recent". Rows with an empty `company`
are skipped.

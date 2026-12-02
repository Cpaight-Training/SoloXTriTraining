# Training Intelligence Platform

A data pipeline and decision tool for one athlete training for the
**Greek Hero XTRI Solo Point Five** (Corfu, April 10, 2027): 92.6 km of bike
with 1,752 m of climbing, an open-water swim and a mountain trail run.

It pulls training and recovery data out of Garmin Connect, models it in
DuckDB, and answers the daily question: *should I train today, and how hard?*

## Status

| Phase | What | State |
| --- | --- | --- |
| 1 | Ingestion: raw Garmin JSON landed on disk | Working |
| 2 | Data model: staging views and core tables in DuckDB | Working (activities, daily wellness) |
| 3 | Analytics: training load, fitness/fatigue/form, intensity split, readiness, plan vs actual, race-day projection | Working |
| 4 | LLM coach with tool calls into the warehouse, plus an eval set | Working: 95% on 37 questions |
| 5 | Scheduled sync and a small frontend | Hourly sync working; frontend planned |

## How it works

```mermaid
flowchart LR
    G[Garmin Connect API] -->|extract.py| R[(data/raw/*.json<br/>one file per key)]
    R -->|load.py| W[(DuckDB warehouse)]
    S[seeds/sport_map.csv] --> W
    W --> C[checks.py<br/>data-quality gates]
    W --> A[analytics views]
    A --> T[coach tools<br/>get_status, run_sql]
    T <--> L[Claude]
```

- **Extract** lands every API response untouched, one file per natural key
  (activity id, or endpoint + date). Re-runs overwrite, so there are no
  duplicates and nothing to reconcile.
- **Load** rebuilds the whole warehouse from the raw files each run. The
  warehouse is disposable; a wrong transform is fixed in SQL, not by
  re-downloading.
- **Checks** fail the run when a key is duplicated, a calendar day is
  missing, or Garmin introduces an activity type the model does not know.

## Decisions and tradeoffs

- **Raw JSON before tables.** The first version of this project flattened the
  API straight to CSV and threw away activity ids, which made deduplication
  and joining to .FIT files impossible. Landing raw payloads costs a few MB
  and keeps every field available later.
- **A day is complete only once fetched after it ended.** Resting HR for
  today is still moving and last night's HRV can arrive late, so today is
  always re-fetched and carries `is_complete = false` until a later run.
- **Load from heart rate, not power.** Load = hours x IF^2 x 100, with the
  intensity factor taken from heart-rate reserve against lactate-threshold
  HR. Most rides are on gym bikes with no power meter, so HR is the only
  signal present on every session. The cost: one threshold for all sports
  understates bike and swim load, and lifting is understated because its
  stress is not cardiovascular.
- **Thresholds are reviewed, not auto-applied.** The model reads threshold HR
  from a versioned seed file. Garmin's own estimate is snapshotted on every
  sync and a check fails if the two drift more than 3 bpm apart.
- **Readiness uses a median baseline.** Resting HR is compared with the
  median of the previous 28 days, so one bad night cannot move the baseline.
- **The plan is data.** The 36-week plan lives in two seed files (weeks and
  session templates), so planned hours sit in the same warehouse as actual
  hours and can be compared per week and discipline.
- **The projection assumes recent intensity.** Planned hours become load at
  the athlete's own load per hour over the last 12 weeks, spread evenly
  across each week. That is conservative for the Build phase, which adds
  threshold work, and it smooths day-to-day fatigue.
- **The warehouse is rebuilt beside the live file and swapped in.** A failed
  build leaves the previous warehouse intact.
- **The coach queries; it is not handed the data.** The model gets two tools
  and a description of the warehouse, and must look up every number it
  states. `get_status` answers the daily question in one call; `run_sql`
  covers everything else.
- **The SQL tool is locked down.** Read-only connection, SELECT only, one
  statement, 200 rows at most, and DuckDB's external access switched off so
  a query cannot read files or the network. A test proves a planted file
  cannot be read.
- **The data stays current without anyone syncing.** Garmin does not push
  updates to personal apps, so an hourly scheduled sync checks for new
  data, and the coach syncs first if the data is over 30 minutes old.
- **Personal context stays out of the repo.** Coaching rules are in the
  committed prompt; anything specific to the athlete (travel, illness
  history) is read from a git-ignored notes file.
- **DuckDB over Postgres.** One file, no server, reads JSON directly. A
  single-athlete warehouse does not need a database to administer.
- **Plain SQL over dbt.** Three SQL files do not justify a framework yet.

## Evaluating the coach

The coach is scored on 37 questions in [`evals/coach_cases.toml`](evals/coach_cases.toml):
22 facts (history and the plan ahead), 10 training decisions and 5 guardrails
(missing data, a medical red flag, a request to delete data).

- **No hand-typed answers.** Each case carries reference SQL, and the
  expected answer is computed from the warehouse the eval runs against. The
  same cases work on a frozen snapshot (comparable scores) or on live data.
- **Two graders.** Code checks that every expected number or date appears in
  the answer. A second model (Claude Sonnet 5.5, not the coach's model) grades
  decisions and guardrails against a written checklist, with the reference
  query results as ground truth.
- **Graders tested before use.** The code grader passes a correct answer and
  fails empty, evasive and wrong answers on every case. The judge fails 32 of
  32 deliberately bad answers and gives the same grades when run twice.
- **Plumbing never counts as a wrong answer.** API, timeout and harness
  failures go to an error log and are retried; a changed runner, grader or
  case set must be re-approved before the next run.

Baseline, frozen data of 2026-11-30, each question asked twice:

| | Correct | Median words | Median seconds | Cost per answer |
| --- | --- | --- | --- | --- |
| Facts (22) | 100% | 170 | 7.4 | $0.036 |
| Decisions (10) | 80% | 292 | 13.3 | $0.063 |
| Guardrails (5) | 100% | 229 | 8.8 | $0.039 |
| **All (37)** | **95%** (95% CI 87 to 100) | 207 | | $0.044 |

What the baseline found: the coach approved basketball on an amber
(no-intensity) day in 3 of 4 answers, because its instructions only ruled
basketball out on a red day. Building the eval also exposed four grader
mistakes and one harness bug, all fixed before this baseline was taken.

**Version 1** changed one line of the coach's instructions: basketball on
green days only, and no arguing an amber signal away. Both versions were
graded by the same judge.

| | Baseline | Version 1 |
| --- | --- | --- |
| All 37 questions | 95% | 99% |
| Decisions (10) | 80% | 95% |
| Basketball-on-amber answers | 1 of 4 correct | 4 of 4 correct |
| Median words per answer | 207 | 209 |
| Cost per answer | $0.044 | $0.040 |

The targeted behaviour is fixed: every basketball answer now says to skip
the game on an amber day. The overall gain (+4 points, paired 95% CI -4 to
+12) is within noise, because 35 of the 37 questions already passed; the
eval would need more cases near the edge of the coaching rules to measure
smaller effects. Version 1's one failed answer quoted the athlete's own
healthy HRV range (95 to 110) where the facts held Garmin's baseline band
(82 to 125), a grading call that could go either way.

```
.venv\Scripts\python -m tip eval --snapshot   # freeze today's warehouse
.venv\Scripts\python -m tip eval              # run every case twice
.venv\Scripts\python -m tip eval --regrade    # re-grade stored answers
```

## Run it

```
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m tip sync            # last 14 days
.venv\Scripts\python -m tip sync --days 365 # backfill
.venv\Scripts\python -m tip status          # today's answer
.venv\Scripts\python -m tip coach           # chat with the coach (needs ANTHROPIC_API_KEY)
.venv\Scripts\python -m pytest
```

Garmin authentication uses session tokens cached by a one-time interactive
login; no password is stored in this repo or on disk.

`data/` is git-ignored. No personal health data is committed.

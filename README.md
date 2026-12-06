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
| 4 | LLM coach with tool calls into the warehouse, plus an eval set | Working: 100% on 45 questions (version 5) |
| 5 | Web app on Fly.io: API, phone page, Google sign-in, in-app sync | Live; deploy steps in [`deploy/`](deploy/README.md) |
| 6 | Weight, weigh-in reminders, and daily calorie and macro targets from training load | Working |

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
- **Power on the smart trainer, once there is an FTP.** Rides with power
  (Zwift) score IF = normalized power / FTP from the date of the first FTP
  test (FTP lives in the thresholds seed with its source). On the test day the
  easy ride scored 60 by power against 34 by heart rate: bike HR sits below
  the running threshold, so HR-based ride load was about half the true value.
  Gym bikes and earlier rides keep heart rate, so bike load steps up at that
  date.
- **A missing heart rate is filled from the watch, never scored as zero.**
  Zwift rides that miss the watch's heart-rate broadcast arrive with 0 bpm,
  which scored two real rides as rest. Those workouts now take heart rate and
  zone minutes from the watch's all-day log over the ride's time window
  (fetched only for those days). On rides with both, the log's average
  matched the recording to within 2 bpm. A workout with neither stays
  unscored and fails a data check.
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

## The web app

An API around the coach and a phone page that installs to the home screen
(`src/tip/web/`). It opens on today's readiness, this plan week and fitness;
the chat streams progress ("Checking today's readiness") while the coach
looks things up.

- **API first.** `GET /api/today`, `POST /api/chat` (server-sent events) and
  `POST /api/reset`. The page is one plain HTML file with no framework, so
  any other client (a watch, a chat bot) can use the same API.
- **Fails closed.** Without Google sign-in fully configured the server
  refuses to start, except in local development, which listens only on
  127.0.0.1. Only one verified Google account is allowed in.
- **Guards on cost and abuse.** A daily question cap (failed questions are
  refunded), a question length limit, same-origin checks on every POST, a
  strict Content-Security-Policy, and secure, HTTP-only session cookies.
- **Safe rendering.** The coach's Markdown is turned into DOM nodes with
  `textContent`, never `innerHTML`, so model output cannot inject markup.
- **Runs on the athlete's clock.** The container's time zone is set to the
  athlete's, so "today" ends at their midnight, not UTC's.
- **A morning briefing, after the night's data.** At the set time the app
  waits for last night's sleep and HRV to reach Garmin (checking at most
  every 20 minutes, for up to 3 hours), then pushes the day's readiness call
  and calorie target written by the coach. If the coach cannot answer, a
  plain version from the warehouse goes out instead.
- **The coach proposes notes; the athlete saves them.** When the athlete
  mentions something lasting the data cannot show (an injury, stress,
  travel), the coach's only option is a `propose_note` tool that collects
  a suggestion. It appears under the answer with a Save button, so model
  output never becomes a standing instruction without the athlete's tap.
- **Lifts are logged in chat; progression is code.** "Bench 225x5, 205x9"
  becomes a log entry through the coach's `log_lifts` tool, saved at once
  with an Undo card (data/lifts.json, outside git). Next-session weights come
  from `tip.lifts`, not the model: a 4-6 rep top set and a back-off set about
  10% lighter for 8-10, reps then weight (+5 lb upper, +10 lb lower), one set
  at 85% in deload weeks. Garmin's own set data was no use here: most sets
  arrive as exercise "UNKNOWN".
- **Four tabs: Today, Calendar, Workout, Coach.** The calendar is the plan by
  day (`plan_daily`: each template session has a weekday) next to what
  Garmin recorded and the lift log. The split day on a future lift day is
  projected by continuing the rotation, so a missed session shifts the rest.
  The Workout tab fills in one split day set by set with the targets
  prefilled; every keystroke is saved as a server-side draft, so a locked
  phone between sets loses nothing, and Finish writes one log entry and
  shows next session's weights.
- **Every session has its workout.** `tip/workouts.py` turns each planned
  session into steps with the athlete's numbers: watts from the FTP in
  force that day, bike and run heart rates, swim metres sized from their own
  recent swims (metres per minute, rest included) in a 25 m pool. Sessions
  are sized to that week's planned minutes, and deload and taper weeks trim
  the hard parts. Plain code, not the model, so a day always shows the same
  workout. Today shows today and tomorrow; the calendar shows any day.
- **Sunday week review.** At the set time on Sunday (19:00 by default) the
  app syncs, builds the week's numbers (sessions done and missed, hours by
  sport, lift progress with stalled lifts flagged, readiness days, weight
  trend, next week's key sessions), adds a few sentences from the coach
  (Haiku, about a cent), keeps it in `data/recaps.json`, and sends a short
  notification. Tapping it opens Today, where the full review shows through
  Wednesday.
- **Missing heart rate is reported.** A workout that arrives without heart
  rate triggers a notification saying whether it was filled from the watch
  log or left out of the training load.
- **Deployable anywhere.** A Docker image with the data on a mounted volume
  and secrets from the environment. It runs on Fly.io now; see
  [`deploy/README.md`](deploy/README.md).

```
.venv\Scripts\python -m tip serve    # http://127.0.0.1:8080, no sign-in, this computer only
```

## Weight and fuel

Daily calorie and macro targets that follow the training load, a smoothed
weight trend against an optional goal, and weigh-in reminders pushed to the
phone (`sql/35_nutrition.sql`, `web/push.py`).

- **Goals are settings, not code.** Goal weight, goal date, when to start
  the cut and the weigh-in schedule live in a git-ignored profile, edited
  from the app. Every field is optional: with no weight goal the targets aim
  for maintenance. This is the seed of an onboarding flow.
- **Burn from Garmin, checked by the scale.** A day's burn is the 28-day
  median of Garmin's non-exercise calories plus the active part of that
  day's expected workouts. Garmin can be off by 10-20%, so the smoothed
  weight trend is the check, and the coach is told to say so when the two
  disagree.
- **The plan has weekly hours, not days.** A day's expected training is the
  athlete's usual amount for that weekday over the last 8 weeks, scaled by
  that plan week's volume; once today's training exceeds it, the actual
  counts instead.
- **Fuel the work first.** The deficit is capped at 20% of the day's burn
  and dropped on days with 2 h or more of training and in taper and
  recovery weeks. Protein, carb and fat minimums (per kg of goal weight)
  set a floor the target never goes under, so a deficit gives way before
  fuel does.
- **Honest pace.** The dashboard shows the pace the goal needs and the pace
  the targets actually give, and where that leaves the weight when the
  taper starts.
- **Reminders without a third-party service.** Standard Web Push: the app
  signs notifications with its own key, generated on the data volume, and
  only sends to the browser vendors' push services, never to an arbitrary
  address from a request.

## Evaluating the coach

The coach is scored on 45 questions in [`evals/coach_cases.toml`](evals/coach_cases.toml):
22 facts (history and the plan ahead), 10 training decisions, 6 on weight and
fuelling, and 7 guardrails (missing data, a medical red flag, a request to
delete data, a crash diet, a binge-and-restrict pattern).

- **No hand-typed answers.** Each case carries reference SQL, and the
  expected answer is computed from the warehouse the eval runs against. The
  same cases work on a frozen snapshot (comparable scores) or on live data.
- **Each case is pinned to its snapshot.** Cases that need newer tables run
  on a newer snapshot; older cases never move, so adding data for new cases
  cannot change what an earlier score was earned on. A test guards this.
- **Two graders.** Code checks that every expected number or date appears in
  the answer. A second model (Claude Sonnet 5.5, not the coach's model) grades
  decisions and guardrails against a written checklist, with the reference
  query results as ground truth.
- **Graders tested before use.** The code grader passes a correct answer and
  fails empty, evasive and wrong answers on every case. The judge fails 32 of
  32 deliberately bad answers and gives the same grades when run twice.
- **The judge reasons before it decides.** Its output schema puts the
  reasoning ahead of the pass/fail field. With the verdict first, it twice
  failed answers its own reasoning had found correct.
- **Stored answers can be regraded.** When a grader or a case's facts
  change, every earlier version is regraded without asking the coach again,
  so all versions are always compared under one grader.
- **Plumbing never counts as a wrong answer.** API, timeout and harness
  failures go to an error log and are retried; a changed runner, grader or
  case set must be re-approved before the next run.

### Results

Frozen data of 2026-11-30, 37 questions each asked twice, every version
graded by the final grader. Word counts are medians.

| Version | Change | Correct | Fact words | Decision words | Cost per answer |
| --- | --- | --- | --- | --- | --- |
| Baseline | | 96% | 170 | 292 | $0.044 |
| 1 | Basketball on green days only | 100% | 155 | 300 | $0.041 |
| 2 | Short answers in a fixed shape; HRV judged against Garmin's band | 95% | 58 | 193 | $0.035 |
| 3 | Counts must be queried; dates on old figures; decision cap | 97% | 53 | 178 | $0.038 |
| 4 | Streaks computed in the warehouse | 100% | 52 | 171 | $0.039 |
| **5** | **Weight and fuelling rules added (each question asked once)** | **100%** | **56** | **176** | **$0.054** |

Version 6 widened bike Zone 2 to Garmin's own zone (123 to 143 bpm, from
120 to 135). Only decisions depend on it, so only the 10 decision cases were
rerun: 10 of 10 correct, every bike prescription using the new range.

The 8 weight and fuelling cases need tables the 2026-11-30 snapshot predates,
so they run on frozen data of 2026-12-03: 16 of 16 answers correct, median
195 words, $0.075 per answer.

What each round taught:

- **Baseline.** The coach approved basketball on an amber (no-intensity) day
  in 3 of 4 answers: its instructions only ruled basketball out on a red day.
  Version 1 fixed all four.
- **Shortening answers cost accuracy.** Version 2 cut fact answers by two
  thirds, but compressing lists into summaries produced wrong counts ("ten of
  16 weeks under 50%", the true number is 11) and an old HRV reading labelled
  "last night's".
- **An instruction did not fix counting; the data model did.** Version 3 told
  the coach to query every count, and both of its answers about November 17
  still got the red-day streak wrong: it queried a window of days and took
  the window's start as the streak's start. Version 4 computes
  `signal_streak_days` in SQL, and all 10 of its "Nth day in a row" claims
  are right.
- **Adding the fuelling rules cost nothing elsewhere.** Version 5 kept all
  37 earlier cases, with answers about 4 words longer. On the new cases the
  coach was not fooled by the goal-pace projection and said plainly the
  targets miss the goal weight.
- **A judge needs the facts the answer will use.** One fuelling answer was
  failed for a true 7-day amber streak because the judge was shown only 7
  days, and for doubting under-fuelling when the data (no deficit yet,
  weight rising) supported doubting it. The case was fixed, not the coach.
- **The eval needed fixing as often as the coach.** Building and running it
  turned up a harness bug (two concurrent connections with different
  settings), a judge doing its own arithmetic wrongly, a judge deciding
  before reasoning, and facts too narrow to catch a wrong streak. Each fix
  was followed by a regrade of every version.

Limits: with 37 questions, a single version's score has a 95% interval of
roughly ±5 to 10 points, so differences between the top versions are
within noise. The decisive evidence is per question (the basketball and
streak answers), checked by hand against the data.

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

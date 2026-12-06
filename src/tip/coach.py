"""The coach: Claude answering from the warehouse through tool calls.

The model never sees the data up front. It is given tools and a
description of the warehouse, and has to query for every number it uses:

    get_status    the current snapshot, for "should I train today" questions
    run_sql       one read-only SELECT, for everything else
    propose_note  suggest a line for the athlete's notes; it is saved only
                  if the athlete confirms (see tip.notes)
    log_lifts     save the lifts the athlete reports; they can undo it
    lift_targets  next session's weights and reps, from tip.lifts

Requires the ANTHROPIC_API_KEY environment variable.
"""

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import anthropic
import duckdb
from anthropic import beta_tool

from tip.config import DATA_DIR, DB_PATH, PACKAGE_DIR
from tip.db import connect_read_only

# Sonnet for chat: half Opus's price per token, and it held up on the
# decision cases in the eval. The morning briefing is two sentences from a
# handful of lookups, so it runs on Haiku. Opus is one line away if needed.
MODEL = "claude-sonnet-5-5"
BRIEFING_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 16000
MAX_TOOL_ROUNDS = 12
MAX_ROWS = 200

# US dollars per million tokens (input, output, cache read, 5-minute cache
# write), used only for the cost readout. Haiku's rate is for prompts up to
# 100K tokens, which the coach's always are.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}
# Models the API can hand a refused request to a fallback for. Haiku has no
# server-side fallback.
SERVER_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}

PROMPT_PATH = PACKAGE_DIR / "coach_prompt.md"
# Optional, git-ignored: personal context that should not be in a public repo
# (travel dates, illness history, anything else the coach should know).
NOTES_PATH = DATA_DIR / "coach_notes.md"


def system_prompt() -> str:
    prompt = PROMPT_PATH.read_text(encoding="utf-8")
    if NOTES_PATH.exists():
        prompt += "\n## Notes about this athlete\n\n" + NOTES_PATH.read_text(encoding="utf-8")
    return prompt


# ---------- warehouse access ----------


def _connect() -> duckdb.DuckDBPyConnection:
    """A connection that can read the warehouse and nothing else (see tip.db)."""
    return connect_read_only(DB_PATH)


def _rows(con, sql: str, limit: int = MAX_ROWS) -> dict:
    cur = con.execute(sql)
    columns = [d[0] for d in cur.description]
    rows = cur.fetchmany(limit + 1)
    return {
        "columns": columns,
        "rows": [list(r) for r in rows[:limit]],
        "truncated": len(rows) > limit,
    }


def _records(con, sql: str) -> list[dict]:
    result = _rows(con, sql)
    return [dict(zip(result["columns"], row)) for row in result["rows"]]


def _dump(value) -> str:
    return json.dumps(value, default=str)


_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)


def check_query(query: str) -> str | None:
    """Return a reason to refuse the query, or None if it may run."""
    bare = _COMMENT.sub(" ", query).strip().rstrip(";").strip()
    if not bare:
        return "The query is empty."
    if ";" in bare:
        return "Send one statement at a time."
    if not re.match(r"(?i)^(select|with)\b", bare):
        return "Only SELECT queries are allowed."
    return None


# ---------- tools ----------


@beta_tool
def get_status() -> str:
    """Get the athlete's current snapshot in one call.

    Returns, as JSON: `as_of` (the latest date with data, which is "today");
    readiness for the last 7 days (signal, reasons, resting HR against its
    baseline, HRV, sleep, whether the day is complete); fitness, fatigue and
    form now for every scope; planned against actual hours for the current
    and previous two plan weeks; the intensity split for the last 4 weeks;
    workouts from the last 7 days; the race-day projection; weight against
    the goal; and calorie and macro targets for today and the next six days.

    Call this first for any question about today, this week, readiness,
    whether and how to train, weight, or what to eat.
    """
    with _connect() as con:
        as_of = con.execute("select max(date) from calendar").fetchone()[0]
        status = {
            "as_of": as_of,
            "readiness_last_7_days": _records(
                con,
                "select date, signal, signal_streak_days, reasons, resting_hr, rhr_baseline, "
                "rhr_delta, hrv_last_night, hrv_baseline_low, hrv_baseline_high, hrv_status, "
                "hrv_status_streak_days, sleep_hours, is_complete "
                "from readiness_daily order by date desc limit 7",
            ),
            "fitness_now": _records(
                con,
                "select scope, ctl, atl, tsb from fitness_daily "
                "where date = (select max(date) from fitness_daily)",
            ),
            "plan_vs_actual_recent_weeks": _records(
                con,
                "select week, week_start, phase, week_type, discipline, planned_hours, "
                "actual_hours, pct_of_plan, in_progress from plan_vs_actual "
                "where week >= (select max(week) - 2 from plan_vs_actual) "
                "order by week desc, discipline",
            ),
            "intensity_split_last_4_weeks": _records(
                con, "select * from weekly_intensity order by week_start desc limit 4"
            ),
            "workouts_last_7_days": _records(
                con,
                "select date, discipline, activity_name, duration_min, distance_km, "
                "avg_hr, load from activity_load "
                "where date > (select max(date) from calendar) - 7 "
                "order by started_at_local desc",
            ),
            "race_day_projection": _records(
                con, "select * from race_day_projection order by scope"
            ),
        }
        # Older warehouses (the eval snapshot) predate the weight views.
        tables = {r[0] for r in con.execute("select table_name from information_schema.tables").fetchall()}
        if "weight_status" in tables:
            status["weight"] = _records(
                con,
                "select s.*, p.lb_per_week as targets_lb_per_week, "
                "p.projected_weight_lb as targets_projected_weight_lb "
                "from weight_status s left join weight_pace_from_targets p on true",
            )
            status["nutrition_next_7_days"] = _records(
                con, "select * from nutrition_daily order by date"
            )
    return _dump(status)


@beta_tool
def run_sql(query: str) -> str:
    """Run one read-only SQL SELECT against the athlete's DuckDB warehouse.

    Use this for anything get_status does not cover: history, trends, a
    particular week or workout, comparisons. The tables and their columns are
    listed in your instructions. DuckDB SQL dialect. Returns JSON with
    `columns`, `rows` and `truncated`; at most 200 rows come back, so
    aggregate or filter in the query instead of pulling raw rows.

    Args:
        query: A single SELECT (or WITH ... SELECT) statement.
    """
    refusal = check_query(query)
    if refusal:
        return f"Query refused: {refusal}"
    try:
        with _connect() as con:
            return _dump(_rows(con, query))
    except duckdb.Error as exc:
        return f"SQL error: {exc}"


@beta_tool
def lift_targets(day: str = "", exercise: str = "", date: str = "") -> str:
    """Get the athlete's next lifting targets, worked out by the progression
    rules (top set 4-6 reps, back-off set about 10% lighter for 8-10; deload
    weeks get one lighter set). Returns `split_days` (the athlete's training
    days in rotation order), `next_split_day` (the day after the last one
    logged), and per exercise: the last four sessions (with an estimated
    one-rep max for the top set, to see the trend) and `next` with the
    target weights, rep ranges and why. With `day`, only that day's
    exercises, in order, including untracked ones (holds, band work) to do
    as written.

    Call this for any question about lifting: what to lift today, whether
    the lifts are progressing or slipping, what to back off to on a deload.
    Use its numbers as given; adjust only for readiness (see your rules).

    Args:
        day: A split day such as "Upper A", or empty for every exercise.
            For "what do I lift today", use `next_split_day` unless the
            athlete names the day.
        exercise: One exercise name, or empty for all of them.
        date: The day to plan for, YYYY-MM-DD; empty means today.
    """
    from datetime import date as date_cls

    from tip import lifts

    try:
        when = date_cls.fromisoformat(date) if date else None
        result = lifts.targets(when, exercise or None, day or None)
    except ValueError as exc:
        return f"Not found: {exc}"
    if not result["exercises"]:
        return "No lifts logged yet" + (f" for {exercise}." if exercise else ".")
    return _dump(result)


TOOLS = [get_status, run_sql, lift_targets]


def note_tool(proposals: list[str]):
    """A propose_note tool that collects proposals into `proposals`. It never
    writes anything: the athlete saves a note, or not, after the answer."""

    @beta_tool
    def propose_note(note: str) -> str:
        """Suggest a note for the athlete's coach notes. The note is NOT saved:
        the athlete sees it under your answer and decides whether to save it.

        Use it when the athlete tells you something lasting that should change
        future advice and that the data cannot show: an injury or illness, life
        stress, alcohol or sleep problems, travel, a schedule or equipment
        change. Not for anything already in the data or the notes, and at most
        once per answer. Call it before writing your answer, so the answer
        comes last.

        Args:
            note: One plain sentence of fact (what happened, not advice),
                under 300 characters, with dates
                (for example "Late Nov 2026: poor sleep and drinking from
                stress outside training; amber Nov 26 to Dec 2 came from that").
        """
        from tip import notes

        try:
            proposals.append(notes.clean(note))
        except notes.NoteError as exc:
            return f"Not proposed: {exc}"
        return "Shown to the athlete with a Save button. It is not saved unless they tap it; do not say it is saved."

    return propose_note


def lift_log_tool(logged: list[dict]):
    """A log_lifts tool that saves straight away and records each entry in
    `logged`, so the answer can show it with an Undo button."""
    from tip import lifts

    @beta_tool
    def log_lifts(exercises: list[lifts.Exercise], date: str = "", day: str = "") -> str:
        """Save lifts the athlete reports having done. It is saved at once
        and shown under your answer with an Undo button.

        Only for lifts the athlete says they did, with weight and reps for
        every set; ask for anything missing instead of guessing. Log all of
        one session in a single call. Reuse the exact exercise names from
        lift_targets for lifts already logged, so the history stays joined.
        Weight is in pounds: for dumbbells, the weight of one dumbbell; for
        bodyweight moves, the added weight (0 if none).

        Args:
            exercises: Each lift: `name` (plain and consistent, like
                "Bench Press" or "Romanian Deadlift"), `region` ("upper" or
                "lower" body), and `sets` in order, each with `weight_lb` and
                `reps`. Warm-up sets are left out.
            date: The day the lifts were done, YYYY-MM-DD; empty means today.
            day: Which split day this was ("Upper A"...), if it was one; it
                moves the rotation on. Empty for an off-plan session.
        """
        from datetime import date as date_cls

        try:
            when = date_cls.fromisoformat(date) if date else None
            entry = lifts.add([dict(e) for e in exercises], when, day or None)
        except (ValueError, KeyError, TypeError) as exc:
            return f"Not saved: {exc}"
        label = f"{entry['day']}, {entry['date']}" if entry.get("day") else entry["date"]
        logged.append({"id": entry["id"], "date": label, "summary": lifts.summary(entry)})
        return (f"Saved for {entry['date']}: {lifts.summary(entry)}. The athlete sees it with an "
                "Undo button. Call lift_targets for what comes next.")

    return log_lifts


# ---------- conversation ----------


@dataclass
class Reply:
    text: str
    tool_calls: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    stop_reason: str | None = None
    model: str | None = None        # as reported by the API, not as requested
    latency_s: float = 0.0
    transcript: list[dict] = field(default_factory=list)  # this question's turns
    proposed_notes: list[str] = field(default_factory=list)  # for the athlete to confirm
    logged_lifts: list[dict] = field(default_factory=list)   # saved; the athlete can undo
    priced_as: str = MODEL          # the model asked for, whose prices apply

    @property
    def cost_usd(self) -> float:
        price_in, price_out, price_read, price_write = PRICES[self.priced_as]
        return (
            self.input_tokens * price_in
            + self.output_tokens * price_out
            + self.cache_read_tokens * price_read
            + self.cache_write_tokens * price_write
        ) / 1_000_000


class Coach:
    """One conversation. Keeps the full history so follow-ups have context."""

    def __init__(self, client: anthropic.Anthropic | None = None, model: str = MODEL):
        if model not in PRICES:
            raise ValueError(f"no prices on file for {model}")
        self.model = model
        self.client = client or anthropic.Anthropic()
        self.system = system_prompt()
        self.messages: list[dict] = []
        self._proposals: list[str] = []
        self._logged: list[dict] = []
        self.tools = [*TOOLS, note_tool(self._proposals), lift_log_tool(self._logged)]

    def ask(self, question: str, on_step: Callable[[str, dict], None] | None = None) -> Reply:
        """Answer one question. on_step(tool_name, tool_input) is called as
        each lookup starts, so a caller can show progress."""
        self.messages.append({"role": "user", "content": question})
        self._proposals.clear()
        self._logged.clear()
        fallback = {}
        if self.model in SERVER_FALLBACK_MODELS:
            # If a safety classifier declines a request, let the API retry it
            # on a fallback model instead of returning nothing.
            fallback = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        runner = self.client.beta.messages.tool_runner(
            model=self.model,
            max_tokens=MAX_TOKENS,
            system=self.system,
            tools=self.tools,
            messages=list(self.messages),  # the runner appends to its own copy
            max_iterations=MAX_TOOL_ROUNDS,
            output_config={"effort": "medium"},
            # Cache the growing prefix: each tool round resends the history.
            cache_control={"type": "ephemeral"},
            **fallback,
        )

        reply = Reply(text="", priced_as=self.model)
        history: list[dict] = []
        last = None
        started = time.monotonic()
        for message in runner:
            last = message
            # Append the turn exactly as returned (thinking and tool-use blocks
            # included); the history is append-only.
            history.append({"role": "assistant", "content": message.content})
            for block in message.content:
                if block.type == "tool_use":
                    reply.tool_calls.append({"name": block.name, "input": block.input})
                    if on_step is not None:
                        on_step(block.name, block.input)
            usage = message.usage
            reply.input_tokens += usage.input_tokens or 0
            reply.output_tokens += usage.output_tokens or 0
            reply.cache_read_tokens += usage.cache_read_input_tokens or 0
            reply.cache_write_tokens += usage.cache_creation_input_tokens or 0
            tool_results = runner.generate_tool_call_response()
            if tool_results is not None:
                history.append(tool_results)

        self.messages.extend(history)
        reply.proposed_notes = list(self._proposals)
        reply.logged_lifts = list(self._logged)
        reply.latency_s = round(time.monotonic() - started, 2)
        reply.transcript = [{"role": "user", "content": question}, *history]
        if last is None:
            reply.text = "The coach returned nothing. Try again."
            return reply

        reply.stop_reason = last.stop_reason
        reply.model = last.model
        reply.text = _text(last.content)
        if not reply.text:
            # The answer can come before a final tool call (a proposed note),
            # leaving the last turn empty: use the latest turn with text.
            for turn in reversed(history):
                if turn["role"] == "assistant" and _text(turn["content"]):
                    reply.text = _text(turn["content"])
                    break
        if last.stop_reason == "refusal":
            reply.text = reply.text or "The model declined to answer that."
        elif last.stop_reason == "max_tokens":
            reply.text += "\n\n(The answer was cut off at the length limit.)"
        elif last.stop_reason == "tool_use":
            reply.text = reply.text or (
                "The coach ran out of tool rounds before finishing. Ask a narrower question."
            )
        return reply


def _text(content) -> str:
    return "\n".join(b.text for b in content if getattr(b, "type", None) == "text").strip()


def explain_api_error(exc: Exception) -> str:
    if isinstance(exc, anthropic.AuthenticationError):
        return "The API key was rejected. Check ANTHROPIC_API_KEY."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "The API key does not have permission for this request."
    if isinstance(exc, anthropic.RateLimitError):
        return "Rate limited by the API. Wait a minute and try again."
    if "credit balance" in str(exc):
        return (
            "Your Anthropic API credit has run out. Add credit in the Claude Console "
            "(Billing), then ask again."
        )
    if isinstance(exc, anthropic.BadRequestError):
        return "The API rejected the request. Try rephrasing, or start a new chat."
    if isinstance(exc, anthropic.APIStatusError):
        return f"The API returned an error ({exc.status_code}). Try again shortly."
    if isinstance(exc, anthropic.APIConnectionError):
        return "Could not reach the API. Check the internet connection."
    return f"Unexpected error: {exc}"

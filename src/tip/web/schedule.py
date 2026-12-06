"""The calendar and the workout screen.

The calendar is the plan by day (plan_daily), what Garmin recorded, and the
lift log. Which split day lands on a future lift day is projected: the
rotation continues from the next split day (see tip.lifts) across the
plan's lift days, so a missed or extra session shifts everything after it,
the same way the coach counts it.

The workout screen fills in one split day set by set. What has been typed
is kept as a draft on the server (data/lift_draft.json) so a locked phone or
a reload loses nothing; Finish turns it into one lift log entry.
"""

import json
import os
import threading
from datetime import date, datetime, timedelta

from tip import config, lifts, workouts
from tip.db import connect_read_only

MAX_DAYS = 62
DRAFT_PATH = config.DATA_DIR / "lift_draft.json"

_draft_lock = threading.Lock()


class ScheduleError(ValueError):
    pass


def _iso(value) -> str:
    return value.isoformat() if isinstance(value, (date, datetime)) else str(value)


def _query(sql: str, params: list) -> list[dict]:
    if not config.DB_PATH.exists():
        return []
    with connect_read_only(config.DB_PATH) as con:
        cur = con.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _lift_dates(start: date, end: date) -> list[date]:
    rows = _query(
        "select distinct date from plan_daily where discipline = 'strength' "
        "and date between ? and ? order by date",
        [start, end],
    )
    return [r["date"] for r in rows]


def project_lift_days(today: date, end: date, logs: list[dict] | None = None) -> dict[date, str]:
    """{date: split day} for the plan's lift days from today to end that are
    not logged yet, continuing the rotation from the next split day."""
    days = [d["name"] for d in lifts.load_split()]
    if not days or end < today:
        return {}
    logs = lifts.load() if logs is None else logs
    logged_dates = {log["date"] for log in logs}
    following = lifts.next_split_day(logs)
    i = days.index(following) if following in days else 0
    out = {}
    for d in _lift_dates(today, end):
        if d.isoformat() in logged_dates:
            continue
        out[d] = days[i % len(days)]
        i += 1
    return out


def swim_rate(today: date) -> float | None:
    """Metres per minute of session time over the last 90 days of swims,
    rest included, so a planned 45 minutes becomes a distance that fits."""
    rows = _query(
        "select sum(distance_km) as km, sum(duration_min) as mins from activity_load "
        "where discipline = 'swim' and distance_km > 0 and date between ? and ?",
        [today - timedelta(days=90), today],
    )
    km, mins = (rows[0].get("km"), rows[0].get("mins")) if rows else (None, None)
    if not km or not mins or float(mins) < 60:
        return None
    rate = float(km) * 1000 / float(mins)
    return rate if 20 <= rate <= 70 else None


def calendar(start: date, end: date, today: date | None = None) -> dict:
    """Every day from start to end: planned sessions, recorded activities,
    and the lift day (logged, or projected for days still to come)."""
    today = today or date.today()
    if end < start:
        raise ScheduleError("The end date is before the start date.")
    if (end - start).days + 1 > MAX_DAYS:
        raise ScheduleError(f"Ask for at most {MAX_DAYS} days at a time.")

    planned = _query(
        "select date, week, phase, week_type, week_note, discipline, session, planned_hours "
        "from plan_daily where date between ? and ? order by date, weekday, discipline",
        [start, end],
    )
    done = _query(
        "select date, discipline, activity_name, duration_min, distance_km, load "
        "from activity_load where date between ? and ? order by started_at_local",
        [start, end],
    )
    race = _query("select name, race_date from race limit 1", [])
    race = race[0] if race else None

    logs = lifts.load()
    projected = project_lift_days(today, end, logs)
    logged: dict[str, list[dict]] = {}
    for log in logs:
        logged.setdefault(log["date"], []).append(log)

    days = []
    by_date = {}
    d = start
    while d <= end:
        item = {
            "date": d.isoformat(), "week": None, "phase": None, "week_type": None, "week_note": None,
            "planned": [], "done": [], "lifts": [], "lift_day": None,
            "is_race": bool(race and race["race_date"] == d),
        }
        days.append(item)
        by_date[d.isoformat()] = item
        d += timedelta(days=1)

    m_per_min = swim_rate(today)
    for p in planned:
        item = by_date[_iso(p["date"])]
        item.update(week=p["week"], phase=p["phase"], week_type=p["week_type"], week_note=p["week_note"])
        if item["is_race"]:
            continue  # the race replaces race day's sessions
        hours = float(p["planned_hours"])
        on = p["date"] if isinstance(p["date"], date) else date.fromisoformat(str(p["date"]))
        item["planned"].append({
            "discipline": p["discipline"], "session": p["session"], "hours": hours,
            "workout": workouts.describe(
                p["discipline"], p["session"], hours, week_type=p["week_type"], phase=p["phase"],
                week=p["week"], ftp=workouts.ftp_on(on), swim_m_per_min=m_per_min,
            ),
        })
    for a in done:
        by_date[_iso(a["date"])]["done"].append({
            "discipline": a["discipline"],
            "name": a["activity_name"],
            "minutes": round(float(a["duration_min"] or 0)),
            "distance_km": round(float(a["distance_km"]), 2) if a["distance_km"] else None,
            "load": float(a["load"]) if a["load"] is not None else None,
        })
    for day_iso, entries in logged.items():
        item = by_date.get(day_iso)
        if item is None:
            continue
        for e in entries:
            item["lifts"].append({"id": e["id"], "day": e.get("day"), "summary": lifts.summary(e)})
        item["lift_day"] = next((e.get("day") for e in entries if e.get("day")), None)
    for d, name in projected.items():
        item = by_date.get(d.isoformat())
        if item is not None:
            item["lift_day"] = name
    for item in days:
        spec = lifts.split_day(item["lift_day"])
        if spec is None:
            continue
        names = [e["name"] for e in spec["exercises"]]
        for p in item["planned"]:
            if p["discipline"] == "strength":
                p["workout"] = {
                    "summary": f"{spec['name']} · {len(names)} exercises",
                    "steps": names,
                    "notes": ["Open it for the sets and today's weights. Rep ranges stay put; "
                              "weights go up when you hit the top of the range."],
                }

    return {
        "today": today.isoformat(),
        "race": {"name": race["name"], "date": _iso(race["race_date"])} if race else None,
        "days": days,
    }


# ---------- workout ----------


def _scheduled_day(on: date, today: date) -> str | None:
    if on < today:
        return None
    return project_lift_days(today, on).get(on)


def next_date_for(day_name: str, after: date, today: date) -> date | None:
    """When this split day comes round next, after a given date."""
    # Project from today: every lift day before the target uses up a turn.
    end = max(after, today) + timedelta(days=28)
    for d, name in sorted(project_lift_days(today, end).items()):
        if d > after and name == day_name:
            return d
    return None


def workout(on: date, day_name: str | None = None, today: date | None = None) -> dict:
    """One split day's exercises with targets, any draft, and what is
    already logged for that date."""
    today = today or date.today()
    scheduled = _scheduled_day(on, today)
    split_days = [d["name"] for d in lifts.load_split()]
    if not split_days:
        raise ScheduleError("No lifting split is set up yet.")
    draft = load_draft()
    # A session half typed on this date reopens where it was left, even if
    # it is not the scheduled day.
    draft_day = draft.get("day") if draft and draft.get("date") == on.isoformat() else None
    chosen = day_name or draft_day or scheduled or lifts.next_split_day()
    if lifts.split_day(chosen) is None:
        raise ScheduleError(f"No split day called {chosen!r}.")
    chosen = lifts.split_day(chosen)["name"]
    plan = lifts.targets(day=on, split=chosen)
    regions = {e["name"]: e.get("region") for e in lifts.split_day(chosen)["exercises"]}
    for e in plan["exercises"]:
        e.setdefault("region", regions.get(e["name"]))
    if draft and not (draft.get("date") == on.isoformat() and draft.get("day") == chosen):
        draft = None
    logged = [
        {"id": log["id"], "day": log.get("day"), "summary": lifts.summary(log)}
        for log in lifts.load() if log["date"] == on.isoformat()
    ]
    return {
        "date": on.isoformat(),
        "today": today.isoformat(),
        "can_log": on <= today,
        "scheduled_day": scheduled,
        "day": chosen,
        "split_days": split_days,
        "deload_week": plan["deload_week"],
        "exercises": plan["exercises"],
        "draft": draft,
        "logged": logged,
    }


def _number(value, low: float, high: float, integer: bool = False):
    if value is None or value == "":
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ScheduleError(f"{value!r} isn't a number.") from None
    if not (low <= n <= high):
        raise ScheduleError(f"{n:g} is out of range.")
    return int(n) if integer else n


def clean_draft(body: dict) -> dict:
    """The typed sets, bounded; blanks allowed while a set is being typed."""
    if not isinstance(body, dict):
        raise ScheduleError("Expected the workout as an object.")
    try:
        on = date.fromisoformat(str(body.get("date")))
    except ValueError:
        raise ScheduleError("The workout needs a date.") from None
    day = lifts.split_day(body.get("day"))
    if day is None:
        raise ScheduleError("Pick a split day.")
    raw = body.get("exercises") or []
    if not isinstance(raw, list) or len(raw) > lifts.MAX_EXERCISES:
        raise ScheduleError("Too many exercises.")
    known = {lifts.name_key(e["name"]): e["name"] for e in day["exercises"]}
    exercises = []
    for e in raw:
        if not isinstance(e, dict) or lifts.name_key(e.get("name", "")) not in known:
            continue
        sets = e.get("sets") or []
        if not isinstance(sets, list) or len(sets) > lifts.MAX_SETS:
            raise ScheduleError("Too many sets.")
        exercises.append({
            "name": known[lifts.name_key(e["name"])],
            "done": bool(e.get("done")),
            "sets": [
                {"weight_lb": _number(s.get("weight_lb"), 0, 1500), "reps": _number(s.get("reps"), 0, 100, True)}
                for s in sets if isinstance(s, dict)
            ],
        })
    return {"date": on.isoformat(), "day": day["name"], "exercises": exercises}


def load_draft() -> dict | None:
    if not DRAFT_PATH.exists():
        return None
    try:
        return json.loads(DRAFT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_draft(body: dict) -> dict:
    draft = clean_draft(body)
    draft["saved_at"] = datetime.now().isoformat(timespec="seconds")
    with _draft_lock:
        DRAFT_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = DRAFT_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(draft, indent=1), encoding="utf-8")
        os.replace(tmp, DRAFT_PATH)
    return draft


def discard_draft() -> None:
    with _draft_lock:
        DRAFT_PATH.unlink(missing_ok=True)


def finish(body: dict, today: date | None = None) -> dict:
    """Log the finished sets as one entry for the split day, clear the
    draft, and return the targets for next time."""
    today = today or date.today()
    draft = clean_draft(body)
    on = date.fromisoformat(draft["date"])
    day = lifts.split_day(draft["day"])
    tracked = {e["name"]: e for e in day["exercises"] if e.get("tracked", True)}
    exercises = []
    for e in draft["exercises"]:
        spec = tracked.get(e["name"])
        sets = [s for s in e["sets"] if s["weight_lb"] is not None and s["reps"]]
        if spec is None or not sets:
            continue
        exercises.append({"name": e["name"], "region": spec["region"], "sets": sets})
    if not exercises:
        raise ScheduleError("Enter the weight and reps for at least one set first.")
    entry = lifts.add(exercises, day=on, split=day["name"])
    discard_draft()
    following = next_date_for(day["name"], on, today)
    upcoming = lifts.targets(day=following or on + timedelta(days=7), split=day["name"])
    return {
        "entry": {"id": entry["id"], "date": entry["date"], "day": entry.get("day"), "summary": lifts.summary(entry)},
        "next_date": following.isoformat() if following else None,
        "next": upcoming,
    }

"""The Sunday week review.

A short notification on Sunday evening (what got done, what was missed,
what next week looks like), and a fuller version in the app: hours by
sport, every missed session, lift progress, readiness days, the weight
trend, next week's key sessions, and a few sentences from the coach.

The numbers are plain code from the calendar, the lift log and the
warehouse; only the coach's paragraph is a model call (Haiku, about a
cent). Reviews are kept in data/recaps.json, the last 12 weeks.
"""

import json
import logging
import os
import threading
from datetime import date, datetime, timedelta

from tip import config, lifts
from tip.web import schedule

log = logging.getLogger("tip.recap")

RECAPS_PATH = config.DATA_DIR / "recaps.json"
KEEP = 12
PUSH_MAX_CHARS = 200
# A lift with no gain in its best set for this many sessions is flagged:
# the cue to change its rep range.
STALL_SESSIONS = 3
KEY_SESSIONS = ("long ride", "long run", "climbing", "vert", "brick", "distance")
NAMES = {"swim": "Swim", "bike": "Bike", "run": "Run", "strength": "Lift", "basketball": "Basketball"}
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

_lock = threading.Lock()


def week_start_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _hours(minutes: float) -> float:
    return round(minutes / 60, 1)


def _sessions(days: list[dict]) -> tuple[int, int, list[str], dict, dict]:
    """(planned, done, missed labels, {discipline: [planned h, done h]},
    {discipline: sessions missed})."""
    planned = done = 0
    missed, hours, missed_kinds = [], {}, {}
    for day in days:
        kinds_done = {a["discipline"] for a in day["done"]}
        for a in day["done"]:
            hours.setdefault(a["discipline"], [0.0, 0.0])[1] += a["minutes"] / 60
        if day["lifts"]:
            # A lift typed into the app counts its planned time when the
            # watch didn't record it.
            if "strength" not in kinds_done:
                lift_hours = sum(p["hours"] for p in day["planned"] if p["discipline"] == "strength")
                hours.setdefault("strength", [0.0, 0.0])[1] += lift_hours
            kinds_done.add("strength")
        for p in day["planned"]:
            planned += 1
            hours.setdefault(p["discipline"], [0.0, 0.0])[0] += p["hours"]
            if p["discipline"] in kinds_done:
                done += 1
                continue
            if p["discipline"] == "strength":
                what = f"Lift ({day['lift_day']})" if day["lift_day"] else "Lift"
            else:
                what = f"{NAMES.get(p['discipline'], p['discipline'])} {p['session']}"
            missed.append(f"{DAY_NAMES[date.fromisoformat(day['date']).weekday()]}: {what}")
            missed_kinds[p["discipline"]] = missed_kinds.get(p["discipline"], 0) + 1
    hours = {k: [round(a, 1), round(b, 1)] for k, (a, b) in hours.items()}
    return planned, done, missed, hours, missed_kinds


def lift_progress(start: date, end: date, logs: list[dict] | None = None) -> list[dict]:
    """Each exercise lifted this week: its best set against the session
    before, and whether it has stalled."""
    logs = lifts.load() if logs is None else logs
    out = []
    for name, item in lifts.by_exercise(logs).items():
        sessions = item["sessions"]
        this_week = [s for s in sessions if start.isoformat() <= s["date"] <= end.isoformat()]
        if not this_week:
            continue
        def best(s):
            return max((lifts.est_1rm(x["weight_lb"], x["reps"]) for x in s["sets"] if x["reps"]), default=0)
        latest = this_week[-1]
        top = max(latest["sets"], key=lambda x: lifts.est_1rm(x["weight_lb"], x["reps"]) if x["reps"] else 0)
        before = [s for s in sessions if s["date"] < this_week[0]["date"]]
        change = None
        if before:
            diff = best(latest) - best(before[-1])
            change = "up" if diff > 0.5 else "down" if diff < -0.5 else "same"
        recent = sessions[-(STALL_SESSIONS + 1):]
        stalled = len(recent) == STALL_SESSIONS + 1 and max(best(s) for s in recent[1:]) <= best(recent[0]) + 0.5
        out.append({"name": name, "top": f"{top['weight_lb']:g} x {top['reps']}",
                    "change": change, "stalled": stalled})
    return out


def _readiness(start: date, end: date) -> dict:
    rows = schedule._query(
        "select signal, count(*) as n from readiness_daily where date between ? and ? group by signal",
        [start, end],
    )
    return {r["signal"]: int(r["n"]) for r in rows if r["signal"]}


def _weight(start: date, end: date) -> dict | None:
    rows = schedule._query(
        "select (select trend_lb from weight_trend where date < ? order by date desc limit 1) as before, "
        "(select trend_lb from weight_trend where date <= ? order by date desc limit 1) as after",
        [start, end],
    )
    if not rows or rows[0]["after"] is None:
        return None
    before, after = rows[0]["before"], float(rows[0]["after"])
    return {"trend_lb": round(after, 1),
            "change_lb": round(after - float(before), 1) if before is not None else None}


def _next_week(start: date, today: date) -> dict:
    data = schedule.calendar(start, start + timedelta(days=6), today)
    days = data["days"]
    first = next((d for d in days if d["week"]), days[0])
    key = []
    for d in days:
        for p in d["planned"]:
            if any(k in p["session"].lower() for k in KEY_SESSIONS):
                summary = (p.get("workout") or {}).get("summary") or ""
                key.append(f"{DAY_NAMES[date.fromisoformat(d['date']).weekday()]}: "
                           f"{NAMES.get(p['discipline'], p['discipline'])} {p['session']}"
                           + (f" ({summary})" if summary else ""))
    return {
        "week": first["week"], "phase": first["phase"], "week_type": first["week_type"],
        "note": first["week_note"],
        "hours": round(sum(p["hours"] for d in days for p in d["planned"]), 1),
        "sessions": sum(len(d["planned"]) for d in days),
        "key": key,
    }


def push_text(r: dict) -> str:
    """The notification: one or two short lines."""
    parts = [f"{r['done']} of {r['planned']} sessions, {r['hours_done']} of {r['hours_planned']} h."]
    if r["missed_kinds"]:
        bits = [f"{n} {NAMES.get(k, k).lower()}{'s' if n > 1 else ''}" for k, n in r["missed_kinds"].items()]
        parts.append("Missed " + (", ".join(bits[:-1]) + " and " + bits[-1] if len(bits) > 1 else bits[0]) + ".")
    gains = sum(1 for x in r["lifts"] if x["change"] == "up")
    if gains:
        parts.append(f"{gains} lift{'s' if gains > 1 else ''} up.")
    n = r["next"]
    if n.get("week"):
        kind = f"{n['week_type']} week" if n["week_type"] and n["week_type"] != "build" else n["phase"]
        parts.append(f"Next: {kind}, {n['hours']} h.")
    text = " ".join(parts)
    return text if len(text) <= PUSH_MAX_CHARS else text[: PUSH_MAX_CHARS - 1].rsplit(" ", 1)[0] + "…"


def build(week_start: date, today: date | None = None) -> dict:
    """The review of the week starting on week_start (a Monday)."""
    today = today or date.today()
    end = week_start + timedelta(days=6)
    data = schedule.calendar(week_start, end, today)
    days = data["days"]
    planned, done, missed, hours, missed_kinds = _sessions(days)
    first = next((d for d in days if d["week"]), days[0])
    r = {
        "week_start": week_start.isoformat(),
        "week": first["week"], "phase": first["phase"], "week_type": first["week_type"],
        "planned": planned, "done": done, "missed": missed, "missed_kinds": missed_kinds,
        "hours": hours,
        "hours_planned": round(sum(h[0] for k, h in hours.items() if k in NAMES), 1),
        "hours_done": round(sum(h[1] for k, h in hours.items() if k in NAMES), 1),
        "lifts": lift_progress(week_start, end),
        "readiness": _readiness(week_start, end),
        "weight": _weight(week_start, end),
        "next": _next_week(end + timedelta(days=1), today),
        "coach": None,
        "built_at": datetime.now().isoformat(timespec="seconds"),
    }
    r["push"] = push_text(r)
    return r


def coach_question(r: dict) -> str:
    return (
        "This is the Sunday week review, shown in the app under the numbers below. In plain text "
        "with no Markdown, at most four sentences: what went well, what to fix, and the one thing "
        "that matters most next week. Don't repeat the numbers back. If a lift is marked stalled, "
        "say whether to change its rep range. Do not propose notes.\n\n"
        + json.dumps({k: r.get(k) for k in ("week", "phase", "week_type", "planned", "done", "missed", "hours",
                                        "lifts", "readiness", "weight", "next")})
    )


# ---------- storage ----------


def load_all() -> list[dict]:
    try:
        return json.loads(RECAPS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save(r: dict) -> None:
    with _lock:
        recaps = [x for x in load_all() if x.get("week_start") != r["week_start"]]
        recaps.append(r)
        recaps.sort(key=lambda x: x["week_start"])
        RECAPS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = RECAPS_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(recaps[-KEEP:], indent=1), encoding="utf-8")
        os.replace(tmp, RECAPS_PATH)


def stored(week_start: date) -> dict | None:
    return next((x for x in load_all() if x.get("week_start") == week_start.isoformat()), None)


def latest(today: date | None = None) -> dict | None:
    """The review the Today tab shows: Sunday's (once it has gone out)
    through Wednesday. Monday to Wednesday, a missing one is built on the
    spot without the coach's paragraph."""
    today = today or date.today()
    if today.weekday() == 6:
        return stored(week_start_of(today))
    if today.weekday() <= 2:
        start = week_start_of(today) - timedelta(days=7)
        return stored(start) or build(start, today)
    return None

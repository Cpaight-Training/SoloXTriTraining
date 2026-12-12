"""What each planned session actually is: the steps, with the athlete's numbers.

The plan says "climbing intervals, 1 h 15 min"; this turns it into
"15 min warm-up, 5 x 8 min at 186-198 W with 4 min easy, 10 min cool-down".
Deterministic code, not the model, so the same day always shows the same
workout and the numbers come straight from the thresholds:

    bike   watts from the FTP in athlete_thresholds, heart rate from Garmin's
           zone 2 (123-143), effort out of 10 for gym bikes with bad power
    run    heart rate: easy under 140, race effort 150-158, hills 160-170
    swim   metres for a 25 m pool, sized from the athlete's own recent swims
           (metres per minute including rest), paces from their moving pace

Volume comes from the plan: each session is sized to that week's planned
minutes, so deload and taper weeks shrink on their own, and the hard parts
are trimmed further in those weeks.
"""

import csv
from datetime import date
from functools import lru_cache

from tip.config import SEEDS_DIR

BIKE_Z2_HR = (123, 143)
RUN_EASY_MAX_HR = 140
RUN_RACE_HR = (150, 158)
RUN_HILL_HR = (160, 170)
LONG_RUN_MAX_MIN = 105
POOL_M = 25
DEFAULT_SWIM_M_PER_MIN = 39.0   # session metres per minute, rest included
DEFAULT_SWIM_PACE_S = 114       # moving seconds per 100 m
DRILLS = ["catch-up", "fingertip drag", "6-kick switch", "single-arm (25 m each arm)"]


@lru_cache(maxsize=1)
def _ftp_rows() -> tuple[tuple[date, float], ...]:
    path = SEEDS_DIR / "athlete_thresholds.csv"
    if not path.exists():
        return ()
    with path.open(encoding="utf-8") as f:
        rows = [(date.fromisoformat(r["valid_from"]), float(r["ftp_w"]))
                for r in csv.DictReader(f) if (r.get("ftp_w") or "").strip()]
    return tuple(sorted(rows))


def ftp_on(day: date) -> float | None:
    """The FTP in force on a date, from the thresholds seed."""
    ftp = None
    for valid_from, value in _ftp_rows():
        if valid_from <= day:
            ftp = value
    return ftp


def _w(ftp: float | None, low: float, high: float) -> str | None:
    if not ftp:
        return None
    return f"{round(ftp * low)}-{round(ftp * high)} W"


def _r50(metres: float) -> int:
    return max(50, int(round(metres / 50.0)) * 50)


def _pace(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _mins(n: float) -> str:
    n = int(round(n))
    if n < 60:
        return f"{n} min"
    return f"{n // 60} h {n % 60} min" if n % 60 else f"{n // 60} h"


def _easy_week(week_type: str | None) -> bool:
    return week_type in ("deload", "taper", "recovery")


# ---------- swim ----------


def _swim(session: str, minutes: float, week_type: str | None, phase: str | None, week: int | None,
          m_per_min: float, pace_s: float) -> dict:
    total = _r50(minutes * m_per_min)
    easy, steady, strong = _pace(pace_s + 6), _pace(pace_s), _pace(pace_s - 8)
    paces = f"Easy about {easy}/100 m, steady about {steady}, strong about {strong}."
    open_water = (week or 0) >= 29
    s = session.lower()
    steps, summary, notes = [], "", [paces]

    # Every branch sizes its sets to the target, then whatever rounding left
    # over goes into the cool-down, so the steps always add up to the total.
    if "technique" in s:
        drills = 6 if total < 1300 else 8
        wu, cd = 300, 100
        reps = max(2, (total - wu - cd - drills * 50) // 100)
        cd = max(cd, total - wu - drills * 50 - reps * 100)
        total = wu + drills * 50 + reps * 100 + cd
        steps = [
            f"Warm-up {wu} m: 200 easy swim, 100 kick",
            f"Drills {drills} x 50 m = {drills * 50:,} m, 15 s rest: 25 drill, 25 swim. Rotate {', '.join(DRILLS)}",
            f"Main {reps} x 100 m = {reps * 100:,} m steady, 15 s rest: long strokes, breathe every 3"
            + ("; lift your eyes to sight every 6 strokes" if phase != "Base I" else ""),
            f"Cool-down {cd} m easy",
        ]
        summary = f"{total:,} m · drills, then 100s"
    elif "short repeats" in s:
        wu, cd, tail = 300, 100, 400
        fifties = max(4, (total - wu - cd - tail) // 50)
        cd = max(cd, total - wu - tail - fifties * 50)
        total = wu + fifties * 50 + tail + cd
        hard = "steady" if _easy_week(week_type) else f"strong (about {_pace((pace_s - 8) / 2)} each)"
        steps = [
            f"Warm-up {wu} m: 200 easy, 100 kick",
            f"Main {fifties} x 50 m = {fifties * 50:,} m {hard}, 20 s rest",
            f"Then 4 x 100 m = {tail} m easy-steady, 15 s rest",
            f"Cool-down {cd} m easy",
        ]
        summary = f"{total:,} m · {fifties} x 50 {'steady' if _easy_week(week_type) else 'strong'}"
    elif "continuous" in s:
        wu, cd = 300, 200
        rep = 400 if phase == "Build" and not _easy_week(week_type) else 300
        reps = max(2, (total - wu - cd) // rep)
        cd = max(cd, total - wu - reps * rep)
        total = wu + reps * rep + cd
        steps = [
            f"Warm-up {wu} m easy",
            f"Main {reps} x {rep} m = {reps * rep:,} m steady (about {steady}/100 m), 30 s rest: even pace, no fading",
            f"Cool-down {cd} m easy",
        ]
        summary = f"{total:,} m · {reps} x {rep} steady"
    elif "distance" in s:
        wu, cd = 200, 100
        main = total - wu - cd
        reps = 3 if main >= 900 else 2
        each = max(100, main // reps // 50 * 50)
        cd = max(cd, total - wu - reps * each)
        total = wu + reps * each + cd
        steps = [
            f"Warm-up {wu} m easy",
            f"Main {reps} x {each} m = {reps * each:,} m steady (about {steady}/100 m), 30 s rest. "
            "Sight every 6 to 8 strokes, like open water",
            f"Cool-down {cd} m easy",
        ]
        summary = f"{total:,} m · {reps} x {each} steady"
        if open_water:
            notes.append("Race prep: swim this one in your wetsuit if the pool allows.")
    else:  # easy swim
        steps = [f"{total:,} m continuous and easy (about {easy}/100 m). "
                 "Pull buoy for the middle third if you like; it should feel like recovery"]
        summary = f"{total:,} m easy"
    if _easy_week(week_type) and "short repeats" not in s:
        notes.append(f"{week_type.capitalize()} week: keep every length relaxed.")
    return {"summary": summary, "steps": steps, "notes": notes}


# ---------- bike ----------


def _bike(session: str, minutes: float, week_type: str | None, phase: str | None, ftp: float | None) -> dict:
    z2 = _w(ftp, 0.60, 0.70)
    z2_text = f"{z2}, heart rate {BIKE_Z2_HR[0]}-{BIKE_Z2_HR[1]}" if z2 else f"heart rate {BIKE_Z2_HR[0]}-{BIKE_Z2_HR[1]}"
    race = _w(ftp, 0.70, 0.75)
    s = session.lower()
    notes = ["On a gym bike, ignore its watts: ride by heart rate, and by effort for the hard parts."]

    if "climbing" in s:
        if week_type == "taper":
            steps = [
                "Warm-up 15 min easy, with 3 x 1 min fast spin",
                f"3 x 4 min at race effort ({race or 'about 6/10'}), 3 min easy",
                f"3 x 1 min hard ({_w(ftp, 1.0, 1.05) or '8/10'}), 2 min easy",
                "Cool-down the rest easy",
            ]
            summary = "openers: short race-effort pieces"
            notes = []
        else:
            build = phase == "Build" and not _easy_week(week_type)
            work, rest = (10, 5) if build else (8, 4)
            target = _w(ftp, 0.92, 0.97) if build else _w(ftp, 0.88, 0.94)
            reps = max(2, min(6, int((minutes - 25) // (work + rest))))
            if week_type == "deload":
                reps = min(reps, 3)
            cadence = "seated, 70-80 rpm, like a long climb" if build else "85-90 rpm"
            steps = [
                "Warm-up 15 min easy, with 3 x 1 min fast spin",
                f"Main {reps} x {work} min at {target or '7/10 effort'} ({cadence}), {rest} min easy between",
                "Cool-down the rest easy",
            ]
            summary = f"{reps} x {work} min at {target or '7/10'}"
            notes = ["Hard but steady, about 7 out of 10: you could say a few words, not chat."]
    elif "long" in s:
        if _easy_week(week_type) or phase == "Base I":
            steps = [f"{_mins(minutes)} at Zone 2: {z2_text}", "Keep cadence 85-95 and stay seated on climbs"]
            summary = f"{_mins(minutes)} Zone 2"
        else:
            finish = 45 if phase == "Build" else 30
            steps = [
                f"{_mins(minutes - finish)} at Zone 2: {z2_text}",
                f"Last {finish} min at race effort: {race or 'about 6/10'}",
            ]
            summary = f"Zone 2, last {finish} min at race effort"
        if minutes >= 90:
            notes.append("Fuel from 30 min in: 60-80 g of carbs an hour, and drink to thirst. "
                         "Use what you'll race with.")
    else:  # zone 2
        steps = [
            "Warm-up 10 min easy",
            f"{_mins(max(10, minutes - 15))} at Zone 2: {z2_text}, cadence 85-95",
            "Cool-down 5 min easy",
        ]
        summary = f"Zone 2 · {z2 or f'HR {BIKE_Z2_HR[0]}-{BIKE_Z2_HR[1]}'}"
        notes = notes[:1] + ["If heart rate and watts disagree, the lower one caps the ride."]
    return {"summary": summary, "steps": steps, "notes": notes}


# ---------- run ----------


def _run(session: str, minutes: float, week_type: str | None, phase: str | None) -> dict:
    s = session.lower()
    notes = []
    if "vert" in s:
        reps = max(3, min(8, int((minutes - 20) // 5)))
        if week_type == "deload":
            reps = min(reps, 3)
        effort = "moderate, about 6/10" if _easy_week(week_type) else f"strong, heart rate {RUN_HILL_HR[0]}-{RUN_HILL_HR[1]}"
        steps = [
            "Warm-up 10 min easy",
            f"Main {reps} x 3 min uphill (treadmill 8-10% incline), {effort}; 2 min easy on the flat between",
            "Cool-down the rest easy",
        ]
        summary = f"{reps} x 3 min uphill"
        notes.append("Short steps, stand tall, drive the arms. This is for the race's climbs.")
    elif "brick" in s:
        steps = [
            "Straight off the long ride, under 5 min to change",
            "First 5 min easy while your legs come around",
            f"{_mins(max(5, minutes - 8))} at race effort: heart rate {RUN_RACE_HR[0]}-{RUN_RACE_HR[1]}",
            "Last 3 min easy",
        ]
        summary = f"off the bike · race effort {RUN_RACE_HR[0]}-{RUN_RACE_HR[1]}"
        notes.append("The point is legs that turn over after riding, not speed.")
    elif "long" in s:
        # Capped at 1 h 45: the quality comes from race-effort sets inside
        # the run, floating back to Zone 2 between them, not from more time.
        minutes = min(minutes, LONG_RUN_MAX_MIN)
        race = f"race effort, heart rate {RUN_RACE_HR[0]}-{RUN_RACE_HR[1]}"
        z2 = f"Zone 2, under {RUN_EASY_MAX_HR}"
        if week_type == "taper":
            work, rest, cap = 8, 4, 2
        elif phase == "Build" or week_type == "peak":
            work, rest, cap = 12, 5, 3
        elif phase == "Base II":
            work, rest, cap = 6, 4, 5
        else:
            work, rest, cap = 3, 4, 6
        if week_type in ("deload", "recovery"):
            cap = 2
        warm, cool = 20, 10
        reps = max(2, min(cap, int((minutes - warm - cool + rest) // (work + rest))))
        set_block = reps * work + (reps - 1) * rest
        steps = [
            f"Warm-up {warm} min at {z2}",
            f"{reps} x {work} min at {race}, {rest} min back at Zone 2 between",
            f"{_mins(max(cool, minutes - warm - set_block))} at {z2} to finish",
        ]
        summary = f"{_mins(minutes)} · {reps} x {work} min at race effort"
        notes.append("Race effort is the pace you'd hold on race day, not faster. "
                     "Ease back to Zone 2 fully between sets.")
        if minutes >= 75:
            notes.append("After the first 45 min, take 30-60 g of carbs an hour.")
    else:  # easy run
        steps = [f"{_mins(minutes)} easy: heart rate under {RUN_EASY_MAX_HR}. Walk for a minute if it drifts over"]
        if not _easy_week(week_type):
            steps.append("Finish with 4 x 20 s strides (quick and relaxed, not a sprint), walking back between")
        summary = f"easy, under {RUN_EASY_MAX_HR}"
    return {"summary": summary, "steps": steps, "notes": notes}


def describe(discipline: str, session: str, hours: float, *, week_type: str | None = None,
             phase: str | None = None, week: int | None = None, ftp: float | None = None,
             swim_m_per_min: float | None = None, swim_pace_s: float | None = None) -> dict:
    """{'summary', 'steps', 'notes'} for one planned session. Lifts are
    described by the split day (see tip.lifts), not here."""
    minutes = hours * 60
    if discipline == "swim":
        return _swim(session, minutes, week_type, phase, week,
                     swim_m_per_min or DEFAULT_SWIM_M_PER_MIN, swim_pace_s or DEFAULT_SWIM_PACE_S)
    if discipline == "bike":
        return _bike(session, minutes, week_type, phase, ftp)
    if discipline == "run":
        return _run(session, minutes, week_type, phase)
    if discipline == "basketball":
        return {"summary": "league game",
                "steps": ["League game: it counts as hard work for the week"],
                "notes": ["Keep tomorrow's ride at Zone 2, and refuel with carbs and protein after."]}
    return {"summary": "", "steps": [], "notes": []}

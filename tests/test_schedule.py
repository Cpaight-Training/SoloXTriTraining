"""The calendar's lift-day projection and the workout screen: drafts,
finishing a session, and the targets that come back for next time."""

import json
from datetime import date, timedelta

import pytest

from tip import lifts
from tip.web import schedule

TUESDAY = date(2026, 12, 1)   # in the past, so lifts can be logged on it
LIFT_WEEKDAYS = {1, 2, 4, 5}  # Tue, Wed, Fri, Sat (Monday = 0)

SPLIT = {"days": [
    {"name": "Lower A", "exercises": [
        {"name": "Iso Squat", "region": "lower", "tracked": False, "note": "hold 45 s"},
        {"name": "Pendulum Squat", "region": "lower", "tracked": True},
        {"name": "SLDL", "region": "lower", "tracked": True},
    ]},
    {"name": "Upper A", "exercises": [{"name": "Incline Press", "region": "upper", "tracked": True}]},
    {"name": "Lower B", "exercises": [{"name": "Leg Extension", "region": "lower", "tracked": True}]},
    {"name": "Upper B", "exercises": [{"name": "Lat Pulldown", "region": "upper", "tracked": True}]},
]}


@pytest.fixture(autouse=True)
def split_and_plan(monkeypatch):
    lifts.SPLIT_PATH.write_text(json.dumps(SPLIT), encoding="utf-8")
    monkeypatch.setattr(lifts, "_deload_weeks", lambda: [])

    def lift_dates(start, end):
        days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
        return [d for d in days if d.weekday() in LIFT_WEEKDAYS]

    monkeypatch.setattr(schedule, "_lift_dates", lift_dates)


def log(day, split, *exercises):
    return lifts.add([{"name": n, "region": r, "sets": [{"weight_lb": w, "reps": reps}]}
                      for n, r, w, reps in exercises], day, split)


def test_the_rotation_continues_across_the_plans_lift_days():
    week = schedule.project_lift_days(TUESDAY, TUESDAY + timedelta(days=6), logs=[])
    assert [week[d] for d in sorted(week)] == ["Lower A", "Upper A", "Lower B", "Upper B"]

    log(TUESDAY, "Lower A", ("Pendulum Squat", "lower", 225, 4))
    after = schedule.project_lift_days(TUESDAY, TUESDAY + timedelta(days=6))
    assert TUESDAY not in after                         # logged days are not projected
    assert after[TUESDAY + timedelta(days=1)] == "Upper A"


def test_the_workout_opens_on_the_scheduled_day_with_targets_and_untracked_moves():
    w = schedule.workout(TUESDAY, today=TUESDAY)
    assert w["scheduled_day"] == w["day"] == "Lower A"
    assert [e["name"] for e in w["exercises"]] == ["Iso Squat", "Pendulum Squat", "SLDL"]
    assert w["exercises"][0]["untracked"] is True
    assert w["exercises"][1]["next"] is None            # nothing logged yet
    assert w["can_log"] is True
    assert schedule.workout(TUESDAY + timedelta(days=1), today=TUESDAY)["can_log"] is False


def test_a_draft_survives_a_reload_and_only_for_its_own_day():
    schedule.save_draft({"date": TUESDAY.isoformat(), "day": "lower a", "exercises": [
        {"name": "pendulum squat", "sets": [{"weight_lb": "225", "reps": ""}]},
        {"name": "Not In This Day", "sets": [{"weight_lb": 1, "reps": 1}]},
    ]})
    w = schedule.workout(TUESDAY, today=TUESDAY)
    assert w["draft"]["exercises"] == [
        {"name": "Pendulum Squat", "done": False, "sets": [{"weight_lb": 225.0, "reps": None}]}
    ]
    assert schedule.workout(TUESDAY, "Upper A", today=TUESDAY)["draft"] is None

    with pytest.raises(schedule.ScheduleError):
        schedule.save_draft({"date": TUESDAY.isoformat(), "day": "Lower A",
                             "exercises": [{"name": "SLDL", "sets": [{"weight_lb": 5000, "reps": 5}]}]})


def test_finishing_logs_complete_sets_clears_the_draft_and_gives_next_targets():
    body = {"date": TUESDAY.isoformat(), "day": "Lower A", "exercises": [
        {"name": "Iso Squat", "done": True, "sets": []},
        {"name": "Pendulum Squat", "sets": [{"weight_lb": 225, "reps": 6}, {"weight_lb": 205, "reps": 10},
                                            {"weight_lb": 205, "reps": None}]},
        {"name": "SLDL", "sets": [{"weight_lb": None, "reps": None}]},
    ]}
    schedule.save_draft(body)
    result = schedule.finish(body, today=TUESDAY)

    assert result["entry"]["summary"] == "Pendulum Squat 225x6, 205x10"   # blanks and untracked left out
    assert result["entry"]["day"] == "Lower A"
    assert schedule.load_draft() is None
    assert result["next_date"] == (TUESDAY + timedelta(days=7)).isoformat()
    squat = next(e for e in result["next"]["exercises"] if e["name"] == "Pendulum Squat")
    assert squat["next"]["top_set"]["weight_lb"] == 235                    # hit 6: +10 lb lower
    assert squat["next"]["backoff_set"]["weight_lb"] == 210                # 90% of the new top set


def test_finishing_needs_at_least_one_complete_set():
    with pytest.raises(schedule.ScheduleError):
        schedule.finish({"date": TUESDAY.isoformat(), "day": "Lower A",
                         "exercises": [{"name": "SLDL", "sets": [{"weight_lb": 315, "reps": None}]}]},
                        today=TUESDAY)


def test_the_calendar_merges_plan_activities_lifts_and_race_day(monkeypatch):
    race_day = TUESDAY + timedelta(days=4)

    def fake_query(sql, params):
        if "from plan_daily" in sql:
            rows = []
            for n in range(7):
                d = TUESDAY - timedelta(days=1) + timedelta(days=n)
                base = {"date": d, "week": 18, "phase": "Base I", "week_type": "build", "week_note": None}
                rows.append({**base, "discipline": "swim", "session": "technique", "planned_hours": 0.75})
                if d.weekday() in LIFT_WEEKDAYS:
                    rows.append({**base, "discipline": "strength", "session": "lift", "planned_hours": 0.85})
            return rows
        if "from activity_load" in sql:
            return [{"date": TUESDAY, "discipline": "bike", "activity_name": "Zwift", "duration_min": 61.5,
                     "distance_km": 30.123, "load": 60.0}]
        if "from race" in sql:
            return [{"name": "Test Race", "race_date": race_day}]
        return []

    monkeypatch.setattr(schedule, "_query", fake_query)
    log(TUESDAY, "Lower A", ("SLDL", "lower", 375, 5))
    cal = schedule.calendar(TUESDAY - timedelta(days=1), TUESDAY + timedelta(days=5), today=TUESDAY)
    days = {d["date"]: d for d in cal["days"]}

    tue = days[TUESDAY.isoformat()]
    assert tue["lift_day"] == "Lower A" and tue["lifts"][0]["summary"] == "SLDL 375x5"
    assert tue["done"] == [{"discipline": "bike", "name": "Zwift", "minutes": 62, "distance_km": 30.12, "load": 60.0}]
    assert days[(TUESDAY + timedelta(days=1)).isoformat()]["lift_day"] == "Upper A"
    assert days[race_day.isoformat()]["is_race"] and days[race_day.isoformat()]["planned"] == []
    assert cal["race"] == {"name": "Test Race", "date": race_day.isoformat()}

    # Each planned session carries its workout; a lift day lists its exercises.
    swim, lift = tue["planned"]
    assert swim["workout"]["summary"].endswith("drills, then 100s") and swim["workout"]["steps"]
    assert lift["workout"]["summary"] == "Lower A · 3 exercises"
    assert lift["workout"]["steps"] == ["Iso Squat", "Pendulum Squat", "SLDL"]

    with pytest.raises(schedule.ScheduleError):
        schedule.calendar(TUESDAY, TUESDAY + timedelta(days=100))


def test_the_week_review_counts_sessions_and_previews_next_week(monkeypatch):
    from tip.web import recap

    monday = TUESDAY - timedelta(days=1)

    def fake_query(sql, params):
        if "from plan_daily" in sql and "planned_hours" in sql:
            start, end = params
            rows = []
            for n in range((end - start).days + 1):
                d = start + timedelta(days=n)
                week = 18 if d < monday + timedelta(days=7) else 19
                base = {"date": d, "week": week, "phase": "Base I", "week_type": "build" if week == 18 else "deload",
                        "week_note": None}
                if d.weekday() == 6:
                    rows.append({**base, "discipline": "run", "session": "long run", "planned_hours": 1.5})
                if d.weekday() in LIFT_WEEKDAYS:
                    rows.append({**base, "discipline": "strength", "session": "lift", "planned_hours": 0.85})
            return rows
        if "from activity_load" in sql and "activity_name" in sql:
            return [{"date": monday + timedelta(days=6), "discipline": "run", "activity_name": "Long run",
                     "duration_min": 95, "distance_km": 15.0, "load": 80.0}] if params[0] == monday else []
        return []

    monkeypatch.setattr(schedule, "_query", fake_query)
    log(TUESDAY - timedelta(days=7), "Upper B", ("SLDL", "lower", 365, 5))
    log(TUESDAY, "Lower A", ("SLDL", "lower", 375, 5))
    log(TUESDAY + timedelta(days=1), "Upper A", ("Incline Press", "upper", 185, 8))

    r = recap.build(monday, today=monday + timedelta(days=6))
    assert (r["planned"], r["done"]) == (5, 3)            # 4 lifts + long run; Fri and Sat lifts missed
    assert r["missed"] == ["Fri: Lift", "Sat: Lift"]   # past days: no split name
    assert r["hours"]["run"] == [1.5, 1.6]
    assert r["hours"]["strength"] == [3.4, 1.7]         # two logged lifts count their planned time
    sldl = next(x for x in r["lifts"] if x["name"] == "SLDL")
    assert sldl["change"] == "up" and sldl["top"] == "375 x 5"
    assert r["next"]["week"] == 19 and r["next"]["week_type"] == "deload"
    assert r["next"]["key"] == ["Sun: Run long run (1 h 30 min · 2 x 3 min at race effort)"]
    assert r["push"] == "3 of 5 sessions, 3.3 of 4.9 h. Missed 2 lifts. 1 lift up. Next: deload week, 4.9 h."
    assert len(r["push"]) <= recap.PUSH_MAX_CHARS

    recap.save(r)
    assert recap.stored(monday)["week"] == 18
    assert recap.latest(monday + timedelta(days=6)) == recap.stored(monday)   # Sunday: the stored one
    assert recap.latest(monday + timedelta(days=10)) is None                 # Thursday: none


def test_a_lift_with_no_gain_for_three_sessions_is_flagged():
    from tip.web import recap

    for n, reps in enumerate([6, 5, 6, 6]):
        log(TUESDAY - timedelta(days=21 - 7 * n), "Lower A", ("SLDL", "lower", 375, reps))
    sldl = recap.lift_progress(TUESDAY - timedelta(days=1), TUESDAY + timedelta(days=5))[0]
    assert sldl["stalled"] is True and sldl["change"] == "same"

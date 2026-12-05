"""The lift log and the progression rules: top set 4-6, back-off ~10% lighter
for 8-10, +5 lb upper / +10 lb lower, deload weeks at 85% with no back-off."""

from datetime import date, timedelta

import pytest

from tip import coach, lifts

MONDAY = date(2026, 11, 2)


def session(day, *sets):
    return {"date": day.isoformat(), "sets": [{"weight_lb": w, "reps": r} for w, r in sets]}


def nxt(region, *sets):
    return lifts.next_targets([session(MONDAY, *sets)], region, deload=False)


def test_reps_build_first_then_weight():
    assert nxt("upper", (225, 5))["top_set"]["weight_lb"] == 225     # aim for 6 next time
    assert nxt("upper", (225, 6))["top_set"]["weight_lb"] == 230     # +5 upper
    assert nxt("lower", (315, 6))["top_set"]["weight_lb"] == 325     # +10 lower
    assert nxt("upper", (225, 3))["top_set"]["weight_lb"] == 215     # missed: drop ~5%


def test_a_top_set_far_past_the_range_jumps_by_estimated_max():
    # 225 x 10 is roughly a 6-rep max of 250.
    assert nxt("upper", (225, 10))["top_set"]["weight_lb"] == 250


def test_backoff_is_ten_percent_lighter_and_progresses_on_its_own():
    assert nxt("upper", (225, 5))["backoff_set"] == {"weight_lb": 205, "reps": "8-10"}
    assert nxt("upper", (225, 5), (205, 10))["backoff_set"]["weight_lb"] == 210
    assert nxt("upper", (225, 5), (195, 7))["backoff_set"]["weight_lb"] == 195


def test_deload_week_is_one_lighter_set_and_does_not_reset_progress(monkeypatch):
    deload_start = MONDAY + timedelta(days=7)
    monkeypatch.setattr(lifts, "_deload_weeks", lambda: [(deload_start, deload_start + timedelta(days=6))])
    lifts.add([{"name": "Bench Press", "region": "upper", "sets": [{"weight_lb": 225, "reps": 6}]}], MONDAY)

    deload = lifts.targets(deload_start + timedelta(days=1))
    assert deload["deload_week"] is True
    assert deload["exercises"][0]["next"]["top_set"]["weight_lb"] == 195   # 85% of 230
    assert deload["exercises"][0]["next"]["backoff_set"] is None

    lifts.add([{"name": "bench press", "region": "upper", "sets": [{"weight_lb": 195, "reps": 5}]}],
              deload_start + timedelta(days=1))
    after = lifts.targets(deload_start + timedelta(days=7))
    assert after["exercises"][0]["next"]["top_set"]["weight_lb"] == 230    # from the last real session
    assert len(after["exercises"]) == 1                                     # names joined case-insensitively


def test_logging_validates_and_undo_removes_one_entry():
    with pytest.raises(lifts.LiftError):
        lifts.add([{"name": "Squat", "region": "legs", "sets": [{"weight_lb": 315, "reps": 5}]}])
    with pytest.raises(lifts.LiftError):
        lifts.add([{"name": "Squat", "region": "lower", "sets": [{"weight_lb": 315, "reps": 5}]}],
                  date.today() + timedelta(days=1))
    first = lifts.add([{"name": "Squat", "region": "lower", "sets": [{"weight_lb": 315, "reps": 5}]}])
    second = lifts.add([{"name": "Squat", "region": "lower", "sets": [{"weight_lb": 315, "reps": 6}]}])
    assert lifts.summary(second) == "Squat 315x6"
    assert lifts.undo(first["id"]) is True
    assert [e["id"] for e in lifts.load()] == [second["id"]]
    assert lifts.undo(first["id"]) is False


def test_coach_tools_log_and_read_targets():
    logged = []
    tool = coach.lift_log_tool(logged)
    out = tool.call({"exercises": [{"name": "Bench Press", "region": "upper",
                                    "sets": [{"weight_lb": 225, "reps": 6}, {"weight_lb": 205, "reps": 9}]}]})
    assert out.startswith("Saved")
    assert logged[0]["summary"] == "Bench Press 225x6, 205x9"
    assert '"weight_lb": 230' in coach.lift_targets.call({"exercise": "bench press"})
    assert tool.call({"exercises": [{"name": "Bench", "region": "upper", "sets": []}]}).startswith("Not saved")


def test_split_days_list_in_order_and_rotate(monkeypatch):
    import json
    monkeypatch.setattr(lifts, "_deload_weeks", lambda: [])
    lifts.SPLIT_PATH.write_text(json.dumps({"days": [
        {"name": "Lower A", "exercises": [
            {"name": "ISO Squat", "region": "lower", "tracked": False, "note": "2 x 10 s hold"},
            {"name": "SLDL", "region": "lower", "tracked": True},
            {"name": "Leg Press", "region": "lower", "tracked": True}]},
        {"name": "Upper A", "exercises": [{"name": "Bench Press", "region": "upper", "tracked": True}]},
    ]}), encoding="utf-8")
    assert lifts.next_split_day() == "Lower A"
    lifts.add([{"name": "SLDL", "region": "lower", "sets": [{"weight_lb": 375, "reps": 5}]}], MONDAY, "lower a")
    assert lifts.next_split_day() == "Upper A"

    day = lifts.targets(MONDAY, split="Lower A")
    assert [e["name"] for e in day["exercises"]] == ["ISO Squat", "SLDL", "Leg Press"]
    assert day["exercises"][0]["untracked"] is True
    assert day["exercises"][1]["next"]["top_set"]["weight_lb"] == 375
    assert day["exercises"][2]["next"] is None                      # nothing logged yet
    with pytest.raises(lifts.LiftError):
        lifts.add([{"name": "SLDL", "region": "lower", "sets": [{"weight_lb": 375, "reps": 5}]}], MONDAY, "Arms")

    lifts.add([{"name": "Bench Press", "region": "upper", "sets": [{"weight_lb": 225, "reps": 5}]}], MONDAY, "Upper A")
    assert lifts.next_split_day() == "Lower A"                      # wraps around

"""Weight trend, goal pace and the daily fuel targets, on synthetic data.

The setup: every day burns 3,000 kcal outside workouts (Garmin BMR 2,400),
and the athlete runs 2.5 h every Monday. Today is Wednesday 2026-02-04. The
goal is 190 lb by 2026-02-28, with a taper week starting 2026-02-16.
"""

import math
import shutil
from datetime import date, timedelta

import duckdb
import pytest

from tip import config, load, profile
from tests.test_analytics import land

TODAY = date(2026, 2, 4)
FIRST = date(2025, 12, 1)


def land_day(raw_dir, day, complete=True):
    key = day.isoformat()
    land(raw_dir, "stats", key, {
        "restingHeartRate": 45, "totalKilocalories": 3000.0, "activeKilocalories": 600.0,
        "bmrKilocalories": 2400.0, "restingCaloriesFromActivity": 0.0,
    }, complete)
    land(raw_dir, "sleep", key, {"dailySleepDTO": {"sleepTimeSeconds": 8 * 3600}}, complete)
    land(raw_dir, "hrv", key, {"hrvSummary": {"lastNightAvg": 60, "status": "BALANCED"}}, complete)


def land_weight(raw_dir, day, lb):
    land(raw_dir, "weight", day.isoformat(), {"allWeightMetrics": [{"weight": lb / 2.20462 * 1000}]})


@pytest.fixture
def athlete(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    seeds = tmp_path / "seeds"
    shutil.copytree(config.SEEDS_DIR, seeds)
    (seeds / "sport_map.csv").write_text("garmin_type,discipline,is_triathlon\nrunning,run,true\n", encoding="utf-8")
    (seeds / "athlete_thresholds.csv").write_text(
        "valid_from,resting_hr,max_hr,lthr,ftp_w,source\n2025-01-01,40,190,160,,test\n", encoding="utf-8")
    weeks = ["week,week_start,phase,week_type,volume_factor,note"]
    start = date(2025, 12, 1)
    for n in range(12):
        ws = start + timedelta(weeks=n)
        kind = "taper" if ws == date(2026, 2, 16) else "build"
        weeks.append(f"{n + 1},{ws},Base,{kind},1.0,")
    (seeds / "plan_weeks.csv").write_text("\n".join(weeks) + "\n", encoding="utf-8")
    (seeds / "plan_template.csv").write_text(
        "week_from,week_to,weekday,discipline,session,hours_start,hours_end\n1,12,1,run,long run,2.5,2.5\n",
        encoding="utf-8")
    (seeds / "race.csv").write_text("name,race_date,bike_km,bike_climb_m\nTest,2026-03-07,90,1000\n", encoding="utf-8")

    day = FIRST
    while day <= TODAY:
        land_day(raw, day, complete=day < TODAY)
        if day.weekday() == 0:
            land(raw, "activities", f"r{day}", {
                "activityId": int(day.strftime("%Y%m%d")), "startTimeLocal": f"{day} 07:00:00",
                "activityType": {"typeKey": "running"}, "duration": 2.5 * 3600, "averageHR": 140.0,
                "calories": 2000.0,
            })
        day += timedelta(days=1)
    land_weight(raw, date(2026, 1, 1), 205.0)
    land_weight(raw, date(2026, 2, 3), 200.0)
    land_weight(raw, TODAY, 200.0)

    db = tmp_path / "warehouse.duckdb"
    monkeypatch.setattr(load, "RAW_DIR", raw)
    monkeypatch.setattr(load, "SEEDS_DIR", seeds)
    monkeypatch.setattr(load, "DB_PATH", db)
    profile.save(profile.validate({"target_weight_lb": 190, "target_date": "2026-02-28"}))
    load.run()
    return raw, db


def rows(db, sql):
    with duckdb.connect(str(db), read_only=True) as con:
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def test_weight_trend_follows_the_time_between_weigh_ins(athlete):
    _, db = athlete
    trend = {r["date"]: r["trend_lb"] for r in rows(db, "select * from weight_trend")}
    after_33_days = 205 + (1 - math.exp(-33 / 10)) * (200 - 205)
    after_1_more = after_33_days + (1 - math.exp(-1 / 10)) * (200 - after_33_days)
    assert trend[date(2026, 2, 3)] == pytest.approx(after_33_days, abs=0.06)
    assert trend[TODAY] == pytest.approx(after_1_more, abs=0.06)


def test_goal_pace_is_capped_and_ends_at_the_taper(athlete):
    _, db = athlete
    [s] = rows(db, "select * from weight_status")
    assert s["deficit_end"] == date(2026, 2, 16)
    assert s["days_since_weigh_in"] == 0
    assert s["required_lb_per_week"] > s["max_lb_per_week"]          # 10 lb in 12 days
    assert s["planned_lb_per_week"] == s["max_lb_per_week"]          # so the cap applies
    assert s["max_lb_per_week"] == pytest.approx(0.0075 * s["trend_lb"], abs=0.01)
    assert "faster than" in s["pace_note"]


def test_energy_baseline_is_the_non_exercise_median(athlete):
    _, db = athlete
    [b] = rows(db, "select * from energy_baseline")
    assert b["non_exercise_kcal"] == 3000 and b["bmr_kcal"] == 2400


def test_rest_day_deficit_is_capped_at_a_fifth_of_the_burn(athlete):
    _, db = athlete
    today = rows(db, "select * from nutrition_daily where is_today")[0]
    assert today["expected_training_h"] == 0
    assert today["burn_kcal"] == 3000
    assert today["deficit_kcal"] == 600           # goal pace wants ~750; 20% cap wins
    assert today["target_kcal"] == 2400
    kg = 190 / 2.20462                            # goal weight, below the current trend
    assert today["protein_g"] == round(1.8 * kg / 5) * 5
    assert today["carbs_g_per_kg"] == 2.0
    assert today["session_carbs_g_per_h"] == 0


def test_long_days_are_fully_fuelled(athlete):
    _, db = athlete
    monday = rows(db, "select * from nutrition_daily where date = '2026-02-09'")[0]
    assert monday["expected_training_h"] == 2.5
    assert monday["deficit_kcal"] <= 0
    assert monday["carbs_g_per_kg"] == 6.0
    assert monday["session_carbs_g_per_h"] == 75
    # workout calories minus the BMR share of 2.5 h, on top of the day's base
    assert monday["burn_kcal"] == round(3000 + 2000 - 2400 / 24 * 2.5, -1)


def test_macros_add_up_to_the_target(athlete):
    _, db = athlete
    for day in rows(db, "select * from nutrition_daily"):
        total = day["protein_g"] * 4 + day["carbs_g"] * 4 + day["fat_g"] * 9
        assert total == pytest.approx(day["target_kcal"], abs=60)   # macros round to 5 g


def test_without_a_goal_the_targets_are_maintenance(athlete):
    _, db = athlete
    profile.save(profile.validate({}))
    load.run()
    for day in rows(db, "select deficit_kcal from nutrition_daily"):
        assert day["deficit_kcal"] <= 0
    [s] = rows(db, "select pace_note from weight_status")
    assert s["pace_note"] == "no weight goal set"
    assert rows(db, "select * from weight_pace_from_targets") == []


def test_profile_validation():
    with pytest.raises(profile.ProfileError):
        profile.validate({"target_weight_lb": 30})
    with pytest.raises(profile.ProfileError):
        profile.validate({"reminder_time": "7pm"})
    with pytest.raises(profile.ProfileError):
        profile.validate({"weigh_in_days": [7]})
    with pytest.raises(profile.ProfileError):
        profile.validate({"is_admin": True})
    p = profile.validate({"target_weight_lb": "180", "weigh_in_days": [4, 0, 0], "reminder_time": "7:05"})
    assert (p.target_weight_lb, p.weigh_in_days, p.reminder_time) == (180.0, [0, 4], "07:05")


def test_before_the_cut_starts_targets_are_maintenance(athlete):
    _, db = athlete
    profile.save(profile.validate({"target_weight_lb": 190, "target_date": "2026-02-28", "cut_start": "2026-02-07"}))
    load.run()
    days = {r["date"]: r for r in rows(db, "select * from nutrition_daily")}
    assert days[TODAY]["before_cut"] and days[TODAY]["deficit_kcal"] <= 0
    assert days[TODAY]["cut_deficit_kcal"] == 600            # what it will be once cutting
    assert not days[date(2026, 2, 7)]["before_cut"]
    assert days[date(2026, 2, 7)]["deficit_kcal"] == 600
    [s] = rows(db, "select cut_start, weeks_left from weight_status")
    assert s["cut_start"] == date(2026, 2, 7)
    assert s["weeks_left"] == round((date(2026, 2, 16) - date(2026, 2, 7)).days / 7, 1)
    [p] = rows(db, "select * from weight_pace_from_targets")
    assert p["lb_per_week"] > 0                               # projected from the cut, not from today

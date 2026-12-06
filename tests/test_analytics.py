"""Tests for the analytics layer, on synthetic data with known answers.

Test thresholds: resting HR 40, threshold HR 160, so the reserve is 120 bpm
and one hour at 160 bpm must score exactly 100.
"""

import json
import shutil
from datetime import date, timedelta

import duckdb
import pytest

from tip import checks, config, load

START = date(2026, 1, 1)


def land(raw_dir, endpoint, key, payload, complete=True):
    folder = raw_dir / endpoint
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{key}.json").write_text(
        json.dumps(
            {
                "source": "garmin",
                "endpoint": endpoint,
                "key": key,
                "fetched_at": "2026-06-01T12:00:00+00:00",
                "complete": complete,
                "payload": payload,
            }
        ),
        encoding="utf-8",
    )


def land_run(raw_dir, activity_id, day, minutes=60, avg_hr=160):
    land(
        raw_dir,
        "activities",
        str(activity_id),
        {
            "activityId": activity_id,
            "startTimeLocal": f"{day} 07:00:00",
            "activityType": {"typeKey": "running"},
            "duration": minutes * 60.0,
            "averageHR": float(avg_hr),
            "hrTimeInZone_2": minutes * 60.0 * 0.75,
            "hrTimeInZone_4": minutes * 60.0 * 0.25,
        },
    )


@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    raw_dir = tmp_path / "raw"
    seeds_dir = tmp_path / "seeds"
    shutil.copytree(config.SEEDS_DIR, seeds_dir)  # real plan seeds, test thresholds
    (seeds_dir / "sport_map.csv").write_text(
        "garmin_type,discipline,is_triathlon\nrunning,run,true\n", encoding="utf-8"
    )
    (seeds_dir / "athlete_thresholds.csv").write_text(
        "valid_from,resting_hr,max_hr,lthr,ftp_w,source\n2025-01-01,40,190,160,,test\n",
        encoding="utf-8",
    )
    db_path = tmp_path / "warehouse.duckdb"
    monkeypatch.setattr(load, "RAW_DIR", raw_dir)
    monkeypatch.setattr(load, "SEEDS_DIR", seeds_dir)
    monkeypatch.setattr(load, "DB_PATH", db_path)
    monkeypatch.setattr(checks, "DB_PATH", db_path)
    return raw_dir, db_path


@pytest.fixture
def small_plan(warehouse, tmp_path):
    """A three-week plan: one long run growing 1 h -> 2 h, week 2 a deload.

    Weeks start Monday 2025-12-29. The race is Saturday of week 3.
    """
    seeds_dir = tmp_path / "seeds"
    (seeds_dir / "plan_weeks.csv").write_text(
        "week,week_start,phase,week_type,volume_factor,note\n"
        "1,2025-12-29,Base,build,1.0,\n"
        "2,2026-01-05,Base,deload,0.6,\n"
        "3,2026-01-12,Base,build,1.0,\n",
        encoding="utf-8",
    )
    (seeds_dir / "plan_template.csv").write_text(
        "week_from,week_to,weekday,discipline,session,hours_start,hours_end\n"
        "1,3,7,run,long run,1.0,2.0\n",
        encoding="utf-8",
    )
    (seeds_dir / "race.csv").write_text(
        "name,race_date,bike_km,bike_climb_m\nTest Race,2026-01-17,90,1000\n",
        encoding="utf-8",
    )
    return warehouse


def query(db_path, sql):
    with duckdb.connect(str(db_path), read_only=True) as con:
        return con.execute(sql).fetchall()


def test_one_hour_at_threshold_scores_100(warehouse):
    raw_dir, db_path = warehouse
    land_run(raw_dir, 1, START, minutes=60, avg_hr=160)
    land_run(raw_dir, 2, START, minutes=60, avg_hr=100)  # half the reserve
    land_run(raw_dir, 3, START, minutes=30, avg_hr=40)   # at resting HR
    load.run()
    rows = query(db_path, "select activity_id, load from activity_load order by 1")
    assert rows == [(1, 100.0), (2, 25.0), (3, 0.0)]


def test_fitness_matches_the_recursive_definition(warehouse):
    raw_dir, db_path = warehouse
    days = 10
    for i in range(days):
        land_run(raw_dir, i + 1, START + timedelta(days=i))  # 100 load a day
    load.run()

    # Reference: the textbook recursion from a zero start.
    ctl = atl = 0.0
    expected = []
    for _ in range(days):
        tsb = ctl - atl
        ctl += (100 - ctl) / 42
        atl += (100 - atl) / 7
        expected.append((round(ctl, 1), round(atl, 1), round(tsb, 1)))

    rows = query(
        db_path,
        "select ctl, atl, tsb from fitness_daily where scope = 'run' order by date",
    )
    assert rows[0][2] is None  # no form value before there is a yesterday
    assert [r[:2] for r in rows] == [e[:2] for e in expected]
    assert [r[2] for r in rows[1:]] == [e[2] for e in expected[1:]]


def test_rest_days_exist_and_decay_fitness(warehouse):
    raw_dir, db_path = warehouse
    land_run(raw_dir, 1, START)
    land_run(raw_dir, 2, START + timedelta(days=2))
    load.run()
    rows = query(
        db_path,
        "select date::varchar, load, sessions from daily_load "
        "where scope = 'run' order by date",
    )
    assert rows == [
        ("2026-01-01", 100.0, 1),
        ("2026-01-02", 0.0, 0),
        ("2026-01-03", 100.0, 1),
    ]
    ctl = query(db_path, "select ctl from fitness_daily where scope = 'run' order by date")
    assert ctl[1][0] < ctl[0][0]


def test_intensity_split(warehouse):
    raw_dir, db_path = warehouse
    land_run(raw_dir, 1, START)  # 75% in zone 2, 25% in zone 4
    load.run()
    rows = query(db_path, "select pct_easy, pct_moderate, pct_hard from weekly_intensity")
    assert rows == [(75.0, 0.0, 25.0)]


def test_readiness_goes_red_when_resting_hr_jumps(warehouse):
    raw_dir, db_path = warehouse
    for i in range(20):
        day = START + timedelta(days=i)
        land(raw_dir, "stats", day.isoformat(), {"restingHeartRate": 42})
    spike = START + timedelta(days=20)
    land(raw_dir, "stats", spike.isoformat(), {"restingHeartRate": 53})
    land_run(raw_dir, 1, START)
    load.run()
    rows = query(
        db_path,
        "select signal, reasons, rhr_baseline from readiness_daily order by date desc limit 2",
    )
    assert rows[0] == ("red", "resting HR +11 over 28-day baseline", 42.0)
    assert rows[1][0] == "green"


def test_readiness_amber_on_unbalanced_hrv(warehouse):
    raw_dir, db_path = warehouse
    land(raw_dir, "stats", START.isoformat(), {"restingHeartRate": 42})
    land(raw_dir, "hrv", START.isoformat(), {"hrvSummary": {"status": "UNBALANCED"}})
    load.run()
    assert query(db_path, "select signal, reasons from readiness_daily") == [
        ("amber", "HRV status UNBALANCED")
    ]


def test_plan_hours_interpolate_and_scale(small_plan):
    raw_dir, db_path = small_plan
    land_run(raw_dir, 1, START)
    load.run()
    rows = query(db_path, "select week, planned_hours from plan_weekly order by week")
    # 1.0 h -> 2.0 h across three weeks; the middle week is a 60% deload
    assert rows == [(1, 1.0), (2, 0.9), (3, 2.0)]


def test_plan_vs_actual(small_plan):
    raw_dir, db_path = small_plan
    land_run(raw_dir, 1, START, minutes=30)  # Thursday of week 1
    load.run()
    rows = query(
        db_path,
        "select week, planned_hours, actual_hours, gap_hours, pct_of_plan, in_progress "
        "from plan_vs_actual order by week",
    )
    # Data ends on that Thursday, so week 1 is still in progress and later
    # weeks have not started.
    assert rows == [(1, 1.0, 0.5, -0.5, 50.0, True)]


def test_projection_runs_to_race_day_and_matches_the_recursion(small_plan):
    raw_dir, db_path = small_plan
    land_run(raw_dir, 1, START)
    load.run()

    series = query(
        db_path,
        "select date::varchar, load, ctl, is_projected from fitness_series "
        "where scope = 'run' order by date",
    )
    assert series[0] == ("2026-01-01", 100.0, 2.4, False)
    assert series[-1][0] == "2026-01-17"                # runs through race day
    assert series[-1][1] == 0.0                         # no training load on race day
    assert all(row[3] for row in series[1:])            # everything after day 1 is plan
    assert all(row[1] > 0 for row in series[1:-1])      # the plan supplies load

    ctl = 0.0
    for _, day_load, got_ctl, _ in series:
        ctl += (day_load - ctl) / 42
        assert got_ctl == pytest.approx(ctl, abs=0.06)

    race = query(
        db_path,
        "select race, race_date::varchar, ctl_race_day, tsb_race_day "
        "from race_day_projection where scope = 'run'",
    )
    assert race[0][:2] == ("Test Race", "2026-01-17")
    assert race[0][2] == series[-1][2]
    assert race[0][3] is not None


def test_streaks_count_consecutive_days_with_the_same_value(warehouse):
    raw_dir, db_path = warehouse
    statuses = ["BALANCED", "LOW", "LOW", "LOW", "BALANCED", "LOW"]
    for i, status in enumerate(statuses):
        day = (START + timedelta(days=i)).isoformat()
        land(raw_dir, "stats", day, {"restingHeartRate": 42})
        land(raw_dir, "hrv", day, {"hrvSummary": {"status": status}})
    land_run(raw_dir, 1, START)
    load.run()
    rows = query(
        db_path,
        "select signal, signal_streak_days, hrv_status_streak_days from readiness_daily order by date",
    )
    assert rows == [
        ("green", 1, 1),
        ("red", 1, 1),
        ("red", 2, 2),
        ("red", 3, 3),
        ("green", 1, 1),
        ("red", 1, 1),
    ]


def land_ride_without_hr(raw_dir, activity_id, day, minutes=60):
    """A Zwift ride whose file has no heart rate: Zwift reports 0 bpm and 0 s in every zone."""
    land(raw_dir, "activities", str(activity_id), {
        "activityId": activity_id,
        "startTimeLocal": f"{day} 07:00:00",
        "startTimeGMT": f"{day} 13:00:00",
        "activityType": {"typeKey": "running"},
        "duration": minutes * 60.0,
        "averageHR": 0.0, "maxHR": 0.0,
        "hrTimeInZone_1": 0.0, "hrTimeInZone_2": 0.0, "hrTimeInZone_3": 0.0,
        "avgPower": 140.0,
    })


def land_watch_log(raw_dir, day, during):
    """The watch's all-day log: a sample every 2 minutes from 12:00 to 15:00 UTC,
    `during(minute)` bpm inside the 13:00-14:00 ride and 60 bpm outside it."""
    from datetime import datetime, timezone
    base = datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc)
    values = []
    for m in range(0, 181, 2):
        bpm = during(m - 60) if 60 <= m <= 120 else 60
        values.append([int((base + timedelta(minutes=m)).timestamp() * 1000), bpm])
    land(raw_dir, "heart_rate", day.isoformat(), {"heartRateValues": values})
    land(raw_dir, "hr_zones", day.isoformat(), [{
        "sport": "DEFAULT", "zone1Floor": 100, "zone2Floor": 120, "zone3Floor": 140,
        "zone4Floor": 150, "zone5Floor": 170,
    }])


def test_missing_ride_heart_rate_comes_from_the_watch_log(warehouse):
    raw_dir, db_path = warehouse
    land_ride_without_hr(raw_dir, 1, START)
    # first half of the ride at 130 (zone 2), second half at 145 (zone 3)
    land_watch_log(raw_dir, START, lambda minute: 130 if minute < 30 else 145)
    load.run()
    [(avg_hr, max_hr, source, z2, z3, load_)] = query(
        db_path, "select avg_hr, max_hr, hr_source, z2_min, z3_min, load from activity_load")
    assert source == "watch_all_day"
    assert max_hr == 145
    assert 130 < avg_hr < 145
    assert z2 + z3 == 60 and 25 <= z2 <= 30
    assert load_ == round(((avg_hr - 40) / 120) ** 2 * 100, 1)


def test_a_ride_with_no_heart_rate_anywhere_is_missing_not_zero(warehouse):
    raw_dir, db_path = warehouse
    land_ride_without_hr(raw_dir, 1, START)
    land_run(raw_dir, 2, START + timedelta(days=1))  # so the warehouse has a recorded workout too
    load.run()
    [(avg_hr, source, load_)] = query(
        db_path, "select avg_hr, hr_source, load from activity_load where activity_id = 1")
    assert (avg_hr, source, load_) == (None, None, None)
    assert not checks.run()  # flagged, not silently scored as zero


def test_a_few_watch_samples_cannot_stand_in_for_a_ride(warehouse):
    raw_dir, db_path = warehouse
    land_ride_without_hr(raw_dir, 1, START)
    # only the first 10 minutes of the ride have readings
    land_watch_log(raw_dir, START, lambda minute: 130 if minute <= 10 else None)
    load.run()
    assert query(db_path, "select hr_source from activity_load") == [(None,)]


def test_extract_fetches_the_watch_log_only_for_workouts_without_hr(tmp_path, monkeypatch):
    from tip import extract

    monkeypatch.setattr(extract, "RAW_DIR", tmp_path)
    monkeypatch.setattr(extract, "POLITE_DELAY_S", 0)
    asked = []

    class FakeGarmin:
        def get_heart_rates(self, day):
            asked.append(day)
            return {"heartRateValues": []}

    activities = [
        {"activityId": 1, "startTimeLocal": "2026-01-01 07:00:00", "averageHR": 140.0},
        {"activityId": 2, "startTimeLocal": "2026-01-02 07:00:00", "averageHR": 0.0},
        {"activityId": 3, "startTimeLocal": "2026-01-03 07:00:00"},
    ]
    assert extract.extract_heart_rate_gaps(FakeGarmin(), activities) == 2
    assert asked == ["2026-01-02", "2026-01-03"]
    # past days are complete and not fetched again
    assert extract.extract_heart_rate_gaps(FakeGarmin(), activities) == 0


def test_rides_with_power_use_ftp_once_one_is_on_file(warehouse, tmp_path):
    """Normalized power / FTP replaces heart rate for rides from the FTP's
    date; earlier rides, rides without power, and runs keep heart rate."""
    raw_dir, db_path = warehouse
    seeds_dir = tmp_path / "seeds"
    (seeds_dir / "sport_map.csv").write_text(
        "garmin_type,discipline,is_triathlon\nrunning,run,true\nvirtual_ride,bike,true\n",
        encoding="utf-8",
    )
    (seeds_dir / "athlete_thresholds.csv").write_text(
        "valid_from,resting_hr,max_hr,lthr,ftp_w,source\n"
        "2025-01-01,40,190,160,,test\n"
        "2026-01-03,40,190,160,200,test\n",
        encoding="utf-8",
    )

    def ride(activity_id, day, norm_power=None):
        payload = {
            "activityId": activity_id,
            "startTimeLocal": f"{day} 07:00:00",
            "activityType": {"typeKey": "virtual_ride"},
            "duration": 3600.0,
            "averageHR": 100.0,  # half the reserve: 25 by heart rate
        }
        if norm_power is not None:
            payload["normPower"] = norm_power
        land(raw_dir, "activities", str(activity_id), payload)

    ride(1, START, norm_power=200.0)                       # before the FTP
    ride(2, START + timedelta(days=2), norm_power=200.0)   # one hour at FTP
    ride(3, START + timedelta(days=2), norm_power=150.0)   # IF 0.75
    ride(4, START + timedelta(days=2))                     # gym bike, no power
    land_run(raw_dir, 5, START + timedelta(days=2), avg_hr=160)
    load.run()
    rows = query(db_path, "select activity_id, load_source, load from activity_load order by 1")
    assert rows == [
        (1, "heart_rate", 25.0),
        (2, "power", 100.0),
        (3, "power", 56.3),
        (4, "heart_rate", 25.0),
        (5, "heart_rate", 100.0),
    ]

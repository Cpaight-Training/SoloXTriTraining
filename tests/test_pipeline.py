"""End-to-end test of load + checks on synthetic raw files (no real data)."""

import json

import duckdb
import pytest

from tip import checks, load


def land(raw_dir, endpoint, key, payload, complete=True):
    folder = raw_dir / endpoint
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{key}.json").write_text(
        json.dumps(
            {
                "source": "garmin",
                "endpoint": endpoint,
                "key": key,
                "fetched_at": "2026-01-03T12:00:00+00:00",
                "complete": complete,
                "payload": payload,
            }
        ),
        encoding="utf-8",
    )


def activity(activity_id, type_key, start="2026-01-01 07:00:00"):
    return {
        "activityId": activity_id,
        "startTimeLocal": start,
        "startTimeGMT": start,
        "activityType": {"typeKey": type_key},
        "activityName": "test",
        "duration": 3600.0,
        "distance": 10000.0,
        "averageHR": 140.0,
    }


@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    raw_dir = tmp_path / "raw"
    db_path = tmp_path / "warehouse.duckdb"
    monkeypatch.setattr(load, "RAW_DIR", raw_dir)
    monkeypatch.setattr(load, "DB_PATH", db_path)
    monkeypatch.setattr(checks, "DB_PATH", db_path)
    return raw_dir, db_path


def query(db_path, sql):
    with duckdb.connect(str(db_path), read_only=True) as con:
        return con.execute(sql).fetchall()


def test_activity_is_typed_and_mapped(warehouse):
    raw_dir, db_path = warehouse
    land(raw_dir, "activities", "1", activity(1, "treadmill_running"))
    load.run()
    rows = query(
        db_path,
        "select discipline, is_triathlon, duration_min, distance_km from activities",
    )
    assert rows == [("run", True, 60.0, 10.0)]


def test_unknown_type_is_kept_and_flagged(warehouse):
    raw_dir, db_path = warehouse
    land(raw_dir, "activities", "1", activity(1, "underwater_hockey"))
    load.run()
    assert query(db_path, "select discipline from activities") == [("other",)]
    assert query(db_path, "select garmin_type from unmapped_types") == [
        ("underwater_hockey",)
    ]
    assert checks.run() is False


def test_today_is_flagged_incomplete(warehouse):
    raw_dir, db_path = warehouse
    for endpoint, payload in [
        ("stats", {"restingHeartRate": 42}),
        ("sleep", {"dailySleepDTO": {"sleepTimeSeconds": 28800}}),
        ("hrv", {"hrvSummary": {"lastNightAvg": 100, "status": "BALANCED"}}),
    ]:
        land(raw_dir, endpoint, "2026-01-01", payload, complete=True)
        land(raw_dir, endpoint, "2026-01-02", payload, complete=False)
    load.run()
    rows = query(
        db_path,
        "select date::varchar, resting_hr, sleep_hours, hrv_last_night, is_complete "
        "from daily_wellness order by date",
    )
    assert rows == [
        ("2026-01-01", 42, 8.0, 100, True),
        ("2026-01-02", 42, 8.0, 100, False),
    ]


def test_empty_raw_dir_builds_empty_warehouse(warehouse):
    _, db_path = warehouse
    load.run()
    assert query(db_path, "select count(*) from activities") == [(0,)]
    assert query(db_path, "select count(*) from daily_wellness") == [(0,)]

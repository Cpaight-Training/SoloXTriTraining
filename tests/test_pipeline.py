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


# ---------- coach tools (no API calls) ----------


def test_coach_query_guard():
    from tip.coach import check_query

    assert check_query("select 1") is None
    assert check_query("  WITH x AS (select 1) select * from x;") is None
    assert check_query("-- a comment\nselect 1") is None
    assert check_query("") is not None
    assert check_query("drop table activities") is not None
    assert check_query("select 1; drop table activities") is not None
    assert check_query("/* select */ delete from activities") is not None


def test_coach_tools_read_the_warehouse_and_nothing_else(warehouse, monkeypatch, tmp_path):
    from tip import coach

    raw_dir, db_path = warehouse
    land(raw_dir, "activities", "1", activity(1, "running"))
    land(raw_dir, "stats", "2026-01-01", {"restingHeartRate": 42})
    load.run()
    monkeypatch.setattr(coach, "DB_PATH", db_path)

    status = json.loads(coach.get_status.call({}))
    assert status["as_of"] == "2026-01-01"
    assert status["workouts_last_7_days"][0]["discipline"] == "run"
    assert status["readiness_last_7_days"][0]["resting_hr"] == 42

    result = json.loads(coach.run_sql.call({"query": "select count(*) as n from activities"}))
    assert result == {"columns": ["n"], "rows": [[1]], "truncated": False}

    # Writes are refused before they reach the database.
    assert coach.run_sql.call({"query": "delete from activities"}).startswith("Query refused")

    # A SELECT cannot be used to read files from disk.
    secret = tmp_path / "secret.txt"
    secret.write_text("do not read me", encoding="utf-8")
    leaked = coach.run_sql.call({"query": f"select * from read_text('{secret.as_posix()}')"})
    assert leaked.startswith("SQL error")
    assert "do not read me" not in leaked

    # Large results are capped.
    big = json.loads(coach.run_sql.call({"query": "select * from range(1000)"}))
    assert len(big["rows"]) == 200 and big["truncated"] is True


def test_eval_and_coach_can_read_the_same_file_at_once(warehouse, monkeypatch):
    """The eval computes answers while the coach queries the same frozen file."""
    import threading

    from tip import coach, evaluate

    raw_dir, db_path = warehouse
    land(raw_dir, "activities", "1", activity(1, "running"))
    load.run()
    monkeypatch.setattr(coach, "DB_PATH", db_path)
    case = {"id": "t", "grader": "numbers", "sql": "select count(*) as n from activities",
            "expect": [{"column": "n", "tol": 0}]}

    failures = []

    def worker():
        try:
            for _ in range(20):
                assert evaluate.resolve(case, db_path)["expected"][0]["value"] == 1
                assert "Connection" not in coach.run_sql.call({"query": "select 1 as x"})
        except Exception as exc:  # collected and reported below
            failures.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert failures == []


def test_every_module_imports():
    """A syntax error in a module nothing else imports (the command line, say)
    would otherwise pass every other test and only fail in production."""
    import importlib
    import pkgutil

    import tip

    for module in pkgutil.walk_packages(tip.__path__, "tip."):
        importlib.import_module(module.name)

"""Load: rebuild the DuckDB warehouse from the raw JSON files.

The warehouse is disposable. Every run recreates it from data/raw, so the raw
files are the only state that matters and a bad transform is fixed by editing
SQL and re-running.

Layers
------
raw_*   one row per raw file: envelope columns + the payload as JSON
stg_*   views that pull typed columns out of the JSON (one per endpoint)
core    activities, daily_wellness: the tables everything else queries
marts   daily_load, fitness_daily, weekly_*, readiness_daily: the answers
"""

import os
import time

import duckdb

from tip.config import DB_PATH, RAW_DIR, SEEDS_DIR, SQL_DIR

RAW_ENDPOINTS = [
    "activities", "stats", "sleep", "hrv", "weight", "lactate_threshold", "heart_rate", "hr_zones",
]

ENVELOPE_COLUMNS = """{
    source: 'VARCHAR',
    endpoint: 'VARCHAR',
    key: 'VARCHAR',
    fetched_at: 'TIMESTAMPTZ',
    complete: 'BOOLEAN',
    payload: 'JSON'
}"""

EMPTY_RAW = """
    select
        null::varchar as source, null::varchar as endpoint, null::varchar as key,
        null::timestamptz as fetched_at, null::boolean as complete,
        null::json as payload
    where false
"""


def _load_raw(con: duckdb.DuckDBPyConnection) -> None:
    for endpoint in RAW_ENDPOINTS:
        folder = RAW_DIR / endpoint
        if folder.exists() and any(folder.glob("*.json")):
            glob = (folder / "*.json").as_posix()
            source = f"select * from read_json('{glob}', columns={ENVELOPE_COLUMNS})"
        else:
            source = EMPTY_RAW
        con.execute(f"create or replace table raw_{endpoint} as {source}")


def _load_seeds(con: duckdb.DuckDBPyConnection) -> None:
    for csv_path in sorted(SEEDS_DIR.glob("*.csv")):
        con.execute(
            f"create or replace table {csv_path.stem} as "
            f"select * from read_csv('{csv_path.as_posix()}', header=true)"
        )


def _load_profile(con: duckdb.DuckDBPyConnection) -> None:
    """One row from data/profile.json (goals); every column null when unset."""
    from tip import profile as profile_mod

    p = profile_mod.load()
    con.execute(
        "create or replace table athlete_profile as "
        "select ?::double as target_weight_lb, ?::date as target_date, ?::date as cut_start",
        [p.target_weight_lb, p.target_date, p.cut_start],
    )


def _run_sql(con: duckdb.DuckDBPyConnection) -> None:
    for sql_path in sorted(SQL_DIR.glob("*.sql")):
        con.execute(sql_path.read_text(encoding="utf-8"))


def run() -> None:
    """Build a fresh warehouse next to the live one, then swap it in.

    Nothing carries over from the previous build, and a failed build leaves
    the previous warehouse untouched.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    building = DB_PATH.with_name(DB_PATH.name + ".building")
    building.unlink(missing_ok=True)
    try:
        with duckdb.connect(str(building)) as con:
            _load_raw(con)
            _load_seeds(con)
            _load_profile(con)
            _run_sql(con)
            for table in ["activities", "daily_wellness", "fitness_daily"]:
                n = con.execute(f"select count(*) from {table}").fetchone()[0]
                print(f"  {table}: {n} rows")
    except Exception:
        building.unlink(missing_ok=True)
        raise
    _swap_in(building)
    print(f"Warehouse rebuilt: {DB_PATH}")


def _swap_in(building) -> None:
    """Replace the live warehouse. On Windows this fails while a reader has the
    file open (the coach mid-query), so wait briefly for it to finish."""
    for attempt in range(10):
        try:
            os.replace(building, DB_PATH)
            return
        except PermissionError:
            if attempt == 9:
                building.unlink(missing_ok=True)
                raise
            time.sleep(0.5)

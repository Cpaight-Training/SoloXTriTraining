"""Data-quality checks. Each query must return zero rows to pass."""


from tip.config import DB_PATH
from tip.db import connect_read_only

CHECKS = {
    "activities.activity_id is unique": """
        select activity_id from activities group by 1 having count(*) > 1
    """,
    "activities have a date and a type": """
        select activity_id from activities where date is null or garmin_type is null
    """,
    "every raw activity file reached the core table": """
        select 1
        where (select count(*) from raw_activities) <> (select count(*) from activities)
    """,
    "daily_wellness.date is unique": """
        select date from daily_wellness group by 1 having count(*) > 1
    """,
    "no calendar gaps in daily_wellness": """
        select d::date as missing_date
        from generate_series(
            (select min(date) from daily_wellness),
            (select max(date) from daily_wellness),
            interval 1 day
        ) t(d)
        where d::date not in (select date from daily_wellness)
    """,
    "resting HR is physiologically plausible (25-110)": """
        select date, resting_hr from daily_wellness
        where resting_hr is not null and resting_hr not between 25 and 110
    """,
    "every activity type is mapped to a discipline": """
        select garmin_type from unmapped_types
    """,
    # Load comes from power on rides once an FTP is on file, else heart rate:
    # recorded, or from the watch's all-day log when the file has none.
    # A workout here had none of them.
    "every activity has a load (power, heart rate, or the watch log)": """
        select activity_id from activity_load where load is null
    """,
    "fitness_daily has one row per day per scope": """
        select date, scope from fitness_daily group by all having count(*) > 1
    """,
    "seed threshold HR is within 3 bpm of Garmin's latest estimate": """
        select seed.lthr as seed_lthr, garmin.lthr as garmin_lthr
        from (select lthr from athlete_thresholds order by valid_from desc limit 1) seed,
             (select lthr from stg_lactate_threshold
              where lthr is not null order by snapshot_date desc limit 1) garmin
        where abs(seed.lthr - garmin.lthr) > 3
    """,
}


def run() -> bool:
    ok = True
    with connect_read_only(DB_PATH) as con:
        for name, sql in CHECKS.items():
            rows = con.execute(sql).fetchall()
            if rows:
                ok = False
                print(f"  FAIL  {name}  ({len(rows)} rows, e.g. {rows[0]})")
            else:
                print(f"  pass  {name}")
    return ok

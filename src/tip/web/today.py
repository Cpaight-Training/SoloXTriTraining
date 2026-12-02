"""The dashboard's numbers: what the home screen shows before any question."""

from datetime import date, datetime

from tip import config
from tip.db import connect_read_only

SCOPE_ORDER = {"triathlon": 0, "swim": 1, "bike": 2, "run": 3, "all": 4}


def _plain(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if hasattr(value, "__float__") and not isinstance(value, (int, float, bool)):
        return float(value)  # Decimal
    return value


def _one(con, sql: str) -> dict | None:
    cur = con.execute(sql)
    row = cur.fetchone()
    if row is None:
        return None
    return {d[0]: _plain(v) for d, v in zip(cur.description, row)}


def _all(con, sql: str) -> list[dict]:
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    return [{c: _plain(v) for c, v in zip(cols, row)} for row in cur.fetchall()]


def snapshot() -> dict:
    """Today's readiness, fitness, this plan week and the race countdown."""
    with connect_read_only(config.DB_PATH) as con:
        readiness = _one(
            con,
            "select date, signal, signal_streak_days, reasons, resting_hr, rhr_baseline, "
            "hrv_last_night, hrv_baseline_low, hrv_baseline_high, hrv_status, sleep_hours, "
            "is_complete from readiness_daily order by date desc limit 1",
        )
        # Last night's figures arrive after the watch syncs; until then, show
        # the most recent night that has them, with its date.
        last_night = _one(
            con,
            "select date, hrv_last_night, sleep_hours from readiness_daily "
            "where hrv_last_night is not null or sleep_hours is not null "
            "order by date desc limit 1",
        )
        fitness = _all(
            con,
            "select scope, ctl, atl, tsb from fitness_daily "
            "where date = (select max(date) from fitness_daily)",
        )
        fitness.sort(key=lambda r: SCOPE_ORDER.get(r["scope"], 9))
        week = _all(
            con,
            "select week, week_start, phase, week_type, discipline, planned_hours, actual_hours "
            "from plan_vs_actual where week = (select max(week) from plan_vs_actual) "
            "and discipline in ('swim', 'bike', 'run', 'strength') order by discipline",
        )
        race = _one(
            con,
            "select r.name, r.race_date, r.race_date - (select max(date) from calendar) as days_to_go, "
            "p.ctl_today, p.ctl_race_day, p.tsb_race_day "
            "from race r left join race_day_projection p on p.scope = 'triathlon'",
        )
    order = ["swim", "bike", "run", "strength"]
    week.sort(key=lambda r: order.index(r["discipline"]))
    return {
        "readiness": readiness,
        "last_night": last_night,
        "fitness": fitness,
        "week": {
            "week": week[0]["week"] if week else None,
            "week_start": week[0]["week_start"] if week else None,
            "phase": week[0]["phase"] if week else None,
            "week_type": week[0]["week_type"] if week else None,
            "disciplines": [
                {"discipline": r["discipline"], "planned": r["planned_hours"], "actual": r["actual_hours"]}
                for r in week
            ],
        },
        "race": race,
    }

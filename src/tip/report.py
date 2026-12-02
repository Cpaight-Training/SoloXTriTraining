"""Print today's answer: readiness, fitness/fatigue/form, and the week so far."""


from tip.config import DB_PATH
from tip.db import connect_read_only

ADVICE = {
    "green": "train as planned",
    "amber": "train, but no intensity",
    "red": "easy only, or rest",
    "unknown": "no recovery data yet",
}


def _table(headers, rows):
    rows = [["" if v is None else str(v) for v in row] for row in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    line = "  ".join(h.ljust(w) for h, w in zip(headers, widths))
    print("  " + line)
    for row in rows:
        print("  " + "  ".join(v.ljust(w) for v, w in zip(row, widths)))


def run() -> None:
    with connect_read_only(DB_PATH) as con:
        r = con.execute(
            """
            select date, signal, reasons, resting_hr, rhr_baseline, hrv_last_night,
                   hrv_status, sleep_hours, is_complete
            from readiness_daily order by date desc limit 1
            """
        ).fetchone()
        if r is None:
            print("No data yet. Run: python -m tip sync")
            return
        day, signal, reasons, rhr, base, hrv, status, sleep, complete = r

        def show(value, unit=""):
            return "not synced yet" if value is None else f"{value}{unit}"

        print(f"\nReadiness for {day}: {signal.upper()} - {ADVICE[signal]}")
        if reasons:
            print(f"  why: {reasons}")
        print(
            f"  resting HR {show(rhr)} (baseline {show(base)}), "
            f"HRV {show(hrv)} (status {show(status)}), sleep {show(sleep, ' h')}"
        )
        if not complete:
            print("  note: today is still in progress; these numbers can change")

        print("\nFitness / fatigue / form")
        _table(
            ["scope", "CTL fitness", "ATL fatigue", "TSB form"],
            con.execute(
                """
                select scope, ctl, atl, tsb from fitness_daily
                where date = (select max(date) from fitness_daily)
                order by case scope when 'all' then 0 when 'triathlon' then 1
                         when 'swim' then 2 when 'bike' then 3 else 4 end
                """
            ).fetchall(),
        )

        print("\nLast 4 weeks by discipline (hours)")
        _table(
            ["week of", "swim", "bike", "run", "strength", "basketball", "load"],
            con.execute(
                """
                select week_start,
                       sum(hours) filter (where discipline = 'swim'),
                       sum(hours) filter (where discipline = 'bike'),
                       sum(hours) filter (where discipline = 'run'),
                       sum(hours) filter (where discipline = 'strength'),
                       sum(hours) filter (where discipline = 'basketball'),
                       cast(sum(load) as integer)
                from weekly_summary
                group by 1 order by 1 desc limit 4
                """
            ).fetchall(),
        )

        print("\nPlan vs actual, last 4 weeks (hours done / hours planned)")
        _table(
            ["week", "week of", "type", "swim", "bike", "run", "strength"],
            con.execute(
                """
                select week, week_start,
                       week_type || case when bool_or(in_progress) then ' (in progress)' else '' end,
                       max(actual_hours || ' / ' || planned_hours) filter (where discipline = 'swim'),
                       max(actual_hours || ' / ' || planned_hours) filter (where discipline = 'bike'),
                       max(actual_hours || ' / ' || planned_hours) filter (where discipline = 'run'),
                       max(actual_hours || ' / ' || planned_hours) filter (where discipline = 'strength')
                from plan_vs_actual
                group by week, week_start, week_type order by week desc limit 4
                """
            ).fetchall(),
        )

        race = con.execute(
            "select race, race_date, race_date - (select max(date) from fitness_daily) "
            "from race_day_projection limit 1"
        ).fetchone()
        if race:
            print(f"\n{race[0]}: {race[1]} ({race[2]} days out), if the plan is followed from here")
            _table(
                ["scope", "fitness now", "fitness race day", "form race day"],
                con.execute(
                    """
                    select scope, ctl_today, ctl_race_day, tsb_race_day
                    from race_day_projection
                    order by case scope when 'all' then 0 when 'triathlon' then 1
                             when 'swim' then 2 when 'bike' then 3 else 4 end
                    """
                ).fetchall(),
            )

        print("\nIntensity split, swim/bike/run only (target: about 80% easy)")
        _table(
            ["week of", "hours", "% easy", "% moderate", "% hard"],
            con.execute(
                """
                select week_start, hours, cast(pct_easy as integer),
                       cast(pct_moderate as integer), cast(pct_hard as integer)
                from weekly_intensity order by 1 desc limit 4
                """
            ).fetchall(),
        )
        print()

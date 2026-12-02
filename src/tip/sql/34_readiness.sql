-- Daily readiness: the "should I train today, and how hard?" signal.
--
--   red    easy only, or rest      resting HR 10+ over baseline, or HRV status LOW
--   amber  train, no intensity     resting HR 5+ over baseline, HRV UNBALANCED,
--                                  or under 6 hours of sleep
--   green  train as planned
--
-- The resting-HR baseline is the median of the previous 28 days, so one bad
-- night cannot move it and an illness does not become the new normal quickly.
-- A row with is_complete = false was fetched before the day ended and can
-- still change.
--
-- signal_streak_days and hrv_status_streak_days count how many consecutive
-- days, ending on that row, had the same value ("the 7th red day in a row").
-- They are computed here so nobody has to count them from a window of rows.

create or replace view readiness_daily as
with base as (
    select
        w.*,
        -- no baseline until the window holds at least a week of readings
        case when count(w.resting_hr) over prior_28_days >= 7
             then median(w.resting_hr) over prior_28_days end as rhr_baseline
    from daily_wellness w
    window prior_28_days as (
        order by w.date
        range between interval 28 days preceding and interval 1 day preceding
    )
),
scored as (
    select
        b.*,
        b.resting_hr - b.rhr_baseline as rhr_delta,
        f.ctl,
        f.atl,
        f.tsb
    from base b
    left join fitness_daily f on f.date = b.date and f.scope = 'all'
),
signals as (
select
    date,
    case
        when resting_hr is null and hrv_status is null then 'unknown'
        when rhr_delta >= 10 or hrv_status in ('LOW', 'POOR') then 'red'
        when rhr_delta >= 5 or hrv_status = 'UNBALANCED' or sleep_hours < 6 then 'amber'
        else 'green'
    end as signal,
    concat_ws(
        '; ',
        case when rhr_delta >= 5
             then 'resting HR +' || cast(rhr_delta as integer) || ' over 28-day baseline' end,
        case when hrv_status in ('LOW', 'POOR', 'UNBALANCED')
             then 'HRV status ' || hrv_status end,
        case when sleep_hours < 6
             then 'slept ' || sleep_hours || ' h' end
    ) as reasons,
    resting_hr,
    rhr_baseline,
    rhr_delta,
    hrv_last_night,
    hrv_baseline_low,
    hrv_baseline_high,
    hrv_status,
    sleep_hours,
    ctl,
    atl,
    tsb,
    is_complete
from scored
),
islands as (
    -- gaps-and-islands: a run of equal values shares one island number
    select
        *,
        row_number() over (order by date)
          - row_number() over (partition by signal order by date) as signal_island,
        row_number() over (order by date)
          - row_number() over (partition by coalesce(hrv_status, '') order by date) as hrv_island
    from signals
)
select
    * exclude (signal_island, hrv_island),
    row_number() over (partition by signal, signal_island order by date) as signal_streak_days,
    case when hrv_status is not null then
        row_number() over (partition by hrv_status, hrv_island order by date)
    end as hrv_status_streak_days
from islands
order by date;

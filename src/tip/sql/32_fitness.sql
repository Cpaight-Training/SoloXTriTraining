-- Fitness, fatigue and form (the performance management chart), for the
-- days already trained and, using the plan, for every day to the race.
--
--   CTL (fitness) = 42-day exponentially weighted average of daily load
--   ATL (fatigue) =  7-day exponentially weighted average of daily load
--   TSB (form)    = yesterday's CTL - yesterday's ATL
--
-- The usual definition is recursive: ctl_today = ctl_yday + (load - ctl_yday) / 42.
-- Unrolled from a zero start that is a weighted sum over every earlier day,
-- with weight (1/42) * (1 - 1/42)^days_ago, which plain SQL can express as a
-- self-join. Both forms give identical numbers.
--
-- CTL starts at zero on the first day of data, so the first ~6 weeks
-- understate fitness.

-- Actual load to date, then planned load from tomorrow to race day.
create or replace view load_series as
select date, scope, load, false as is_projected from daily_load
union all
select date, scope, load, true as is_projected from planned_daily_load;

create or replace table fitness_series as
with ewma as (
    select
        t.date,
        t.scope,
        sum(p.load * (1.0 / 42) * power(1 - 1.0 / 42, date_diff('day', p.date, t.date))) as ctl,
        sum(p.load * (1.0 / 7)  * power(1 - 1.0 / 7,  date_diff('day', p.date, t.date))) as atl
    from load_series t
    join load_series p on p.scope = t.scope and p.date <= t.date
    group by all
)
select
    d.date,
    d.scope,
    d.load,
    round(e.ctl, 1)                                 as ctl,
    round(e.atl, 1)                                 as atl,
    round(lag(e.ctl) over w - lag(e.atl) over w, 1) as tsb,
    d.is_projected
from load_series d
join ewma e using (date, scope)
window w as (partition by d.scope order by d.date)
order by d.scope, d.date;

create or replace view fitness_daily as
select date, scope, load, ctl, atl, tsb
from fitness_series
where not is_projected;

create or replace view fitness_projection as
select date, scope, load, ctl, atl, tsb
from fitness_series
where is_projected;

-- Where the plan lands on race day, next to where things stand now.
create or replace view race_day_projection as
with today as (
    select scope, ctl
    from fitness_daily
    where date = (select max(date) from fitness_daily)
),
peak as (
    select scope, max(ctl) as ctl_peak, arg_max(date, ctl) as ctl_peak_date
    from fitness_projection
    group by 1
),
race_day as (
    select p.scope, p.ctl, p.atl, p.tsb
    from fitness_projection p
    where p.date = (select max(race_date) from race)
)
select
    r.name                              as race,
    r.race_date,
    t.scope,
    t.ctl                               as ctl_today,
    k.ctl_peak,
    k.ctl_peak_date,
    d.ctl                               as ctl_race_day,
    d.tsb                               as tsb_race_day
from race r
cross join today t
left join peak k using (scope)
left join race_day d using (scope);

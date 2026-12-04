-- Training load per activity, then per day.
--
-- load = hours x IF^2 x 100, the same shape as TSS, where the intensity
-- factor is taken from heart-rate reserve instead of power:
--
--     IF = (avg HR - resting HR) / (threshold HR - resting HR)
--
-- One hour at lactate threshold scores 100. Heart rate is used because it is
-- the only intensity signal present on every session; most rides here are on
-- gym bikes with no power meter. A workout file without heart rate gets it
-- from the watch's all-day log (see watch_hr_for_activities).
--
-- Known limits: one threshold for all sports (bike and swim HR run lower, so
-- their load is understated), lifting is understated because its stress is
-- not cardiovascular, and wrist-HR errors on runs flow straight through.

create or replace view activity_load as
select
    a.*,
    t.resting_hr                                                as threshold_resting_hr,
    t.lthr,
    -- No heart rate means no load, not zero load. (greatest() skips nulls,
    -- so without the case it would score a missing heart rate as rest.)
    case when a.avg_hr is not null then
        round(greatest(a.avg_hr - t.resting_hr, 0)
              / (t.lthr - t.resting_hr), 3) end                 as intensity_factor,
    case when a.avg_hr is not null then
        round(a.duration_min / 60
              * power(greatest(a.avg_hr - t.resting_hr, 0)
                      / (t.lthr - t.resting_hr), 2) * 100, 1) end as load
from activities a
asof left join athlete_thresholds t on a.date >= t.valid_from;

-- Every calendar day from the first activity to the latest data, so rest
-- days exist as rows with zero load.
create or replace view calendar as
select cast(d as date) as date
from generate_series(
    (select min(date) from activities),
    (select greatest(max(date), coalesce((select max(date) from daily_wellness), max(date)))
     from activities),
    interval 1 day
) t(d);

-- Scopes a load can be summed over. 'all' includes lifting and basketball
-- because fatigue does not care which sport caused it.
create or replace view load_scopes as
select date, 'all' as scope, load, duration_min from activity_load
union all
select date, 'triathlon', load, duration_min from activity_load where is_triathlon
union all
select date, discipline, load, duration_min from activity_load
where discipline in ('swim', 'bike', 'run');

create or replace table daily_load as
select
    c.date,
    s.scope,
    round(coalesce(sum(l.load), 0), 1)          as load,
    round(coalesce(sum(l.duration_min), 0), 1)  as minutes,
    count(l.duration_min)                       as sessions
from calendar c
cross join (values ('all'), ('triathlon'), ('swim'), ('bike'), ('run')) s(scope)
left join load_scopes l on l.date = c.date and l.scope = s.scope
group by all;

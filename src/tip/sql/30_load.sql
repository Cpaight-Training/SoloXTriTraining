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
-- Rides with a power meter (Zwift on the smart trainer) use power instead,
-- once an FTP is on file: IF = normalized power / FTP, which is TSS proper.
-- Power is the better signal on the bike because bike HR runs lower than
-- the running threshold, so HR understates ride load. Gym bikes and rides
-- before the first FTP keep heart rate.
--
-- Known limits: one HR threshold for all sports (bike and swim HR run lower,
-- so their HR-based load is understated), lifting is understated because its
-- stress is not cardiovascular, and wrist-HR errors on runs flow straight
-- through.

create or replace view activity_load as
with scored as (
    select
        a.*,
        t.resting_hr                                            as threshold_resting_hr,
        t.lthr,
        try_cast(t.ftp_w as double)                             as ftp_w,
        case
            when a.discipline = 'bike' and a.norm_power_w > 0 and try_cast(t.ftp_w as double) > 0
                then 'power'
            -- No heart rate means no load, not zero load.
            when a.avg_hr is not null then 'heart_rate'
        end                                                     as load_source
    from activities a
    asof left join athlete_thresholds t on a.date >= t.valid_from
),
factored as (
    select
        *,
        case load_source
            when 'power' then norm_power_w / ftp_w
            -- greatest() skips nulls, which is why load_source guards it.
            when 'heart_rate' then greatest(avg_hr - threshold_resting_hr, 0)
                                   / (lthr - threshold_resting_hr)
        end                                                     as if_raw
    from scored
)
select
    * exclude (if_raw),
    round(if_raw, 3)                                            as intensity_factor,
    round(duration_min / 60 * power(if_raw, 2) * 100, 1)        as load
from factored;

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

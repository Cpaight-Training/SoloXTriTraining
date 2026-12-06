-- The training plan, as data.
--
-- plan_weeks     one row per plan week: phase, type, volume factor
-- plan_template  the weekly sessions for a range of weeks, each with a
--                starting and ending duration so long sessions can grow
--
-- Planned hours for a session in a given week = its duration, interpolated
-- linearly across the template's week range, times that week's volume
-- factor (deload 0.6, taper 0.8 / 0.6 / 0.4).
--
-- Each template row is one session on one weekday (1 = Monday), so the plan
-- can be shown as a calendar (plan_daily) as well as summed by week.

create or replace view plan_daily as
select
    cast(w.week_start + cast(t.weekday - 1 as integer) as date) as date,
    w.week,
    w.week_start,
    w.phase,
    w.week_type,
    w.note                                                     as week_note,
    t.weekday,
    t.discipline,
    t.session,
    round(
        (t.hours_start + (t.hours_end - t.hours_start)
            * case when t.week_to = t.week_from then 0
                   else (w.week - t.week_from) * 1.0 / (t.week_to - t.week_from) end)
        * w.volume_factor
    , 2)                                                       as planned_hours
from plan_weeks w
join plan_template t on w.week between t.week_from and t.week_to;

create or replace view plan_weekly as
select
    w.week,
    w.week_start,
    w.phase,
    w.week_type,
    t.discipline,
    round(sum(
        (t.hours_start + (t.hours_end - t.hours_start)
            * case when t.week_to = t.week_from then 0
                   else (w.week - t.week_from) * 1.0 / (t.week_to - t.week_from) end)
        * w.volume_factor
    ), 2) as planned_hours
from plan_weeks w
join plan_template t on w.week between t.week_from and t.week_to
group by all
order by w.week, t.discipline;

-- Planned against done, per week and discipline, up to the current week.
create or replace view plan_vs_actual as
with actual as (
    select
        cast(date_trunc('week', date) as date) as week_start,
        discipline,
        sum(duration_min) / 60                 as hours
    from activity_load
    group by all
)
select
    p.week,
    p.week_start,
    p.phase,
    p.week_type,
    p.discipline,
    p.planned_hours,
    round(coalesce(a.hours, 0), 2)                                  as actual_hours,
    round(coalesce(a.hours, 0) - p.planned_hours, 2)                as gap_hours,
    round(coalesce(a.hours, 0) / nullif(p.planned_hours, 0) * 100)  as pct_of_plan,
    p.week_start + 6 > (select max(date) from calendar)             as in_progress
from plan_weekly p
left join actual a using (week_start, discipline)
where p.week_start <= (select max(date) from calendar)
order by p.week, p.discipline;

-- To project fitness the plan's hours must become load. Each discipline is
-- assumed to continue at the athlete's own recent intensity: load per hour
-- over the last 12 weeks, falling back to all-time when there is none.
-- This is conservative for the Build phase, which adds threshold work.
create or replace view load_per_hour as
with recent as (
    select discipline, sum(load) / nullif(sum(duration_min) / 60, 0) as lph
    from activity_load
    where date > (select max(date) from calendar) - 84
    group by 1
),
all_time as (
    select discipline, sum(load) / nullif(sum(duration_min) / 60, 0) as lph
    from activity_load
    group by 1
)
select
    d.discipline,
    round(coalesce(r.lph, a.lph, 0), 1) as load_per_hour
from (select distinct discipline from plan_template) d
left join recent r using (discipline)
left join all_time a using (discipline);

-- Planned load for every day after the latest data, through race day.
-- A week's load is spread evenly over its seven days. Race day itself is a
-- row with zero planned load, so form on race morning can be read off it.
create or replace view planned_daily_load as
with days as (
    select cast(d as date) as date
    from generate_series(
        (select max(date) + 1 from calendar),
        (select max(race_date) from race),
        interval 1 day
    ) t(d)
),
per_day as (
    select
        d.date,
        p.discipline,
        p.planned_hours / 7 * l.load_per_hour as load
    from days d
    join plan_weekly p on d.date between p.week_start and p.week_start + 6
    join load_per_hour l using (discipline)
    where d.date < (select max(race_date) from race)
),
scoped as (
    select date, 'all' as scope, load from per_day
    union all
    select date, 'triathlon', load from per_day where discipline in ('swim', 'bike', 'run')
    union all
    select date, discipline, load from per_day where discipline in ('swim', 'bike', 'run')
)
select
    d.date,
    s.scope,
    round(coalesce(sum(x.load), 0), 1) as load
from days d
cross join (values ('all'), ('triathlon'), ('swim'), ('bike'), ('run')) s(scope)
left join scoped x on x.date = d.date and x.scope = s.scope
group by all;

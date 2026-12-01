-- Weekly rollups. Weeks start on Monday.

create or replace view weekly_summary as
select
    cast(date_trunc('week', date) as date)  as week_start,
    discipline,
    count(*)                                as sessions,
    round(sum(duration_min) / 60, 1)        as hours,
    round(sum(distance_km), 1)              as km,
    round(sum(load))                        as load
from activity_load
group by all
order by week_start, discipline;

-- Intensity distribution across swim, bike and run only: the 80/20 check.
-- Easy = everything below Garmin HR zone 3. Hard = zones 4 and 5.
create or replace view weekly_intensity as
select
    cast(date_trunc('week', date) as date)                              as week_start,
    round(sum(duration_min) / 60, 1)                                    as hours,
    round(100 - sum(z3_min + z4_min + z5_min) / sum(duration_min) * 100) as pct_easy,
    round(sum(z3_min) / sum(duration_min) * 100)                        as pct_moderate,
    round(sum(z4_min + z5_min) / sum(duration_min) * 100)               as pct_hard
from activity_load
where is_triathlon and duration_min > 0
group by all
order by week_start;

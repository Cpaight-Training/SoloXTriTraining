-- Core tables: what the analytics layer and the coach query.

-- Heart rate for workouts recorded without it, from the watch's all-day log
-- over the workout's time window. On rides that have both, the log's average
-- matched the recording to within 2 bpm. Zone minutes split the duration by
-- the share of samples in each of Garmin's zones (latest snapshot, the
-- athlete's default zones). Needs a sample for at least half of the
-- workout's 2-minute slots, so a few readings cannot stand in for a session.
create or replace table watch_hr_for_activities as
with zones as (
    select * from stg_hr_zones
    where sport = 'DEFAULT'
    order by snapshot_date desc limit 1
),
gaps as (
    select activity_id, started_at_utc, duration_s
    from stg_activities
    where avg_hr is null and started_at_utc is not null and duration_s > 0
    qualify row_number() over (partition by activity_id order by fetched_at desc) = 1
)
select
    g.activity_id,
    round(avg(h.bpm))                                       as avg_hr,
    max(h.bpm)                                              as max_hr,
    count(*)                                                as samples,
    avg(case when h.bpm < z.zone2_floor then 1 else 0 end)                              as share_z1,
    avg(case when h.bpm >= z.zone2_floor and h.bpm < z.zone3_floor then 1 else 0 end)   as share_z2,
    avg(case when h.bpm >= z.zone3_floor and h.bpm < z.zone4_floor then 1 else 0 end)   as share_z3,
    avg(case when h.bpm >= z.zone4_floor and h.bpm < z.zone5_floor then 1 else 0 end)   as share_z4,
    avg(case when h.bpm >= z.zone5_floor then 1 else 0 end)                             as share_z5
from gaps g
join stg_heart_rate_samples h
  on h.sampled_at_utc >= g.started_at_utc
 and h.sampled_at_utc <= g.started_at_utc + to_seconds(cast(g.duration_s as bigint))
left join zones z on true
group by g.activity_id, g.duration_s
having count(*) >= g.duration_s / 120 / 2;

-- One row per workout. Types Garmin adds later fall through to 'other'
-- instead of disappearing; unmapped_types (below) surfaces them.
create or replace table activities as
select
    s.activity_id,
    cast(s.started_at_local as date)        as date,
    s.started_at_local,
    s.started_at_utc,
    s.garmin_type,
    coalesce(m.discipline, 'other')         as discipline,
    coalesce(m.is_triathlon, false)         as is_triathlon,
    s.activity_name,
    round(s.duration_s / 60, 1)             as duration_min,
    round(s.moving_duration_s / 60, 1)      as moving_min,
    round(s.distance_m / 1000, 2)           as distance_km,
    s.elev_gain_m,
    coalesce(s.avg_hr, w.avg_hr)            as avg_hr,
    coalesce(s.max_hr, w.max_hr)            as max_hr,
    case when s.avg_hr is not null then 'recorded'
         when w.avg_hr is not null then 'watch_all_day' end
                                            as hr_source,
    s.avg_power_w,
    s.norm_power_w,
    s.avg_run_cadence_spm,
    s.calories,
    s.aerobic_te,
    s.anaerobic_te,
    s.garmin_training_load,
    round(case when s.avg_hr is not null then coalesce(s.hr_z1_s, 0)
               else coalesce(w.share_z1 * s.duration_s, 0) end / 60, 1)    as z1_min,
    round(case when s.avg_hr is not null then coalesce(s.hr_z2_s, 0)
               else coalesce(w.share_z2 * s.duration_s, 0) end / 60, 1)    as z2_min,
    round(case when s.avg_hr is not null then coalesce(s.hr_z3_s, 0)
               else coalesce(w.share_z3 * s.duration_s, 0) end / 60, 1)    as z3_min,
    round(case when s.avg_hr is not null then coalesce(s.hr_z4_s, 0)
               else coalesce(w.share_z4 * s.duration_s, 0) end / 60, 1)    as z4_min,
    round(case when s.avg_hr is not null then coalesce(s.hr_z5_s, 0)
               else coalesce(w.share_z5 * s.duration_s, 0) end / 60, 1)    as z5_min,
    s.fetched_at
from stg_activities s
left join sport_map m using (garmin_type)
left join watch_hr_for_activities w using (activity_id)
where s.activity_id is not null
qualify row_number() over (partition by s.activity_id order by s.fetched_at desc) = 1;

create or replace view unmapped_types as
select garmin_type, count(*) as activities
from activities
where garmin_type not in (select garmin_type from sport_map)
group by 1;

-- One row per calendar day, from the first to the last day with any data.
-- is_complete = false means the day was fetched before it ended (today).
create or replace table daily_wellness as
with days as (
    select date from stg_stats
    union select date from stg_sleep
    union select date from stg_hrv
    union select date from stg_weight
)
select
    d.date,
    st.resting_hr,
    h.hrv_last_night,
    h.hrv_weekly_avg,
    h.hrv_status,
    h.hrv_baseline_low,
    h.hrv_baseline_high,
    round(sl.sleep_hours, 2)                as sleep_hours,
    round(sl.deep_sleep_hours, 2)           as deep_sleep_hours,
    round(sl.rem_sleep_hours, 2)            as rem_sleep_hours,
    sl.sleep_score,
    st.body_battery_high,
    st.body_battery_low,
    st.avg_stress,
    st.steps,
    st.kcal_total,
    st.kcal_active,
    st.kcal_bmr,
    st.kcal_resting_in_workouts,
    round(w.weight_kg, 1)                   as weight_kg,
    round(w.weight_kg * 2.20462, 1)         as weight_lb,
    coalesce(st.complete, false)
        and coalesce(sl.complete, false)
        and coalesce(h.complete, false)     as is_complete
from days d
left join stg_stats  st using (date)
left join stg_sleep  sl using (date)
left join stg_hrv    h  using (date)
left join stg_weight w  using (date)
order by d.date;

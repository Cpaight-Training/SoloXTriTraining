-- One view per wellness endpoint, each one row per calendar day.
-- Garmin dates sleep and overnight HRV to the morning you wake up.

create or replace view stg_stats as
select
    cast(key as date)                                             as date,
    try_cast(payload ->> '$.restingHeartRate' as integer)         as resting_hr,
    try_cast(payload ->> '$.bodyBatteryHighestValue' as integer)  as body_battery_high,
    try_cast(payload ->> '$.bodyBatteryLowestValue' as integer)   as body_battery_low,
    try_cast(payload ->> '$.averageStressLevel' as integer)       as avg_stress,
    try_cast(payload ->> '$.totalSteps' as integer)               as steps,
    -- Garmin's calorie estimates: total = resting (BMR) + active, where
    -- active includes workouts. resting_kcal_in_workouts is the BMR share of
    -- the workout calories, which Garmin's workout totals also include.
    try_cast(payload ->> '$.totalKilocalories' as double)         as kcal_total,
    try_cast(payload ->> '$.activeKilocalories' as double)        as kcal_active,
    try_cast(payload ->> '$.bmrKilocalories' as double)           as kcal_bmr,
    try_cast(payload ->> '$.restingCaloriesFromActivity' as double)
                                                                  as kcal_resting_in_workouts,
    complete,
    fetched_at
from raw_stats;

create or replace view stg_sleep as
select
    cast(key as date)                                                          as date,
    try_cast(payload ->> '$.dailySleepDTO.sleepTimeSeconds' as double) / 3600  as sleep_hours,
    try_cast(payload ->> '$.dailySleepDTO.deepSleepSeconds' as double) / 3600  as deep_sleep_hours,
    try_cast(payload ->> '$.dailySleepDTO.remSleepSeconds' as double) / 3600   as rem_sleep_hours,
    try_cast(payload ->> '$.dailySleepDTO.sleepScores.overall.value' as integer)
                                                                               as sleep_score,
    complete,
    fetched_at
from raw_sleep;

create or replace view stg_hrv as
select
    cast(key as date)                                              as date,
    try_cast(payload ->> '$.hrvSummary.lastNightAvg' as integer)   as hrv_last_night,
    try_cast(payload ->> '$.hrvSummary.weeklyAvg' as integer)      as hrv_weekly_avg,
    payload ->> '$.hrvSummary.status'                              as hrv_status,
    try_cast(payload ->> '$.hrvSummary.baseline.balancedLow' as integer)
                                                                   as hrv_baseline_low,
    try_cast(payload ->> '$.hrvSummary.baseline.balancedUpper' as integer)
                                                                   as hrv_baseline_high,
    complete,
    fetched_at
from raw_hrv;

create or replace view stg_weight as
select
    cast(key as date)                                                         as date,
    try_cast(payload ->> '$.allWeightMetrics[0].weight' as double) / 1000     as weight_kg,
    complete,
    fetched_at
from raw_weight;

-- The watch's all-day heart rate, one row per sample (about every 2 minutes).
-- Landed only for days with a workout that arrived without heart rate.
create or replace view stg_heart_rate_samples as
with samples as (
    select cast(key as date) as date,
           unnest(from_json(payload -> '$.heartRateValues', '[["BIGINT"]]')) as v
    from raw_heart_rate
)
select date,
       make_timestamp(v[1] * 1000)  as sampled_at_utc,
       cast(v[2] as integer)        as bpm
from samples
where v[2] is not null;

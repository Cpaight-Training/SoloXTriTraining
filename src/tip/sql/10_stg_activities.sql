-- One row per raw activity file, typed. No business logic here.
create or replace view stg_activities as
select
    try_cast(payload ->> '$.activityId' as bigint)              as activity_id,
    try_cast(payload ->> '$.startTimeLocal' as timestamp)       as started_at_local,
    try_cast(payload ->> '$.startTimeGMT' as timestamp)         as started_at_utc,
    payload ->> '$.activityType.typeKey'                        as garmin_type,
    payload ->> '$.activityName'                                as activity_name,
    try_cast(payload ->> '$.duration' as double)                as duration_s,
    try_cast(payload ->> '$.movingDuration' as double)          as moving_duration_s,
    try_cast(payload ->> '$.distance' as double)                as distance_m,
    try_cast(payload ->> '$.elevationGain' as double)           as elev_gain_m,
    -- A file recorded without heart rate (a Zwift ride that never received
    -- the watch's broadcast) reports 0 bpm: that is missing, not zero.
    nullif(try_cast(payload ->> '$.averageHR' as double), 0)    as avg_hr,
    nullif(try_cast(payload ->> '$.maxHR' as double), 0)        as max_hr,
    try_cast(payload ->> '$.avgPower' as double)                as avg_power_w,
    try_cast(payload ->> '$.normPower' as double)               as norm_power_w,
    try_cast(payload ->> '$.averageRunningCadenceInStepsPerMinute' as double)
                                                                as avg_run_cadence_spm,
    try_cast(payload ->> '$.calories' as double)                as calories,
    try_cast(payload ->> '$.aerobicTrainingEffect' as double)   as aerobic_te,
    try_cast(payload ->> '$.anaerobicTrainingEffect' as double) as anaerobic_te,
    try_cast(payload ->> '$.activityTrainingLoad' as double)    as garmin_training_load,
    -- seconds in each of Garmin's five heart-rate zones
    try_cast(payload ->> '$.hrTimeInZone_1' as double)          as hr_z1_s,
    try_cast(payload ->> '$.hrTimeInZone_2' as double)          as hr_z2_s,
    try_cast(payload ->> '$.hrTimeInZone_3' as double)          as hr_z3_s,
    try_cast(payload ->> '$.hrTimeInZone_4' as double)          as hr_z4_s,
    try_cast(payload ->> '$.hrTimeInZone_5' as double)          as hr_z5_s,
    fetched_at
from raw_activities;

-- Garmin's auto-detected lactate threshold, snapshotted on every sync.
-- The model uses the reviewed value in seeds/athlete_thresholds.csv; this
-- view exists so a check can warn when Garmin's estimate drifts away from it.
create or replace view stg_lactate_threshold as
select
    cast(key as date)                                                    as snapshot_date,
    try_cast(payload ->> '$.speed_and_heart_rate.heartRate' as integer)  as lthr,
    try_cast(payload ->> '$.speed_and_heart_rate.calendarDate' as timestamp)
                                                                         as measured_at
from raw_lactate_threshold;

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

-- The athlete's Garmin heart-rate zones, snapshotted on every sync. Each
-- floor is the lowest bpm of that zone.
create or replace view stg_hr_zones as
with sports as (
    select cast(key as date) as snapshot_date,
           unnest(from_json(payload, '["JSON"]')) as z
    from raw_hr_zones
)
select snapshot_date,
       z ->> 'sport'                              as sport,
       try_cast(z ->> 'zone1Floor' as integer)    as zone1_floor,
       try_cast(z ->> 'zone2Floor' as integer)    as zone2_floor,
       try_cast(z ->> 'zone3Floor' as integer)    as zone3_floor,
       try_cast(z ->> 'zone4Floor' as integer)    as zone4_floor,
       try_cast(z ->> 'zone5Floor' as integer)    as zone5_floor
from sports;

-- Weight, the weight goal, and daily calorie and macro targets.
--
-- All of it is guidance built from Garmin's own estimates, which can be off
-- by 10-20%. The weight trend is the check: if it does not move as planned,
-- the burn estimate is off, and the targets should be adjusted.

-- Weight smoothed over time, so one heavy morning (water, salt) does not
-- swing the picture. Each weigh-in pulls the trend toward itself by an amount
-- that depends on the gap since the last one: a weigh-in after a day moves it
-- about 10%, after a month nearly all the way. (Time constant: 10 days.)
create or replace view weight_trend as
with recursive w as (
    select date, weight_lb, row_number() over (order by date) as rn
    from daily_wellness
    where weight_lb is not null
),
t as (
    select rn, date, weight_lb, cast(weight_lb as double) as trend_lb
    from w where rn = 1
    union all
    select w.rn, w.date, w.weight_lb,
           t.trend_lb + (1 - exp(-(w.date - t.date) / 10.0)) * (w.weight_lb - t.trend_lb)
    from t join w on w.rn = t.rn + 1
)
select date, weight_lb, round(trend_lb, 1) as trend_lb
from t
order by date;

-- One row: where the weight stands against the goal.
--
-- The deficit ends when the taper starts (or on the goal date when there is
-- no taper before it): taper and race week are for arriving fresh, not for
-- losing weight. The pace is capped at 0.75% of body weight a week, the top
-- of what endurance athletes in full training usually sustain without
-- losing quality in key sessions.
create or replace view weight_status as
with today as (
    select max(date) as d from calendar
),
latest as (
    select * from weight_trend order by date desc limit 1
),
goal as (
    select
        p.target_weight_lb,
        coalesce(p.target_date, (select max(race_date) from race)) as target_date,
        -- The cut starts on the chosen date, or now when none is set.
        greatest(coalesce(p.cut_start, t.d), t.d)                  as cut_start
    from athlete_profile p, today t
),
ends as (
    select
        g.*,
        coalesce(
            (select min(week_start) from plan_weeks
             where week_type = 'taper' and week_start <= g.target_date),
            g.target_date
        ) as deficit_end
    from goal g
),
recent as (
    select
        regr_slope(w.weight_lb, w.date - date '2000-01-01') * 7  as slope,
        count(*)                                                 as n,
        max(w.date) - min(w.date)                                as span
    from daily_wellness w, today
    where w.weight_lb is not null and w.date > today.d - 28
),
base as (
    select
        l.date                                                    as last_weigh_in,
        l.weight_lb                                               as last_weight_lb,
        l.trend_lb,
        t.d - l.date                                              as days_since_weigh_in,
        e.target_weight_lb,
        e.target_date,
        e.cut_start,
        e.deficit_end,
        round(l.trend_lb - e.target_weight_lb, 1)                 as lb_to_go,
        -- weeks of cutting left: from the cut's start to the taper
        round(greatest(e.deficit_end - e.cut_start, 0) / 7.0, 1)  as weeks_left,
        round(0.0075 * l.trend_lb, 2)                             as max_lb_per_week,
        case when r.n >= 3 and r.span >= 10 then round(r.slope, 2) end
                                                                  as recent_lb_per_week
    from today t
    left join latest l on true
    cross join ends e
    cross join recent r
),
paced as (
    select
        *,
        case when lb_to_go > 0 and weeks_left > 0
             then round(lb_to_go / weeks_left, 2) end             as required_lb_per_week
    from base
)
select
    *,
    case when required_lb_per_week is not null
         then least(required_lb_per_week, max_lb_per_week) else 0 end
                                                                  as planned_lb_per_week,
    case when required_lb_per_week is not null
         then round(trend_lb - least(required_lb_per_week, max_lb_per_week) * weeks_left, 1)
         else trend_lb end                                        as projected_weight_lb,
    case
        when target_weight_lb is null then 'no weight goal set'
        when trend_lb is null then 'no weigh-ins yet'
        when lb_to_go <= 0 then 'at or below goal: eat for maintenance'
        when weeks_left <= 0 then 'goal date reached: eat for maintenance'
        when required_lb_per_week > max_lb_per_week then
            'goal needs ' || required_lb_per_week || ' lb a week, faster than the '
            || max_lb_per_week || ' lb limit; targets use the limit'
        else 'needs ' || required_lb_per_week || ' lb a week'
    end                                                           as pace_note
from paced;

-- What a day burns outside of workouts: Garmin's total minus the active part
-- of workout calories, as a median over the last 28 complete days (Garmin's
-- daily resting estimate jumps around, so a median beats a single day).
create or replace view energy_baseline as
with today as (
    select max(date) as d from calendar
),
workout_kcal as (
    select date, sum(calories) as kcal from activities group by 1
),
days as (
    select
        w.date,
        w.kcal_bmr,
        w.kcal_total
          - greatest(coalesce(k.kcal, 0) - coalesce(w.kcal_resting_in_workouts, 0), 0)
                                                as kcal_non_exercise
    from daily_wellness w
    left join workout_kcal k using (date)
    cross join today
    where w.is_complete and w.kcal_total > 0
      and w.date > today.d - 29 and w.date < today.d
)
select
    round(median(kcal_non_exercise))  as non_exercise_kcal,
    round(median(kcal_bmr))           as bmr_kcal,
    count(*)                          as days
from days;

-- The athlete's usual training on each weekday over the last 8 full weeks:
-- the plan says how many hours a week, not which day, so habits fill that in.
create or replace view training_by_weekday as
with today as (
    select max(date) as d from calendar
),
win as (
    select cast(date_trunc('week', d) as date) - 56 as start,
           cast(date_trunc('week', d) as date)      as stop
    from today
),
acts as (
    select a.date, a.duration_min, a.calories
    from activities a, win
    where a.date >= win.start and a.date < win.stop
)
select
    dow.isodow,
    round(coalesce(sum(a.duration_min), 0) / 60 / 8, 2)  as avg_hours,
    round(coalesce(sum(a.calories), 0) / 8)               as avg_workout_kcal
from generate_series(1, 7) dow(isodow)
left join acts a on isodow(a.date) = dow.isodow
group by 1
order by 1;

-- Calorie and macro targets for today and the next six days.
--
-- burn      = non-exercise burn + the active part of the day's expected
--             workouts (today: whichever is larger, what is already done or
--             the usual for this weekday; later days: the usual, scaled by
--             that plan week's volume against the last 8 weeks)
-- deficit   = the weight-goal pace in kcal (3,500 kcal per lb), at most 20%
--             of the day's burn, and none on days with 2 h or more of
--             training or in taper and recovery weeks: fuel the work first
-- macros    = per kg of reference weight: the goal weight when there is one
--             below the current weight (per-kg guidance overshoots for a
--             heavier athlete losing weight), otherwise the current trend.
--             Protein 1.8 g/kg; carbs by training hours (2 g/kg on rest
--             days up to 7 g/kg on 3 h+ days, the low end of sports-nutrition
--             ranges because of the deficit); fat at least 0.6 g/kg and
--             about 25% of calories. The target never drops below what
--             those minimums need, so a deficit gives way before fuel does.
create or replace view nutrition_daily as
with today as (
    select max(date) as d from calendar
),
win as (
    select cast(date_trunc('week', d) as date) - 56 as start,
           cast(date_trunc('week', d) as date)      as stop
    from today
),
week_hours as (
    select week, week_start, sum(planned_hours) as hours
    from plan_weekly group by all
),
recent_plan as (
    select avg(h.hours) as avg_hours
    from week_hours h, win
    where h.week_start >= win.start and h.week_start < win.stop
),
days as (
    select t.d + cast(i as integer) as date, i = 0 as is_today
    from today t, generate_series(0, 6) g(i)
),
done_today as (
    select coalesce(sum(a.duration_min), 0) / 60 as hours, coalesce(sum(a.calories), 0) as kcal
    from activities a, today where a.date = today.d
),
expected as (
    select
        d.date,
        d.is_today,
        pw.week_type,
        coalesce(h.hours / nullif(rp.avg_hours, 0), 1)         as scale,
        tw.avg_hours, tw.avg_workout_kcal
    from days d
    left join plan_weeks pw on d.date between pw.week_start and pw.week_start + 6
    left join week_hours h on h.week = pw.week
    cross join recent_plan rp
    join training_by_weekday tw on tw.isodow = isodow(d.date)
),
sized as (
    select
        e.date, e.is_today, e.week_type,
        case when e.is_today and dt.hours >= e.avg_hours * e.scale then dt.hours
             else e.avg_hours * e.scale end                     as hours,
        case when e.is_today and dt.hours >= e.avg_hours * e.scale then dt.kcal
             else e.avg_workout_kcal * e.scale end              as workout_kcal,
        case when e.is_today and dt.hours >= e.avg_hours * e.scale then 'done so far'
             else 'usual ' || dayname(e.date) end               as basis
    from expected e
    cross join done_today dt
),
burned as (
    select
        s.*,
        b.non_exercise_kcal
          + greatest(s.workout_kcal - b.bmr_kcal / 24 * s.hours, 0) as burn_kcal,
        least(ws.trend_lb, coalesce(ws.target_weight_lb, ws.trend_lb)) / 2.20462
                                                                    as kg,
        case
            when ws.target_weight_lb is null or ws.trend_lb is null
                 or ws.lb_to_go <= 0 or s.date >= ws.deficit_end then 0
            when s.week_type in ('taper', 'recovery') then 0
            when s.hours >= 2 then 0
            else least(ws.planned_lb_per_week * 500,
                       0.2 * (b.non_exercise_kcal
                              + greatest(s.workout_kcal - b.bmr_kcal / 24 * s.hours, 0)))
        end                                                         as cut_deficit_goal,
        s.date < ws.cut_start                                       as before_cut,
        case when s.hours < 0.25 then 2.0 when s.hours < 1 then 3.0
             when s.hours < 2 then 4.0 when s.hours < 3 then 6.0 else 7.0 end
                                                                    as carbs_g_per_kg
    from sized s
    cross join energy_baseline b
    cross join weight_status ws
),
floored as (
    select
        *,
        1.8 * kg                                                    as protein,
        carbs_g_per_kg * kg                                         as carb_floor,
        0.6 * kg                                                    as fat_min,
        -- the target if cutting, and the one that applies (none before the
        -- cut starts); the first feeds the pace projection
        greatest(burn_kcal - cut_deficit_goal,
                 coalesce(1.8 * kg * 4 + carbs_g_per_kg * kg * 4 + 0.6 * kg * 9, 0))
                                                                    as cut_target,
        greatest(burn_kcal - case when before_cut then 0 else cut_deficit_goal end,
                 coalesce(1.8 * kg * 4 + carbs_g_per_kg * kg * 4 + 0.6 * kg * 9, 0))
                                                                    as target
    from burned
),
split as (
    select
        *,
        greatest(fat_min, least(0.25 * target / 9, (target - protein * 4 - carb_floor * 4) / 9))
                                                                    as fat
    from floored
)
select
    date,
    dayname(date)                                   as weekday,
    is_today,
    week_type,
    round(hours, 1)                                 as expected_training_h,
    basis,
    round(burn_kcal, -1)                            as burn_kcal,
    round(burn_kcal - target, -1)                   as deficit_kcal,
    round(target, -1)                               as target_kcal,
    before_cut,
    round(burn_kcal - cut_target, -1)               as cut_deficit_kcal,
    round(protein / 5) * 5                          as protein_g,
    round((target - protein * 4 - fat * 9) / 4 / 5) * 5
                                                    as carbs_g,
    round(fat / 5) * 5                              as fat_g,
    carbs_g_per_kg,
    -- Carbs per hour to take in during a session longer than about 75 min
    -- (part of the day's carbs, not on top of them).
    case when hours >= 2.5 then 75 when hours >= 1.25 then 45 else 0 end
                                                    as session_carbs_g_per_h
from split
order by date;

-- One row: the pace a week of cutting targets adds up to (the next seven
-- days, as if the cut were on), and where that leaves the weight when the
-- taper starts if it holds through the weeks of cutting left. This is the
-- honest version of weight_status.projected_weight_lb, which assumes the
-- goal pace; the 20% cap and fully fuelled long days can make it slower.
create or replace view weight_pace_from_targets as
with pace as (
    select avg(cut_deficit_kcal) * 7 / 3500 as lb_per_week from nutrition_daily
)
select
    round(p.lb_per_week, 2)                                          as lb_per_week,
    round(w.trend_lb - p.lb_per_week * w.weeks_left, 1)              as projected_weight_lb,
    w.target_weight_lb,
    w.deficit_end
from pace p
cross join weight_status w
where w.target_weight_lb is not null and w.trend_lb is not null;

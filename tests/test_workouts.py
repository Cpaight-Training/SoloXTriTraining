"""The workout behind each planned session: sized to the planned time, with
the athlete's own watts, heart rates and swim distances."""

from datetime import date

from tip import workouts


def describe(discipline, session, hours, **kw):
    kw.setdefault("ftp", 211)
    kw.setdefault("week_type", "build")
    return workouts.describe(discipline, session, hours, **kw)


def test_climbing_intervals_use_the_ftp_and_fit_the_planned_time():
    w = describe("bike", "climbing intervals", 1.25, phase="Base II")
    assert w["summary"] == "4 x 8 min at 186-198 W"     # 88-94% of 211 W
    build = describe("bike", "climbing intervals", 1.25, phase="Build")
    assert "10 min at 194-205 W" in build["summary"]
    assert "70-80 rpm" in build["steps"][1]


def test_easy_weeks_shrink_the_hard_parts():
    deload = describe("bike", "climbing intervals", 2.0, phase="Base II", week_type="deload")
    assert deload["summary"].startswith("3 x")
    taper = describe("bike", "climbing intervals", 1.0, phase="Taper", week_type="taper")
    assert taper["summary"].startswith("openers")
    run = describe("run", "easy run", 0.7, week_type="deload")
    assert not any("strides" in s for s in run["steps"])


def test_zone_2_rides_give_watts_and_heart_rate_and_fall_back_to_heart_rate():
    w = describe("bike", "zone 2", 1.0)
    assert "127-148 W" in w["steps"][1] and "123-143" in w["steps"][1]
    no_ftp = describe("bike", "zone 2", 1.0, ftp=None)
    assert "W" not in no_ftp["summary"] and "123-143" in no_ftp["summary"]


def test_swims_are_sized_from_the_swimmers_own_rate_and_add_up():
    w = describe("swim", "technique", 0.6, phase="Base I", swim_m_per_min=39)
    assert w["summary"].startswith("1,400 m")
    metres = [300, 8 * 50, 6 * 100, 100]                 # warm-up, drills, main, cool-down
    assert sum(metres) == 1400
    faster = describe("swim", "technique", 0.6, phase="Base I", swim_m_per_min=45)
    assert faster["summary"].startswith("1,600 m")


def test_open_water_prep_starts_late_in_the_plan():
    early = describe("swim", "distance day", 1.0, phase="Build", week=22)
    late = describe("swim", "distance day", 1.0, phase="Build", week=30)
    assert not any("wetsuit" in n for n in early["notes"])
    assert any("wetsuit" in n for n in late["notes"])


def test_runs_are_by_heart_rate():
    assert "under 140" in describe("run", "long run", 1.5, phase="Base I")["steps"][0]
    assert "150-158" in describe("run", "brick run", 0.4, phase="Build")["summary"]


def test_the_ftp_in_force_on_a_date():
    assert workouts.ftp_on(date(2026, 12, 4)) is None
    assert workouts.ftp_on(date(2026, 12, 5)) == 211


def _swim_metres(steps):
    """Add up a swim's steps: 'N x M m' sets count once (the '= T m' is a
    restatement), lone 'X m' pieces count as they are."""
    import re
    total = 0
    for step in steps:
        sets = re.findall(r"(\d+) x (\d+) m", step)
        if sets:
            total += sum(int(n) * int(m) for n, m in sets)
        else:
            total += sum(int(x.replace(",", "")) for x in re.findall(r"(\d[\d,]*) m\b", step)[:1])
    return total


def test_every_swims_steps_add_up_to_its_total():
    for session in ("technique", "technique and drills", "short repeats", "continuous sets",
                    "distance day", "easy swim"):
        for hours in (0.4, 0.5, 0.6, 0.65, 0.75, 0.8, 0.9, 1.0, 1.1):
            for rate in (33, 39, 45):
                for phase, week_type in (("Base I", "build"), ("Build", "build"), ("Build", "deload")):
                    w = describe("swim", session, hours, phase=phase, week_type=week_type, swim_m_per_min=rate)
                    stated = int(w["summary"].split(" m")[0].replace(",", ""))
                    assert _swim_metres(w["steps"]) == stated, (session, hours, rate, phase, w)

"""The athlete's goals and reminder settings: what onboarding would ask.

Kept in data/profile.json, which is git-ignored, because a goal weight is
personal. Every field is optional: with no target weight the app still runs,
and the nutrition targets aim for maintenance instead of a deficit.

    target_weight_lb   goal weight, or null for no weight goal
    target_date        when to reach it; null means race day
    cut_start          when to start eating in a deficit; null means now
                       (until then, targets are for maintenance)
    weigh_in_days      0 = Monday ... 6 = Sunday
    reminder_time      "HH:MM", local time, for the weigh-in reminder
    reminders          send weigh-in reminders to subscribed phones
    briefing_time      "HH:MM", earliest time for the morning briefing
    briefing           send the morning briefing to subscribed phones
    recap_time         "HH:MM", when the Sunday week review goes out
    recap              send the Sunday week review to subscribed phones
"""

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date

from tip.config import DATA_DIR

PROFILE_PATH = DATA_DIR / "profile.json"
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class ProfileError(ValueError):
    pass


@dataclass
class Profile:
    target_weight_lb: float | None = None
    target_date: date | None = None
    cut_start: date | None = None
    weigh_in_days: list[int] = field(default_factory=lambda: [0, 2, 4])
    reminder_time: str = "07:00"
    reminders: bool = True
    briefing_time: str = "06:30"
    briefing: bool = True
    recap_time: str = "19:00"
    recap: bool = True

    def to_json(self) -> dict:
        data = asdict(self)
        for name in ("target_date", "cut_start"):
            value = getattr(self, name)
            data[name] = value.isoformat() if value else None
        return data


def validate(data: dict) -> Profile:
    """Build a Profile from untrusted input, or raise ProfileError."""
    known = {f for f in Profile.__dataclass_fields__}
    unknown = set(data) - known
    if unknown:
        raise ProfileError(f"Unknown settings: {', '.join(sorted(unknown))}")
    profile = Profile()

    weight = data.get("target_weight_lb")
    if weight not in (None, ""):
        try:
            weight = round(float(weight), 1)
        except (TypeError, ValueError):
            raise ProfileError("Goal weight must be a number.") from None
        if not 80 <= weight <= 500:
            raise ProfileError("Goal weight must be between 80 and 500 lb.")
        profile.target_weight_lb = weight

    for name, label in (("target_date", "Goal date"), ("cut_start", "Start date")):
        when = data.get(name)
        if when not in (None, ""):
            try:
                setattr(profile, name, date.fromisoformat(str(when)))
            except ValueError:
                raise ProfileError(f"{label} must look like 2027-04-10.") from None

    if "weigh_in_days" in data:
        days = data["weigh_in_days"]
        if not isinstance(days, list) or not all(isinstance(d, int) and 0 <= d <= 6 for d in days):
            raise ProfileError("Weigh-in days must be numbers from 0 (Monday) to 6 (Sunday).")
        profile.weigh_in_days = sorted(set(days))

    for name, label in (("reminder_time", "Reminder time"), ("briefing_time", "Briefing time"),
                        ("recap_time", "Week review time")):
        if name in data:
            m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(data[name]))
            if not m:
                raise ProfileError(f"{label} must look like 07:00.")
            setattr(profile, name, f"{int(m.group(1)):02d}:{m.group(2)}")

    for name, label in (("reminders", "Reminders"), ("briefing", "Briefing"), ("recap", "Week review")):
        if name in data:
            if not isinstance(data[name], bool):
                raise ProfileError(f"{label} must be true or false.")
            setattr(profile, name, data[name])
    return profile


def load() -> Profile:
    if not PROFILE_PATH.exists():
        return Profile()
    try:
        return validate(json.loads(PROFILE_PATH.read_text(encoding="utf-8")))
    except (ProfileError, json.JSONDecodeError):
        return Profile()


def save(profile: Profile) -> None:
    PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PROFILE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(profile.to_json(), indent=2), encoding="utf-8")
    os.replace(tmp, PROFILE_PATH)

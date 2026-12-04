"""Extract: pull Garmin Connect data and land it, untouched, as raw JSON.

Design rules
------------
1. Land first, model later. Each API response is written to disk exactly as
   Garmin returned it, wrapped in a small envelope. All cleaning happens in
   SQL, so a modelling mistake never needs a re-download.
2. One file per natural key (activity id, or endpoint + calendar date).
   Re-running overwrites the same file, so the extract is idempotent and
   duplicates cannot exist.
3. A calendar day is only "complete" once it has been fetched after it ended.
   Today's resting HR is still moving, so today is always re-fetched and is
   flagged complete=false until a later run picks it up again.
"""

import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from garminconnect import Garmin

from tip.config import GARMIN_TOKENSTORE, RAW_DIR

# endpoint name -> the client method that fetches one calendar day
WELLNESS_ENDPOINTS = {
    "stats": "get_stats",
    "sleep": "get_sleep_data",
    "hrv": "get_hrv_data",
}

POLITE_DELAY_S = 0.3


def connect() -> Garmin:
    api = Garmin()
    api.login(tokenstore=str(GARMIN_TOKENSTORE))
    return api


def _write(endpoint: str, key: str, payload, complete: bool) -> Path:
    path = RAW_DIR / endpoint / f"{key}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    envelope = {
        "source": "garmin",
        "endpoint": endpoint,
        "key": key,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "complete": complete,
        "payload": payload,
    }
    path.write_text(json.dumps(envelope), encoding="utf-8")
    return path


def _is_complete(endpoint: str, key: str) -> bool:
    path = RAW_DIR / endpoint / f"{key}.json"
    if not path.exists():
        return False
    try:
        return bool(json.loads(path.read_text(encoding="utf-8")).get("complete"))
    except (json.JSONDecodeError, OSError):
        return False


def extract_activities(api: Garmin, start: date, end: date) -> list[dict]:
    """One file per activity, keyed by Garmin's activityId."""
    activities = api.get_activities_by_date(start.isoformat(), end.isoformat())
    for a in activities:
        _write("activities", str(a["activityId"]), a, complete=True)
    return activities


def extract_heart_rate_gaps(api: Garmin, activities: list[dict]) -> int:
    """The watch's all-day heart rate, for days with a workout that arrived
    without heart rate (a Zwift ride that never received the watch's
    broadcast, for example). One file per day; only those days are fetched."""
    today = date.today()
    days = sorted({a["startTimeLocal"][:10] for a in activities
                   if not a.get("averageHR") and a.get("startTimeLocal")})
    n = 0
    for key in days:
        if _is_complete("heart_rate", key):
            continue
        _write("heart_rate", key, api.get_heart_rates(key), complete=date.fromisoformat(key) < today)
        n += 1
        time.sleep(POLITE_DELAY_S)
    return n


def extract_wellness(api: Garmin, start: date, end: date) -> dict:
    """One file per endpoint per calendar day. Skips days already complete."""
    today = date.today()
    counts = {"fetched": 0, "skipped": 0, "failed": 0}
    day = start
    while day <= end:
        key = day.isoformat()
        for endpoint, method in WELLNESS_ENDPOINTS.items():
            if _is_complete(endpoint, key):
                counts["skipped"] += 1
                continue
            try:
                payload = getattr(api, method)(key)
            except Exception as exc:  # one bad day must not kill the run
                print(f"  ! {endpoint} {key}: {exc}")
                counts["failed"] += 1
                continue
            _write(endpoint, key, payload, complete=day < today)
            counts["fetched"] += 1
            time.sleep(POLITE_DELAY_S)
        day += timedelta(days=1)
    return counts


def extract_weight(api: Garmin, start: date, end: date) -> int:
    """One file per day that has a weigh-in."""
    today = date.today()
    result = api.get_weigh_ins(start.isoformat(), end.isoformat()) or {}
    n = 0
    for summary in result.get("dailyWeightSummaries", []):
        key = (summary.get("summaryDate") or "")[:10]
        if not key:
            continue
        _write("weight", key, summary, complete=date.fromisoformat(key) < today)
        n += 1
    return n


def extract_thresholds(api: Garmin) -> None:
    """Snapshot Garmin's auto-detected lactate threshold and the athlete's
    heart-rate zones, keyed by today."""
    _write(
        "lactate_threshold",
        date.today().isoformat(),
        api.get_lactate_threshold(),
        complete=True,
    )
    _write(
        "hr_zones",
        date.today().isoformat(),
        api.connectapi("/biometric-service/heartRateZones"),
        complete=True,
    )


def run(days: int) -> None:
    end = date.today()
    start = end - timedelta(days=days)
    api = connect()
    print(f"Extracting {start} .. {end}")

    activities = extract_activities(api, start, end)
    print(f"  activities: {len(activities)} landed")

    try:
        n = extract_heart_rate_gaps(api, activities)
        print(f"  heart rate: {n} days of all-day heart rate landed for workouts without it")
    except Exception as exc:
        print(f"  ! all-day heart rate unavailable: {exc}")

    c = extract_wellness(api, start, end)
    print(
        f"  wellness:   {c['fetched']} fetched, {c['skipped']} already complete, "
        f"{c['failed']} failed"
    )

    try:
        n = extract_weight(api, start, end)
        print(f"  weight:     {n} weigh-in days landed")
    except Exception as exc:
        print(f"  ! weight unavailable: {exc}")

    try:
        extract_thresholds(api)
        print("  thresholds: snapshot landed")
    except Exception as exc:
        print(f"  ! thresholds unavailable: {exc}")

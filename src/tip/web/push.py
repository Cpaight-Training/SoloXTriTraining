"""Phone notifications (Web Push): the weigh-in reminder, the morning
briefing, the Sunday week review, and a heads-up when a workout arrives
without heart rate.

The app signs its notifications with its own key pair (VAPID). The private
key is generated on first use and kept on the data volume, readable only by
the app, so there is no extra secret to manage; a phone that subscribed
keeps working across deploys because the volume persists.

Subscriptions are the push addresses the athlete's phones handed over when
notifications were turned on. The server only ever sends to the browser
vendors' push services (Apple, Google, Mozilla, Microsoft), never to an
arbitrary address, because a subscription's address arrives from a request.
"""

import base64
import json
import logging
import os
import re
import threading
from datetime import date, datetime, time, timedelta
from urllib.parse import urlparse

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid02
from pywebpush import WebPushException, webpush

from tip import config
from tip import profile as profile_mod
from tip.db import connect_read_only

log = logging.getLogger("tip.push")

PUSH_DIR = config.DATA_DIR / "push"
KEY_PATH = PUSH_DIR / "vapid_private.pem"
SUBS_PATH = PUSH_DIR / "subscriptions.json"
STATE_PATH = PUSH_DIR / "state.json"
MAX_SUBSCRIPTIONS = 10

# Hosts of the browser vendors' push services.
PUSH_HOST_SUFFIXES = (
    ".push.apple.com",
    "fcm.googleapis.com",
    ".push.services.mozilla.com",
    ".notify.windows.com",
)

# A reminder is sent in the first hours after the set time, not late at
# night if the server was down at the right moment.
REMINDER_WINDOW = timedelta(hours=3)

# The briefing waits for last night's sleep and HRV to reach Garmin (they
# arrive when the watch syncs with the phone), checking Garmin at most every
# BRIEFING_SYNC_EVERY, then goes out without them after BRIEFING_WAIT.
BRIEFING_WAIT = timedelta(hours=3)
BRIEFING_WINDOW = timedelta(hours=4)
BRIEFING_SYNC_EVERY = timedelta(minutes=20)
BRIEFING_MAX_CHARS = 240
BRIEFING_QUESTION = (
    "This is the morning briefing, shown as a phone notification. Answer in plain "
    "text with no Markdown, in at most two short sentences and 200 characters: "
    "today's call (what session, how long, how hard) and today's calorie target. "
    "If last night's sleep and HRV have not synced yet, say so first. "
    "Do not propose notes."
)
BRIEFING_TITLES = {
    "green": "Green: train as planned",
    "amber": "Amber: easy only today",
    "red": "Red: easy or rest today",
}

# The Sunday review goes out from the set time, for a few hours.
RECAP_WINDOW = timedelta(hours=4)

# Workouts without heart rate are reported once, for the last two days. One
# with no heart rate anywhere is reported only once the watch log has had
# time to arrive, so a ride that just finished is not reported too early.
ALERT_DAYS = 2
NO_HR_GRACE = timedelta(hours=2)

_lock = threading.Lock()


# ---------- keys ----------


def _private_key() -> Vapid02:
    with _lock:
        if not KEY_PATH.exists():
            PUSH_DIR.mkdir(parents=True, exist_ok=True)
            key = ec.generate_private_key(ec.SECP256R1())
            pem = key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            fd = os.open(KEY_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(pem)
        return Vapid02.from_file(str(KEY_PATH))


def public_key() -> str:
    """The key phones need to subscribe, as base64url (no padding)."""
    raw = _private_key().public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


# ---------- subscriptions ----------


class SubscriptionError(ValueError):
    pass


def _read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path, value) -> None:
    PUSH_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def validate_subscription(data: dict) -> dict:
    """Keep only the fields a push needs, and only for a known push service."""
    endpoint = data.get("endpoint")
    keys = data.get("keys") or {}
    if not isinstance(endpoint, str) or len(endpoint) > 2048:
        raise SubscriptionError("Missing push address.")
    url = urlparse(endpoint)
    host = (url.hostname or "").lower()
    if url.scheme != "https" or not any(
        host == s.lstrip(".") or host.endswith(s) for s in PUSH_HOST_SUFFIXES
    ):
        raise SubscriptionError("That push address is not a known push service.")
    p256dh, auth = keys.get("p256dh"), keys.get("auth")
    if not (isinstance(p256dh, str) and isinstance(auth, str) and 0 < len(p256dh) < 200 and 0 < len(auth) < 100):
        raise SubscriptionError("Missing push keys.")
    return {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}


def subscriptions() -> list[dict]:
    return _read_json(SUBS_PATH, [])


def subscribe(data: dict) -> None:
    sub = validate_subscription(data)
    with _lock:
        subs = [s for s in subscriptions() if s["endpoint"] != sub["endpoint"]]
        subs.append(sub)
        _write_json(SUBS_PATH, subs[-MAX_SUBSCRIPTIONS:])


def unsubscribe(endpoint: str) -> None:
    with _lock:
        _write_json(SUBS_PATH, [s for s in subscriptions() if s["endpoint"] != endpoint])


def send(title: str, body: str, subject: str, url: str = "/") -> int:
    """Send to every subscribed phone. Returns how many accepted it.

    `subject` is the app's public address; push services use it to contact
    the sender about problems. Subscriptions the service reports as gone
    (the phone turned notifications off) are removed.
    """
    key = _private_key()
    payload = json.dumps({"title": title, "body": body, "url": url if url.startswith("/") and not url.startswith("//") else "/"})
    sent, gone = 0, []
    for sub in subscriptions():
        try:
            webpush(sub, data=payload, vapid_private_key=key,
                    vapid_claims={"sub": subject}, ttl=6 * 3600, timeout=15)
            sent += 1
        except WebPushException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (404, 410):
                gone.append(sub["endpoint"])
            else:
                log.warning("push failed: %s", status or exc)
    for endpoint in gone:
        unsubscribe(endpoint)
    return sent


# ---------- the weigh-in reminder ----------


def reminder_due(now: datetime, p: profile_mod.Profile, last_sent: date | None, weighed_today: bool) -> bool:
    """Whether to send the weigh-in reminder at `now` (local time)."""
    if not p.reminders or now.weekday() not in p.weigh_in_days:
        return False
    if last_sent == now.date() or weighed_today:
        return False
    hour, minute = map(int, p.reminder_time.split(":"))
    start = datetime.combine(now.date(), time(hour, minute))
    return start <= now < start + REMINDER_WINDOW


def _weigh_in_status(today: date) -> tuple[bool, int | None]:
    """(weighed today?, days since the last weigh-in) from the warehouse."""
    if not config.DB_PATH.exists():
        return False, None
    with connect_read_only(config.DB_PATH) as con:
        last = con.execute(
            "select max(date) from daily_wellness where weight_lb is not null"
        ).fetchone()[0]
    if last is None:
        return False, None
    return last >= today, (today - last).days


def check_reminder(subject: str, sync_first) -> bool:
    """Send the weigh-in reminder if it is due. True if one went out."""
    now = datetime.now()
    p = profile_mod.load()
    state = _read_json(STATE_PATH, {})
    last_sent = date.fromisoformat(state["last_reminder"]) if state.get("last_reminder") else None
    weighed, _ = _weigh_in_status(now.date())
    if not reminder_due(now, p, last_sent, weighed):
        return False
    if not subscriptions():
        return False
    # The athlete may have weighed in and logged it since the last sync.
    sync_first()
    weighed, days_since = _weigh_in_status(now.date())
    if weighed:
        _write_json(STATE_PATH, {**state, "last_reminder": now.date().isoformat()})
        return False
    since = f" Last weigh-in: {days_since} days ago." if days_since else ""
    sent = send(
        "Weigh-in day",
        "Step on the scale before breakfast, then log it in Garmin Connect." + since,
        subject,
    )
    _write_json(STATE_PATH, {**state, "last_reminder": now.date().isoformat()})
    log.info("weigh-in reminder sent to %d phone(s)", sent)
    return sent > 0


# ---------- the morning briefing ----------


def briefing_due(now: datetime, p: profile_mod.Profile, last_sent: date | None) -> bool:
    """Whether the briefing's window is open at `now` and it has not gone out today."""
    if not p.briefing or last_sent == now.date():
        return False
    hour, minute = map(int, p.briefing_time.split(":"))
    start = datetime.combine(now.date(), time(hour, minute))
    return start <= now < start + BRIEFING_WINDOW


def _today(today: date) -> dict | None:
    """Today's readiness and fuel targets, or None before today's data exists."""
    if not config.DB_PATH.exists():
        return None
    with connect_read_only(config.DB_PATH) as con:
        row = con.execute(
            "select r.signal, r.reasons, "
            "(r.hrv_last_night is not null or r.sleep_hours is not null) as night_synced, "
            "n.target_kcal, n.protein_g, n.carbs_g, n.fat_g "
            "from readiness_daily r left join nutrition_daily n on n.date = r.date "
            "where r.date = ?",
            [today],
        ).fetchone()
    if row is None:
        return None
    keys = ["signal", "reasons", "night_synced", "target_kcal", "protein_g", "carbs_g", "fat_g"]
    return dict(zip(keys, row))


def plain_text(text: str, limit: int = BRIEFING_MAX_CHARS) -> str:
    """A coach answer as notification text: no Markdown, one paragraph, short."""
    text = re.sub(r"[*_`#>|]", "", text)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"


def _fallback_briefing(t: dict | None) -> str:
    """The briefing without the coach, if the coach cannot answer."""
    if not t:
        return "Today's data hasn't arrived from Garmin yet. Open the app for the latest."
    parts = []
    if t.get("reasons") and t.get("signal") != "green":
        parts.append(f"{t['reasons']}.")
    if t.get("target_kcal"):
        parts.append(
            f"Eat {t['target_kcal']:,.0f} kcal: {t['protein_g']:.0f} g protein, "
            f"{t['carbs_g']:.0f} g carbs, {t['fat_g']:.0f} g fat."
        )
    if not t.get("night_synced"):
        parts.append("Last night's sleep and HRV haven't synced yet.")
    return " ".join(parts) or "Open the app for today's plan."


def _ask_coach(question: str) -> str:
    from tip.coach import BRIEFING_MODEL, Coach

    return Coach(model=BRIEFING_MODEL).ask(question).text


def check_briefing(subject: str, sync_first, ask=_ask_coach, now: datetime | None = None) -> bool:
    """Send the morning briefing if it is due. True if one went out."""
    now = now or datetime.now()
    p = profile_mod.load()
    state = _read_json(STATE_PATH, {})
    last_sent = date.fromisoformat(state["last_briefing"]) if state.get("last_briefing") else None
    if not briefing_due(now, p, last_sent) or not subscriptions():
        return False

    hour, minute = map(int, p.briefing_time.split(":"))
    start = datetime.combine(now.date(), time(hour, minute))
    t = _today(now.date())
    if not (t and t["night_synced"]) and now < start + BRIEFING_WAIT:
        synced_at = state.get("briefing_sync_at")
        if synced_at and now - datetime.fromisoformat(synced_at) < BRIEFING_SYNC_EVERY:
            return False
        _write_json(STATE_PATH, {**state, "briefing_sync_at": now.isoformat(timespec="seconds")})
        state = _read_json(STATE_PATH, {})
        sync_first()
        t = _today(now.date())
        if not (t and t["night_synced"]):
            return False

    # Marked first, so a slow or failing coach can never send it twice.
    _write_json(STATE_PATH, {**state, "last_briefing": now.date().isoformat()})
    try:
        body = plain_text(ask(BRIEFING_QUESTION)) or _fallback_briefing(t)
    except Exception:
        log.exception("briefing: the coach could not answer; sending the plain version")
        body = _fallback_briefing(t)
    title = BRIEFING_TITLES.get((t or {}).get("signal"), "Today's briefing")
    sent = send(title, body, subject)
    log.info("morning briefing sent to %d phone(s)", sent)
    return sent > 0


# ---------- the Sunday week review ----------


def recap_due(now: datetime, p: profile_mod.Profile, last_sent: date | None) -> bool:
    if not p.recap or now.weekday() != 6 or last_sent == now.date():
        return False
    hour, minute = map(int, p.recap_time.split(":"))
    start = datetime.combine(now.date(), time(hour, minute))
    return start <= now < start + RECAP_WINDOW


def check_recap(subject: str, sync_first, ask=_ask_coach, now: datetime | None = None) -> bool:
    """Build, keep and send the Sunday review if it is due. True if one went out."""
    from tip.web import recap

    now = now or datetime.now()
    p = profile_mod.load()
    state = _read_json(STATE_PATH, {})
    last_sent = date.fromisoformat(state["last_recap"]) if state.get("last_recap") else None
    if not recap_due(now, p, last_sent):
        return False
    # Marked first, so a slow or failing coach can never send it twice.
    _write_json(STATE_PATH, {**state, "last_recap": now.date().isoformat()})
    sync_first()  # today's long session may not be in yet
    r = recap.build(recap.week_start_of(now.date()), now.date())
    try:
        r["coach"] = plain_text(ask(recap.coach_question(r)), limit=700) or None
    except Exception:
        log.exception("recap: the coach could not answer; keeping the numbers only")
    recap.save(r)
    if not subscriptions():
        return False
    title = f"Week {r['week']} review" if r.get("week") else "Week review"
    sent = send(title, r["push"], subject, url="/#today")
    log.info("week review sent to %d phone(s)", sent)
    return sent > 0


# ---------- workouts without heart rate ----------


def check_workout_alerts(subject: str, now: datetime | None = None) -> int:
    """Report each recent workout that arrived without heart rate, once.
    Returns how many were reported."""
    now = now or datetime.now()
    if not config.DB_PATH.exists():
        return 0
    with connect_read_only(config.DB_PATH) as con:
        rows = con.execute(
            "select activity_id, date, activity_name, hr_source, avg_hr, "
            "started_at_local + to_seconds(cast(duration_min * 60 as bigint)) as ended_at "
            "from activity_load "
            "where date >= ? and hr_source is distinct from 'recorded' order by started_at_local",
            [now.date() - timedelta(days=ALERT_DAYS)],
        ).fetchall()
    state = _read_json(STATE_PATH, {})
    seen = state.get("alerted_activities")
    if seen is None:
        # First run: what is already there is old news.
        _write_json(STATE_PATH, {**state, "alerted_activities": [r[0] for r in rows]})
        return 0
    new = [r for r in rows if r[0] not in seen
           and (r[3] == "watch_all_day" or (r[5] and now - r[5] >= NO_HR_GRACE))]
    if not new:
        return 0
    for activity_id, day, name, source, avg_hr, _ended in new:
        what = f"{(name or 'A workout')[:60]} ({day:%b} {day.day})"
        if source == "watch_all_day":
            body = (f"{what} arrived without heart rate, so it was filled in from your watch's "
                    f"all-day log (avg {avg_hr:.0f} bpm). If it was a Zwift ride, check Zwift is "
                    "paired to your heart rate.")
        else:
            body = (f"{what} has no heart rate, and your watch has no readings for it, "
                    "so it isn't counted in your training load.")
        if subscriptions():
            send("Workout without heart rate", body, subject)
        seen.append(activity_id)
    _write_json(STATE_PATH, {**_read_json(STATE_PATH, {}), "alerted_activities": seen[-100:]})
    return len(new)


def start(subject: str, sync_first, stop: threading.Event, every_minutes: int = 5) -> threading.Thread:
    def loop() -> None:
        while not stop.wait(every_minutes * 60):
            for name, check in (
                ("reminder", lambda: check_reminder(subject, sync_first)),
                ("briefing", lambda: check_briefing(subject, sync_first)),
                ("week review", lambda: check_recap(subject, sync_first)),
                ("workout alert", lambda: check_workout_alerts(subject)),
            ):
                try:
                    check()
                except Exception:
                    log.exception("%s check failed", name)

    thread = threading.Thread(target=loop, name="tip-reminders", daemon=True)
    thread.start()
    return thread

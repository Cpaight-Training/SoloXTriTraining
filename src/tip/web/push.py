"""Phone notifications (Web Push) and the weigh-in reminder.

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


def send(title: str, body: str, subject: str) -> int:
    """Send to every subscribed phone. Returns how many accepted it.

    `subject` is the app's public address; push services use it to contact
    the sender about problems. Subscriptions the service reports as gone
    (the phone turned notifications off) are removed.
    """
    key = _private_key()
    payload = json.dumps({"title": title, "body": body})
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


def start(subject: str, sync_first, stop: threading.Event, every_minutes: int = 5) -> threading.Thread:
    def loop() -> None:
        while not stop.wait(every_minutes * 60):
            try:
                check_reminder(subject, sync_first)
            except Exception:
                log.exception("reminder check failed")

    thread = threading.Thread(target=loop, name="tip-reminders", daemon=True)
    thread.start()
    return thread

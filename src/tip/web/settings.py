"""Web settings, all from environment variables.

The app fails closed: unless Google sign-in is fully configured it refuses
to start, except in local development mode, which only listens on this
computer (127.0.0.1).

    GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET   the Google OAuth client
    ALLOWED_EMAILS          comma-separated Google accounts that may sign in
    SESSION_SECRET          random string that signs the session cookie
    PUBLIC_URL              the app's address, e.g. https://name.fly.dev
    DAILY_QUESTION_LIMIT    questions per day before the coach stops (cost cap)
    SYNC_INTERVAL_MINUTES   how often the background sync runs (0 = never)
    TIP_DEV=1               local development: no sign-in, localhost only
"""

import os
from dataclasses import dataclass


class SettingsError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    dev: bool
    google_client_id: str
    google_client_secret: str
    allowed_emails: frozenset[str]
    session_secret: str
    public_url: str
    daily_question_limit: int
    sync_interval_minutes: int

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")


def load() -> Settings:
    dev = os.environ.get("TIP_DEV") == "1"
    allowed = frozenset(
        e.strip().lower() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()
    )
    settings = Settings(
        dev=dev,
        google_client_id=os.environ.get("GOOGLE_CLIENT_ID", ""),
        google_client_secret=os.environ.get("GOOGLE_CLIENT_SECRET", ""),
        allowed_emails=allowed,
        session_secret=os.environ.get("SESSION_SECRET", "dev-only-not-secret" if dev else ""),
        public_url=os.environ.get("PUBLIC_URL", "http://127.0.0.1:8080" if dev else "").rstrip("/"),
        daily_question_limit=int(os.environ.get("DAILY_QUESTION_LIMIT", "50")),
        sync_interval_minutes=int(os.environ.get("SYNC_INTERVAL_MINUTES", "0" if dev else "60")),
    )
    if not dev:
        missing = [
            name
            for name, value in [
                ("GOOGLE_CLIENT_ID", settings.google_client_id),
                ("GOOGLE_CLIENT_SECRET", settings.google_client_secret),
                ("ALLOWED_EMAILS", settings.allowed_emails),
                ("SESSION_SECRET", settings.session_secret),
                ("PUBLIC_URL", settings.public_url),
            ]
            if not value
        ]
        if missing:
            raise SettingsError(
                "Refusing to start without sign-in configured. Missing: " + ", ".join(missing)
            )
        if len(settings.session_secret) < 32:
            raise SettingsError("SESSION_SECRET must be at least 32 characters.")
    return settings

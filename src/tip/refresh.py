"""Keep the warehouse current without anyone remembering to sync.

Garmin does not notify personal apps when new data arrives, so the app
checks instead: an hourly scheduled sync, and a check before the coach
answers. Both go through sync(), which records every run in data/sync.log.
"""

import contextlib
import io
from datetime import datetime, timedelta

from tip import checks, extract, load
from tip.config import DATA_DIR

SYNC_LOG = DATA_DIR / "sync.log"
STALE_AFTER = timedelta(minutes=30)
RECENT_DAYS = 3  # today plus any day not yet final


def last_sync() -> datetime | None:
    """When the last successful sync finished, or None if there has been none."""
    if not SYNC_LOG.exists():
        return None
    for line in reversed(SYNC_LOG.read_text(encoding="utf-8").splitlines()):
        stamp, _, status = line.partition(" ")
        if status.startswith("ok"):
            try:
                return datetime.fromisoformat(stamp)
            except ValueError:
                continue
    return None


def _log(status: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with SYNC_LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now().isoformat(timespec='seconds')} {status}\n")


def sync(days: int = RECENT_DAYS, quiet: bool = False) -> bool:
    """Extract, rebuild, check. Returns True when everything passed."""
    sink = io.StringIO() if quiet else None
    try:
        with contextlib.redirect_stdout(sink) if quiet else contextlib.nullcontext():
            extract.run(days)
            load.run()
            ok = checks.run()
    except Exception as exc:  # no network, expired Garmin session, ...
        _log(f"failed {type(exc).__name__}: {exc}".replace("\n", " ")[:300])
        if not quiet:
            raise
        return False
    _log("ok" if ok else "ok checks-failed")
    return ok


def refresh_if_stale() -> str:
    """Sync if the data is older than STALE_AFTER. Returns a one-line note."""
    last = last_sync()
    if last is not None and datetime.now() - last < STALE_AFTER:
        minutes = int((datetime.now() - last).total_seconds() // 60)
        return f"Data synced {minutes} min ago."
    if sync(quiet=True):
        return "Data refreshed from Garmin just now."
    when = last.strftime("%b %d %H:%M") if last else "never"
    return f"Could not reach Garmin; using data last synced {when}."

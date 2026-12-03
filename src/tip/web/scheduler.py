"""Background sync inside the web app.

On a server there is no Windows Task Scheduler, so the app runs the Garmin
sync itself on a timer, starting with one sync at startup. On first start
with no warehouse, it backfills a year instead. A sync never runs twice at
once.
"""

import logging
import threading

from tip import config, refresh

log = logging.getLogger("tip.sync")

_lock = threading.Lock()
BACKFILL_DAYS = 365


def run_once(days: int = refresh.RECENT_DAYS) -> bool:
    """One sync, skipped if another is already running. True if it ran and passed."""
    if not _lock.acquire(blocking=False):
        log.info("sync already running; skipped")
        return False
    try:
        ok = refresh.sync(days=days, quiet=True)
        log.info("sync finished: %s", "ok" if ok else "failed or checks failed")
        return ok
    finally:
        _lock.release()


def rebuild() -> None:
    """Rebuild the warehouse from the files already on disk (after the goals
    change). Waits for a running sync to finish rather than racing it."""
    from tip import load

    with _lock:
        load.run()


def is_running() -> bool:
    return _lock.locked()


def start(interval_minutes: int, stop: threading.Event) -> threading.Thread | None:
    """Start the timer thread. interval_minutes <= 0 disables it."""
    if interval_minutes <= 0:
        return None

    def loop() -> None:
        if not config.DB_PATH.exists():
            log.info("no warehouse yet; backfilling %d days", BACKFILL_DAYS)
            run_once(BACKFILL_DAYS)
        else:
            # Sync (and so rebuild) on start, so a deploy that changes the
            # SQL serves the new tables right away, not after an hour.
            run_once()
        while not stop.wait(interval_minutes * 60):
            run_once()

    thread = threading.Thread(target=loop, name="tip-sync", daemon=True)
    thread.start()
    return thread

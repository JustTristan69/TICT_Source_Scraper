"""
Background scheduler that periodically re-scrapes all enabled sources.

Runs as a daemon thread started from FastAPI's lifespan hook. Each enabled
source is scraped once every SCRAPE_INTERVAL_SECONDS (default 7 days). The
scheduler tracks the last scrape timestamp per source and only re-scrapes
sources whose cooldown has elapsed.

This avoids the need for an external cron job or manual re-scraping.
"""

import logging
import time
from threading import Event, Thread
from typing import Any, Dict, List

# How often to check for sources that need re-scraping (every 5 minutes).
POLL_INTERVAL_SECONDS = 5 * 60
# How long to wait between scrapes of the same source (7 days).
SCRAPE_INTERVAL_SECONDS = 7 * 24 * 60 * 60
# Maximum time window over which a batch of due sources is spread (15 minutes).
SCRAPE_SPREAD_SECONDS = 15 * 60

log = logging.getLogger("tict.scheduler")


class BackgroundScheduler:
    """Daemon thread that periodically re-scrapes enabled sources."""

    def __init__(self, scrape_fn, poll_interval: int = POLL_INTERVAL_SECONDS,
                 interval: int = SCRAPE_INTERVAL_SECONDS,
                 spread_window: int = SCRAPE_SPREAD_SECONDS) -> None:
        self._scrape_fn = scrape_fn
        self._poll_interval = poll_interval
        self._interval = interval
        self._spread_window = max(0, spread_window)
        self._stop_event = Event()
        self._thread: Thread | None = None
        self._last_check: float = 0.0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        # Run one check immediately at startup. The per-source timestamp
        # enforces the 7-day interval, so an immediate check does not cause
        # recently scraped sources to be scraped again.
        self._last_check = time.monotonic() - self._poll_interval
        self._thread = Thread(target=self._run, daemon=True, name="tict-scheduler")
        self._thread.start()
        log.info("Background scheduler started (poll=%ss, interval=%ss)", self._poll_interval, self._interval)

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)
        log.info("Background scheduler stopped")

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._tick()
            except Exception as exc:  # pragma: no cover - defensive
                log.exception("Scheduler tick failed: %s", exc)
            # Sleep in small increments so stop() can interrupt promptly.
            if self._stop_event.wait(5):
                break

    def _tick(self) -> None:
        """Check each enabled source and re-scrape if its cooldown elapsed."""
        # Import lazily to avoid circular imports at module load time.
        # Support both package-relative and direct-module import styles.
        try:
            from ..core.database import get_database
            from ..main import utc_now
        except ImportError:
            from core.database import get_database
            from main import utc_now

        now = time.monotonic()
        if now - self._last_check < self._poll_interval:
            return
        self._last_check = now

        db = get_database()
        sources = list(db["sources"].find({"enabled": True}))
        if not sources:
            return

        now_utc = utc_now()
        due_sources = []
        for source in sources:
            last_scraped = source.get("last_scraped_at")
            if last_scraped is None:
                # Never scraped — schedule immediately.
                due_sources.append(source)
                continue
            # MongoDB commonly returns BSON datetimes without timezone info;
            # treat those values as UTC rather than treating subtraction errors
            # as an expired cooldown on every application restart.
            try:
                from datetime import datetime as _dt, timezone as _timezone
                if isinstance(last_scraped, _dt):
                    parsed = last_scraped
                else:
                    parsed = _dt.fromisoformat(str(last_scraped).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=_timezone.utc)
                elapsed = (now_utc - parsed).total_seconds()
            except (TypeError, ValueError) as exc:
                log.warning(
                    "Skipping source %s because last_scraped_at is invalid: %s",
                    source.get("name") or source.get("url"),
                    exc,
                )
                continue
            if elapsed >= self._interval:
                due_sources.append(source)

        # Run one scrape at a time, spreading a batch over the configured
        # window. Waiting is interruptible so stopping the app doesn't leave
        # the scheduler sleeping for the entire window.
        delay = self._spread_window / (len(due_sources) - 1) if len(due_sources) > 1 else 0
        batch_started = time.monotonic()
        for index, source in enumerate(due_sources):
            target_start = batch_started + delay * index
            wait_seconds = max(0, target_start - time.monotonic())
            if wait_seconds and self._stop_event.wait(wait_seconds):
                break
            self._scrape_source(source)

    def _scrape_source(self, source: Dict[str, Any]) -> None:
        """Run the scrape function for a single source."""
        try:
            self._scrape_fn(source)
            log.info("Background scrape completed for source %s", source.get("name") or source.get("url"))
        except Exception as exc:
            log.warning("Background scrape failed for source %s: %s", source.get("name") or source.get("url"), exc)
"Regression tests for the persistent per-source scrape schedule."""
from datetime import datetime, timedelta, timezone
from backend.core import database
from backend import main
from backend.scraping import scheduler as scheduler_module
from backend.scraping.scheduler import BackgroundScheduler

def _tick_with_timestamp(monkeypatch, last_scraped_at, interval=7 * 24 * 60 * 60):
    db = database.MemoryDatabase()
    db["sources"].insert_one({
        "_id": "scheduled-source",
        "name": "Scheduled source",
        "url": "https://example.com",
        "enabled": True,
        "last_scraped_at": last_scraped_at,
    })
    now = datetime(2026, 11, 24, tzinfo=timezone.utc)
    monkeypatch.setattr(database, "get_database", lambda: db)
    monkeypatch.setattr(main, "utc_now", lambda: now)
    scraped = []
    scheduler = BackgroundScheduler(scraped.append, poll_interval=0, interval=interval)
    scheduler._tick()
    return scraped

def test_scheduler_does_not_rescrape_recent_naive_mongodb_timestamp(monkeypatch):
    now = datetime(2026, 11, 24)
    scraped = _tick_with_timestamp(monkeypatch, now - timedelta(days=1))
    assert scraped == []


def test_scheduler_rescrapes_after_seven_days(monkeypatch):
    now = datetime(2026, 11, 24)
    scraped = _tick_with_timestamp(monkeypatch, now - timedelta(days=8))
    assert len(scraped) == 1
    assert scraped[0]["_id"] == "scheduled-source"


def test_scheduler_skips_unparseable_scrape_timestamp(monkeypatch):
    assert _tick_with_timestamp(monkeypatch, "not-a-date") == []


def test_scheduler_spreads_due_sources_sequentially(monkeypatch):
    db = database.MemoryDatabase()
    old_timestamp = datetime(2026, 11, 16, tzinfo=timezone.utc)
    for source_id in ("first", "second", "third"):
        db["sources"].insert_one({
            "_id": source_id,
            "name": source_id,
            "url": f"https://{source_id}.example.com",
            "enabled": True,
            "last_scraped_at": old_timestamp,
        })
    now = datetime(2026, 11, 24, tzinfo=timezone.utc)
    monkeypatch.setattr(database, "get_database", lambda: db)
    monkeypatch.setattr(main, "utc_now", lambda: now)
    scraped = []
    waits = []
    clock = [0.0]

    class NoDelayEvent:
        def wait(self, seconds):
            waits.append(seconds)
            clock[0] += seconds
            return False
    monkeypatch.setattr(scheduler_module.time, "monotonic", lambda: clock[0])
    scheduler = BackgroundScheduler(scraped.append, poll_interval=0, spread_window=60)
    scheduler._stop_event = NoDelayEvent()
    scheduler._tick()

    assert [source["_id"] for source in scraped] == ["first", "second", "third"]
    assert waits == [30, 30]

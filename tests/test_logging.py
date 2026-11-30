from datetime import datetime, timedelta
import logging
from pathlib import Path
from backend.core.logging_config import (
    DailyDirectoryFileHandler,
    configure_logging,
    read_recent_logs,
)


def test_daily_logging_creates_date_folder_and_text_file(tmp_path: Path):
    logger = configure_logging(tmp_path)
    logger.info("test log entry")
    today = datetime.now().date().isoformat()
    log_file = tmp_path / today / f"{today}.txt"
    assert log_file.is_file()
    assert "test log entry" in log_file.read_text(encoding="utf-8")
    assert read_recent_logs(tmp_path)[-1]["line"].endswith("test log entry")


def test_startup_cleanup_removes_only_logs_older_than_30_days(tmp_path: Path):
    today = datetime.now().date()
    expired = tmp_path / (today - timedelta(days=31)).isoformat()
    retained = tmp_path / (today - timedelta(days=30)).isoformat()
    invalid = tmp_path / "not-a-date"
    for directory in (expired, retained, invalid):
        directory.mkdir()

    configure_logging(tmp_path)

    assert not expired.exists()
    assert retained.is_dir()
    assert invalid.is_dir()


def test_log_endpoint_is_available_in_both_api_versions(test_db):
    _db, client = test_db
    assert client.get("/api/logs").status_code == 200
    response = client.get("/api/v1/logs?limit=5")
    assert response.status_code == 200
    assert isinstance(response.json()["logs"], list)

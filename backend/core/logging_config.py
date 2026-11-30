# Daily file logging and retention helpers for the application.
from __future__ import annotations
import logging
import shutil
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOG_ROOT = PROJECT_ROOT / "logs"
LOGGER_NAME = "tict"
RETENTION_DAYS = 30
class DailyDirectoryFileHandler(logging.Handler):
    # Write each log record to a text file inside its calendar-day directory.

    def __init__(self, root: Path = LOG_ROOT) -> None:
        super().__init__()
        self.root = Path(root)
        self._active_day: date | None = None
        self._stream: Any = None
        self._lock = threading.RLock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            with self._lock:
                log_day = datetime.fromtimestamp(record.created).date()
                if log_day != self._active_day:
                    if self._stream:
                        self._stream.close()
                    day_name = log_day.isoformat()
                    day_directory = self.root / day_name
                    day_directory.mkdir(parents=True, exist_ok=True)
                    self._stream = (day_directory / f"{day_name}.txt").open(
                        "a", encoding="utf-8"
                    )
                    self._active_day = log_day
                self._stream.write(self.format(record) + "\n")
                self._stream.flush()
        except Exception:
            self.handleError(record)

    def close(self) -> None:
        with self._lock:
            if self._stream:
                self._stream.close()
                self._stream = None
            super().close()


def configure_logging(root: Path = LOG_ROOT, now: datetime | None = None) -> logging.Logger:
    # Configure daily logging and remove dated log folders older than 30 days.
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    current_date = (now or datetime.now()).date()
    cutoff = current_date - timedelta(days=RETENTION_DAYS)
    for directory in root.iterdir():
        if not directory.is_dir():
            continue
        if directory.is_symlink():
            continue
        try:
            directory_date = date.fromisoformat(directory.name)
        except ValueError:
            continue
        if directory_date < cutoff:
            shutil.rmtree(directory)

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    has_handler = any(
        isinstance(handler, DailyDirectoryFileHandler) and handler.root == root
        for handler in logger.handlers
    )
    if not has_handler:
        handler = DailyDirectoryFileHandler(root)
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s: %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S%z",
            )
        )
        logger.addHandler(handler)
    return logger

def read_recent_logs(root: Path = LOG_ROOT, limit: int = 100) -> list[dict[str, str]]:
    # Return the newest log lines, in chronological order, from dated folders.
    root = Path(root)
    if not root.is_dir():
        return []
    collected: list[dict[str, str]] = []
    for directory in sorted(root.iterdir(), key=lambda item: item.name, reverse=True):
        if not directory.is_dir() or directory.is_symlink():
            continue
        try:
            day = date.fromisoformat(directory.name).isoformat()
        except ValueError:
            continue
        log_file = directory / f"{day}.txt"
        if not log_file.is_file():
            continue
        try:
            lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        collected.extend({"date": day, "line": line} for line in reversed(lines))
        if len(collected) >= limit:
            break
    return list(reversed(collected[:limit]))

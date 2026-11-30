"Shared fixtures for isolated API tests."""
import pytest
from fastapi.testclient import TestClient
from backend.core import database
from backend import main
from backend.core.database import MemoryDatabase
from backend.auth.api_keys import create_api_key
@pytest.fixture(autouse=True)
def set_api_key_encryption_key(monkeypatch):
    monkeypatch.setenv(
        "API_KEY_ENCRYPTION_KEY",
        "YmXHJx1lOa7PN7W8RioKl3C6vW5Z7DBdcKmhWzaFgQw=",
    )

@pytest.fixture
def test_db(monkeypatch):
    db = MemoryDatabase()
    test_key = create_api_key(db, "test-suite")
    monkeypatch.setattr(main, "get_database", lambda: db)
    database.use_test_database(db)
    monkeypatch.setattr(main, "is_private_or_local_destination", lambda _url: False)
    monkeypatch.setattr(main, "scan_source_metadata", lambda _data: {
        "provider": "VirusTotal", "status": "completed", "verdict": "accept", "score": 0,
        "stats": {"malicious": 0, "suspicious": 0, "harmless": 10, "undetected": 5},
        "reasons": ["Test VirusTotal result."], "scope": "Mock scan for tests.",
    })
    with TestClient(main.app, headers={"Authorization": f"Bearer {test_key}"}) as client:
        yield db, client
    database.use_test_database(None)

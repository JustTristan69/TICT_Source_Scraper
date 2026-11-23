"Shared fixtures for isolated API tests."""
import pytest
from fastapi.testclient import TestClient
from backend import database, main
from backend.database import MemoryDatabase
@pytest.fixture
def test_db(monkeypatch):
    db = MemoryDatabase()
    database.use_test_database(db)
    monkeypatch.setattr(main, "is_private_or_local_destination", lambda _url: False)
    monkeypatch.setattr(main, "scan_source_metadata", lambda _data: {
        "provider": "VirusTotal", "status": "completed", "verdict": "accept", "score": 0,
        "stats": {"malicious": 0, "suspicious": 0, "harmless": 10, "undetected": 5},
        "reasons": ["Test VirusTotal result."], "scope": "Mock scan for tests.",
    })
    with TestClient(main.app) as client:
        yield db, client
    database.use_test_database(None)

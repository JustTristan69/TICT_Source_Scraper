from fastapi.testclient import TestClient
from backend.core import database
from backend import main
from backend.auth.api_keys import create_api_key, hash_api_key
from backend.core.database import MemoryDatabase

def make_client(monkeypatch):
    db = MemoryDatabase()
    key = create_api_key(db, "test-client")
    database.use_test_database(db)
    monkeypatch.setattr(main, "get_database", lambda: db)
    return db, key, TestClient(main.app)


def test_api_requires_authorization_bearer_key(monkeypatch):
    _db, key, client = make_client(monkeypatch)
    with client:
        assert client.get("/api/health").status_code == 401
        assert client.get("/api/health", headers={"Authorization": "Bearer wrong-key"}).status_code == 401
        response = client.get("/api/health", headers={"Authorization": f"Bearer {key}"})
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert client.get("/api/health", headers={"X-API-Key": key}).status_code == 401

def test_api_keys_are_hashed_not_stored_as_plaintext(monkeypatch):
    db, key, client = make_client(monkeypatch)
    with client:
        record = db["apiKeys"].find_one({"key_hash": hash_api_key(key)})
        assert record is not None
        assert record["key_hash"] != key
        assert "key" not in record
        assert record["active"] is True

def test_revoked_key_is_rejected_immediately(monkeypatch):
    db, key, client = make_client(monkeypatch)
    with client:
        db["apiKeys"].update_one({"key_hash": hash_api_key(key)}, {"$set": {"active": False}})
        assert client.get("/api/health", headers={"Authorization": f"Bearer {key}"}).status_code == 401

def test_missing_database_auth_fails_closed(monkeypatch):
    monkeypatch.setattr(main, "get_database", lambda: (_ for _ in ()).throw(ConnectionError("offline")))
    db = MemoryDatabase()
    database.use_test_database(db)
    with TestClient(main.app) as client:
        response = client.get("/api/health", headers={"Authorization": "Bearer tict_live_not-a-valid-key"})
        assert response.status_code == 503

def test_ui_shell_and_static_assets_remain_public():
    with TestClient(main.app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/static/app.js").status_code == 200

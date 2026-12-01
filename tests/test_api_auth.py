import pytest
from fastapi.testclient import TestClient
from backend.core import database
from backend import main
from backend.auth.api_keys import create_api_key, decrypt_api_key, encrypt_api_key, hash_api_key, verify_api_key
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
        assert verify_api_key(db, key)

def test_revoked_key_is_rejected_immediately(monkeypatch):
    db, key, client = make_client(monkeypatch)
    with client:
        db["apiKeys"].update_one({"key_hash": hash_api_key(key)}, {"$set": {"active": False}})
        assert client.get("/api/health", headers={"Authorization": f"Bearer {key}"}).status_code == 401

def test_api_key_management_is_available_and_secrets_are_one_time(monkeypatch):
    db, key, client = make_client(monkeypatch)
    with client:
        headers = {"Authorization": f"Bearer {key}"}
        listed = client.get("/api/api-keys", headers=headers)
        assert listed.status_code == 200
        listed_keys = listed.json()["api_keys"]
        assert any(item["id"] for item in listed_keys)
        assert all("prefix" not in item for item in listed_keys)
        assert "key_hash" not in listed.text
        assert key not in listed.text
        created = client.post("/api/api-keys", headers=headers, json={"name": "integration"})
        assert created.status_code == 201
        generated_key = created.json()["api_key"]
        assert len(generated_key) == 64
        assert all(character in "0123456789abcdef" for character in generated_key)
        assert not generated_key.startswith("tict_live_")
        assert generated_key not in client.get("/api/api-keys", headers=headers).text
        key_record = db["apiKeys"].find_one({"key_hash": hash_api_key(generated_key)})
        assert key_record is not None
        assert key_record["name"] == "integration"
        assert set(key_record).isdisjoint({"key", "raw_key", "key_prefix"})
        assert key_record["encrypted_key"] != generated_key
        assert decrypt_api_key(key_record["encrypted_key"]) == generated_key
        assert client.post(f"/api/api-keys/{key_record['_id']}/reveal").status_code == 401
        revealed = client.post(
            f"/api/api-keys/{key_record['_id']}/reveal",
            headers=headers,
        )
        assert revealed.status_code == 200
        assert revealed.json()["api_key"] == generated_key
        assert revealed.headers["cache-control"] == "no-store"
        revoked = client.delete(f"/api/api-keys/{key_record['_id']}", headers=headers)
        assert revoked.status_code == 200
        assert db["apiKeys"].find_one({"key_hash": hash_api_key(generated_key)}) is None

def test_api_key_toggle_disable_and_enable(monkeypatch):
    db, key, client = make_client(monkeypatch)
    with client:
        headers = {"Authorization": f"Bearer {key}"}
        created = client.post("/api/api-keys", headers=headers, json={"name": "toggle-me"})
        assert created.status_code == 201
        generated_key = created.json()["api_key"]
        key_record = db["apiKeys"].find_one({"key_hash": hash_api_key(generated_key)})
        key_id = str(key_record["_id"])

        # Disable the key
        disabled = client.patch(f"/api/api-keys/{key_id}/toggle", headers=headers, json={"enabled": False})
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False
        record = db["apiKeys"].find_one({"key_hash": hash_api_key(generated_key)})
        assert record["active"] is False
        assert "disabled_at" in record
        assert verify_api_key(db, generated_key) is False

        # Re-enable the key
        enabled = client.patch(f"/api/api-keys/{key_id}/toggle", headers=headers, json={"enabled": True})
        assert enabled.status_code == 200
        assert enabled.json()["enabled"] is True
        record = db["apiKeys"].find_one({"key_hash": hash_api_key(generated_key)})
        assert record["active"] is True


def test_env_key_cannot_be_toggled_or_deleted(monkeypatch):
    db, key, client = make_client(monkeypatch)
    with client:
        headers = {"Authorization": f"Bearer {key}"}
        listed = client.get("/api/api-keys", headers=headers)
        env_key = next((k for k in listed.json()["api_keys"] if k.get("name") == "env"), None)
        if env_key:
            assert client.patch(f"/api/api-keys/{env_key['id']}/toggle", headers=headers, json={"enabled": False}).status_code == 403
            assert client.delete(f"/api/api-keys/{env_key['id']}", headers=headers).status_code == 403


def test_api_key_delete_removes_record(monkeypatch):
    db, key, client = make_client(monkeypatch)
    with client:
        headers = {"Authorization": f"Bearer {key}"}
        created = client.post("/api/api-keys", headers=headers, json={"name": "delete-me"})
        assert created.status_code == 201
        generated_key = created.json()["api_key"]
        key_record = db["apiKeys"].find_one({"key_hash": hash_api_key(generated_key)})
        key_id = str(key_record["_id"])
        assert db["apiKeys"].find_one({"_id": key_record["_id"]}) is not None
        deleted = client.delete(f"/api/api-keys/{key_id}", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        assert db["apiKeys"].find_one({"_id": key_record["_id"]}) is None


def test_env_key_seeding_accepts_new_prefix_free_keys(monkeypatch):
    from backend.core.database import _seed_api_key_from_env
    from backend.auth.api_keys import decrypt_api_key, generate_api_key
    db = MemoryDatabase()
    key = generate_api_key()
    monkeypatch.setenv("API_KEY", key)
    _seed_api_key_from_env(db)
    record = db["apiKeys"].find_one({"key_hash": hash_api_key(key)})
    assert record is not None
    assert record["name"] == "env"
    assert "key_prefix" not in record
    assert record["encrypted_key"] != key
    assert decrypt_api_key(record["encrypted_key"]) == key
    assert verify_api_key(db, key)
    assert record["encrypted_key"] != key
    assert decrypt_api_key(record["encrypted_key"]) == key

def test_legacy_prefixed_api_keys_remain_valid_during_migration():
    from backend.auth.api_keys import verify_api_key
    db = MemoryDatabase()
    legacy_key = "tict_live_" + ("a" * 43)
    db["apiKeys"].insert_one({
        "name": "legacy",
        "key_hash": hash_api_key(legacy_key),
        "key_prefix": legacy_key[:16],
        "active": True,
    })
    assert verify_api_key(db, legacy_key)


def test_encryption_key_is_required_and_encryption_is_authenticated(monkeypatch):
    from backend.auth.api_keys import validate_encryption_configuration
    monkeypatch.delenv("API_KEY_ENCRYPTION_KEY")
    with pytest.raises(ValueError, match="API_KEY_ENCRYPTION_KEY is required"):
        validate_encryption_configuration()
    monkeypatch.setenv("API_KEY_ENCRYPTION_KEY", "YmXHJx1lOa7PN7W8RioKl3C6vW5Z7DBdcKmhWzaFgQw=")
    ciphertext = encrypt_api_key("secret-value")
    assert decrypt_api_key(ciphertext) == "secret-value"
    monkeypatch.setenv("API_KEY_ENCRYPTION_KEY", "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")
    with pytest.raises(ValueError, match="could not be decrypted"):
        decrypt_api_key(ciphertext)

def test_knowledge_export_zip_includes_requested_json_and_source_documents(monkeypatch):
    db, key, client = make_client(monkeypatch)
    db["categories"].insert_one({"_id": "cat-1", "category_id": "cat-1", "title": "Category"})
    db["courses"].insert_one({"_id": "course-1", "course_id": "course-1", "title": "Course", "summary": "Useful course content", "source_id": "source-1"})
    db["coursesSections"].insert_one({"_id": "section-1", "section_id": "section-1", "course_id": "course-1", "title": "Section", "body": "Section body"})
    db["questions"].insert_one({"_id": "question-1", "question": "What is this?"})
    db["sources"].insert_one({"_id": "source-1", "source_id": "source-1", "name": "Source", "url": "https://example.test"})
    db["sources"].insert_one({"_id": "source-knowledge", "source_id": "source-1", "title": "Imported Source", "summary": "Useful course content"})
    db["scraping_runs"].insert_one({
        "_id": "run-1",
        "source_id": "source-1",
        "status": "completed",
        "scraped_payload": {"_full_text": "Full original source text", "_raw_html": "<secret>raw html excluded</secret>"},
    })
    with client:
        assert client.post("/api/knowledge/export").status_code == 401
        response = client.post("/api/knowledge/export", headers={"Authorization": "Bearer invalid"})
        assert response.status_code == 401
        response = client.post("/api/knowledge/export", headers={"Authorization": f"Bearer {key}"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/zip")
        assert response.headers["cache-control"] == "no-store"
        import io
        import json
        import zipfile
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            archive_names = set(archive.namelist())
            assert "knowledge_items.json" in archive_names
            assert "categories.json" in archive_names
            assert "courses.json" in archive_names
            assert "coursesSections.json" in archive_names
            assert "questions.json" in archive_names
            assert "branches.json" in archive_names
            assert "export_manifest.json" in archive_names
            assert "sources.json" not in archive_names
            source_txt_files = [name for name in archive_names if name.startswith("sources/") and name.endswith(".txt")]
            assert len(source_txt_files) == 2
            source_texts = [archive.read(name).decode("utf-8") for name in source_txt_files]
            assert any("Useful course content" in text for text in source_texts)
            assert any("Full original source text" in text for text in source_texts)
            assert all("raw_html" not in text and "raw html excluded" not in text for text in source_texts)
            items = json.loads(archive.read("knowledge_items.json"))
            assert {item["target_collection"] for item in items} == {"categories", "courses", "coursesSections", "sources"}
            assert json.loads(archive.read("questions.json"))[0]["question"] == "What is this?"

def test_knowledge_export_includes_approved_source_text_when_no_scrape_run(monkeypatch):
    db, key, client = make_client(monkeypatch)
    db["sources"].insert_one({"_id": "source-2", "source_id": "source-2", "name": "Source", "url": "https://example.test"})
    db["sources"].update_one({"_id": "source-2"}, {"$set": {"_full_text": "Approved source full text"}})
    with client:
        response = client.post("/api/knowledge/export", headers={"Authorization": f"Bearer {key}"})
        import io
        import json
        import zipfile
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            source_txt_files = [name for name in archive.namelist() if name.startswith("sources/") and name.endswith(".txt")]
            assert len(source_txt_files) == 1
            assert "Approved source full text" in archive.read(source_txt_files[0]).decode("utf-8")

def test_api_key_management_requires_authentication(monkeypatch):
    _db, _key, client = make_client(monkeypatch)
    with client:
        assert client.get("/api/api-keys").status_code == 401
        assert client.post("/api/api-keys", json={"name": "unauthorized"}).status_code == 401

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

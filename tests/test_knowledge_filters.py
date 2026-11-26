from fastapi.testclient import TestClient
from backend.core import database
from backend import main
from backend.core.database import MemoryDatabase
from backend.auth.api_keys import create_api_key

def test_knowledge_filters_combine_and_search_fields(monkeypatch):
    db = MemoryDatabase()
    api_key = create_api_key(db, "knowledge-filter-test")
    database.use_test_database(db)
    monkeypatch.setattr(main, "get_database", lambda: db)
    monkeypatch.setattr(main, "is_private_or_local_destination", lambda _url: False)
    monkeypatch.setattr(main, "scan_source_metadata", lambda _data: {"provider": "VirusTotal", "status": "unavailable", "verdict": "unavailable", "score": None, "reasons": [], "scope": "test"})
    client_context = TestClient(main.app, headers={"Authorization": f"Bearer {api_key}"})
    client = client_context.__enter__()
    db["courses"].insert_one({"_id": "course-a", "course_id": "a", "title": "Privacy Basics", "summary": "online safety", "category_id": "privacy", "branch_id": "policy"})
    db["courses"].insert_one({"_id": "course-b", "course_id": "b", "title": "Climate Guide", "summary": "privacy online", "category_id": "climate", "branch_id": "policy"})
    db["coursesSections"].insert_one({"_id": "section-a", "section_id": "s-a", "course_id": "a", "title": "Privacy Details", "body": "deep dive", "category_id": "privacy", "branch_id": "policy"})
    db["branches"].insert_one({"_id": "branch-policy", "branch_id": "policy", "name": "Policy", "description": "Policies"})

    assert [item["id"] for item in client.get("/api/knowledge?category_id=privacy").json()] == ["course-a", "section-a"]
    assert [item["id"] for item in client.get("/api/knowledge?include_lookup_records=true&target_collection=branches").json()] == ["branch-policy"]
    assert [item["id"] for item in client.get("/api/knowledge?include_lookup_records=true").json() if item["target_collection"] == "branches"] == ["branch-policy"]
    assert client.get("/api/dashboard/stats").json()["collections"]["branches"] == 1
    assert client.get("/api/dashboard/stats").json()["collections"]["courses"] == 2
    assert client.get("/api/knowledge?target_collection=branches").json() == []
    assert sorted(item["id"] for item in client.get("/api/knowledge?branch_id=policy&target_collection=courses").json()) == ["course-a", "course-b"]
    assert sorted(item["id"] for item in client.get("/api/knowledge?search=ONLINE").json()) == ["course-a", "course-b"]
    assert [item["id"] for item in client.get("/api/knowledge?search=deep%20dive&target_collection=coursesSections").json()] == ["section-a"]
    assert client.get("/api/knowledge?target_collection=invalid").status_code == 400
    client_context.__exit__(None, None, None)
    database.use_test_database(None)

def test_knowledge_collection_filter_options_match_supported_records():
    assert set(main.TARGET_COLLECTIONS) == {"categories", "branches", "courses", "coursesSections", "sources"}

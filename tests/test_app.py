"""Automated tests for extraction, comparison, approval, and API behavior."""

import os

import pytest
from fastapi.testclient import TestClient

from backend import database, main
from backend.approval import approve_proposal, bulk_approve_new_proposals
from backend.comparator import compare_tict_record
from backend.database import MemoryDatabase
from backend.extractor import extract_tict_payload, validate_tict_record


@pytest.fixture
def test_db(monkeypatch):
    db = MemoryDatabase()
    database.use_test_database(db)
    monkeypatch.setattr(main, "is_private_or_local_destination", lambda _url: False)
    with TestClient(main.app) as client:
        yield db, client
    database.use_test_database(None)


def test_extract_course_schema_from_sample_html():
    sample_path = os.path.join(os.path.dirname(__file__), "..", "sample_data", "sample_article.html")
    with open(sample_path, encoding="utf-8") as sample:
        html = sample.read()
    result = extract_tict_payload(
        html,
        "courses",
        {"title": "h1", "body": "article"},
        {"category_id": "privacy", "branch_id": "environment"},
    )
    assert result["course_id"] == "ai-governance-in-modern-enterprises"
    assert result["category_id"] == "privacy"
    assert result["branch_id"] == "environment"
    assert len(result["content_hash"]) == 64
    assert set(result) >= {"course_id", "title", "category_id", "branch_id", "summary", "content_hash"}
    assert result.get("_full_text")


def test_extraction_fills_section_fields_from_universal_fallbacks():
    html = "<html><body><h1>Lesson one</h1><article>All about topics.</article></body></html>"
    section = extract_tict_payload(html, "coursesSections", {}, {"course_id": "course-1", "url": "https://example.com/courses/course-1/sections/lesson-one"})
    assert section["title"] == "Lesson one"
    assert section["body"]


def test_extraction_never_fails_on_empty_page_with_url_context():
    payload = extract_tict_payload(
        "<html></html>", "coursesSections", {},
        {"course_id": "course-1", "url": "https://example.com/courses/course-1/sections/intro"},
    )
    assert payload["course_id"] == "course-1"
    assert payload["title"]


def test_extracts_category_branch_and_course_section_schemas():
    html = "<html><body><h1>Privacy</h1><article>Learning material</article></body></html>"
    category = extract_tict_payload(html, "categories", {"title": "h1", "description": "article"})
    assert set(category) >= {"category_id", "title", "description", "slug", "created_at"}
    assert category.get("_full_text")
    branch = extract_tict_payload(html, "branches", {"name": "h1", "description": "article"})
    assert set(branch) >= {"branch_id", "name", "description"}
    assert branch.get("_full_text")
    section = extract_tict_payload(
        html,
        "coursesSections",
        {"title": "h1", "body": "article"},
        {"course_id": "privacy-course", "order": 2},
    )
    assert set(section) >= {"section_id", "course_id", "title", "body", "order"}
    assert section["section_id"] == "privacy"
    assert section["course_id"] == "privacy-course"
    assert section["title"] == "Privacy"
    assert section["body"] == "Learning material"
    assert section["order"] == 2
    assert section.get("_full_text")


def test_target_models_reject_fields_outside_schema():
    with pytest.raises(ValueError, match="Invalid courses record"):
        validate_tict_record(
            "courses",
            {
                "course_id": "course-1",
                "title": "Course",
                "category_id": "privacy",
                "branch_id": "ethics",
                "summary": "Summary",
                "content_hash": "hash",
                "source_url": "https://example.com",
            },
        )


def test_compare_new_updated_duplicate_and_conflict():
    original = {
        "course_id": "course-one",
        "title": "Course One",
        "category_id": "privacy",
        "branch_id": "policy",
        "summary": "An introduction to privacy",
        "content_hash": "hash-1",
    }
    assert compare_tict_record("courses", original, [])["change_type"] == "new"
    assert compare_tict_record("courses", original, [dict(original, _id="db-1")])["change_type"] == "duplicate"
    changed = {**original, "summary": "A revised introduction", "content_hash": "hash-2"}
    assert compare_tict_record("courses", changed, [dict(original, _id="db-1")])["change_type"] == "updated"
    conflict = {**original, "course_id": "course-two"}
    assert compare_tict_record("courses", conflict, [dict(original, _id="db-1")])["change_type"] == "conflict"


def test_source_endpoints_store_tict_source_fields(test_db):
    db, client = test_db
    response = client.post(
        "/api/sources",
        json={
            "name": "TICT Courses",
            "url": "https://example.com/courses",
            "enabled": True,
            "target_collection": "courses",
            "selectors": {"title": "h1", "body": "article"},
            "category_id": "privacy",
            "branch_id": "governance",
        },
    )
    assert response.status_code == 202
    proposal_id = response.json()["id"]
    assert db["sources"].count_documents({}) == 0
    assert db["source_proposals"].count_documents({"status": "pending"}) == 1
    assert client.get("/api/sources").json() == []
    assert client.get("/api/source-proposals").json()[0]["id"] == proposal_id

    approval = client.post(f"/api/source-proposals/{proposal_id}/approve")
    assert approval.status_code == 200
    assert approval.json()["approved"] is True
    stored = db["sources"].find_one({"_id": approval.json()["source"]["id"]})
    assert stored["enabled"] is True
    assert stored["target_collection"] == "courses"
    assert client.get("/api/sources").status_code == 200
    assert client.get("/api/dashboard/stats").json()["collections"]["courses"] == 0


def test_rejected_source_request_never_enters_sources(test_db):
    db, client = test_db
    response = client.post(
        "/api/sources",
        json={
            "name": "Rejected source",
            "url": "https://example.com/rejected",
            "enabled": True,
            "target_collection": "categories",
            "selectors": {"title": "h1"},
        },
    )
    proposal_id = response.json()["id"]
    rejected = client.post(f"/api/source-proposals/{proposal_id}/reject")
    assert rejected.status_code == 200
    assert db["sources"].count_documents({}) == 0
    assert db["source_proposals"].find_one({"_id": proposal_id})["status"] == "rejected"


def test_source_latest_scrape_endpoint_returns_extracted_content(test_db):
    db, client = test_db
    source_request = client.post(
        "/api/sources",
        json={
            "name": "Content source",
            "url": "https://example.com/content",
            "enabled": True,
            "target_collection": "courses",
            "selectors": {"title": "h1", "body": "article"},
            "category_id": "privacy",
            "branch_id": "governance",
        },
    )
    source_proposal_id = source_request.json()["id"]
    approved_source = client.post(f"/api/source-proposals/{source_proposal_id}/approve").json()["source"]
    db["scraping_runs"].insert_one(
        {
            "_id": "run-content",
            "source_id": approved_source["id"],
            "source_name": "Content source",
            "started_at": "2026-11-11T10:00:00+00:00",
            "completed_at": "2026-11-11T10:01:00+00:00",
            "status": "completed",
            "scraped_payload": {
                "course_id": "course-content",
                "title": "Scraped course",
                "category_id": "privacy",
                "branch_id": "governance",
                "summary": "The actual scraped course text.",
                "content_hash": "hash",
            },
        }
    )

    response = client.get(f"/api/sources/{approved_source['id']}/latest-scrape")
    assert response.status_code == 200
    assert response.json()["scraped"]["summary"] == "The actual scraped course text."
    assert response.json()["source_name"] == "Content source"


def test_scrape_persists_content_for_later_source_and_history_views(test_db, monkeypatch):
    db, client = test_db
    source = {
        "_id": "source-archive",
        "name": "Archived source",
        "url": "https://example.com/archive",
        "enabled": True,
        "target_collection": "courses",
        "selectors": {},
        "category_id": "privacy",
        "branch_id": "governance",
    }
    db["sources"].insert_one(source)
    scraped_payload = {
        "course_id": "archived-course",
        "title": "Archived course",
        "category_id": "privacy",
        "branch_id": "governance",
        "summary": "Persist this extracted text.",
        "content_hash": "archive-hash",
    }
    monkeypatch.setattr(main, "scrape_source", lambda _source: scraped_payload)

    scrape_response = client.post("/api/sources/source-archive/scrape")
    assert scrape_response.status_code == 200
    run_id = scrape_response.json()["run"]["id"]
    stored_run = db["scraping_runs"].find_one({"_id": run_id})
    assert stored_run["scraped_payload"] == scraped_payload

    db["change_proposals"].delete_one({"_id": scrape_response.json()["proposal"]["id"]})
    latest = client.get("/api/sources/source-archive/latest-scrape")
    history_detail = client.get(f"/api/scraping-runs/{run_id}")
    assert latest.status_code == 200
    assert latest.json()["scraped"]["summary"] == "Persist this extracted text."
    assert history_detail.status_code == 200
    assert history_detail.json()["scraped_payload"] == scraped_payload
    assert history_detail.json()["source_url"] == source["url"]


def test_scraped_content_survives_failure_after_extraction(test_db, monkeypatch):
    db, client = test_db
    source = {
        "_id": "source-partial",
        "name": "Partially processed source",
        "url": "https://example.com/partial",
        "enabled": True,
        "target_collection": "courses",
        "selectors": {},
        "category_id": "privacy",
        "branch_id": "governance",
    }
    db["sources"].insert_one(source)
    scraped_payload = {
        "course_id": "partial-course",
        "title": "Extracted before error",
        "category_id": "privacy",
        "branch_id": "governance",
        "summary": "This content must remain available.",
        "content_hash": "partial-hash",
    }

    def fail_comparison(*_args):
        raise RuntimeError("comparison failed")

    monkeypatch.setattr(main, "scrape_source", lambda _source: scraped_payload)
    monkeypatch.setattr(main, "compare_tict_record", fail_comparison)

    scrape_response = client.post("/api/sources/source-partial/scrape")
    assert scrape_response.status_code == 502
    stored_run = db["scraping_runs"].find_one({"source_id": "source-partial"})
    assert stored_run["status"] == "failed"
    assert stored_run["scraped_payload"] == scraped_payload

    latest = client.get("/api/sources/source-partial/latest-scrape")
    assert latest.status_code == 200
    assert latest.json()["scraped"] == scraped_payload


def test_duplicate_source_request_is_not_staged(test_db):
    db, client = test_db
    request_data = {
        "name": "Unique URL",
        "url": "https://example.com/unique",
        "enabled": True,
        "target_collection": "branches",
        "selectors": {"title": "h1"},
    }
    assert client.post("/api/sources", json=request_data).status_code == 202
    duplicate = client.post("/api/sources", json=request_data)
    assert duplicate.status_code == 409
    assert db["source_proposals"].count_documents({"status": "pending"}) == 1


def test_mongodb_connection_errors_are_explicit(monkeypatch):
    database.use_test_database(None)

    class UnavailableMongoClient:
        def __init__(self, *_args, **_kwargs):
            pass

        @property
        def admin(self):
            return self

        def command(self, _command):
            raise OSError("MongoDB is unavailable")

    monkeypatch.setattr(database, "MongoClient", UnavailableMongoClient)
    with pytest.raises(ConnectionError, match="Could not connect to MongoDB"):
        database.get_database()


def test_unapproved_proposal_never_enters_knowledge(test_db):
    db, _client = test_db
    db["categories"].insert_one(
        {"category_id": "privacy", "title": "Privacy", "description": "", "slug": "privacy"}
    )
    db["branches"].insert_one(
        {"branch_id": "governance", "name": "Governance", "description": ""}
    )
    db["change_proposals"].insert_one(
        {
            "_id": "proposal-pending",
            "target_collection": "courses",
            "target_id": None,
            "change_type": "new",
            "payload": {
                "course_id": "pending-course",
                "title": "Pending course",
                "category_id": "privacy",
                "branch_id": "governance",
                "summary": "Not yet approved",
                "content_hash": "abc",
            },
            "status": "pending",
        }
    )
    assert db["courses"].count_documents({}) == 0
    approved = approve_proposal("proposal-pending")
    assert approved["course_id"] == "pending-course"
    assert db["courses"].count_documents({}) == 1
    assert db["versions"].count_documents({"collection_name": "courses"}) == 1


def test_updated_record_is_snapshotted_only_after_approval(test_db):
    db, _client = test_db
    db["categories"].insert_one(
        {"category_id": "privacy", "title": "Privacy", "description": "", "slug": "privacy"}
    )
    db["branches"].insert_one(
        {"branch_id": "policy", "name": "Policy", "description": ""}
    )
    old_record = {
        "_id": "course-record",
        "course_id": "course-one",
        "title": "Course One",
        "category_id": "privacy",
        "branch_id": "policy",
        "summary": "Old summary",
        "content_hash": "old-hash",
    }
    db["courses"].insert_one(old_record)
    db["change_proposals"].insert_one(
        {
            "_id": "proposal-update",
            "target_collection": "courses",
            "target_id": "course-record",
            "change_type": "updated",
            "payload": {
                key: value
                for key, value in {**old_record, "summary": "New summary", "content_hash": "new-hash"}.items()
                if key != "_id"
            },
            "status": "pending",
        }
    )
    assert db["courses"].find_one({"_id": "course-record"})["summary"] == "Old summary"
    approve_proposal("proposal-update")
    assert db["courses"].find_one({"_id": "course-record"})["summary"] == "New summary"
    versions = db["versions"].find({"document_id": "course-record"}, sort=[("version_number", 1)])
    assert versions[0]["snapshot"]["summary"] == "Old summary"
    assert versions[0]["version_number"] == 1
    assert versions[1]["snapshot"]["summary"] == "New summary"
    assert versions[1]["version_number"] == 2


def test_duplicate_or_conflict_proposals_cannot_overwrite(test_db):
    db, _client = test_db
    db["change_proposals"].insert_one(
        {
            "_id": "proposal-conflict",
            "target_collection": "courses",
            "target_id": "existing",
            "change_type": "conflict",
            "payload": {
                "course_id": "different",
                "title": "Similar course",
                "category_id": "privacy",
                "branch_id": "policy",
                "summary": "Do not apply",
                "content_hash": "hash",
            },
            "status": "pending",
        }
    )
    with pytest.raises(ValueError, match="cannot be applied"):
        approve_proposal("proposal-conflict")
    assert db["courses"].count_documents({}) == 0


def test_bulk_approval_requires_confirmation_and_new_only(test_db):
    db, _client = test_db
    proposal = {
        "_id": "proposal-bulk",
        "target_collection": "branches",
        "target_id": None,
        "change_type": "new",
        "payload": {"branch_id": "climate", "name": "Climate", "description": "Climate domain"},
        "status": "pending",
    }
    db["change_proposals"].insert_one(proposal)
    with pytest.raises(ValueError, match="confirmation"):
        bulk_approve_new_proposals(["proposal-bulk"], confirmed=False)
    assert db["branches"].count_documents({}) == 0
    bulk_approve_new_proposals(["proposal-bulk"], confirmed=True)
    assert db["branches"].count_documents({"branch_id": "climate"}) == 1

def test_scraper_detects_collection_from_html(monkeypatch):
    from backend import scraper

    html = (
        "<html><head><meta name='description' content='About privacy'></head>"
        "<body><h1>Privacy</h1><article>Learning material</article></body></html>"
    )
    monkeypatch.setattr(scraper, "fetch_html", lambda _url: html)
    source = {
        "_id": "source-auto",
        "name": "Auto source",
        "url": "https://example.com/topics/privacy",
        "enabled": True,
        "selectors": {},
        "target_collection": None,
        "category_id": None,
        "branch_id": None,
        "course_id": None,
        "section_order": None,
    }
    payload = scraper.scrape_source(source)
    assert payload["title"] == "Privacy"
    assert payload["summary"]


def test_source_created_with_name_and_url_only(test_db):
    db, client = test_db
    response = client.post(
        "/api/sources",
        json={"name": "Minimal source", "url": "https://example.com/minimal"},
    )
    assert response.status_code == 202
    proposal_id = response.json()["id"]
    approval = client.post(f"/api/source-proposals/{proposal_id}/approve")
    assert approval.status_code == 200
    stored = db["sources"].find_one({"_id": approval.json()["source"]["id"]})
    assert stored["target_collection"] is None
    assert stored["enabled"] is True


def test_scrape_of_universal_source_uses_detected_collection(test_db, monkeypatch):
    from backend import scraper as scraper_module

    db, client = test_db
    db["sources"].insert_one(
        {
            "_id": "source-universal",
            "name": "Universal source",
            "url": "https://example.com/learn/data-ethics",
            "enabled": True,
            "target_collection": None,
            "selectors": {},
        }
    )
    payload = {
        "course_id": "data-ethics",
        "title": "Data Ethics",
        "category_id": "",
        "branch_id": "",
        "summary": "Automatically detected.",
        "content_hash": "hash",
    }
    monkeypatch.setattr(main, "scrape_source", lambda _source: payload)

    response = client.post("/api/sources/source-universal/scrape")
    assert response.status_code == 200
    proposal = response.json()["proposal"]
    assert proposal["target_collection"] == "courses"
    assert proposal["change_type"] == "new"
    assert db["change_proposals"].count_documents({"status": "pending", "change_type": "new"}) == 1


def test_preview_endpoint_returns_full_content_without_storing(test_db, monkeypatch):
    db, client = test_db
    db["sources"].insert_one(
        {"_id": "source-preview", "name": "Preview source", "url": "https://example.com/preview",
         "enabled": True, "target_collection": None, "selectors": {}}
    )
    payload = {"course_id": "preview-course", "title": "Preview course", "category_id": "",
               "branch_id": "", "summary": "Full preview content.", "content_hash": "h"}
    monkeypatch.setattr(main, "scrape_source", lambda _source: payload)

    response = client.post("/api/sources/source-preview/preview")
    assert response.status_code == 200
    assert response.json()["scraped"] == payload
    assert response.json()["source_url"] == "https://example.com/preview"
    # Nothing stored: no runs, no proposals.
    assert db["scraping_runs"].count_documents({}) == 0
    assert db["change_proposals"].count_documents({}) == 0

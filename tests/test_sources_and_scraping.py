"API and scraper behavior tests for sources, runs, and previews."""
from datetime import datetime, timedelta
from urllib.robotparser import RobotFileParser
import fitz
from backend import main
from backend.scraping import scraper

def test_source_endpoints_store_tict_source_fields(test_db):
    db, client = test_db
    response = client.post("/api/sources", json={"name": "TICT Courses", "url": "https://example.com/courses", "enabled": True, "target_collection": "courses", "selectors": {"title": "h1", "body": "article"}, "category_id": "privacy", "branch_id": "governance"})
    assert response.status_code == 202
    proposal_id = response.json()["id"]
    assert db["sources"].count_documents({}) == 0
    assert db["source_proposals"].count_documents({"status": "pending"}) == 1
    assert client.get("/api/sources").json() == []
    assert client.get("/api/source-proposals").json()[0]["id"] == proposal_id
    approval = client.post(f"/api/source-proposals/{proposal_id}/approve")
    assert approval.status_code == 200
    stored = db["sources"].find_one({"_id": approval.json()["source"]["id"]})
    assert stored["enabled"] is True
    assert stored["target_collection"] == "courses"
    stats = client.get("/api/dashboard/stats").json()
    assert stats["collections"]["courses"] == 0
    assert stats["collections"]["branches"] == 0
    assert "sources" not in stats["collections"]

def test_sources_include_next_scrape_time_for_naive_mongodb_timestamps(test_db):
    db, client = test_db
    last_scraped = datetime.utcnow() - timedelta(days=1)
    db["sources"].insert_one({
        "_id": "source-with-schedule",
        "name": "Scheduled source",
        "url": "https://example.com/scheduled",
        "enabled": False,
        "last_scraped_at": last_scraped,
    })
    main.cache_invalidate()

    response = client.get("/api/sources")

    assert response.status_code == 200
    source = response.json()[0]
    assert source["next_scheduled_at"]
    assert source["next_scheduled_at"].startswith((last_scraped + timedelta(days=7)).date().isoformat())


def test_rejected_source_request_never_enters_sources(test_db):
    db, client = test_db
    response = client.post("/api/sources", json={"name": "Rejected source", "url": "https://example.com/rejected", "enabled": True, "target_collection": "categories", "selectors": {"title": "h1"}})
    proposal_id = response.json()["id"]
    rejected = client.post(f"/api/source-proposals/{proposal_id}/reject")
    assert rejected.status_code == 200
    assert db["sources"].count_documents({}) == 0
    assert db["source_proposals"].find_one({"_id": proposal_id})["status"] == "rejected"

def test_source_latest_scrape_endpoint_returns_extracted_content(test_db):
    db, client = test_db
    source_request = client.post("/api/sources", json={"name": "Content source", "url": "https://example.com/content", "enabled": True, "target_collection": "courses", "selectors": {"title": "h1", "body": "article"}, "category_id": "privacy", "branch_id": "governance"})
    approved_source = client.post(f"/api/source-proposals/{source_request.json()['id']}/approve").json()["source"]
    scraped_payload = {"course_id": "course-content", "title": "Scraped course", "category_id": "privacy", "branch_id": "governance", "summary": "The actual scraped course text.", "content_hash": "hash"}
    db["scraping_runs"].insert_one({"_id": "run-content", "source_id": approved_source["id"], "source_name": "Content source", "started_at": "2026-11-11T10:00:00+00:00", "completed_at": "2026-11-11T10:01:00+00:00", "status": "completed", "scraped_payload": scraped_payload})
    response = client.get(f"/api/sources/{approved_source['id']}/latest-scrape")
    assert response.status_code == 200
    assert response.json()["scraped"]["summary"] == "The actual scraped course text."
    assert response.json()["source_name"] == "Content source"

def test_scrape_persists_content_for_later_source_and_history_views(test_db, monkeypatch):
    db, client = test_db
    source = {"_id": "source-archive", "name": "Archived source", "url": "https://example.com/archive", "enabled": True, "target_collection": "courses", "selectors": {}, "category_id": "privacy", "branch_id": "governance"}
    db["sources"].insert_one(source)
    scraped_payload = {"course_id": "archived-course", "title": "Archived course", "category_id": "privacy", "branch_id": "governance", "summary": "Persist this extracted text.", "content_hash": "archive-hash"}
    monkeypatch.setattr(main, "scrape_source", lambda _source: scraped_payload)
    scrape_response = client.post("/api/sources/source-archive/scrape")
    assert scrape_response.status_code == 200
    run_id = scrape_response.json()["run"]["id"]
    assert db["scraping_runs"].find_one({"_id": run_id})["scraped_payload"] == scraped_payload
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
    source = {"_id": "source-partial", "name": "Partially processed source", "url": "https://example.com/partial", "enabled": True, "target_collection": "courses", "selectors": {}, "category_id": "privacy", "branch_id": "governance"}
    db["sources"].insert_one(source)
    scraped_payload = {"course_id": "partial-course", "title": "Extracted before error", "category_id": "privacy", "branch_id": "governance", "summary": "This content must remain available.", "content_hash": "partial-hash"}
    monkeypatch.setattr(main, "scrape_source", lambda _source: scraped_payload)
    monkeypatch.setattr(main, "compare_tict_record", lambda *_args: (_ for _ in ()).throw(RuntimeError("comparison failed")))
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
    data = {"name": "Unique URL", "url": "https://example.com/unique", "enabled": True, "target_collection": "branches", "selectors": {"title": "h1"}}
    assert client.post("/api/sources", json=data).status_code == 202
    assert client.post("/api/sources", json=data).status_code == 202
    assert db["source_proposals"].count_documents({"status": "pending"}) == 1

def test_mongodb_connection_errors_are_explicit(monkeypatch):
    from backend.core import database
    database.use_test_database(None)
    class UnavailableMongoClient:
        def __init__(self, *_args, **_kwargs): pass
        @property
        def admin(self): self
        def command(self, _command): raise OSError("MongoDB is unavailable")
    monkeypatch.setattr(database, "MongoClient", UnavailableMongoClient)
    import pytest
    with pytest.raises(ConnectionError, match="Could not connect to MongoDB"):
        database.get_database()

def test_scraper_detects_collection_from_html(monkeypatch):
    html = "<html><head><meta name='description' content='About privacy'></head><body><h1>Privacy</h1><article>Learning material</article></body></html>"
    monkeypatch.setattr(scraper, "fetch_html", lambda _url: html)
    source = {"_id": "source-auto", "name": "Auto source", "url": "https://example.com/topics/privacy", "enabled": True, "selectors": {}, "target_collection": None, "category_id": None, "branch_id": None, "course_id": None, "section_order": None}
    payload = scraper.scrape_source(source)
    assert payload["title"] == "Auto source"
    assert payload["summary"]

def test_source_created_with_name_and_url_only(test_db):
    db, client = test_db
    response = client.post("/api/sources", json={"name": "Minimal source", "url": "https://example.com/minimal"})
    assert response.status_code == 202
    approval = client.post(f"/api/source-proposals/{response.json()['id']}/approve")
    assert approval.status_code == 200
    stored = db["sources"].find_one({"_id": approval.json()["source"]["id"]})
    assert stored["target_collection"] is None
    assert stored["enabled"] is True

def test_scrape_of_universal_source_uses_detected_collection(test_db, monkeypatch):
    db, client = test_db
    db["sources"].insert_one({"_id": "source-universal", "name": "Universal source", "url": "https://example.com/learn/data-ethics", "enabled": True, "target_collection": None, "selectors": {}})
    payload = {"course_id": "data-ethics", "title": "Data Ethics", "category_id": "", "branch_id": "", "summary": "Automatically detected.", "content_hash": "hash"}
    monkeypatch.setattr(main, "scrape_source", lambda _source: payload)
    response = client.post("/api/sources/source-universal/scrape")
    assert response.status_code == 200
    assert response.json()["proposal"]["target_collection"] == "courses"
    assert response.json()["proposal"]["change_type"] == "new"
    assert db["change_proposals"].count_documents({"status": "pending", "change_type": "new"}) == 1

def test_preview_endpoint_returns_full_content_without_storing(test_db, monkeypatch):
    db, client = test_db
    db["sources"].insert_one({"_id": "source-preview", "name": "Preview source", "url": "https://example.com/preview", "enabled": True, "target_collection": None, "selectors": {}})
    payload = {"course_id": "preview-course", "title": "Preview course", "category_id": "", "branch_id": "", "summary": "Full preview content.", "content_hash": "h"}
    monkeypatch.setattr(main, "scrape_source", lambda _source: payload)
    response = client.post("/api/sources/source-preview/preview")
    assert response.status_code == 200
    assert response.json()["scraped"] == payload
    assert response.json()["source_url"] == "https://example.com/preview"
    assert db["scraping_runs"].count_documents({}) == 0
    assert db["change_proposals"].count_documents({}) == 0

def test_approving_scraped_source_updates_registry_record_in_place(test_db):
    from backend.review.comparator import compare_tict_record
    from backend.review.approval import approve_proposal
    db, _client = test_db
    source = {"_id": "source-knowledge-1", "name": "Example source", "url": "https://example.com/knowledge", "enabled": True, "selectors": {"title": "h1"}, "target_collection": None}
    db["sources"].insert_one(source)
    first_payload = {"source_id": source["_id"], "title": source["name"], "category_id": "", "branch_id": "general", "summary": "Original scraped content", "content_hash": "hash-1"}
    comparison = compare_tict_record("sources", first_payload, db["sources"].find())
    assert comparison["change_type"] == "updated"
    assert comparison["target_id"] == source["_id"]
    db["change_proposals"].insert_one({"_id": "source-content-approval-1", "target_collection": "sources", "target_id": comparison["target_id"], "change_type": comparison["change_type"], "payload": first_payload, "status": "pending"})
    approve_proposal("source-content-approval-1")
    assert db["sources"].count_documents({}) == 1
    stored = db["sources"].find_one({"_id": source["_id"]})
    assert stored["url"] == source["url"] and stored["enabled"] and stored["selectors"] == source["selectors"]
    assert stored["summary"] == "Original scraped content"
    changed_payload = {**first_payload, "summary": "Revised scraped content", "content_hash": "hash-2"}
    comparison = compare_tict_record("sources", changed_payload, db["sources"].find())
    assert comparison["change_type"] == "updated"
    db["change_proposals"].insert_one({"_id": "source-content-approval-2", "target_collection": "sources", "target_id": comparison["target_id"], "change_type": comparison["change_type"], "payload": changed_payload, "status": "pending"})
    approve_proposal("source-content-approval-2")
    stored = db["sources"].find_one({"_id": source["_id"]})
    assert db["sources"].count_documents({}) == 1
    assert stored["summary"] == "Revised scraped content"
    assert stored["url"] == source["url"]

def test_pdf_scrape_extracts_text(monkeypatch):
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "PDF Security Handbook")
    page.insert_text((72, 100), "Readable extracted text from this PDF document.")
    pdf_bytes = document.tobytes()
    document.close()
    class FakeResponse:
        status_code = 200
        headers = {"Content-Type": "application/pdf", "Content-Length": str(len(pdf_bytes))}
        url = "https://example.com/handbook.pdf"
        def iter_content(self, chunk_size): yield pdf_bytes
        def raise_for_status(self): pass
    monkeypatch.setattr(scraper, "is_private_or_local_destination", lambda _url: False)
    monkeypatch.setattr(scraper.requests, "get", lambda *args, **kwargs: FakeResponse())
    monkeypatch.setattr(scraper, "_ROBOTS_CACHE", {"https://example.com": RobotFileParser()})
    scraper._ROBOTS_CACHE["https://example.com"].parse(["User-agent: *", "Allow: /"])
    html = scraper.fetch_html("https://example.com/handbook.pdf")
    assert "PDF Security Handbook" in html
    assert "Readable extracted text from this PDF document." in html


def test_retry_source_scan_preserves_actionable_unavailable_reason(test_db, monkeypatch):
    db, client = test_db
    proposal = {
        "_id": "gdpr-proposal",
        "payload": {"name": "GDPR", "url": "https://gdpr.eu.org/full.pdf"},
        "status": "pending",
        "security_scan": {"provider": "VirusTotal", "status": "unavailable", "verdict": "unavailable", "reasons": ["Previous scan did not finish."]},
    }
    db["source_proposals"].insert_one(proposal)
    monkeypatch.setattr(main, "scan_source_metadata", lambda _payload: {
        "provider": "VirusTotal", "status": "unavailable", "verdict": "unavailable",
        "score": None, "reasons": ["VirusTotal rate limit exceeded (HTTP 429). Wait before retrying."],
    })

    class ImmediateThread:
        def __init__(self, target, args, daemon):
            self.target = target
            self.args = args
        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(main, "Thread", ImmediateThread)
    response = client.post("/api/source-proposals/gdpr-proposal/scan")

    assert response.status_code == 200
    stored = db["source_proposals"].find_one({"_id": "gdpr-proposal"})
    assert stored["security_scan"]["status"] == "unavailable"
    assert stored["security_scan"]["reasons"] == ["VirusTotal rate limit exceeded (HTTP 429). Wait before retrying."]

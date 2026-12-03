"""
FastAPI application for the TICT Knowledge Database.
Provides versioned REST endpoints (/api/v1, with legacy /api compatibility) for:
- source submission and management,
- scraping execution and history,
- source/content proposal review and bulk actions,
- approved knowledge browsing and version history,
- dashboard statistics and UI/static asset serving.
"""
import os
import logging
import time
import io
import json
import re
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
from uuid import uuid4
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from threading import Lock, Thread
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pymongo.errors import PyMongoError
try:
    from .review.approval import (
        approve_proposal,
        bulk_approve_new_proposals,
        bulk_approve_pending_proposals,
        bulk_approve_pending_source_proposals,
        defer_proposal,
        reject_proposal,
        _save_snapshot,
    )
    from .core.cache import cache_get, cache_invalidate, cache_set
    from .core.logging_config import configure_logging, read_recent_logs
    from .auth.api_keys import create_api_key, decrypt_api_key, encrypt_api_key, hash_api_key, lookup_api_key, verify_api_key
    from .review.comparator import compare_tict_record
    from .core.database import get_database, initialize_database, utc_now
    from .scraping.extractor import TARGET_COLLECTIONS, RECORD_MODELS, ChangeProposalRecord, slugify, validate_tict_record, content_hash_for_record
    from .scraping.scraper import is_private_or_local_destination, scrape_source, test_selectors
    from .scraping.security_scan import scan_source_metadata, virustotal_configuration_status
    from .scraping.scheduler import BackgroundScheduler
except ImportError:  # pragma: no cover
    from review.approval import (
        approve_proposal,
        bulk_approve_new_proposals,
        bulk_approve_pending_proposals,
        bulk_approve_pending_source_proposals,
        defer_proposal,
        reject_proposal,
        _save_snapshot,
    )
    from core.cache import cache_get, cache_invalidate, cache_set
    from core.logging_config import configure_logging, read_recent_logs
    from auth.api_keys import create_api_key, decrypt_api_key, encrypt_api_key, hash_api_key, lookup_api_key, verify_api_key
    from review.comparator import compare_tict_record
    from core.database import get_database, initialize_database, utc_now
    from scraping.extractor import TARGET_COLLECTIONS, RECORD_MODELS, ChangeProposalRecord, slugify, validate_tict_record, content_hash_for_record
    from scraping.scraper import is_private_or_local_destination, scrape_source, test_selectors
    from scraping.security_scan import scan_source_metadata, virustotal_configuration_status
    from scraping.scheduler import BackgroundScheduler
BASE_DIR = os.path.dirname(__file__)
STATIC_DIR = os.path.join(BASE_DIR, "static")
API_V1_PREFIX = "/api/v1"
OPENAPI_TAGS = [
    {"name": "Health", "description": "Service status and health checks."},
    {"name": "Dashboard Statistics", "description": "Aggregate counts and latest activity shown on the dashboard."},
    {"name": "API Keys", "description": "Create, list, reveal, and revoke API credentials."},
    {"name": "Application Logs", "description": "Read recent application and API request logs."},
    {"name": "Sources", "description": "Manage approved source configurations, test extraction, and preview content."},
    {"name": "Source Proposals", "description": "Review, scan, approve, and reject submitted source requests."},
    {"name": "Scraping", "description": "Start scrapes and control the automatic scraping scheduler."},
    {"name": "Scraping Runs", "description": "Inspect stored scraping runs and the latest result for a source."},
    {"name": "Change Proposals", "description": "Review, approve, reject, defer, and bulk-apply scraped content changes."},
    {"name": "Knowledge", "description": "Browse, update, export, and manage approved knowledge records."},
]
@asynccontextmanager
async def lifespan(_app):
    """Initialize database resources on application startup."""
    configure_logging()
    logging.getLogger("tict").info("Application startup")
    initialize_database()
    # Start the background scheduler that re-scrapes enabled sources on a
    # configurable interval and spreads each due batch over SCRAPE_SPREAD_SECONDS.
    scheduler = BackgroundScheduler(
        scrape_fn=_run_scrape_for_source,
        interval=int(os.getenv("SCRAPE_INTERVAL_SECONDS", str(7 * 24 * 60 * 60))),
        spread_window=int(os.getenv("SCRAPE_SPREAD_SECONDS", str(15 * 60))),
    )
    scheduler.start()
    _app.state.scheduler = scheduler
    yield
    scheduler.stop()
app = FastAPI(
    title="TICT Knowledge Database API",
    version="1.0.0",
    summary="Versioned API for source ingestion, scraping, review, and knowledge management.",
    description=(
        "Professional, versioned REST API for the TICT Knowledge Database.\n\n"
        "- **Current version:** `v1` under `/api/v1`\n"
        "- **Backward compatibility:** legacy `/api` routes remain supported\n"
        "- **Workflow:** submit source -> review source request -> scrape -> review content proposals -> approve into knowledge base"
    ),
    openapi_tags=OPENAPI_TAGS,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
router = APIRouter()

@app.middleware("http")
async def log_api_requests(request, call_next):
    # Record API requests, response statuses, durations, and the API key used
    # (traced by name) so every request can be attributed to a key.
    if not request.url.path.startswith("/api/"):
        return await call_next(request)
    logger = logging.getLogger("tict")
    started = time.perf_counter()
    authorization = request.headers.get("authorization", "")
    scheme, _, supplied_key = authorization.partition(" ")
    key_name = "no-key"
    if scheme.lower() == "bearer" and supplied_key.strip():
        try:
            record = lookup_api_key(get_database(), supplied_key.strip())
            if record:
                key_name = record.get("name", "unknown-key")
        except Exception:
            key_name = "lookup-error"
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("API request failed: %s %s key=%s", request.method, request.url.path, key_name)
        raise
    duration_ms = (time.perf_counter() - started) * 1000
    message = "API request: %s %s -> %s key=%s (%.1f ms)"
    if response.status_code >= 500:
        logger.error(message, request.method, request.url.path, response.status_code, key_name, duration_ms)
    elif response.status_code >= 400:
        logger.warning(message, request.method, request.url.path, response.status_code, key_name, duration_ms)
    else:
        logger.info(message, request.method, request.url.path, response.status_code, key_name, duration_ms)
    return response
@app.middleware("http")
async def require_api_key(request, call_next):
    # Require a configured API key for both versioned and legacy API routes.
    protected_paths = {"/api"}
    if request.url.path not in protected_paths and not request.url.path.startswith("/api/"):
        return await call_next(request)
    # Until the first API key is created, allow unauthenticated access so
    # the UI can load and a key can be generated via the CLI.
    try:
        if not get_database()["apiKeys"].find_one({}):
            return await call_next(request)
    except Exception:
        pass
    authorization = request.headers.get("authorization", "")
    scheme, _, supplied_key = authorization.partition(" ")
    if scheme.lower() != "bearer" or not supplied_key.strip():
        return JSONResponse(
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
            content={"detail": "Provide an API key using Authorization: Bearer <api-key>."},
        )
    try:
        try:
            from .auth.api_keys import verify_api_key
        except ImportError:  # pragma: no cover - direct-module startup
            from auth.api_keys import verify_api_key
        is_valid = verify_api_key(get_database(), supplied_key.strip())
    except ConnectionError:
        return JSONResponse(status_code=503, content={"detail": "Authentication database is unavailable."})
    if not is_valid:
        return JSONResponse(
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
            content={"detail": "The API key is invalid, revoked, or expired."},
        )
    return await call_next(request)

# ---------------------------------------------------------------------------
# Simple in-memory response cache (TTL-based, invalidated on writes)
# Implementation lives in backend/cache.py so it can be unit-tested in isolation.
# ---------------------------------------------------------------------------

NATURAL_KEYS = {
    "categories": "category_id",
    "branches": "branch_id",
    "courses": "course_id",
    "coursesSections": "section_id",
    "sources": "source_id",
}
@app.get("/", tags=["Health"], summary="Serve web UI", include_in_schema=False)
def index():
    """Serve the frontend application."""
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))
@router.get("/health", tags=["Health"], summary="Health check")
def health_check():
    """Return service health and API version metadata."""
    return {"status": "ok", "service": "tict-knowledge-database", "version": app.version, "api": "v1"}
# ---------------------------------------------------------------------------
# Request/response models
# ---------------------------------------------------------------------------
class SourcePayload(BaseModel):
    """Request model for creating or updating a source."""
    model_config = ConfigDict(extra="allow")
    name: str = Field(..., description="Display name for the source.")
    url: str = Field(..., description="Public http/https URL of the source.")
    enabled: bool = Field(True, description="Whether scraping is enabled for this source.")
    target_collection: Optional[str] = Field(
        None, description="Optional target collection hint; detection is automatic when omitted."
    )
    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        if is_private_or_local_destination(value):
            raise ValueError("Local and private network URLs are not allowed.")
        return value
class ApiKeyCreatePayload(BaseModel):
    # Request body for creating a named API key."
    name: str = Field(..., min_length=1, max_length=100)

class BulkApprovalRequest(BaseModel):
    """Request model for bulk approval actions requiring explicit confirmation."""
    confirmed: bool = Field(False, description="Must be true to execute the bulk operation.")
    proposal_ids: Optional[List[str]] = Field(
        None, description="Optional list of proposal IDs (required for bulk NEW content approval)."
    )

class SecurityScanResult(BaseModel):
    status: str
    verdict: str
    score: int
    reasons: List[str]
    scope: str
    scanned_at: datetime
class KnowledgeUpdatePayload(BaseModel):
    # Editable fields for an approved knowledge record.
    model_config = ConfigDict(extra="forbid")
    title: Optional[str] = None
    name: Optional[str] = None
    summary: Optional[str] = None
    description: Optional[str] = None
    body: Optional[str] = None
    category_id: Optional[str] = None
    branch_id: Optional[str] = None
    course_id: Optional[str] = None
    section_id: Optional[str] = None
    source_id: Optional[str] = None
    content_hash: Optional[str] = None
    slug: Optional[str] = None
    order: Optional[int] = None
    created_at: Optional[datetime] = None
@app.exception_handler(ConnectionError)
def mongo_connection_error_handler(_request, exc: ConnectionError):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=503, content={"detail": str(exc)})
def _serialize(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            ("id" if key == "_id" else key): _serialize(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if value is not None and not isinstance(value, (str, int, float, bool)):
        return str(value)
    return value
def _record_with_id(document: Dict[str, Any], collection_name: str) -> Dict[str, Any]:
    return {
        **_serialize(document),
        "target_collection": collection_name,
    }
def _find_by_id(collection, document_id: str):
    document = collection.find_one({"_id": document_id})
    if document:
        return document
    try:
        from bson import ObjectId
        if ObjectId.is_valid(document_id):
            return collection.find_one({"_id": ObjectId(document_id)})
    except ImportError:
        pass
    return None
def _find_knowledge_item(document_id: str):
    db = get_database()
    for collection_name in TARGET_COLLECTIONS:
        document = _find_by_id(db[collection_name], document_id)
        if document:
            return _record_with_id(document, collection_name)
    return None
def _error_status(exc: ValueError) -> int:
    return 404 if str(exc).endswith("not found.") or str(exc).endswith("no longer exists.") else 409
def _source_payload_for_approval(stored: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize a stored source proposal payload for approval.

    Performs structural/default normalization without re-running network-dependent
    URL reachability checks that may block approving an already-submitted request.
    """
    data = dict(stored or {})
    data.setdefault("name", "Unnamed source")
    data.setdefault("url", "")
    data.setdefault("enabled", True)
    # Basic required-field and type normalization.
    if not isinstance(data.get("name"), str) or not data["name"].strip():
        data["name"] = "Unnamed source"
    url = data.get("url")
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Source URL is required.")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("A valid http or https URL is required.")
    if parsed.hostname.lower().rstrip(".") in {"localhost"} or parsed.hostname.lower().endswith(".localhost"):
        raise ValueError("Local and private network URLs are not allowed.")
    # Preserve known fields; drop internal review/security fields.
    data.pop("security_scan", None)
    data.pop("last_scraped_at", None)
    data.pop("_id", None)
    return data


def _source_security_scan(db, source: Dict[str, Any]) -> Dict[str, Any]:
    # Only show provider-authenticated scans as trusted scan results.
    source_proposal = db["source_proposals"].find_one({"approved_source_id": str(source["_id"])})
    scan = (source_proposal or {}).get("security_scan") or source.get("security_scan") or {}
    if scan.get("provider") == "VirusTotal" and scan.get("status") == "completed":
        return scan
    return {
        "provider": "VirusTotal", "status": "unavailable", "verdict": "unavailable",
        "score": None, "reasons": ["No stored VirusTotal scan is available for this source."],
        "scope": "VirusTotal public URL reputation scan; the submitted URL is shared with VirusTotal.",
    }


def _approve_source_proposal_doc(db, proposal: Dict[str, Any]) -> Dict[str, Any]:
    scan = proposal.get("security_scan") or (proposal.get("payload") or {}).get("security_scan") or {}
    if scan.get("provider") != "VirusTotal" or scan.get("status") != "completed" or scan.get("verdict") != "accept":
        detail = "This source is flagged by VirusTotal and cannot be approved." if scan.get("provider") == "VirusTotal" and scan.get("verdict") == "flag" else "A completed VirusTotal ACCEPT scan is required before this source can be approved. Configure VIRUSTOTAL_API_KEY and submit the source again."
        raise HTTPException(status_code=409, detail=detail)
    try:
        payload = _source_payload_for_approval(dict(proposal.get("payload") or {}))
        payload.pop("security_scan", None)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"This source request is invalid and cannot be approved ({exc}). Reject it and add the source again.",
        ) from exc
    existing = db["sources"].find_one({"url": payload["url"]})
    if existing:
        # If already approved, mark proposal accordingly instead of hard-failing.
        db["source_proposals"].update_one(
            {"_id": proposal["_id"]},
            {"$set": {"status": "approved", "reviewed_at": utc_now(), "approved_source_id": str(existing["_id"]), "note": "Source URL already approved"}},
        )
        return existing
    source = {"_id": str(uuid4()), **payload, "last_scraped_at": None, "security_scan": scan}
    db["sources"].insert_one(source)
    db["source_proposals"].update_one(
        {"_id": proposal["_id"]},
        {"$set": {"status": "approved", "reviewed_at": utc_now(), "approved_source_id": source["_id"]}},
    )
    return source
# ---------------------------------------------------------------------------
# Routes: Sources
# ---------------------------------------------------------------------------
@router.get("/sources", tags=["Sources"], summary="List approved sources")
def list_sources():
    """Return all approved/configured scraping sources."""
    cached = cache_get("/sources", {})
    if cached is not None:
        return cached
    interval = int(os.getenv("SCRAPE_INTERVAL_SECONDS", str(7 * 24 * 60 * 60)))
    spread_window = max(0, int(os.getenv("SCRAPE_SPREAD_SECONDS", str(15 * 60))))
    source_collection = get_database()["sources"]
    enabled_count = max(1, source_collection.count_documents({"enabled": True}))
    result = []
    for item in source_collection.find():
        serialized = _serialize(item)
        # Calculate the source's next due time from its persisted scrape time.
        # New sources are due immediately; naive MongoDB datetimes are UTC.
        last_scraped = item.get("last_scraped_at")
        try:
            from datetime import timedelta as _td
            now = utc_now()
            if last_scraped is None:
                next_scheduled = now
            else:
                from datetime import datetime as _dt
                if isinstance(last_scraped, _dt):
                    parsed = last_scraped
                else:
                    parsed = _dt.fromisoformat(str(last_scraped).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                next_scheduled = parsed + _td(seconds=interval)
                if item.get("enabled", True):
                    next_scheduled += _td(seconds=spread_window * (enabled_count - 1) / enabled_count)
            serialized["next_scheduled_at"] = next_scheduled.isoformat()
        except (TypeError, ValueError):
            pass
        result.append(serialized)
 
    cache_set("/sources", {}, result)
    return result
@router.post("/sources", tags=["Sources"], status_code=202, summary="Submit a source request")
def create_source(payload: SourcePayload):
    """Submit a new source for review. Creates a pending source proposal; approved sources appear only after approval."""
    cache_invalidate()
    db = get_database()
    data = payload.model_dump()
    security_scan = {
        "provider": "VirusTotal", "status": "scanning", "verdict": "scanning",
        "score": None, "reasons": ["VirusTotal is checking this source URL. This may take a little while."],
        "scope": "VirusTotal public URL reputation scan; the submitted URL is shared with VirusTotal.",
    }
    stale = db["sources"].find_one({"url": payload.url})
    if stale:
        raise HTTPException(status_code=409, detail="A source with this URL is already approved.")
    stale_prop = db["source_proposals"].find_one({"payload.url": payload.url, "status": "pending"})
    if stale_prop:
        db["source_proposals"].update_one(
            {"_id": stale_prop["_id"]},
            {"$set": {"status": "rejected", "reviewed_at": utc_now()}},
        )
    for old_proposal in db["source_proposals"].find({"payload.url": payload.url}):
        if old_proposal.get("status") == "pending":
            db["source_proposals"].update_one(
                {"_id": old_proposal["_id"]},
                {"$set": {"status": "rejected", "reviewed_at": utc_now()}},
            )
    data["security_scan"] = security_scan
    proposal = {
        "_id": str(uuid4()),
        "payload": {**data, "security_scan": security_scan},
        "security_scan": security_scan,
        "status": "pending",
        "detected_at": utc_now(),
    }
    db["source_proposals"].insert_one(proposal)
    _start_source_proposal_scan(proposal["_id"], data)
    return _serialize(proposal)
@router.put("/sources/{source_id}", tags=["Sources"], summary="Update a source")
def update_source(source_id: str, payload: SourcePayload):
    """Update an approved source's configuration."""
    db = get_database()
    source = _find_by_id(db["sources"], source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    dup = db["sources"].find_one({"url": payload.url, "_id": {"$ne": source["_id"]}})
    if dup:
        raise HTTPException(status_code=409, detail="A source with this URL is already approved.")
    update = payload.model_dump()
    db["sources"].update_one({"_id": source["_id"]}, {"$set": update})
    return _serialize({**source, **update})
@router.post("/sources/{source_id}/test", tags=["Sources"], summary="Test source extraction")
def test_source(source_id: str):
    """Run selector/extraction checks for a source without storing results."""
    source = _find_by_id(get_database()["sources"], source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    try:
        return test_selectors(source["url"], {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not test source: {exc}") from exc
@router.post("/sources/{source_id}/preview", tags=["Sources"], summary="Preview scraped content")
def preview_source(source_id: str):
    """Fetch and extract full content for a source without persisting runs or proposals."""
    source = _find_by_id(get_database()["sources"], source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    try:
        return {"source_name": source["name"], "source_url": source["url"], "scraped": scrape_source(source)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not preview source: {exc}") from exc
@router.get("/sources/{source_id}/latest-scrape", tags=["Scraping Runs"], summary="Get latest stored scrape")
def get_latest_source_scrape(source_id: str):
    """Return the most recent stored scraped payload for a source."""
    db = get_database()
    source = _find_by_id(db["sources"], source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    runs = db["scraping_runs"].find(
        {"$or": [{"source_id": str(source["_id"])}, {"source_id": source["_id"]}]},
        sort=[("started_at", -1)],
    )
    for run in runs:
        scraped_payload = run.get("scraped_payload")
        proposal_id = run.get("proposal_id")
        proposal = _find_by_id(db["change_proposals"], str(proposal_id)) if proposal_id and not scraped_payload else None
        scraped_payload = scraped_payload or (proposal or {}).get("payload")
        if scraped_payload:
            clean_payload = {k: v for k, v in (scraped_payload or {}).items() if k != "_raw_html"}
            clean_run = dict(run)
            if isinstance(clean_run.get("scraped_payload"), dict):
                clean_run["scraped_payload"] = {k: v for k, v in clean_run["scraped_payload"].items() if k != "_raw_html"}
            return {
                "source_name": source["name"],
                "source_url": source["url"],
                "run": _serialize(clean_run),
                "scraped": _serialize(clean_payload),
            }
    raise HTTPException(status_code=404, detail="No extracted content has been saved for this source yet.")
@router.delete("/sources/{source_id}", tags=["Sources"], summary="Delete a source")
def delete_source(source_id: str):
    """Delete an approved source and all related data (runs, proposals, and knowledge records)."""
    cache_invalidate()
    db = get_database()
    source = _find_by_id(db["sources"], source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")

    source_ids = {str(source["_id"]), str(source_id)}
    source_url = source.get("url")

    # 1) Related scraping runs for this source.
    runs = list(db["scraping_runs"].find({"source_id": {"$in": list(source_ids)}}))
    run_ids = [str(r["_id"]) for r in runs]
    proposal_ids = [str(r.get("proposal_id")) for r in runs if r.get("proposal_id")]

    # 2) Related content change proposals produced by those runs.
    related_proposals = []
    if proposal_ids:
        # Fetch by id (handles string/ObjectId forms best-effort).
        for pid in set(proposal_ids):
            p = _find_by_id(db["change_proposals"], pid)
            if p:
                related_proposals.append(p)

    # 3) Delete approved/related knowledge records and their versions.
    deleted_knowledge = 0
    # Directly delete knowledge records tagged with this source_id.
    for collection_name in TARGET_COLLECTIONS:
        for doc in list(db[collection_name].find({"source_id": {"$in": list(source_ids)}})):
            res = db[collection_name].delete_one({"_id": doc["_id"]})
            deleted_knowledge += getattr(res, "deleted_count", 0)
            version_ids = list({str(doc.get("_id")), str(source_id)})
            if hasattr(db["versions"], "delete_many"):
                db["versions"].delete_many({"document_id": {"$in": version_ids}})
            else:
                for vid in version_ids:
                    db["versions"].delete_one({"document_id": vid})
    for proposal in related_proposals:
        target_collection = proposal.get("target_collection")
        if target_collection not in TARGET_COLLECTIONS:
            continue
        collection = db[target_collection]
        natural_key = NATURAL_KEYS.get(target_collection)
        payload = dict(proposal.get("payload") or {})
        targets = []
        if proposal.get("target_id"):
            doc = _find_by_id(collection, str(proposal.get("target_id")))
            if doc:
                targets.append(doc)
        if natural_key and payload.get(natural_key) is not None:
            doc = collection.find_one({natural_key: payload[natural_key]})
            if doc and not any(str(t.get("_id")) == str(doc.get("_id")) for t in targets):
                targets.append(doc)
        for doc in targets:
            # Skip if already deleted via source_id above.
            if not _find_by_id(collection, str(doc.get("_id"))):
                continue
            res = collection.delete_one({"_id": doc["_id"]})
            deleted_knowledge += getattr(res, "deleted_count", 0)
            version_ids = list({str(doc.get("_id")), str(source_id)})
            if hasattr(db["versions"], "delete_many"):
                db["versions"].delete_many({"document_id": {"$in": version_ids}})
            else:
                for vid in version_ids:
                    db["versions"].delete_one({"document_id": vid})

    # 4) Delete change proposals linked to runs.
    deleted_proposals = 0
    for proposal in related_proposals:
        res = db["change_proposals"].delete_one({"_id": proposal["_id"]})
        deleted_proposals += getattr(res, "deleted_count", 0)

    # 5) Delete scraping runs.
    deleted_runs = 0
    for run in runs:
        res = db["scraping_runs"].delete_one({"_id": run["_id"]})
        deleted_runs += getattr(res, "deleted_count", 0)

    # 6) Delete source proposals/requests for this source (by approved id or URL).
    deleted_source_proposals = 0
    source_proposal_docs = []
    for sp in db["source_proposals"].find():
        if str(sp.get("approved_source_id")) in source_ids:
            source_proposal_docs.append(sp)
            continue
        sp_url = (sp.get("payload") or {}).get("url")
        if source_url and sp_url == source_url:
            source_proposal_docs.append(sp)
    seen_sp = set()
    for sp in source_proposal_docs:
        sid = str(sp.get("_id"))
        if sid in seen_sp:
            continue
        seen_sp.add(sid)
        res = db["source_proposals"].delete_one({"_id": sp["_id"]})
        deleted_source_proposals += getattr(res, "deleted_count", 0)

    # 7) Delete the source itself.
    db["sources"].delete_one({"_id": source["_id"]})

    return {
        "deleted": True,
        "id": source_id,
        "removed": {
            "knowledge_records": deleted_knowledge,
            "change_proposals": deleted_proposals,
            "scraping_runs": deleted_runs,
            "source_proposals": deleted_source_proposals,
        },
    }
# ---------------------------------------------------------------------------
# Routes: Source proposals
# ---------------------------------------------------------------------------
_ACTIVE_SOURCE_SCANS = set()
_ACTIVE_SOURCE_SCANS_LOCK = Lock()


def _scan_source_proposal_in_background(proposal_id: str, payload: Dict[str, Any]) -> None:
    # Refresh the scan without blocking the review page.
    try:
        scan = scan_source_metadata(payload)
    except Exception as exc:
        scan = {
            "provider": "VirusTotal", "status": "unavailable", "verdict": "unavailable",
            "score": None, "reasons": [f"VirusTotal scan failed ({type(exc).__name__}); approval is blocked until a scan completes."],
            "scope": "VirusTotal public URL reputation scan; the submitted URL is shared with VirusTotal.",
        }
    if scan.get("provider") != "VirusTotal" or scan.get("status") not in {"completed", "unavailable"}:
        scan = {
            "provider": "VirusTotal", "status": "unavailable", "verdict": "unavailable",
            "score": None, "reasons": ["VirusTotal returned an incomplete result; approval is blocked until a completed scan is available."],
            "scope": "VirusTotal public URL reputation scan; the submitted URL is shared with VirusTotal.",
        }
    update = {"security_scan": scan}
    unset = {}
    if scan.get("verdict") == "unavailable":
        update["review_note"] = "A VirusTotal scan could not be completed. Approval is blocked until a completed scan is available."
    else:
        unset["review_note"] = ""
    try:
        get_database()["source_proposals"].update_one(
            {"_id": proposal_id, "status": "pending"}, {"$set": update, **({"$unset": unset} if unset else {})}
        )
    finally:
        cache_invalidate()
        with _ACTIVE_SOURCE_SCANS_LOCK:
            _ACTIVE_SOURCE_SCANS.discard(proposal_id)


def _start_source_proposal_scan(proposal_id: str, payload: Dict[str, Any]) -> None:
    with _ACTIVE_SOURCE_SCANS_LOCK:
        if proposal_id in _ACTIVE_SOURCE_SCANS:
            return
        _ACTIVE_SOURCE_SCANS.add(proposal_id)
    Thread(
        target=_scan_source_proposal_in_background,
        args=(proposal_id, payload),
        daemon=True,
    ).start()

@router.get("/source-proposals", tags=["Source Proposals"], summary="List source proposals")
def list_source_proposals(status: Optional[str] = Query(None, description="Filter by status (pending/approved/rejected).")):
    """List submitted source requests/proposals."""
    query = {"status": status} if status else {}
    cached = cache_get("/source-proposals", {"status": status})
    if cached is not None:
        return cached
    proposals = get_database()["source_proposals"].find(query, sort=[("detected_at", -1)])
    result = []
    for item in proposals:
        existing_scan = item.get("security_scan") or {}
        with _ACTIVE_SOURCE_SCANS_LOCK:
            scan_in_progress = str(item["_id"]) in _ACTIVE_SOURCE_SCANS
        # Only (re)start a scan when the stored result is genuinely missing
        # or still in progress. A completed scan (accept OR flag) and an
        # unavailable result (no API key, network error, etc.) are both
        # terminal states — re-scanning them forever is what caused the
        # "constantly loading" loop on the review page.
        scan_status = existing_scan.get("status")
        should_start_scan = (
            item.get("status") == "pending"
            and existing_scan.get("provider") == "VirusTotal"
            and scan_status not in {"completed", "unavailable"}
            and not scan_in_progress
        )
        if should_start_scan:
            scanning = {
                "provider": "VirusTotal", "status": "scanning", "verdict": "scanning",
                "score": None, "reasons": ["VirusTotal is checking this source URL. This may take a little while."],
                "scope": "VirusTotal public URL reputation scan; the submitted URL is shared with VirusTotal.",
            }
            item["security_scan"] = scanning
            get_database()["source_proposals"].update_one(
                {"_id": item["_id"], "status": "pending"}, {"$set": {"security_scan": scanning}, "$unset": {"review_note": ""}}
            )
            item.pop("review_note", None)
            _start_source_proposal_scan(str(item["_id"]), item.get("payload") or {})
        result.append(_serialize(item))
    cache_set("/source-proposals", {"status": status}, result)
    return result
@router.post("/source-proposals/bulk-approve", tags=["Source Proposals"], summary="Approve all pending source requests")
def approve_all_source_proposals(payload: BulkApprovalRequest):
    """Approve all currently pending source requests."""
    if not payload.confirmed:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required for bulk approval.")
    cache_invalidate()
    db = get_database()
    pending = list(db["source_proposals"].find({"status": "pending"}))
    approved = []
    failed = []
    for proposal in pending:
        try:
            scan = proposal.get("security_scan") or {}
            if scan.get("provider") != "VirusTotal" or scan.get("status") not in {"completed", "unavailable"}:
                scan = scan_source_metadata(proposal.get("payload") or {})
            update = {"security_scan": scan}
            if scan.get("verdict") == "unavailable":
                update["review_note"] = "A VirusTotal scan could not be completed. Approval is blocked until a scan completes."
            db["source_proposals"].update_one(
                {"_id": proposal["_id"]}, {"$set": update}
            )
            source = _approve_source_proposal_doc(db, {**proposal, "security_scan": scan})
            approved.append(_serialize(source))
        except HTTPException as exc:
            failed.append({"id": str(proposal["_id"]), "error": str(exc.detail)})
        except Exception as exc:
            failed.append({"id": str(proposal.get("_id")), "error": str(exc)})
    return {"approved": approved, "failed": failed, "count": len(approved)}
@router.post("/source-proposals/{proposal_id}/scan", tags=["Source Proposals"], summary="Retry a source URL security scan")
def retry_source_proposal_scan(proposal_id: str):
    # Start a fresh VirusTotal scan for a pending source request.
    cache_invalidate()
    proposals = get_database()["source_proposals"]
    proposal = _find_by_id(proposals, proposal_id)
    if not proposal:
        raise HTTPException(status_code=404, detail="Source proposal not found.")
    if proposal.get("status") != "pending":
        raise HTTPException(status_code=409, detail="Only pending source proposals can be scanned.")
    with _ACTIVE_SOURCE_SCANS_LOCK:
        if proposal_id in _ACTIVE_SOURCE_SCANS:
            return {"scanning": True, "message": "A VirusTotal scan is already in progress."}
        _ACTIVE_SOURCE_SCANS.add(proposal_id)
    scanning = {
        "provider": "VirusTotal", "status": "scanning", "verdict": "scanning",
        "score": None, "reasons": ["VirusTotal is checking this source URL. This may take a little while."],
        "scope": "VirusTotal public URL reputation scan; the submitted URL is shared with VirusTotal.",
    }
    proposals.update_one(
        {"_id": proposal["_id"], "status": "pending"},
        {"$set": {"security_scan": scanning}, "$unset": {"review_note": ""}},
    )
    try:
        Thread(target=_scan_source_proposal_in_background, args=(proposal_id, proposal.get("payload") or {}), daemon=True).start()
    except Exception:
        with _ACTIVE_SOURCE_SCANS_LOCK:
            _ACTIVE_SOURCE_SCANS.discard(proposal_id)
        raise
    return {"scanning": True, "message": "A new VirusTotal scan has started."}

@router.post("/source-proposals/{proposal_id}/approve", tags=["Source Proposals"], summary="Approve a source request")
def approve_source_proposal(proposal_id: str):
    """Approve a pending source request and create an approved source."""
    cache_invalidate()
    db = get_database()
    proposal = _find_by_id(db["source_proposals"], proposal_id)
    if not proposal:
        raise HTTPException(status_code=404, detail="Source proposal not found.")
    if proposal.get("status") != "pending":
        raise HTTPException(status_code=409, detail="Only pending source proposals can be approved.")
    security_scan = proposal.get("security_scan") or {}
    if security_scan.get("provider") != "VirusTotal" or security_scan.get("status") not in {"completed", "unavailable", "scanning"}:
        security_scan = scan_source_metadata(proposal.get("payload") or {})
    if security_scan.get("status") == "scanning":
        raise HTTPException(status_code=409, detail="The VirusTotal scan is still in progress. Retry approval when it completes.")
    update = {"security_scan": security_scan}
    if security_scan.get("provider") != "VirusTotal" or security_scan.get("status") not in {"completed", "unavailable"}:
        security_scan = {
            "provider": "VirusTotal", "status": "unavailable", "verdict": "unavailable",
            "score": None, "reasons": ["VirusTotal returned an incomplete result; approval is blocked until a scan completes."],
            "scope": "VirusTotal public URL reputation scan; the submitted URL is shared with VirusTotal.",
        }
        update["security_scan"] = security_scan
    if security_scan.get("verdict") == "unavailable":
        update["review_note"] = "A VirusTotal scan could not be completed. Approval is blocked until a scan completes."
    else:
        update["review_note"] = ""
    db["source_proposals"].update_one({"_id": proposal["_id"]}, {"$set": update})
    if security_scan.get("verdict") != "accept":
        detail = "This source is flagged by VirusTotal and cannot be approved." if security_scan.get("verdict") == "flag" else "A completed VirusTotal scan is required before this source can be approved. Configure VIRUSTOTAL_API_KEY and resubmit the source."
        raise HTTPException(status_code=409, detail=detail)
    source = _approve_source_proposal_doc(db, {**proposal, "security_scan": security_scan})
    return {"approved": True, "source": _serialize(source)}
@router.post("/source-proposals/{proposal_id}/reject", tags=["Source Proposals"], summary="Reject a source request")
def reject_source_proposal(proposal_id: str):
    """Reject a pending source request."""
    cache_invalidate()
    proposals = get_database()["source_proposals"]
    proposal = _find_by_id(proposals, proposal_id)
    if not proposal:
        raise HTTPException(status_code=404, detail="Source proposal not found.")
    if proposal.get("status") != "pending":
        raise HTTPException(status_code=409, detail="Only pending source proposals can be rejected.")
    update = {"status": "rejected", "reviewed_at": utc_now()}
    proposals.update_one({"_id": proposal["_id"]}, {"$set": update})
    return {"rejected": True, "proposal": _serialize({**proposal, **update})}
# ---------------------------------------------------------------------------
# Routes: Scraping and runs
# ---------------------------------------------------------------------------
@router.post("/sources/{source_id}/scrape", tags=["Scraping"], summary="Scrape a source and create proposals")
def scrape_source_endpoint(source_id: str):
    """Run scraping for an approved source, store the run/payload, and generate pending content proposals."""
    cache_invalidate()
    db = get_database()
    source = _find_by_id(db["sources"], source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    if not source.get("enabled", True):
        raise HTTPException(status_code=409, detail="This source is disabled.")
    last_scraped_at = source.get("last_scraped_at")
    if isinstance(last_scraped_at, datetime):
        if last_scraped_at.tzinfo is None:
            last_scraped_at = last_scraped_at.replace(tzinfo=timezone.utc)
        elapsed = (utc_now() - last_scraped_at).total_seconds()
        if elapsed < 5:
            raise HTTPException(status_code=429, detail="Please wait before scraping this source again.")
    run = {
        "_id": str(uuid4()),
        "source_id": str(source["_id"]),
        "source_name": source["name"],
        "started_at": utc_now(),
        "completed_at": None,
        "status": "running",
        "items_found": 0,
        "items_processed": 0,
        "errors": [],
    }
    db["scraping_runs"].insert_one(run)
    try:
        payload = scrape_source(source)
        run["scraped_payload"] = payload
        db["scraping_runs"].update_one({"_id": run["_id"]}, {"$set": {"scraped_payload": payload}})
        natural_key = next(key for key in ("source_id", "section_id", "course_id", "branch_id", "category_id") if key in payload)
        target_collection = next(name for name, candidate_key in NATURAL_KEYS.items() if candidate_key == natural_key)
        run["target_collection"] = target_collection
        comparison = compare_tict_record(target_collection, payload, db[target_collection].find())
        source_scan = _source_security_scan(db, source)
        proposal_record = ChangeProposalRecord(
            target_collection=target_collection,
            target_id=comparison["target_id"],
            change_type=comparison["change_type"],
            payload=payload,
            detected_at=utc_now(),
        ).model_dump()
        proposal_record["source_id"] = str(source["_id"])
        proposal_record["source_name"] = source.get("name")
        proposal_record["source_url"] = source.get("url")
        proposal_record["security_scan"] = source_scan
        proposal = {"_id": str(uuid4()), **proposal_record}
        # Reuse only an identical pending proposal (same source outcome/content) to avoid
        # cross-source confusion when different pages share the same derived identifier.
        pending_duplicate = None
        for candidate in db["change_proposals"].find({
            "target_collection": target_collection,
            "change_type": proposal["change_type"],
            "status": "pending",
            "payload." + natural_key: payload[natural_key],
        }):
            if candidate.get("target_id") == proposal.get("target_id") and candidate.get("payload") == payload:
                pending_duplicate = candidate
                break
        if not pending_duplicate:
            db["change_proposals"].insert_one(proposal)
        proposal_for_run = pending_duplicate or proposal
        run["proposal_id"] = str(proposal_for_run["_id"])
        # Store the page as a single whole-document proposal (no section splitting).
        payload.pop("_extracted_sections", None)
        run.update(
            completed_at=utc_now(),
            status="completed",
            items_found=1,
            items_processed=1,
        )
        db["scraping_runs"].update_one({"_id": run["_id"]}, {"$set": run})
        db["sources"].update_one({"_id": source["_id"]}, {"$set": {"last_scraped_at": run["completed_at"]}})
        # Strip _raw_html from the response to keep it small; it remains in the DB run record.
        response_payload = {k: v for k, v in payload.items() if k != "_raw_html"}
        response_run = dict(run)
        if isinstance(response_run.get("scraped_payload"), dict):
            response_run["scraped_payload"] = {k: v for k, v in response_run["scraped_payload"].items() if k != "_raw_html"}
        return {
            "scraped": _serialize(response_payload),
            "proposal": _serialize(proposal_for_run),
            "run": _serialize(response_run),
        }
    except ValueError as exc:
        run.update(completed_at=utc_now(), status="failed", errors=[str(exc)])
        db["scraping_runs"].update_one({"_id": run["_id"]}, {"$set": run})
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        run.update(completed_at=utc_now(), status="failed", errors=[str(exc)])
        db["scraping_runs"].update_one({"_id": run["_id"]}, {"$set": run})
        raise HTTPException(status_code=502, detail=f"Scraping failed: {exc}") from exc
def _run_scrape_for_source(source):
    """Run a scrape for a source, used by the background scheduler.

    Unlike the HTTP endpoint, this does not enforce the 5-second cooldown
    (the scheduler only calls it when the 7-day interval has elapsed) and
    does not raise HTTPException; it logs and returns so the scheduler
    thread keeps running.
    """
    db = get_database()
    run = {
        "_id": str(uuid4()),
        "source_id": str(source["_id"]),
        "source_name": source["name"],
        "started_at": utc_now(),
        "completed_at": None,
        "status": "running",
        "items_found": 0,
        "items_processed": 0,
        "errors": [],
    }
    db["scraping_runs"].insert_one(run)
    try:
        payload = scrape_source(source)
        run["scraped_payload"] = payload
        db["scraping_runs"].update_one({"_id": run["_id"]}, {"$set": {"scraped_payload": payload}})
        natural_key = next(key for key in ("source_id", "section_id", "course_id", "branch_id", "category_id") if key in payload)
        target_collection = next(name for name, candidate_key in NATURAL_KEYS.items() if candidate_key == natural_key)
        run["target_collection"] = target_collection
        comparison = compare_tict_record(target_collection, payload, db[target_collection].find())
        source_scan = _source_security_scan(db, source)
        proposal_record = ChangeProposalRecord(
            target_collection=target_collection,
            target_id=comparison["target_id"],
            change_type=comparison["change_type"],
            payload=payload,
            detected_at=utc_now(),
        )
        proposal = proposal_record.model_dump()
        proposal["_id"] = str(uuid4())
        proposal["status"] = "pending"
        proposal["created_at"] = utc_now()
        proposal["review_note"] = ""
        existing_proposals = list(db["change_proposals"].find({"target_id": proposal["target_id"], "status": "pending"}))
        pending_duplicate = None
        for candidate in existing_proposals:
            if candidate.get("target_id") == proposal.get("target_id") and candidate.get("payload") == payload:
                pending_duplicate = candidate
                break
        if not pending_duplicate:
            db["change_proposals"].insert_one(proposal)
        proposal_for_run = pending_duplicate or proposal
        run["proposal_id"] = str(proposal_for_run["_id"])
        payload.pop("_extracted_sections", None)
        run.update(
            completed_at=utc_now(),
            status="completed",
            items_found=1,
            items_processed=1,
        )
        db["scraping_runs"].update_one({"_id": run["_id"]}, {"$set": run})
        db["sources"].update_one({"_id": source["_id"]}, {"$set": {"last_scraped_at": run["completed_at"]}})
    except Exception as exc:
        try:
            db["scraping_runs"].update_one(
                {"_id": run["_id"]},
                {"$set": {"completed_at": utc_now(), "status": "failed", "errors": [str(exc)]}},
            )
        except Exception:
            pass
        raise


@router.get("/scraping-runs", tags=["Scraping Runs"], summary="List scraping runs")
def list_scraping_runs():
    """List scraping run history (newest first)."""
    cached = cache_get("/scraping-runs", {})
    if cached is not None:
        return cached
    runs = get_database()["scraping_runs"].find(sort=[("started_at", -1)])
    result = [_serialize(run) for run in runs]
    cache_set("/scraping-runs", {}, result)
    return result
@router.get("/scraping-runs/{run_id}", tags=["Scraping Runs"], summary="Get a scraping run")
def get_scraping_run(run_id: str):
    """Get scraping run details including stored payload when available."""
    db = get_database()
    run = _find_by_id(db["scraping_runs"], run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Scraping run not found.")
    source = _find_by_id(db["sources"], str(run.get("source_id", "")))
    if source:
        run["source_name"] = source.get("name", run.get("source_name"))
        run["source_url"] = source.get("url")
    if not run.get("scraped_payload") and run.get("proposal_id"):
        proposal = _find_by_id(db["change_proposals"], str(run["proposal_id"]))
        if proposal:
            run["scraped_payload"] = proposal.get("payload")
    return _serialize(run)
# ---------------------------------------------------------------------------
# Routes: Content change proposals
# ---------------------------------------------------------------------------
@router.get("/proposals", tags=["Change Proposals"], summary="List content change proposals")
def list_proposals(
    status: Optional[str] = Query(None, description="Filter by status (pending/approved/rejected/deferred)."),
    change_type: Optional[str] = Query(None, description="Filter by change type (new/updated/duplicate/conflict)."),
):
    """List scraped content change proposals."""
    params = {"status": status, "change_type": change_type}
    cached = cache_get("/proposals", params)
    if cached is not None:
        return cached
    query: Dict[str, Any] = {}
    if status:
        query["status"] = status
    if change_type:
        query["change_type"] = change_type
    result = [_serialize(item) for item in get_database()["change_proposals"].find(query)]
    cache_set("/proposals", params, result)
    return result
@router.get("/proposals/{proposal_id}", tags=["Change Proposals"], summary="Get a content change proposal")
def get_proposal(proposal_id: str):
    """Get proposal details including existing record comparison and source metadata."""
    db = get_database()
    proposal = _find_by_id(db["change_proposals"], proposal_id)
    if not proposal:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    result = _serialize(proposal)
    # Resolve the comparison record from the proposal's target collection to avoid
    # cross-collection mismatches when different collections share an id form.
    existing_record = None
    target_id = proposal.get("target_id")
    target_collection = proposal.get("target_collection")
    if target_id and target_collection in TARGET_COLLECTIONS:
        existing = _find_by_id(db[target_collection], str(target_id))
        if existing:
            existing_record = _record_with_id(existing, target_collection)
    elif target_id:
        existing_record = _find_knowledge_item(str(target_id))
    result["existing_record"] = existing_record
    run = db["scraping_runs"].find_one({"proposal_id": str(proposal["_id"])})
    source_id = proposal.get("source_id") or (run or {}).get("source_id")
    if source_id:
        source = _find_by_id(db["sources"], str(source_id))
        if source:
            result["source_url"] = source.get("url")
            result["source_name"] = source.get("name")
            result["source_id"] = str(source["_id"])
            proposal_scan = proposal.get("security_scan") or {}
            result["security_scan"] = proposal_scan if proposal_scan.get("provider") == "VirusTotal" and proposal_scan.get("status") == "completed" else _source_security_scan(db, source)
        else:
            result["security_scan"] = proposal.get("security_scan")
    else:
        result["security_scan"] = proposal.get("security_scan")
    result["reason"] = proposal.get("reason") or {
        "new": "No existing record has the same TICT identifier.",
        "updated": "An existing TICT identifier has different schema fields.",
        "duplicate": "An existing record has the same identifier and unchanged fields.",
        "conflict": "A similarly named TICT record exists with a different identifier.",
    }.get(proposal.get("change_type"), "The comparison result is unavailable.")
    return result
@router.post("/proposals/bulk-approve", tags=["Change Proposals"], summary="Bulk approve selected NEW proposals")
def bulk_approve_endpoint(payload: BulkApprovalRequest):
    """Bulk approve a provided list of pending NEW content proposals (explicit confirmation required)."""
    try:
        if not payload.proposal_ids:
            raise ValueError("proposal_ids is required for this endpoint.")
        records = bulk_approve_new_proposals(payload.proposal_ids, payload.confirmed)
        return {"approved": [_serialize(record) for record in records], "count": len(records)}
    except ValueError as exc:
        status = 400 if "confirmation" in str(exc).lower() or "required" in str(exc).lower() else 409
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    finally:
        cache_invalidate()
@router.post("/proposals/bulk-approve-pending", tags=["Change Proposals"], summary="Approve all approvable pending content changes")
def bulk_approve_pending_endpoint(payload: BulkApprovalRequest):
    """Approve all pending content proposals that can be applied automatically (new/updated)."""
    try:
        result = bulk_approve_pending_proposals(payload.confirmed)
        return {
            "approved": [_serialize(record) for record in result.get("approved", [])],
            "failed": result.get("failed", []),
            "count": result.get("count", 0),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        cache_invalidate()
@router.post("/proposals/{proposal_id}/approve", tags=["Change Proposals"], summary="Approve a content proposal")
def approve_proposal_endpoint(proposal_id: str):
    """Approve and apply a pending content proposal to the knowledge base."""
    try:
        return {"approved": True, "record": _serialize(approve_proposal(proposal_id))}
    except ValueError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    finally:
        cache_invalidate()
@router.post("/proposals/{proposal_id}/reject", tags=["Change Proposals"], summary="Reject a content proposal")
def reject_proposal_endpoint(proposal_id: str):
    """Reject a pending content proposal."""
    try:
        return {"rejected": True, "proposal": _serialize(reject_proposal(proposal_id))}
    except ValueError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    finally:
        cache_invalidate()
@router.post("/proposals/{proposal_id}/defer", tags=["Change Proposals"], summary="Defer a content proposal")
def defer_proposal_endpoint(proposal_id: str):
    """Mark a pending content proposal as deferred."""
    try:
        return {"deferred": True, "proposal": _serialize(defer_proposal(proposal_id))}
    except ValueError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    finally:
        cache_invalidate()
# ---------------------------------------------------------------------------
# Routes: Knowledge and dashboard
# ---------------------------------------------------------------------------
@router.get("/categories", tags=["Knowledge"], summary="List categories")
def list_categories():
    """List approved category records."""
    cached = cache_get("/categories", {})
    if cached is not None:
        return cached
    result = [_serialize(item) for item in get_database()["categories"].find()]
    cache_set("/categories", {}, result)
    return result
@router.get("/branches", tags=["Knowledge"], summary="List branches")
def list_branches():
    """List approved branch records."""
    cached = cache_get("/branches", {})
    if cached is not None:
        return cached
    result = [_serialize(item) for item in get_database()["branches"].find()]
    cache_set("/branches", {}, result)
    return result
@router.get("/knowledge", tags=["Knowledge"], summary="Search knowledge records")
def list_knowledge(
    search: Optional[str] = Query(None, description="Case-insensitive text search across records."),
    category_id: Optional[str] = Query(None, description="Filter by category_id."),
    branch_id: Optional[str] = Query(None, description="Filter by branch_id."),
    target_collection: Optional[str] = Query(None, description="Restrict results to one TICT collection."),
    include_lookup_records: bool = Query(False, description="Include category and branch lookup records in the result list."),
    page: int = Query(1, ge=1, description="1-based page number."),
    limit: Optional[int] = Query(None, ge=1, le=10000, description="Page size. Omit to return all matching records."),
):
    """Search and paginate approved knowledge records across TICT collections."""
    if target_collection and target_collection not in TARGET_COLLECTIONS:
        raise HTTPException(status_code=400, detail="Unsupported target_collection.")
    params = {
        "search": search,
        "category_id": category_id,
        "branch_id": branch_id,
        "target_collection": target_collection,
        "include_lookup_records": include_lookup_records,
        "page": page,
        "limit": limit,
    }
    cached = cache_get("/knowledge", params)
    if cached is not None:
        return cached
    collections = [target_collection] if target_collection else list(TARGET_COLLECTIONS)
    records = []
    for collection_name in collections:
        for document in get_database()[collection_name].find():
            if collection_name in {"categories", "branches"} and not include_lookup_records:
                continue
            if category_id and document.get("category_id") != category_id:
                continue
            if branch_id and document.get("branch_id") != branch_id:
                continue
            if search:
                searchable = " ".join(
                    str(value) for value in document.values()
                    if isinstance(value, (str, int, float, bool))
                )
                if search.casefold() not in searchable.casefold():
                    continue
            records.append(_record_with_id(document, collection_name))
    records.sort(key=lambda record: (record.get("target_collection", ""), str(record.get("title") or record.get("name") or record.get("branch_id") or record.get("category_id") or "").casefold()))
    if limit is None:
        cache_set("/knowledge", params, records)
        return records
    start = (page - 1) * limit
    result = records[start : start + limit]
    cache_set("/knowledge", params, result)
    return result
@router.post("/knowledge/export", tags=["Knowledge"], summary="Export knowledge database as ZIP")
def export_knowledge_database(request: Request):
    # Re-authenticate with a key different from the UI session key before exposing bulk data.
    authorization = request.headers.get("authorization", "")
    scheme, _, supplied_key = authorization.partition(" ")
    supplied_key = supplied_key.strip()
    db = get_database()
    if scheme.lower() != "bearer" or not verify_api_key(db, supplied_key):
        raise HTTPException(status_code=401, detail="Enter a valid API key to export the knowledge database.")

    export_collections = ("categories", "courses", "coursesSections", "questions", "sources")
    serialized: Dict[str, List[Dict[str, Any]]] = {}
    for collection_name in export_collections:
        try:
            documents = db[collection_name].find()
        except Exception:
            documents = []
        records = [_serialize(record) for record in documents]
        serialized[collection_name] = records
    full_sources = []
    source_text_files = []
    used_source_filenames = set()
    for source in serialized["sources"]:
        source_id = str(source.get("id") or source.get("source_id") or "")
        matching_runs = db["scraping_runs"].find({"source_id": source_id}, sort=[("started_at", -1)])
        matching_proposals = db["change_proposals"].find({"source_id": source_id})
        source_texts = []
        seen_source_texts = set()
        for collection_name in TARGET_COLLECTIONS:
            for record in db[collection_name].find({"source_id": source_id}):
                text = record.get("_full_text") or record.get("body") or record.get("summary") or record.get("description")
                if collection_name == "sources" and not record.get("_full_text"):
                    source_text = db["sources"].find_one({"_id": record.get("source_id")})
                    text = (source_text or {}).get("_full_text") or (source_text or {}).get("body") or (source_text or {}).get("summary") or text
                if text and str(text) not in seen_source_texts:
                    seen_source_texts.add(str(text))
                    source_texts.append({
                        "text": _serialize(text),
                        "url": source.get("url"),
                        "captured_at": _serialize(record.get("created_at")),
                        "knowledge_record_id": str(record.get("_id", "")),
                        "target_collection": collection_name,
                    })
        for run in matching_runs:
            payload = run.get("scraped_payload") or {}
            text = payload.get("_full_text") or payload.get("body") or payload.get("summary")
            if text and str(text) not in seen_source_texts:
                seen_source_texts.add(str(text))
                source_texts.append({
                    "text": _serialize(text),
                    "url": source.get("url"),
                    "captured_at": _serialize(run.get("completed_at") or run.get("started_at")),
                    "scraping_run_id": str(run.get("_id", "")),
                })
        for proposal in matching_proposals:
            payload = proposal.get("payload") or {}
            text = payload.get("_full_text") or payload.get("body") or payload.get("summary")
            if text and str(text) not in seen_source_texts:
                seen_source_texts.add(str(text))
                source_texts.append({
                    "text": _serialize(text),
                    "url": source.get("url"),
                    "captured_at": _serialize(proposal.get("detected_at")),
                    "proposal_id": str(proposal.get("_id", "")),
                })
        source["documents"] = source_texts
        source["full_text"] = "\n\n".join(dict.fromkeys(item["text"] for item in source_texts))
        source["document_count"] = len(source_texts)
        full_sources.append(source)
        source_label = str(source.get("name") or source.get("title") or source.get("source_id") or source.get("id") or "source")
        safe_label = re.sub(r"[^A-Za-z0-9._-]+", "_", source_label).strip("._-") or "source"
        source_identifier = str(source.get("source_id") or source.get("id") or len(full_sources))
        safe_identifier = re.sub(r"[^A-Za-z0-9._-]+", "_", source_identifier).strip("._-") or str(len(full_sources))
        filename = f"sources/{safe_label}-{safe_identifier}.txt"
        suffix = 2
        while filename.casefold() in used_source_filenames:
            filename = f"sources/{safe_label}-{safe_identifier}-{suffix}.txt"
            suffix += 1
        used_source_filenames.add(filename.casefold())
        document_parts = []
        for document in source_texts:
            metadata = [f"URL: {document.get('url') or source.get('url') or ''}"]
            if document.get("captured_at"):
                metadata.append(f"Captured: {document['captured_at']}")
            document_parts.append("\n".join(metadata) + "\n\n" + str(document["text"]))
        if not document_parts:
            document_parts.append("No full source text is stored for this source yet.")
        source_text_files.append((filename, "\n\n".join(document_parts).strip() + "\n"))
    serialized["sources"] = full_sources
    knowledge_items = []
    for collection_name in TARGET_COLLECTIONS:
        for record in db[collection_name].find():
            item = _serialize(record)
            item["target_collection"] = collection_name
            knowledge_items.append(item)
    knowledge_items.sort(key=lambda item: (
        item.get("target_collection", ""),
        str(item.get("title") or item.get("name") or "").casefold(),
    ))
    questions = serialized["questions"]
    if not questions:
        questions = [
            item for item in knowledge_items
            if item.get("target_collection") == "questions"
            or any(key in item for key in ("question", "answer", "faq_question"))
        ]
        serialized["questions"] = questions

    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "knowledge_items.json",
            json.dumps(knowledge_items, ensure_ascii=False, indent=2, default=str),
        )
        for collection_name in export_collections:
            if collection_name == "sources":
                continue
            archive.writestr(
                f"{collection_name}.json",
                json.dumps(serialized[collection_name], ensure_ascii=False, indent=2, default=str),
            )
        for source_filename, source_text in source_text_files:
            archive.writestr(source_filename, source_text)
        archive.writestr(
            "branches.json",
            json.dumps([_serialize(item) for item in db["branches"].find()], ensure_ascii=False, indent=2, default=str),
        )
        archive.writestr(
            "export_manifest.json",
            json.dumps({
                "format_version": 1,
                "exported_at": utc_now().isoformat(),
                "files": ["knowledge_items.json", *(f"{name}.json" for name in export_collections if name != "sources"), "branches.json", *(filename for filename, _ in source_text_files)],
                "source_documents_included": True,
                "source_count": len(source_text_files),
                "sources_format": "One UTF-8 TXT file per source under sources/; sources.json is intentionally omitted.",
                "note": "Source text is collected from stored knowledge records, scraping runs, and proposals; no raw HTML or credentials are exported.",
            }, ensure_ascii=False, indent=2),
        )
    archive_buffer.seek(0)
    filename = f"knowledge-database-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.zip"
    response = StreamingResponse(archive_buffer, media_type="application/zip")
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.headers["Cache-Control"] = "no-store"
    return response
@router.get("/knowledge/{knowledge_id}", tags=["Knowledge"], summary="Get a knowledge record")
def get_knowledge_item(knowledge_id: str):
    """Get a single approved knowledge record by ID."""
    cached = cache_get(f"/knowledge/{knowledge_id}", {})
    if cached is not None:
        return cached
    record = _find_knowledge_item(knowledge_id)
    if not record:
        raise HTTPException(status_code=404, detail="Knowledge item not found.")
    cache_set(f"/knowledge/{knowledge_id}", {}, record)
    return record
@router.put("/knowledge/{knowledge_id}", tags=["Knowledge"], summary="Update an approved knowledge record")
def update_knowledge_item(knowledge_id: str, payload: KnowledgeUpdatePayload):
    # Validate and apply an approved record update.
    cache_invalidate()
    db = get_database()
    for collection_name in TARGET_COLLECTIONS:
        record = _find_by_id(db[collection_name], knowledge_id)
        if not record:
            continue
        fields = payload.model_dump(exclude_unset=True)
        if not fields:
            raise HTTPException(status_code=400, detail="Provide at least one field to update.")
        allowed_fields = set(RECORD_MODELS[collection_name].model_fields.keys())
        fields = {key: value for key, value in fields.items() if key in allowed_fields}
        if not fields:
            raise HTTPException(status_code=400, detail="No editable fields were provided for this record type.")
        updated = {key: value for key, value in record.items() if key in allowed_fields}
        updated.update(fields)
        if collection_name == "sources":
            # Source records share a collection with scraper configuration and
            # may not yet have the knowledge-schema identity fields populated.
            updated.setdefault("source_id", str(record["_id"]))
            updated.setdefault("title", record.get("name", "Unnamed source"))
            updated.setdefault("category_id", "")
            updated.setdefault("branch_id", "general")
            updated.setdefault("summary", "")
            updated.setdefault("content_hash", "")
        try:
            validated = validate_tict_record(collection_name, updated)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Validation recomputes course hashes from the approved schema content.
        if collection_name == "courses":
            validated["content_hash"] = content_hash_for_record({k: v for k, v in validated.items() if k != "content_hash"})
        if collection_name == "sources":
            # Keep source configuration as-is while updating the editable
            # knowledge fields that are stored alongside it.
            validated = {**fields, **validated}
        db[collection_name].update_one({"_id": record["_id"]}, {"$set": validated})
        cache_invalidate()
        version_count = db["versions"].count_documents(
            {"collection_name": collection_name, "document_id": str(record["_id"])}
        )
        if version_count == 0:
            _save_snapshot(collection_name, record, 1)
            version_number = 2
        else:
            version_number = version_count + 1
        _save_snapshot(collection_name, {**record, **validated, "_id": record["_id"]}, version_number)
        return _record_with_id({**record, **validated, "_id": record["_id"]}, collection_name)
    raise HTTPException(status_code=404, detail="Knowledge item not found.")

@router.get("/knowledge/{knowledge_id}/versions", tags=["Knowledge"], summary="Get record version history")
def get_knowledge_versions(knowledge_id: str):
    """Return stored version snapshots for a knowledge record."""
    cached = cache_get(f"/knowledge/{knowledge_id}/versions", {})
    if cached is not None:
        return cached
    versions = get_database()["versions"].find({"document_id": knowledge_id}, sort=[("version_number", 1)])
    result = [_serialize(version) for version in versions]
    cache_set(f"/knowledge/{knowledge_id}/versions", {}, result)
    return result

@router.delete("/knowledge/{knowledge_id}", tags=["Knowledge"], summary="Delete a knowledge record")
def delete_knowledge_item(knowledge_id: str):
    """Delete an approved knowledge record and its stored version snapshots."""
    cache_invalidate()
    db = get_database()
    for collection_name in TARGET_COLLECTIONS:
        document = _find_by_id(db[collection_name], knowledge_id)
        if document:
            # Delete by the exact stored _id; fall back to common alternate forms.
            deleted = db[collection_name].delete_one({"_id": document["_id"]}).deleted_count
            if not deleted:
                deleted = db[collection_name].delete_one({"_id": str(document["_id"])}).deleted_count
            if not deleted:
                try:
                    from bson import ObjectId
                    if isinstance(document["_id"], str) and ObjectId.is_valid(document["_id"]):
                        deleted = db[collection_name].delete_one({"_id": ObjectId(document["_id"])}).deleted_count
                except ImportError:
                    pass
            if not deleted:
                raise HTTPException(status_code=500, detail="Failed to delete the knowledge record from the database.")
            # Remove associated version snapshots (stored with string document_id).
            version_ids = {str(document["_id"]), str(knowledge_id)}
            if hasattr(db["versions"], "delete_many"):
                db["versions"].delete_many({"document_id": {"$in": list(version_ids)}})
            else:
                for vid in version_ids:
                    db["versions"].delete_one({"document_id": vid})
            # Cascade: if this knowledge record came from a scraped source, delete that source too.
            source_id = document.get("source_id")
            if source_id:
                source = _find_by_id(db["sources"], str(source_id))
                if source:
                    # Reuse the source deletion logic by calling it directly.
                    delete_source(str(source["_id"]))
            cache_invalidate()
            return {"deleted": True, "id": knowledge_id, "target_collection": collection_name, "source_deleted": bool(source_id)}
    raise HTTPException(status_code=404, detail="Knowledge item not found.")
def _api_key_is_expired(expires_at: Any, now: datetime) -> bool:
    if not isinstance(expires_at, datetime):
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= now
@router.get("/api-keys", tags=["API Keys"], summary="List API key metadata")
def list_api_keys():
    # List key metadata only; secret API keys are never returned here.
    records = get_database()["apiKeys"].find(sort=[("created_at", -1)])
    now = datetime.now(timezone.utc)
    return {
        "api_keys": [
            {
                "id": str(record.get("_id", "")),
                "name": record.get("name", "Unnamed key"),
                "legacy": "key_prefix" in record,
                "revealable": bool(record.get("encrypted_key")),
                "active": bool(record.get("active", True)),
                "created_at": _serialize(record.get("created_at")),
                "expires_at": _serialize(record.get("expires_at")),
                "revoked_at": _serialize(record.get("revoked_at")),
                "expired": _api_key_is_expired(record.get("expires_at"), now),
            }
            for record in records
        ]
    }

@router.post("/api-keys", tags=["API Keys"], summary="Create an API key", status_code=201)
def create_api_key_endpoint(payload: ApiKeyCreatePayload):
    # Create an API key; its plaintext value is returned once only.
    try:
        raw_key = create_api_key(get_database(), payload.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"api_key": raw_key, "name": payload.name.strip()}

@router.post("/api-keys/{key_id}/reveal", tags=["API Keys"], summary="Reveal an API key")
def reveal_api_key(key_id: str, request: Request, response: Response):
    # Return the decrypted secret only on an explicit, authenticated action.
    db = get_database()
    record = _find_by_id(db["apiKeys"], key_id)
    if not record:
        raise HTTPException(status_code=404, detail="API key not found.")
    if not record.get("active", True):
        raise HTTPException(status_code=409, detail="Revoked API keys cannot be revealed.")
    authorization = getattr(request, "headers", {}).get("authorization", "")
    scheme, _, supplied_key = authorization.partition(" ")
    if scheme.lower() != "bearer" or not verify_api_key(db, supplied_key.strip()):
        raise HTTPException(status_code=401, detail="A valid API key is required to reveal secrets.")
    encrypted_key = record.get("encrypted_key")
    if not encrypted_key:
        raise HTTPException(
            status_code=409,
            detail="This older key was created before encrypted key recovery. Create a replacement key.",
        )
    try:
        raw_key = decrypt_api_key(encrypted_key)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    response.headers["Cache-Control"] = "no-store"
    return {"api_key": raw_key}

@router.delete("/api-keys/{key_id}", tags=["API Keys"], summary="Delete an API key")
def delete_api_key(key_id: str):
    # Permanently delete an API key record and all its metadata.
    db = get_database()
    record = _find_by_id(db["apiKeys"], key_id)
    if not record:
        raise HTTPException(status_code=404, detail="API key not found.")
    if record.get("name") == "env":
        raise HTTPException(status_code=403, detail="The environment API key cannot be deleted here.")
    db["apiKeys"].delete_one({"_id": record["_id"]})
    return {"deleted": True, "id": key_id}


@router.patch("/api-keys/{key_id}/toggle", tags=["API Keys"], summary="Enable or disable an API key")
def toggle_api_key(key_id: str, payload: Dict[str, Any]):
    # Enable or disable an API key without deleting it. Disabled keys stop
    # working immediately but keep their audit metadata.
    db = get_database()
    record = _find_by_id(db["apiKeys"], key_id)
    if not record:
        raise HTTPException(status_code=404, detail="API key not found.")
    if record.get("name") == "env":
        raise HTTPException(status_code=403, detail="The environment API key cannot be toggled here.")
    enabled = bool(payload.get("enabled", True))
    update: Dict[str, Any] = {"active": enabled}
    if not enabled:
        update["disabled_at"] = utc_now()
    else:
        update.pop("disabled_at", None)
    db["apiKeys"].update_one({"_id": record["_id"]}, {"$set": update})
    return {"enabled": enabled, "id": key_id}


@router.get("/logs", tags=["Application Logs"], summary="Get recent application logs")
def get_recent_application_logs(limit: int = Query(100, ge=1, le=500)):
    # Return recent API request and application error logs for the dashboard.
    return {"logs": read_recent_logs(limit=limit)}

@router.get("/dashboard/stats", tags=["Dashboard Statistics"], summary="Get dashboard statistics")
def dashboard_stats():
    """Return aggregate counts for dashboard and review center summaries."""
    cached = cache_get("/dashboard/stats", {})
    if cached is not None:
        return cached
    db = get_database()
    # `sources` holds both scraper configuration and approved source-knowledge
    # records, so it belongs in the knowledge total alongside the TICT
    # collections.
    stats: Dict[str, Any] = {
        "collections": {name: db[name].count_documents({}) for name in ("categories", "branches", "courses", "coursesSections")},
        "sources": db["sources"].count_documents({}),
        "total_sources": db["sources"].count_documents({}),
        "active_sources": db["sources"].count_documents({"enabled": True}),

        "pending_source_proposals": db["source_proposals"].count_documents({"status": "pending"}),
        "virustotal": virustotal_configuration_status(),
        "total_scraping_runs": db["scraping_runs"].count_documents({}),
        "pending_proposals": db["change_proposals"].count_documents({"status": "pending"}),
        "new_proposals": db["change_proposals"].count_documents({"status": "pending", "change_type": "new"}),
        "updated_proposals": db["change_proposals"].count_documents({"status": "pending", "change_type": "updated"}),
        "duplicate_proposals": db["change_proposals"].count_documents({"status": "pending", "change_type": "duplicate"}),
        "conflicts": db["change_proposals"].count_documents({"status": "pending", "change_type": "conflict"}),
    }
    last_runs = list(db["scraping_runs"].find(sort=[("started_at", -1)]).limit(1)) if hasattr(db["scraping_runs"].find(), "limit") else db["scraping_runs"].find(sort=[("started_at", -1)])[:1]
    stats["last_scraping_execution"] = _serialize(last_runs[0]) if last_runs else None
    cache_set("/dashboard/stats", {}, stats)
    return stats
@router.post("/scheduler/toggle", tags=["Scraping"], summary="Toggle the background auto-scrape scheduler")
def toggle_scheduler(payload: Dict[str, Any]):
    """Enable or disable the background auto-scrape scheduler."""
    enabled = bool(payload.get("enabled", True))
    scheduler = getattr(app.state, "scheduler", None)
    if scheduler is None:
        raise HTTPException(status_code=503, detail="Scheduler is not available on this instance.")
    if enabled:
        scheduler.start()
    else:
        scheduler.stop()
    return {"enabled": enabled, "message": "Scheduler enabled." if enabled else "Scheduler disabled."}
@router.get("/scheduler/status", tags=["Scraping"], summary="Get scheduler status")
def scheduler_status():
    """Return whether the background auto-scrape scheduler is running."""
    scheduler = getattr(app.state, "scheduler", None)
    return {"enabled": scheduler is not None and scheduler._thread is not None and scheduler._thread.is_alive()}
# Versioned API (documented) + legacy /api paths for backward compatibility.
app.include_router(router, prefix="/api/v1")
app.include_router(router, prefix="/api", include_in_schema=False)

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
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4
from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator
try:
    from .approval import (
        approve_proposal,
        bulk_approve_new_proposals,
        bulk_approve_pending_proposals,
        bulk_approve_pending_source_proposals,
        defer_proposal,
        reject_proposal,
    )
    from .comparator import compare_tict_record
    from .database import get_database, initialize_database, utc_now
    from .extractor import TARGET_COLLECTIONS, ChangeProposalRecord, slugify, validate_tict_record
    from .scraper import is_private_or_local_destination, scrape_source, test_selectors
except ImportError:  # pragma: no cover
    from approval import (
        approve_proposal,
        bulk_approve_new_proposals,
        bulk_approve_pending_proposals,
        bulk_approve_pending_source_proposals,
        defer_proposal,
        reject_proposal,
    )
    from comparator import compare_tict_record
    from database import get_database, initialize_database, utc_now
    from extractor import TARGET_COLLECTIONS, ChangeProposalRecord, slugify, validate_tict_record
    from scraper import is_private_or_local_destination, scrape_source, test_selectors
BASE_DIR = os.path.dirname(__file__)
STATIC_DIR = os.path.join(BASE_DIR, "static")
API_V1_PREFIX = "/api/v1"
OPENAPI_TAGS = [
    {"name": "Health", "description": "Service status and web UI entrypoint."},
    {"name": "Dashboard", "description": "Aggregate metrics for sources, scraping, and review queues."},
    {"name": "Sources", "description": "Manage approved scraping sources and run scrape/test/preview actions."},
    {"name": "Source Proposals", "description": "Review and approve/reject newly submitted source requests."},
    {"name": "Scraping Runs", "description": "Inspect scraping execution history and stored payloads."},
    {"name": "Change Proposals", "description": "Review, approve, reject, defer, and bulk-apply scraped content changes."},
    {"name": "Knowledge", "description": "Browse approved knowledge records and version history."},
]
@asynccontextmanager
async def lifespan(_app):
    """Initialize database resources on application startup."""
    initialize_database()
    yield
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
NATURAL_KEYS = {
    "categories": "category_id",
    "branches": "branch_id",
    "courses": "course_id",
    "coursesSections": "section_id",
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
class BulkApprovalRequest(BaseModel):
    """Request model for bulk approval actions requiring explicit confirmation."""
    confirmed: bool = Field(False, description="Must be true to execute the bulk operation.")
    proposal_ids: Optional[List[str]] = Field(
        None, description="Optional list of proposal IDs (required for bulk NEW content approval)."
    )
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
def _approve_source_proposal_doc(db, proposal: Dict[str, Any]) -> Dict[str, Any]:
    stored = dict(proposal.get("payload") or {})
    stored.setdefault("name", "Unnamed source")
    stored.setdefault("url", "")
    stored.setdefault("enabled", True)
    try:
        payload = SourcePayload.model_validate(stored).model_dump()
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"This source request is invalid and cannot be approved ({exc}). Reject it and add the source again.",
        ) from exc
    if db["sources"].find_one({"url": payload["url"]}):
        raise HTTPException(status_code=409, detail="A source with this URL is already approved.")
    source = {"_id": str(uuid4()), **payload, "last_scraped_at": None}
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
    return [_serialize(item) for item in get_database()["sources"].find()]
@router.post("/sources", tags=["Sources"], status_code=202, summary="Submit a source request")
def create_source(payload: SourcePayload):
    """Submit a new source for review. Creates a pending source proposal; approved sources appear only after approval."""
    db = get_database()
    data = payload.model_dump()
    if db["sources"].find_one({"url": payload.url}):
        raise HTTPException(status_code=409, detail="A source with this URL is already approved.")
    if db["source_proposals"].find_one({"payload.url": payload.url, "status": "pending"}):
        raise HTTPException(status_code=409, detail="A source proposal for this URL is already awaiting review.")
    proposal = {"_id": str(uuid4()), "payload": data, "status": "pending", "detected_at": utc_now()}
    db["source_proposals"].insert_one(proposal)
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
@router.get("/sources/{source_id}/latest-scrape", tags=["Sources", "Scraping Runs"], summary="Get latest stored scrape")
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
            return {
                "source_name": source["name"],
                "source_url": source["url"],
                "run": _serialize(run),
                "scraped": _serialize(scraped_payload),
            }
    raise HTTPException(status_code=404, detail="No extracted content has been saved for this source yet.")
@router.delete("/sources/{source_id}", tags=["Sources"], summary="Delete a source")
def delete_source(source_id: str):
    """Delete an approved source."""
    collection = get_database()["sources"]
    source = _find_by_id(collection, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    collection.delete_one({"_id": source["_id"]})
    return {"deleted": True, "id": source_id}
# ---------------------------------------------------------------------------
# Routes: Source proposals
# ---------------------------------------------------------------------------
@router.get("/source-proposals", tags=["Source Proposals"], summary="List source proposals")
def list_source_proposals(status: Optional[str] = Query(None, description="Filter by status (pending/approved/rejected).")):
    """List submitted source requests/proposals."""
    query = {"status": status} if status else {}
    proposals = get_database()["source_proposals"].find(query, sort=[("detected_at", -1)])
    return [_serialize(item) for item in proposals]
@router.post("/source-proposals/bulk-approve", tags=["Source Proposals"], summary="Approve all pending source requests")
def approve_all_source_proposals(payload: BulkApprovalRequest):
    """Approve all currently pending source requests."""
    if not payload.confirmed:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required for bulk approval.")
    db = get_database()
    pending = list(db["source_proposals"].find({"status": "pending"}))
    approved = []
    failed = []
    for proposal in pending:
        try:
            source = _approve_source_proposal_doc(db, proposal)
            approved.append(_serialize(source))
        except HTTPException as exc:
            failed.append({"id": str(proposal["_id"]), "error": str(exc.detail)})
        except Exception as exc:
            failed.append({"id": str(proposal.get("_id")), "error": str(exc)})
    return {"approved": approved, "failed": failed, "count": len(approved)}
@router.post("/source-proposals/{proposal_id}/approve", tags=["Source Proposals"], summary="Approve a source request")
def approve_source_proposal(proposal_id: str):
    """Approve a pending source request and create an approved source."""
    db = get_database()
    proposal = _find_by_id(db["source_proposals"], proposal_id)
    if not proposal:
        raise HTTPException(status_code=404, detail="Source proposal not found.")
    if proposal.get("status") != "pending":
        raise HTTPException(status_code=409, detail="Only pending source proposals can be approved.")
    source = _approve_source_proposal_doc(db, proposal)
    return {"approved": True, "source": _serialize(source)}
@router.post("/source-proposals/{proposal_id}/reject", tags=["Source Proposals"], summary="Reject a source request")
def reject_source_proposal(proposal_id: str):
    """Reject a pending source request."""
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
@router.post("/sources/{source_id}/scrape", tags=["Sources", "Scraping Runs", "Change Proposals"], summary="Scrape a source and create proposals")
def scrape_source_endpoint(source_id: str):
    """Run scraping for an approved source, store the run/payload, and generate pending content proposals."""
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
        if elapsed < 30:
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
        natural_key = next(key for key in ("section_id", "course_id", "branch_id", "category_id") if key in payload)
        target_collection = next(name for name, candidate_key in NATURAL_KEYS.items() if candidate_key == natural_key)
        run["target_collection"] = target_collection
        comparison = compare_tict_record(target_collection, payload, db[target_collection].find())
        proposal_record = ChangeProposalRecord(
            target_collection=target_collection,
            target_id=comparison["target_id"],
            change_type=comparison["change_type"],
            payload=payload,
            detected_at=utc_now(),
        ).model_dump()
        proposal = {"_id": str(uuid4()), **proposal_record}
        pending_duplicate = db["change_proposals"].find_one({
            "target_collection": target_collection,
            "change_type": proposal["change_type"],
            "status": "pending",
            "payload." + natural_key: payload[natural_key],
        })
        if not pending_duplicate:
            db["change_proposals"].insert_one(proposal)
        proposal_for_run = pending_duplicate or proposal
        run["proposal_id"] = str(proposal_for_run["_id"])
        sections = payload.pop("_extracted_sections", None)
        section_proposals = []
        if sections and target_collection == "courses":
            course_id = payload.get("course_id")
            for section in sections:
                section_payload = {
                    "section_id": slugify(section["title"]),
                    "course_id": course_id,
                    "title": section["title"],
                    "body": section["body"],
                    "order": section["order"],
                }
                try:
                    section_payload = validate_tict_record("coursesSections", section_payload)
                except ValueError:
                    continue
                sec_comparison = compare_tict_record("coursesSections", section_payload, db["coursesSections"].find())
                sec_proposal_record = ChangeProposalRecord(
                    target_collection="coursesSections",
                    target_id=sec_comparison["target_id"],
                    change_type=sec_comparison["change_type"],
                    payload=section_payload,
                    detected_at=utc_now(),
                ).model_dump()
                sec_proposal = {"_id": str(uuid4()), **sec_proposal_record}
                sec_pending = db["change_proposals"].find_one({
                    "target_collection": "coursesSections",
                    "change_type": sec_proposal["change_type"],
                    "status": "pending",
                    "payload.section_id": section_payload["section_id"],
                })
                if not sec_pending:
                    db["change_proposals"].insert_one(sec_proposal)
                section_proposals.append(sec_pending or sec_proposal)
        run.update(
            completed_at=utc_now(),
            status="completed",
            items_found=1 + len(section_proposals),
            items_processed=1 + len(section_proposals),
        )
        db["scraping_runs"].update_one({"_id": run["_id"]}, {"$set": run})
        db["sources"].update_one({"_id": source["_id"]}, {"$set": {"last_scraped_at": run["completed_at"]}})
        return {
            "scraped": _serialize(payload),
            "proposal": _serialize(proposal_for_run),
            "section_proposals": [_serialize(p) for p in section_proposals],
            "run": _serialize(run),
        }
    except ValueError as exc:
        run.update(completed_at=utc_now(), status="failed", errors=[str(exc)])
        db["scraping_runs"].update_one({"_id": run["_id"]}, {"$set": run})
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        run.update(completed_at=utc_now(), status="failed", errors=[str(exc)])
        db["scraping_runs"].update_one({"_id": run["_id"]}, {"$set": run})
        raise HTTPException(status_code=502, detail=f"Scraping failed: {exc}") from exc
@router.get("/scraping-runs", tags=["Scraping Runs"], summary="List scraping runs")
def list_scraping_runs():
    """List scraping run history (newest first)."""
    runs = get_database()["scraping_runs"].find(sort=[("started_at", -1)])
    return [_serialize(run) for run in runs]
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
    query: Dict[str, Any] = {}
    if status:
        query["status"] = status
    if change_type:
        query["change_type"] = change_type
    return [_serialize(item) for item in get_database()["change_proposals"].find(query)]
@router.get("/proposals/{proposal_id}", tags=["Change Proposals"], summary="Get a content change proposal")
def get_proposal(proposal_id: str):
    """Get proposal details including existing record comparison and source metadata."""
    proposal = _find_by_id(get_database()["change_proposals"], proposal_id)
    if not proposal:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    result = _serialize(proposal)
    result["existing_record"] = _find_knowledge_item(proposal.get("target_id")) if proposal.get("target_id") else None
    run = get_database()["scraping_runs"].find_one({"proposal_id": str(proposal["_id"])})
    if run:
        source = _find_by_id(get_database()["sources"], str(run.get("source_id", "")))
        if source:
            result["source_url"] = source.get("url")
            result["source_name"] = source.get("name")
    result["reason"] = {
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
@router.post("/proposals/{proposal_id}/approve", tags=["Change Proposals"], summary="Approve a content proposal")
def approve_proposal_endpoint(proposal_id: str):
    """Approve and apply a pending content proposal to the knowledge base."""
    try:
        return {"approved": True, "record": _serialize(approve_proposal(proposal_id))}
    except ValueError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
@router.post("/proposals/{proposal_id}/reject", tags=["Change Proposals"], summary="Reject a content proposal")
def reject_proposal_endpoint(proposal_id: str):
    """Reject a pending content proposal."""
    try:
        return {"rejected": True, "proposal": _serialize(reject_proposal(proposal_id))}
    except ValueError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
@router.post("/proposals/{proposal_id}/defer", tags=["Change Proposals"], summary="Defer a content proposal")
def defer_proposal_endpoint(proposal_id: str):
    """Mark a pending content proposal as deferred."""
    try:
        return {"deferred": True, "proposal": _serialize(defer_proposal(proposal_id))}
    except ValueError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
# ---------------------------------------------------------------------------
# Routes: Knowledge and dashboard
# ---------------------------------------------------------------------------
@router.get("/categories", tags=["Knowledge"], summary="List categories")
def list_categories():
    """List approved category records."""
    return [_serialize(item) for item in get_database()["categories"].find()]
@router.get("/branches", tags=["Knowledge"], summary="List branches")
def list_branches():
    """List approved branch records."""
    return [_serialize(item) for item in get_database()["branches"].find()]
@router.get("/knowledge", tags=["Knowledge"], summary="Search knowledge records")
def list_knowledge(
    search: Optional[str] = Query(None, description="Case-insensitive text search across records."),
    category_id: Optional[str] = Query(None, description="Filter by category_id."),
    branch_id: Optional[str] = Query(None, description="Filter by branch_id."),
    target_collection: Optional[str] = Query(None, description="Restrict results to one TICT collection."),
    page: int = Query(1, ge=1, description="1-based page number."),
    limit: Optional[int] = Query(None, ge=1, le=10000, description="Page size. Omit to return all matching records."),
):
    """Search and paginate approved knowledge records across TICT collections."""
    if target_collection and target_collection not in TARGET_COLLECTIONS:
        raise HTTPException(status_code=400, detail="Unsupported target_collection.")
    collections = [target_collection] if target_collection else list(TARGET_COLLECTIONS)
    records = []
    for collection_name in collections:
        for document in get_database()[collection_name].find():
            if category_id and document.get("category_id") != category_id:
                continue
            if branch_id and document.get("branch_id") != branch_id:
                continue
            if search and search.casefold() not in str(document).casefold():
                continue
            records.append(_record_with_id(document, collection_name))
    if limit is None:
        return records
    start = (page - 1) * limit
    return records[start : start + limit]
@router.get("/knowledge/{knowledge_id}", tags=["Knowledge"], summary="Get a knowledge record")
def get_knowledge_item(knowledge_id: str):
    """Get a single approved knowledge record by ID."""
    record = _find_knowledge_item(knowledge_id)
    if not record:
        raise HTTPException(status_code=404, detail="Knowledge item not found.")
    return record
@router.get("/knowledge/{knowledge_id}/versions", tags=["Knowledge"], summary="Get record version history")
def get_knowledge_versions(knowledge_id: str):
    """Return stored version snapshots for a knowledge record."""
    versions = get_database()["versions"].find({"document_id": knowledge_id}, sort=[("version_number", 1)])
    return [_serialize(version) for version in versions]
@router.get("/dashboard/stats", tags=["Dashboard"], summary="Get dashboard statistics")
def dashboard_stats():
    """Return aggregate counts for dashboard and review center summaries."""
    db = get_database()
    stats: Dict[str, Any] = {
        "collections": {name: db[name].count_documents({}) for name in ("categories", "branches", "courses", "coursesSections")},
        "total_sources": db["sources"].count_documents({}),
        "active_sources": db["sources"].count_documents({"enabled": True}),
        "pending_source_proposals": db["source_proposals"].count_documents({"status": "pending"}),
        "total_scraping_runs": db["scraping_runs"].count_documents({}),
        "pending_proposals": db["change_proposals"].count_documents({"status": "pending"}),
        "new_proposals": db["change_proposals"].count_documents({"status": "pending", "change_type": "new"}),
        "updated_proposals": db["change_proposals"].count_documents({"status": "pending", "change_type": "updated"}),
        "duplicate_proposals": db["change_proposals"].count_documents({"status": "pending", "change_type": "duplicate"}),
        "conflicts": db["change_proposals"].count_documents({"status": "pending", "change_type": "conflict"}),
    }
    last_runs = list(db["scraping_runs"].find(sort=[("started_at", -1)]).limit(1)) if hasattr(db["scraping_runs"].find(), "limit") else db["scraping_runs"].find(sort=[("started_at", -1)])[:1]
    stats["last_scraping_execution"] = _serialize(last_runs[0]) if last_runs else None
    return stats
# Versioned API (documented) + legacy /api paths for backward compatibility.
app.include_router(router, prefix="/api/v1")
app.include_router(router, prefix="/api", include_in_schema=False)

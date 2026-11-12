"""
Approval and proposal application logic.
Handles sanitization/validation of proposed payloads, safe application of
approved content changes (with version snapshots), and bulk approval helpers.
"""
from typing import Any, Dict, List
from uuid import uuid4
try:
    from .database import get_database, utc_now
    from .extractor import RECORD_MODELS, TARGET_COLLECTIONS, VersionRecord, validate_tict_record
except ImportError:  # pragma: no cover
    from database import get_database, utc_now
    from extractor import RECORD_MODELS, TARGET_COLLECTIONS, VersionRecord, validate_tict_record
# Natural identifier field per TICT collection.
NATURAL_KEYS = {
    "categories": "category_id",
    "branches": "branch_id",
    "courses": "course_id",
    "coursesSections": "section_id",
}
def _strip_internal_fields(payload: Dict[str, Any], target_collection: str) -> Dict[str, Any]:
    """Remove internal/scrape-only fields and keep only schema-allowed keys."""
    cleaned = dict(payload)
    for key in ["_raw_html", "_full_text", "_extracted_sections"]:
        cleaned.pop(key, None)
    allowed = set(RECORD_MODELS[target_collection].model_fields.keys())
    cleaned = {k: v for k, v in cleaned.items() if k in allowed}
    return cleaned
def _find_by_id(collection, document_id: str):
    """Find a document by string/ObjectId _id (best-effort)."""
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
def _save_snapshot(collection_name: str, document: Dict[str, Any], version_number: int) -> None:
    """Persist an immutable version snapshot for an approved knowledge record."""
    version = VersionRecord(
        collection_name=collection_name,
        document_id=str(document["_id"]),
        version_number=version_number,
        snapshot=document,
        approved_at=utc_now(),
    )
    get_database()["versions"].insert_one({"_id": str(uuid4()), **version.model_dump()})
def _ensure_category(db, category_id: str) -> str:
    """Ensure a category exists; auto-create a placeholder when missing."""
    category_id = (category_id or "").strip() or "uncategorized"
    if not db["categories"].find_one({"category_id": category_id}):
        title = "Uncategorized" if category_id == "uncategorized" else category_id.replace("-", " ").replace("_", " ").strip().title() or category_id
        record = {
            "_id": str(uuid4()),
            "category_id": category_id,
            "title": title,
            "description": "",
            "slug": category_id,
            "created_at": utc_now(),
        }
        try:
            validate_tict_record("categories", {k: v for k, v in record.items() if k != "_id"})
        except Exception:
            pass
        db["categories"].insert_one(record)
    return category_id
def _ensure_branch(db, branch_id: str) -> str:
    """Ensure a branch exists; auto-create a placeholder when missing."""
    branch_id = (branch_id or "").strip() or "general"
    if not db["branches"].find_one({"branch_id": branch_id}):
        name = "General" if branch_id == "general" else branch_id.replace("-", " ").replace("_", " ").strip().title() or branch_id
        record = {
            "_id": str(uuid4()),
            "branch_id": branch_id,
            "name": name,
            "description": "",
        }
        db["branches"].insert_one(record)
    return branch_id
def approve_proposal(proposal_id: str) -> Dict[str, Any]:
    """Validate and apply a single pending content proposal (new/updated).
    Creates version snapshots and marks the proposal approved on success.
    Raises ValueError for missing/invalid/not-applicable proposals.
    """
    db = get_database()
    proposals = db["change_proposals"]
    proposal = _find_by_id(proposals, proposal_id)
    if not proposal:
        raise ValueError("Proposal not found.")
    if proposal.get("status") != "pending":
        raise ValueError("Only pending proposals can be approved.")
    target_collection = proposal.get("target_collection")
    if target_collection not in TARGET_COLLECTIONS:
        raise ValueError("Proposal targets an unsupported TICT collection.")
    change_type = proposal.get("change_type")
    if change_type not in {"new", "updated"}:
        raise ValueError("Duplicate and conflict proposals cannot be applied automatically; reject or defer them.")
    payload = validate_tict_record(target_collection, _strip_internal_fields(dict(proposal.get("payload", {})), target_collection))
    target = db[target_collection]
    if target_collection == "courses":
        payload["category_id"] = _ensure_category(db, payload.get("category_id"))
        payload["branch_id"] = _ensure_branch(db, payload.get("branch_id"))
        payload = validate_tict_record(target_collection, payload)
    elif target_collection == "coursesSections":
        course_id = (payload.get("course_id") or "").strip()
        if not course_id:
            raise ValueError("Missing course_id for course section proposal.")
        if not db["courses"].find_one({"course_id": course_id}):
            title = course_id.replace("-", " ").replace("_", " ").strip().title() or course_id
            cat_id = _ensure_category(db, "")
            branch_id = _ensure_branch(db, "")
            stub = validate_tict_record("courses", {
                "course_id": course_id,
                "title": title,
                "category_id": cat_id,
                "branch_id": branch_id,
                "summary": "Auto-created placeholder course for approved section content.",
                "content_hash": "",
            })
            db["courses"].insert_one({"_id": str(uuid4()), **stub})
            _save_snapshot("courses", db["courses"].find_one({"course_id": course_id}), 1)
    if change_type == "new":
        if target.find_one({NATURAL_KEYS[target_collection]: payload[NATURAL_KEYS[target_collection]]}):
            raise ValueError("A TICT record with this identifier already exists; rescrape to compare it.")
        document = {"_id": str(uuid4()), **payload}
        target.insert_one(document)
        _save_snapshot(target_collection, document, 1)
    else:
        target_id = proposal.get("target_id")
        existing = _find_by_id(target, target_id) if target_id else None
        if not existing:
            raise ValueError("The record to update no longer exists.")
        if existing.get(NATURAL_KEYS[target_collection]) != payload.get(NATURAL_KEYS[target_collection]):
            raise ValueError("An update proposal cannot change the record's TICT identifier.")
        if target_collection == "categories":
            payload["created_at"] = existing.get("created_at", payload["created_at"])
        document = {"_id": existing["_id"], **payload}
        existing_versions = db["versions"].count_documents(
            {"collection_name": target_collection, "document_id": str(existing["_id"])}
        )
        version_number = existing_versions + 1
        if existing_versions == 0:
            _save_snapshot(target_collection, existing, 1)
            version_number = 2
        target.update_one({"_id": existing["_id"]}, {"$set": payload})
        _save_snapshot(target_collection, document, version_number)
    proposals.update_one(
        {"_id": proposal["_id"]},
        {"$set": {"status": "approved", "reviewed_at": utc_now()}},
    )
    return document
def reject_proposal(proposal_id: str) -> Dict[str, Any]:
    """Mark a pending content proposal as rejected."""
    proposals = get_database()["change_proposals"]
    proposal = _find_by_id(proposals, proposal_id)
    if not proposal:
        raise ValueError("Proposal not found.")
    if proposal.get("status") != "pending":
        raise ValueError("Only pending proposals can be rejected.")
    update = {"status": "rejected", "reviewed_at": utc_now()}
    proposals.update_one({"_id": proposal["_id"]}, {"$set": update})
    return {**proposal, **update}
def defer_proposal(proposal_id: str) -> Dict[str, Any]:
    """Mark a pending content proposal as deferred."""
    proposals = get_database()["change_proposals"]
    proposal = _find_by_id(proposals, proposal_id)
    if not proposal:
        raise ValueError("Proposal not found.")
    if proposal.get("status") != "pending":
        raise ValueError("Only pending proposals can be deferred.")
    update = {"status": "deferred", "reviewed_at": utc_now()}
    proposals.update_one({"_id": proposal["_id"]}, {"$set": update})
    return {**proposal, **update}
def bulk_approve_new_proposals(proposal_ids: List[str], confirmed: bool) -> List[Dict[str, Any]]:
    """Approve a specific list of pending NEW proposals (confirmation required)."""
    if not confirmed:
        raise ValueError("Explicit confirmation is required for bulk approval.")
    proposals = get_database()["change_proposals"]
    pending = []
    for proposal_id in proposal_ids:
        proposal = _find_by_id(proposals, proposal_id)
        if not proposal or proposal.get("status") != "pending" or proposal.get("change_type") != "new":
            raise ValueError("Bulk approval accepts pending NEW proposals only.")
        pending.append(proposal)
    return [approve_proposal(str(proposal["_id"])) for proposal in pending]
def bulk_approve_pending_proposals(confirmed: bool) -> Dict[str, Any]:
    """Approve all pending content proposals that can be applied automatically (new/updated)."""
    if not confirmed:
        raise ValueError("Explicit confirmation is required for bulk approval.")
    db = get_database()
    pending = [
        proposal for proposal in db["change_proposals"].find({"status": "pending"})
        if proposal.get("change_type") in {"new", "updated"}
    ]
    approved: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    for proposal in pending:
        proposal_id = str(proposal.get("_id"))
        try:
            approved.append(approve_proposal(proposal_id))
        except ValueError as exc:
            # Leave proposals that cannot be applied in current state pending, but report why.
            failed.append({"id": proposal_id, "change_type": proposal.get("change_type"), "error": str(exc)})
        except Exception as exc:
            failed.append({"id": proposal_id, "change_type": proposal.get("change_type"), "error": str(exc)})
    return {"approved": approved, "failed": failed, "count": len(approved)}
def bulk_approve_pending_source_proposals(confirmed: bool) -> Dict[str, Any]:
    """Approve all pending source requests."""
    if not confirmed:
        raise ValueError("Explicit confirmation is required for bulk approval.")
    db = get_database()
    proposals = db["source_proposals"]
    pending = list(proposals.find({"status": "pending"}))
    approved_sources = []
    failed = []
    for proposal in pending:
        try:
            # Inline logic mirroring endpoint behavior
            stored = dict(proposal.get("payload") or {})
            stored.setdefault("name", "Unnamed source")
            stored.setdefault("url", "")
            stored.setdefault("enabled", True)
            if not stored.get("url"):
                failed.append({"id": str(proposal.get("_id")), "error": "Missing URL"})
                continue
            if db["sources"].find_one({"url": stored["url"]}):
                proposals.update_one({"_id": proposal["_id"]}, {"$set": {"status": "rejected", "reviewed_at": utc_now(), "error": "Source URL already approved"}})
                failed.append({"id": str(proposal.get("_id")), "error": "Source URL already approved"})
                continue
            source = {"_id": str(uuid4()), **stored, "last_scraped_at": None}
            db["sources"].insert_one(source)
            proposals.update_one({"_id": proposal["_id"]}, {"$set": {"status": "approved", "reviewed_at": utc_now(), "approved_source_id": source["_id"]}})
            approved_sources.append(source)
        except Exception as exc:
            failed.append({"id": str(proposal.get("_id")), "error": str(exc)})
    return {"approved": approved_sources, "failed": failed}

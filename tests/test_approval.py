"Tests for knowledge proposal approval and versioning."""
import pytest
from backend.review.approval import approve_proposal, bulk_approve_new_proposals

def test_unapproved_proposal_never_enters_knowledge(test_db):
    db, _client = test_db
    db["categories"].insert_one({"category_id": "privacy", "title": "Privacy", "description": "", "slug": "privacy"})
    db["branches"].insert_one({"branch_id": "governance", "name": "Governance", "description": ""})
    db["change_proposals"].insert_one({"_id": "proposal-pending", "target_collection": "courses", "target_id": None, "change_type": "new", "payload": {"course_id": "pending-course", "title": "Pending course", "category_id": "privacy", "branch_id": "governance", "summary": "Not yet approved", "content_hash": "abc"}, "status": "pending"})
    assert db["courses"].count_documents({}) == 0
    approved = approve_proposal("proposal-pending")
    assert approved["course_id"] == "pending-course"
    assert db["courses"].count_documents({}) == 1
    assert db["versions"].count_documents({"collection_name": "courses"}) == 1

def test_updated_record_is_snapshotted_only_after_approval(test_db):
    db, _client = test_db
    db["categories"].insert_one({"category_id": "privacy", "title": "Privacy", "description": "", "slug": "privacy"})
    db["branches"].insert_one({"branch_id": "policy", "name": "Policy", "description": ""})
    old_record = {"_id": "course-record", "course_id": "course-one", "title": "Course One", "category_id": "privacy", "branch_id": "policy", "summary": "Old summary", "content_hash": "old-hash"}
    db["courses"].insert_one(old_record)
    db["change_proposals"].insert_one({"_id": "proposal-update", "target_collection": "courses", "target_id": "course-record", "change_type": "updated", "payload": {key: value for key, value in {**old_record, "summary": "New summary", "content_hash": "new-hash"}.items() if key != "_id"}, "status": "pending"})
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
    db["change_proposals"].insert_one({"_id": "proposal-conflict", "target_collection": "courses", "target_id": "existing", "change_type": "conflict", "payload": {"course_id": "different", "title": "Similar course", "category_id": "privacy", "branch_id": "policy", "summary": "Do not apply", "content_hash": "hash"}, "status": "pending"})
    with pytest.raises(ValueError, match="cannot be applied"):
        approve_proposal("proposal-conflict")
    assert db["courses"].count_documents({}) == 0

def test_bulk_approval_requires_confirmation_and_new_only(test_db):
    db, _client = test_db
    db["change_proposals"].insert_one({"_id": "proposal-bulk", "target_collection": "branches", "target_id": None, "change_type": "new", "payload": {"branch_id": "climate", "name": "Climate", "description": "Climate domain"}, "status": "pending"})
    with pytest.raises(ValueError, match="confirmation"):
        bulk_approve_new_proposals(["proposal-bulk"], confirmed=False)
    assert db["branches"].count_documents({}) == 0
    bulk_approve_new_proposals(["proposal-bulk"], confirmed=True)
    assert db["branches"].count_documents({"branch_id": "climate"}) == 1

"Focused tests for extraction, schema validation, and record comparison."""
import os
import pytest
from backend.review.comparator import compare_tict_record
from backend.scraping.extractor import extract_tict_payload, validate_tict_record

def test_extract_course_schema_from_sample_html():
    sample_path = os.path.join(os.path.dirname(__file__), "..", "sample_data", "sample_article.html")
    with open(sample_path, encoding="utf-8") as sample:
        html = sample.read()
    result = extract_tict_payload(html, "courses", {"title": "h1", "body": "article"}, {"category_id": "privacy", "branch_id": "environment"})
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
    payload = extract_tict_payload("<html></html>", "coursesSections", {}, {"course_id": "course-1", "url": "https://example.com/courses/course-1/sections/intro"})
    assert payload["course_id"] == "course-1"
    assert payload["title"]

def test_extracts_category_branch_and_course_section_schemas():
    html = "<html><body><h1>Privacy</h1><article>Learning material</article></body></html>"
    category = extract_tict_payload(html, "categories", {"title": "h1", "description": "article"})
    branch = extract_tict_payload(html, "branches", {"name": "h1", "description": "article"})
    section = extract_tict_payload(html, "coursesSections", {"title": "h1", "body": "article"}, {"course_id": "privacy-course", "order": 2})
    assert set(category) >= {"category_id", "title", "description", "slug", "created_at"}
    assert category.get("_full_text")
    assert set(branch) >= {"branch_id", "name", "description"}
    assert branch.get("_full_text")
    assert set(section) >= {"section_id", "course_id", "title", "body", "order"}
    assert section["section_id"] == "privacy"
    assert section["course_id"] == "privacy-course"
    assert section["title"] == "Privacy"
    assert section["body"] == "Learning material"
    assert section["order"] == 2
    assert section.get("_full_text")

def test_target_models_reject_fields_outside_schema():
    with pytest.raises(ValueError, match="Invalid courses record"):
        validate_tict_record("courses", {"course_id": "course-1", "title": "Course", "category_id": "privacy", "branch_id": "ethics", "summary": "Summary", "content_hash": "hash", "source_url": "https://example.com"})

def test_compare_new_updated_duplicate_and_conflict():
    original = {"course_id": "course-one", "title": "Course One", "category_id": "privacy", "branch_id": "policy", "summary": "An introduction to privacy", "content_hash": "hash-1"}
    assert compare_tict_record("courses", original, [])["change_type"] == "new"
    assert compare_tict_record("courses", original, [dict(original, _id="db-1")])["change_type"] == "duplicate"
    changed = {**original, "summary": "A revised introduction", "content_hash": "hash-2"}
    assert compare_tict_record("courses", changed, [dict(original, _id="db-1")])["change_type"] == "updated"
    conflict = {**original, "course_id": "course-two"}
    assert compare_tict_record("courses", conflict, [dict(original, _id="db-1")])["change_type"] == "conflict"

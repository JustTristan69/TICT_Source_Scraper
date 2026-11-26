"""
Comparison logic for determining how a scraped TICT record relates to existing data.

Produces change descriptors with `change_type` of: new, updated, duplicate, or conflict.
"""

from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, Optional

try:
    from ..scraping.extractor import content_hash_for_record
except ImportError:  # pragma: no cover
    from scraping.extractor import content_hash_for_record


# Natural identifier field per TICT collection.
NATURAL_KEYS = {
    "categories": "category_id",
    "branches": "branch_id",
    "courses": "course_id",
    "coursesSections": "section_id",
    "sources": "source_id",
}
# Display/title field per collection used for similarity checks.
DISPLAY_FIELDS = {
    "categories": ("title",),
    "branches": ("name",),
    "courses": ("title",),
    "coursesSections": ("title",),
    "sources": ("title",),
}


def _comparable(record: Dict[str, Any]) -> Dict[str, Any]:
    """Return a record view excluding technical/volatile fields for hashing."""
    return {
        key: value
        for key, value in record.items()
        if key not in {"_id", "created_at", "content_hash", "_raw_html", "_full_text", "_extracted_sections"}
    }


def _similarity(left: Optional[str], right: Optional[str]) -> float:
    """Compute a normalized 0..1 similarity ratio between two display strings."""
    return SequenceMatcher(None, (left or "").casefold(), (right or "").casefold()).ratio()


def compare_tict_record(
    target_collection: str,
    payload: Dict[str, Any],
    existing_items: Iterable[Dict[str, Any]],
) -> Dict[str, Any]:
    """Compare a candidate record against existing items in the same collection.

    Returns a proposal descriptor with change_type (new/updated/duplicate/conflict),
    optional target_id, a human-readable reason, and a similarity score.
    """
    natural_key = NATURAL_KEYS[target_collection]
    same_id = None
    similar_item = None
    similar_score = 0.0
    display_field = DISPLAY_FIELDS[target_collection][0]

    for item in existing_items:
        same_natural_id = item.get(natural_key) == payload.get(natural_key)
        # The source registry and the scraped-source knowledge records share the
        # `sources` collection. A scrape's source_id is the registry document _id,
        # so recognize that registry entry as the same record even if it predates
        # the source_id field being added to its document.
        same_source_document = (
            target_collection == "sources"
            and payload.get(natural_key) is not None
            and str(item.get("_id")) == str(payload.get(natural_key))
        )
        if same_natural_id or same_source_document:
            same_id = item
            break
        score = _similarity(item.get(display_field), payload.get(display_field))
        if score > similar_score:
            similar_item, similar_score = item, score

    if same_id:
        old_comparable = _comparable(same_id)
        new_comparable = _comparable(payload)
        if target_collection == "sources":
            # `sources` also holds scraper configuration. Compare only schema
            # fields from extracted knowledge (e.g. ignore URL/raw scrape fields),
            # mapping registry identity/name and schema defaults for comparison.
            knowledge_fields = {"source_id", "title", "category_id", "branch_id", "summary"}
            new_comparable = {key: value for key, value in new_comparable.items() if key in knowledge_fields}
            source_defaults = {
             
                "source_id": str(same_id.get("_id")),
                "title": same_id.get("name"),
                "category_id": "",
                "branch_id": "general",
                "summary": "",
            }
            old_comparable = {
                key: same_id.get(key, source_defaults.get(key))
                for key in new_comparable
            }
        old_hash = content_hash_for_record(old_comparable)
        new_hash = content_hash_for_record(new_comparable)
        identical = old_hash == new_hash
        return {
            "change_type": "duplicate" if identical else "updated",
            "target_id": str(same_id.get("_id")),
            "reason": (
                "The TICT record has the same identifier and unchanged fields."
                if identical
                else f"The {natural_key} already exists, but one or more schema fields differ."
            ),
            "similarity_score": 1.0,
        }

    # Only flag a conflict when another record is nearly identical by name but has
    # a different identifier. A moderate/partial title overlap is common for
    # related pages (e.g. OWASP LLM Top 10 entries) and should be treated as new.
    if similar_item and similar_score >= 0.97:
        return {
            "change_type": "conflict",
            "target_id": str(similar_item.get("_id")),
            "reason": f"A record with a very similar {display_field} exists under a different {natural_key}.",
            "similarity_score": round(similar_score, 3),
        }

    return {
        "change_type": "new",
        "target_id": None,
        "reason": f"No {target_collection} record has the same {natural_key}.",
        "similarity_score": round(similar_score, 3) if similar_item else 0.0,
    }


def compare_with_existing(scraped_record: Dict[str, Any], existing_items: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Compatibility wrapper for callers using course-shaped records."""
    return compare_tict_record("courses", scraped_record, existing_items)

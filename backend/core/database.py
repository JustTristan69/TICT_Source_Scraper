"""
Database layer for the TICT Knowledge Database.

Responsibilities:
- Load environment configuration (.env) for MongoDB connection settings.
- Provide a cached MongoDB database handle and initialize collections/indexes.
- Supply a lightweight in-memory database test double used by the test suite.
"""

import hashlib
import os
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional
from uuid import uuid4

from pymongo import MongoClient

KEY_PREFIX = "tict_live_"


#: All MongoDB collections used by the application.
COLLECTIONS = (
    "sources",
    "source_proposals",
    "categories",
    "branches",
    "courses",
    "coursesSections",
    "questions",
    "change_proposals",
    "versions",
    "scraping_runs",
    "apiKeys",
)


def utc_now() -> datetime:
    """Return the current UTC timestamp as an aware datetime."""
    return datetime.now(timezone.utc)


def _load_env_file() -> None:
    """Load key/value pairs from the repository .env file into os.environ.

    Existing environment variables are not overridden.
    """
    root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    env_path = os.path.join(root, ".env")
    if not os.path.isfile(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()

# Cached MongoDB client/database handles (lazily initialized).
_client: Optional[MongoClient] = None
_database: Any = None


def get_database():
    """Return the active database handle.

    Connects to MongoDB on first use using MONGODB_URI/MONGODB_DATABASE.
    Raises ConnectionError with an actionable message when unavailable.
    """
    global _client, _database
    if _database is not None:
        return _database
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    database_name = os.getenv("MONGODB_DATABASE", "tict_poc")
    try:
        _client = MongoClient(uri, serverSelectionTimeoutMS=3000, connectTimeoutMS=3000)
        _client.admin.command("ping")
        _database = _client[database_name]
    except Exception as exc:
        _client = None
        raise ConnectionError(
            f"Could not connect to MongoDB at {uri!r}. Start MongoDB and verify MONGODB_URI."
        ) from exc
    return _database


def initialize_database() -> None:
    """Ensure required collections, schema compatibility, and indexes exist.

    Safe to call repeatedly (idempotent index creation; tolerant schema update).
    """
    try:
        from ..auth.api_keys import validate_encryption_configuration
    except ImportError:  # pragma: no cover - direct-module startup
        from auth.api_keys import validate_encryption_configuration
    validate_encryption_configuration()
    db = get_database()
    # Sources added with only a name and URL rely on automatic record-type
    # detection, so target_collection may be null. Older databases were
    # created with a stricter schema validator; relax it if present.
    try:
        db.command({
            "collMod": "sources",
            "validator": {
                "$jsonSchema": {
                    "bsonType": "object",
                    "title": "sources",
                    "required": ["name", "url", "enabled"],
                    "properties": {
                        "_id": {"bsonType": ["string", "objectId"]},
                        "name": {"bsonType": "string"},
                        "url": {"bsonType": "string"},
                        "enabled": {"bsonType": "bool"},
                        "target_collection": {
                            "enum": ["categories", "branches", "courses", "coursesSections", None],
                        },
                    },
                },
            },
            "validationLevel": "moderate",
        })
    except Exception:
        # Collection may not exist yet (created lazily) or Mongo lacks collMod
        # support in this deployment; the schema stays as-is then.
        pass
    indexes = {
        "sources": [("url", 1)],
        "source_proposals": [("status", 1), ("detected_at", -1)],
        "categories": [],
        "branches": [],
        "courses": [("category_id", 1), ("branch_id", 1), ("content_hash", 1)],
        "coursesSections": [("course_id", 1)],
        "change_proposals": [("status", 1), ("target_collection", 1), ("target_id", 1)],
        "versions": [("collection_name", 1), ("document_id", 1), ("version_number", 1)],
        "scraping_runs": [("source_id", 1), ("started_at", -1)],
    }
    for collection_name in COLLECTIONS:
        db[collection_name]
    for collection_name, keys in indexes.items():
        for key in keys:
            db[collection_name].create_index([key])
    # Migrate the non-unique key_hash_1 index created by earlier builds,
    # retaining all API key records while enforcing uniqueness going forward.
    existing_indexes = db["apiKeys"].index_information()
    existing_hash_index = existing_indexes.get("key_hash_1")
    if existing_hash_index and existing_hash_index.get("unique") is not True:
        db["apiKeys"].drop_index("key_hash_1")
    db["apiKeys"].create_index([("key_hash", 1)], unique=True, name="api_key_hash_unique")
    try:
        db["sources"].create_index([("url", 1)], unique=True, sparse=True)
    except Exception:
        pass
    for collection_name, field in (
        ("categories", "category_id"),
        ("branches", "branch_id"),
        ("courses", "course_id"),
        ("coursesSections", "section_id"),
    ):
        db[collection_name].create_index(
            field,
            unique=True,
            sparse=True,
            name=f"{field}_unique",
        )
    # Seed an API key from the API_KEY environment variable into the apiKeys
    # collection so it can be used immediately with Authorization: Bearer <key>.
    # If a record with the same key hash already exists, nothing is inserted.
    _seed_api_key_from_env(db)


def _seed_api_key_from_env(db: Any) -> None:
    """Insert the API_KEY from the environment into apiKeys if not already present."""
    try:
        from ..auth.api_keys import encrypt_api_key, hash_api_key, is_supported_api_key
    except ImportError:  # pragma: no cover - direct-module startup
        from auth.api_keys import encrypt_api_key, hash_api_key, is_supported_api_key
    raw_key = os.getenv("API_KEY", "").strip()
    if not is_supported_api_key(raw_key):
        return
    digest = hash_api_key(raw_key)
    existing = db["apiKeys"].find_one({"key_hash": digest})
    if existing:
        if "encrypted_key" not in existing:
            db["apiKeys"].update_one(
                {"_id": existing["_id"]},
                {"$set": {"encrypted_key": encrypt_api_key(raw_key)}},
            )
        return
    db["apiKeys"].insert_one({
        "name": "env",
        "key_hash": digest,
        "encrypted_key": encrypt_api_key(raw_key),
        "active": True,
        "created_at": datetime.now(timezone.utc),
        "source": "env",
    })


class MemoryCollection:
    """In-memory collection test double with a MongoDB-like subset API.

    Supports insert/find/update/delete/count operations used by the app/tests.
    """

    def __init__(self):
        self.items: List[Dict[str, Any]] = []

    def _value(self, item: Dict[str, Any], key: str):
        """Resolve a (possibly dotted) key from a document."""
        value: Any = item
        for segment in key.split("."):
            if not isinstance(value, dict):
                return None
            value = value.get(segment)
        return value

    def _matches(self, item: Dict[str, Any], query: Optional[Dict[str, Any]]) -> bool:
        """Evaluate a minimal Mongo-style query ($or, $in, $ne and equality)."""
        if not query:
            return True
        for key, expected in query.items():
            if isinstance(expected, dict) and "$exists" in expected:
                exists = self._value(item, key) is not None
                if exists != expected["$exists"]:
                    return False
            elif key == "$or":
                if not any(self._matches(item, part) for part in expected):
                    return False
            elif isinstance(expected, dict) and "$in" in expected:
                if self._value(item, key) not in expected["$in"]:
                    return False
            elif isinstance(expected, dict) and "$ne" in expected:
                if self._value(item, key) == expected["$ne"]:
                    return False
            elif self._value(item, key) != expected:
                return False
        return True

    def insert_one(self, document: Dict[str, Any]):
        """Insert a document and return an object with inserted_id."""
        saved = dict(document)
        saved.setdefault("_id", str(uuid4()))
        self.items.append(saved)
        return type("InsertResult", (), {"inserted_id": saved["_id"]})()

    def find(self, query=None, sort=None):
        """Return documents matching query, optionally sorted."""
        result = [dict(item) for item in self.items if self._matches(item, query)]
        if sort:
            for key, direction in reversed(sort):
                result.sort(key=lambda item: self._value(item, key) or "", reverse=direction < 0)
        return result

    def find_one(self, query=None):
        """Return the first matching document or None."""
        return next((dict(item) for item in self.items if self._matches(item, query)), None)

    def update_one(self, query, update, upsert=False):
        """Apply $set/update fields to the first matching document."""
        for item in self.items:
            if self._matches(item, query):
                item.update(update.get("$set", update))
                for key in update.get("$unset", {}):
                    item.pop(key, None)
                return type("UpdateResult", (), {"matched_count": 1, "modified_count": 1})()
        if upsert:
            new_doc = dict(query)
            new_doc.update(update.get("$set", update))
            self.items.append(new_doc)
            return type("UpdateResult", (), {"matched_count": 0, "modified_count": 1})()
        return type("UpdateResult", (), {"matched_count": 0, "modified_count": 0})()

    def delete_one(self, query):
        """Delete the first matching document."""
        for index, item in enumerate(self.items):
            if self._matches(item, query):
                del self.items[index]
                return type("DeleteResult", (), {"deleted_count": 1})()
        return type("DeleteResult", (), {"deleted_count": 0})()

    def delete_many(self, query=None):
        """Delete all matching documents and return a result with deleted_count."""
        before = len(self.items)
        self.items = [item for item in self.items if not self._matches(item, query)]
        return type("DeleteResult", (), {"deleted_count": before - len(self.items)})()

    def count_documents(self, query=None):
        """Return the number of documents matching query."""
        return len(self.find(query))

    def create_index(self, *args, **kwargs):
        """No-op for index creation in the in-memory double."""
        return None

    def index_information(self):
        """Return empty index metadata for the in-memory test double."""
        return {}

    def drop_index(self, _name):
        """No-op index removal for the in-memory test double."""
        return None


class MemoryDatabase:
    """In-memory database test double exposing collection access by name."""

    def __init__(self):
        self.collections: Dict[str, MemoryCollection] = {}

    def __getitem__(self, name):
        if name not in self.collections:
            self.collections[name] = MemoryCollection()
        return self.collections[name]


def use_test_database(database: Any) -> None:
    """Override the active database handle (used by tests)."""
    global _database
    _database = database

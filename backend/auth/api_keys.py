# Secure API-key generation, hashing, verification, and administrative CLI.
import argparse
from datetime import datetime, timezone
import hashlib
import secrets
from typing import Any
try:
    from ..core.database import get_database
except ImportError:  # pragma: no cover - direct module execution
    from core.database import get_database
KEY_PREFIX = "tict_live_"


def generate_api_key() -> str:
    # Return a high-entropy API key; callers must display it only once.
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_api_key(key: str) -> str:
    # Hash a high-entropy API key for storage (raw keys are never persisted).
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def verify_api_key(db: Any, key: str) -> bool:
    # Return whether a presented raw key matches an active, non-expired record.
    if not key or not key.startswith(KEY_PREFIX):
        return False
    digest = hash_api_key(key)
    record = db["apiKeys"].find_one({"key_hash": digest})
    if not record or not record.get("active", True):
        return False
    expires_at = record.get("expires_at")
    if expires_at is not None:
        if not isinstance(expires_at, datetime):
            return False
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            return False
    stored_hash = str(record.get("key_hash") or "")
    return secrets.compare_digest(digest, stored_hash)


def create_api_key(db: Any, name: str) -> str:
    # Create a key and persist only its hash and non-secret metadata.
    normalized_name = name.strip()
    if not normalized_name:
        raise ValueError("A non-empty key name is required.")
    raw_key = generate_api_key()
    db["apiKeys"].insert_one({
        "name": normalized_name,
        "key_hash": hash_api_key(raw_key),
        "key_prefix": raw_key[:16],
        "active": True,
        "created_at": datetime.now(timezone.utc),
    })
    return raw_key

def _main() -> None:
    parser = argparse.ArgumentParser(description="Manage API credentials stored in MongoDB.")
    commands = parser.add_subparsers(dest="command", required=True)
    create_parser = commands.add_parser("create", help="Create an API key (shown only once).")
    create_parser.add_argument("--name", required=True, help="Human-readable key label.")
    list_parser = commands.add_parser("list", help="List key metadata without revealing keys.")
    list_parser.set_defaults(command="list")
    revoke_parser = commands.add_parser("revoke", help="Revoke an API key by MongoDB document ID.")
    revoke_parser.add_argument("key_id", help="The API key record's MongoDB _id.")
    args = parser.parse_args()

    db = get_database()
    if args.command == "create":
        print("Copy this API key now; it cannot be retrieved later:")
        print(create_api_key(db, args.name))
    elif args.command == "list":
        for item in db["apiKeys"].find():
            created = item.get("created_at", "unknown")
            print(f"{item.get('_id')}  {item.get('name')}  {item.get('key_prefix')}…  active={item.get('active', True)}  created={created}")
    elif args.command == "revoke":
        result = db["apiKeys"].update_one(
            {"_id": args.key_id, "active": True},
            {"$set": {"active": False, "revoked_at": datetime.now(timezone.utc)}},
        )
        if not result.modified_count:
            parser.error("No active API key found with that ID.")
        print("API key revoked.")

if __name__ == "__main__":
    _main()

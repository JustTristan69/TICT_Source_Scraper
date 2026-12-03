# Secure API-key generation, hashing, verification, and administrative CLI.
import argparse
import hashlib
import os
import re
import secrets
from datetime import datetime, timezone
from typing import Any
from cryptography.fernet import Fernet, InvalidToken
try:
    from ..core.database import get_database
except ImportError:  # pragma: no cover - direct module execution
    from core.database import get_database
LEGACY_KEY_PREFIX = "tict_live_"
NEW_KEY_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def generate_api_key() -> str:
    # A 256-bit cryptographically secure random token, encoded as 64 hex characters.
    return secrets.token_hex(32)


def is_supported_api_key(key: str) -> bool:
    # Accept new prefix-free keys and existing prefixed keys during migration.
    if not isinstance(key, str):
        return False
    if NEW_KEY_PATTERN.fullmatch(key):
        return True
    legacy_secret = key.removeprefix(LEGACY_KEY_PREFIX) if key.startswith(LEGACY_KEY_PREFIX) else ""
    return len(legacy_secret) >= 43 and re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", legacy_secret) is not None


def hash_api_key(key: str) -> str:
    # Hash a high-entropy API key for indexed lookups and constant-time verification.
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _fernet(secret: str | None = None) -> Fernet:
    configured_secret = secret or os.getenv("API_KEY_ENCRYPTION_KEY", "").strip()
    if not configured_secret:
        raise ValueError(
            "API_KEY_ENCRYPTION_KEY is required to encrypt or reveal API keys. "
            "Generate one with Fernet.generate_key() and store it in the environment."
        )
    try:
        return Fernet(configured_secret.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise ValueError("API_KEY_ENCRYPTION_KEY must be a valid Fernet key.") from exc

def validate_encryption_configuration() -> None:
    # Fail fast rather than silently storing any key without recoverable encryption.
    _fernet()

def encrypt_api_key(key: str) -> str:
    # Authenticated encryption enables explicit reveal while protecting database dumps.
    return _fernet().encrypt(key.encode("utf-8")).decode("ascii")


def decrypt_api_key(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeEncodeError, UnicodeDecodeError) as exc:
        raise ValueError("API key could not be decrypted; check the encryption key configuration.") from exc

def verify_api_key(db: Any, key: str) -> bool:
    # Return whether a presented raw key matches an active, non-expired record.
    if not is_supported_api_key(key):
        return False
    record = lookup_api_key(db, key)
    return record is not None


def lookup_api_key(db: Any, key: str) -> dict | None:
    # Return the API key record for a presented raw key, or None if not found,
    # inactive, or expired. The caller can read the record's name for traceability.
    if not is_supported_api_key(key):
        return None
    digest = hash_api_key(key)
    record = db["apiKeys"].find_one({"key_hash": digest})
    if not record or not record.get("active", True):
        return None
    expires_at = record.get("expires_at")
    if expires_at is not None:
        if not isinstance(expires_at, datetime):
            return None
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            return None
    return record


def create_api_key(db: Any, name: str) -> str:
    # Create a key and persist only its hash and non-secret metadata.
    normalized_name = name.strip()
    if not normalized_name:
        raise ValueError("A non-empty key name is required.")
    raw_key = generate_api_key()
    ciphertext = encrypt_api_key(raw_key)
    db["apiKeys"].insert_one({
        "name": normalized_name,
        "key_hash": hash_api_key(raw_key),
        "encrypted_key": ciphertext,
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
    disable_parser = commands.add_parser("disable", help="Disable an API key by MongoDB document ID.")
    disable_parser.add_argument("key_id", help="The API key record's MongoDB document ID.")
    enable_parser = commands.add_parser("enable", help="Enable an API key by MongoDB document ID.")
    enable_parser.add_argument("key_id", help="The API key record's MongoDB document ID.")
    delete_parser = commands.add_parser("delete", help="Delete an API key by MongoDB document ID.")
    delete_parser.add_argument("key_id", help="The API key record's MongoDB document ID.")
    args = parser.parse_args()

    db = get_database()
    if args.command == "create":
        print("Copy this API key now; it cannot be retrieved later:")
        print(create_api_key(db, args.name))
    elif args.command == "list":
        for item in db["apiKeys"].find():
            created = item.get("created_at", "unknown")
            print(f"{item.get('_id')}  {item.get('name')}  SHA-256 hash stored  active={item.get('active', True)}  created={created}")
    elif args.command == "disable":
        result = db["apiKeys"].update_one(
            {"_id": args.key_id},
            {"$set": {"active": False, "disabled_at": datetime.now(timezone.utc)}},
        )
        if not result.modified_count:
            parser.error("API key not found or already disabled.")
        print("API key disabled.")
    elif args.command == "enable":
        result = db["apiKeys"].update_one(
            {"_id": args.key_id},
            {"$set": {"active": True}},
        )
        if not result.modified_count:
            parser.error("API key not found.")
        print("API key enabled.")
    elif args.command == "delete":
        result = db["apiKeys"].delete_one({"_id": args.key_id})
        if result.deleted_count == 0:
            parser.error("API key not found.")
        print("API key deleted.")

if __name__ == "__main__":
    _main()

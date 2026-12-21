"""Password hashing (Argon2id), opaque token generation and hashing."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()  # argon2id with library defaults (t=3, m=64MiB, p=4)

API_KEY_PREFIX = "lli_"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


# A precomputed hash so failed logins for unknown emails cost the same as for known ones.
_DUMMY_HASH = _hasher.hash("timing-equalizer-not-a-real-password")


def dummy_verify() -> None:
    verify_password("invalid-password", _DUMMY_HASH)


def generate_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(token: str) -> str:
    """Tokens (sessions, API keys, reset tokens) are high-entropy, so a fast SHA-256 is appropriate."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def generate_api_key() -> tuple[str, str, str]:
    """Return (full_key, display_prefix, key_hash). Only the hash is stored."""
    body = secrets.token_urlsafe(32)
    full = f"{API_KEY_PREFIX}{body}"
    return full, full[:12], hash_token(full)

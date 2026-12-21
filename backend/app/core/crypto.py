"""Symmetric encryption for provider credentials at rest (Fernet: AES-128-CBC + HMAC-SHA256)."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from functools import lru_cache
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

logger = logging.getLogger("llminsight.crypto")


@lru_cache
def _fernet() -> Fernet:
    settings = get_settings()
    key = settings.encryption_key
    if not key:
        if settings.is_production:
            raise RuntimeError("ENCRYPTION_KEY must be set in production")
        # Development fallback: derive a stable key from SECRET_KEY so restarts can still decrypt.
        logger.warning("ENCRYPTION_KEY not set; deriving a development key from SECRET_KEY")
        key = base64.urlsafe_b64encode(hashlib.sha256(settings.secret_key.encode()).digest()).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt_json(payload: dict[str, Any]) -> str:
    return _fernet().encrypt(json.dumps(payload).encode("utf-8")).decode("ascii")


def decrypt_json(token: str | None) -> dict[str, Any]:
    if not token:
        return {}
    try:
        return json.loads(_fernet().decrypt(token.encode("ascii")))
    except (InvalidToken, ValueError) as exc:
        raise RuntimeError("Unable to decrypt stored credentials (wrong ENCRYPTION_KEY?)") from exc


def mask_secret(value: str | None) -> str | None:
    """Return a display-safe hint such as 'sk-…a1b2'. Never returns more than 4 trailing characters."""
    if not value:
        return None
    if len(value) <= 8:
        return "••••"
    return f"{value[:3]}…{value[-4:]}"

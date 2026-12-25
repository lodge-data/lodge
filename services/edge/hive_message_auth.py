"""Standard-library-only authentication for Hive edge payloads."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import stat
from pathlib import Path
from typing import Any, Mapping

SIGNATURE_FIELD = "signature"
MIN_SIGNING_KEY_BYTES = 32


def load_signing_key(path: Path) -> bytes:
    """Read a private local key and reject broadly readable Unix files."""

    try:
        file_stat = path.stat()
        key = path.read_bytes().strip()
    except OSError as exc:
        raise ValueError(f"could not read signing key {path}: {exc}") from exc
    if len(key) < MIN_SIGNING_KEY_BYTES:
        raise ValueError(f"signing key must contain at least {MIN_SIGNING_KEY_BYTES} bytes")
    if os.name == "posix" and file_stat.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ValueError("signing key file must not be accessible by group or others")
    return key


def sign_payload(payload: Mapping[str, Any], key: bytes) -> dict[str, Any]:
    if SIGNATURE_FIELD in payload:
        raise ValueError("unsigned payload must not already contain a signature")
    signed = dict(payload)
    signed[SIGNATURE_FIELD] = hmac.new(key, canonical_payload(payload), hashlib.sha256).hexdigest()
    return signed


def verify_payload(payload: Mapping[str, Any], key: bytes) -> bool:
    signature = payload.get(SIGNATURE_FIELD)
    if not isinstance(signature, str) or len(signature) != 64:
        return False
    unsigned = {name: value for name, value in payload.items() if name != SIGNATURE_FIELD}
    try:
        encoded = canonical_payload(unsigned)
    except (RecursionError, TypeError, ValueError):
        return False
    expected = hmac.new(key, encoded, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def canonical_payload(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode()


__all__ = [
    "MIN_SIGNING_KEY_BYTES",
    "SIGNATURE_FIELD",
    "canonical_payload",
    "load_signing_key",
    "sign_payload",
    "verify_payload",
]

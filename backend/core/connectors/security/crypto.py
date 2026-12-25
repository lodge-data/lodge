"""
Symmetric encryption for connector credentials stored in the database.

Uses Fernet (AES-128-CBC + HMAC-SHA256) with a key derived from
LODGE_SECRET_KEY. The cryptography library is already a dependency.
"""

import base64
import hashlib
import json

from cryptography.fernet import Fernet

from backend.config import settings


def _get_fernet() -> Fernet:
    key = hashlib.sha256(settings.secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_credentials(data: dict) -> str:
    return _get_fernet().encrypt(json.dumps(data).encode()).decode()


def decrypt_credentials(encrypted: str) -> dict:
    data = json.loads(_get_fernet().decrypt(encrypted.encode()))
    if isinstance(data, dict) and "__lodge_account_id" in data:
        raise ValueError("Account-backed credentials require the connection access check.")
    return data


def encrypt_string(plaintext: str) -> str:
    """Fernet-encrypt an arbitrary string (not a JSON dict)."""
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_string(ciphertext: str) -> str:
    """Decrypt a string previously encrypted by :func:`encrypt_string`."""
    return _get_fernet().decrypt(ciphertext.encode()).decode()

"""Opaque token-bound node handles used by public graph artifacts."""

from __future__ import annotations

import hashlib
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESSIV

from backend.config import settings
from backend.models.assets.embed_tokens import AssetEmbedToken

_MAX_NODE_HANDLE_LENGTH = 256


class PublicGraphUnavailableError(LookupError):
    """Opaque public-graph scope or capability failure."""


class PublicNodeCodec:
    """Token-bound authenticated encryption for public entity handles."""

    def __init__(self, token: AssetEmbedToken) -> None:
        key_material = f"{settings.secret_key}:public-graph:{token.id}:{token.token_hash}".encode()
        self._cipher = AESSIV(hashlib.sha512(key_material).digest())
        self._associated_data = [b"lodge-public-graph-node-v1"]

    def encode(self, entity_id: uuid.UUID) -> str:
        return self.encode_packed(entity_id.bytes).hex()

    def encode_packed(self, entity_bytes: bytes) -> bytes:
        if len(entity_bytes) != 16:
            raise ValueError("entity identifier must be 16 bytes")
        return self._cipher.encrypt(entity_bytes, self._associated_data)

    def decode(self, handle: str) -> uuid.UUID:
        if not handle or len(handle) > _MAX_NODE_HANDLE_LENGTH:
            raise PublicGraphUnavailableError("invalid node handle")
        try:
            encrypted = bytes.fromhex(handle)
            raw = self._cipher.decrypt(encrypted, self._associated_data)
            if len(raw) != 16:
                raise PublicGraphUnavailableError("invalid node handle")
            return uuid.UUID(bytes=raw)
        except (InvalidTag, ValueError) as exc:
            raise PublicGraphUnavailableError("invalid node handle") from exc


__all__ = ["PublicGraphUnavailableError", "PublicNodeCodec"]

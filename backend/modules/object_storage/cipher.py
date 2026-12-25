"""Authenticated encryption primitives for object-storage blobs.

New blobs use a versioned, chunked AES-256-GCM envelope so reads and writes
remain bounded in memory. ``FernetCipher`` remains available for legacy blobs
written before the streaming envelope shipped.
"""

from __future__ import annotations

import base64
import binascii
import io
import os
import struct
from abc import ABC, abstractmethod
from hashlib import sha256
from typing import IO

_AES_MAGIC = b"LDGAES01"
_AES_HEADER = struct.Struct(">8sI8s")
_AES_LENGTH = struct.Struct(">I")
_AES_TAG_BYTES = 16
_AES_DEFAULT_CHUNK_BYTES = 1024 * 1024
_AES_MAX_CHUNK_BYTES = 64 * 1024 * 1024
_AES_KDF_SALT = b"Lodge object storage AES-GCM envelope v1"


class CipherError(Exception):
    """Base for cipher failures."""


class DecryptionError(CipherError):
    """Raised when ciphertext is corrupt, tampered with, or uses the wrong key."""


class CipherUnavailableError(CipherError):
    """Raised when the cryptography dependency is unavailable."""


class Cipher(ABC):
    """Authenticated symmetric cipher contract."""

    @abstractmethod
    def encrypt(self, plaintext: bytes) -> bytes:
        """Encrypt and authenticate a byte string."""

    @abstractmethod
    def decrypt(self, ciphertext: bytes) -> bytes:
        """Decrypt a byte string or raise :class:`DecryptionError`."""

    def encrypt_stream(
        self,
        source: IO[bytes],
        destination: IO[bytes],
        *,
        associated_data: bytes = b"",
    ) -> int:
        """Encrypt a stream and return the plaintext byte count."""
        del associated_data
        plaintext = source.read()
        destination.write(self.encrypt(plaintext))
        return len(plaintext)

    def decrypt_stream(
        self,
        source: IO[bytes],
        destination: IO[bytes],
        *,
        associated_data: bytes = b"",
    ) -> int:
        """Decrypt a stream and return the plaintext byte count."""
        del associated_data
        plaintext = self.decrypt(source.read())
        destination.write(plaintext)
        return len(plaintext)


class FernetCipher(Cipher):
    """Legacy whole-blob Fernet cipher."""

    def __init__(self, key: bytes | str) -> None:
        try:
            from cryptography.fernet import Fernet, InvalidToken
        except ImportError as exc:
            raise CipherUnavailableError("cryptography is required for at-rest encryption") from exc
        encoded_key = key.encode("ascii") if isinstance(key, str) else key
        if not encoded_key:
            raise CipherError("FernetCipher requires a non-empty key")
        try:
            self._fernet = Fernet(encoded_key)
        except ValueError as exc:
            raise CipherError("FernetCipher key must be a 32-byte base64url value") from exc
        self._invalid_token_cls = InvalidToken

    def encrypt(self, plaintext: bytes) -> bytes:
        if not isinstance(plaintext, (bytes, bytearray)):
            raise CipherError(f"encrypt() requires bytes; got {type(plaintext).__name__}")
        return self._fernet.encrypt(bytes(plaintext))

    def decrypt(self, ciphertext: bytes) -> bytes:
        if not isinstance(ciphertext, (bytes, bytearray)):
            raise DecryptionError(f"decrypt() requires bytes; got {type(ciphertext).__name__}")
        try:
            return self._fernet.decrypt(bytes(ciphertext))
        except self._invalid_token_cls as exc:
            raise DecryptionError("ciphertext failed authentication") from exc


class ChunkedAesGcmCipher(Cipher):
    """Chunked AES-256-GCM writer with authenticated legacy Fernet reads."""

    def __init__(
        self,
        key: bytes | str,
        *,
        chunk_bytes: int = _AES_DEFAULT_CHUNK_BYTES,
        legacy_cipher: Cipher | None = None,
    ) -> None:
        try:
            from cryptography.exceptions import InvalidTag
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        except ImportError as exc:
            raise CipherUnavailableError("cryptography is required for at-rest encryption") from exc
        if not 1 <= chunk_bytes <= _AES_MAX_CHUNK_BYTES:
            raise CipherError(f"chunk_bytes must be between 1 and {_AES_MAX_CHUNK_BYTES}")
        encoded_key = key.encode("ascii") if isinstance(key, str) else key
        try:
            raw_key = base64.urlsafe_b64decode(encoded_key)
        except (ValueError, binascii.Error) as exc:
            raise CipherError("encryption key must be a 32-byte base64url value") from exc
        if len(raw_key) != 32:
            raise CipherError("encryption key must be a 32-byte base64url value")
        derived_key = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=_AES_KDF_SALT,
            info=b"chunked-aes-256-gcm",
        ).derive(raw_key)
        self._aesgcm = AESGCM(derived_key)
        self._invalid_tag_cls = InvalidTag
        self._chunk_bytes = chunk_bytes
        self._legacy_cipher = legacy_cipher

    def encrypt(self, plaintext: bytes) -> bytes:
        if not isinstance(plaintext, (bytes, bytearray)):
            raise CipherError(f"encrypt() requires bytes; got {type(plaintext).__name__}")
        destination = io.BytesIO()
        self.encrypt_stream(io.BytesIO(bytes(plaintext)), destination)
        return destination.getvalue()

    def decrypt(self, ciphertext: bytes) -> bytes:
        if not isinstance(ciphertext, (bytes, bytearray)):
            raise DecryptionError(f"decrypt() requires bytes; got {type(ciphertext).__name__}")
        destination = io.BytesIO()
        self.decrypt_stream(io.BytesIO(bytes(ciphertext)), destination)
        return destination.getvalue()

    def encrypt_stream(
        self,
        source: IO[bytes],
        destination: IO[bytes],
        *,
        associated_data: bytes = b"",
    ) -> int:
        nonce_prefix = os.urandom(8)
        header = _AES_HEADER.pack(_AES_MAGIC, self._chunk_bytes, nonce_prefix)
        destination.write(header)
        context_hash = sha256(associated_data).digest()
        total = 0
        counter = 0
        while True:
            chunk = bytearray()
            while len(chunk) < self._chunk_bytes:
                part = source.read(self._chunk_bytes - len(chunk))
                if not part:
                    break
                if len(chunk) + len(part) > self._chunk_bytes:
                    raise CipherError("Source returned more bytes than requested")
                chunk.extend(part)
            if not chunk:
                break
            if counter >= 2**32 - 1:
                raise CipherError("AES-GCM envelope exceeded its chunk counter")
            length = len(chunk)
            destination.write(_AES_LENGTH.pack(length))
            destination.write(
                self._aesgcm.encrypt(
                    nonce_prefix + counter.to_bytes(4, "big"),
                    bytes(chunk),
                    _chunk_aad(header, context_hash, counter, length),
                )
            )
            total += length
            counter += 1
        destination.write(_AES_LENGTH.pack(0))
        destination.write(
            self._aesgcm.encrypt(
                nonce_prefix + counter.to_bytes(4, "big"),
                b"",
                _chunk_aad(header, context_hash, counter, 0),
            )
        )
        return total

    def encrypted_size(self, plaintext_size: int) -> int:
        """Exact envelope length; short source reads are combined into full records."""
        records = (plaintext_size + self._chunk_bytes - 1) // self._chunk_bytes
        if plaintext_size < 0 or records >= 2**32:
            raise CipherError("Plaintext length exceeds the encryption envelope")
        return (
            _AES_HEADER.size + plaintext_size + (records + 1) * (_AES_LENGTH.size + _AES_TAG_BYTES)
        )

    def decrypt_stream(
        self,
        source: IO[bytes],
        destination: IO[bytes],
        *,
        associated_data: bytes = b"",
    ) -> int:
        header = source.read(_AES_HEADER.size)
        if not header.startswith(_AES_MAGIC):
            if self._legacy_cipher is None:
                raise DecryptionError("ciphertext has an unknown envelope")
            plaintext = self._legacy_cipher.decrypt(header + source.read())
            destination.write(plaintext)
            return len(plaintext)
        if len(header) != _AES_HEADER.size:
            raise DecryptionError("ciphertext header is truncated")
        magic, chunk_bytes, nonce_prefix = _AES_HEADER.unpack(header)
        if magic != _AES_MAGIC or not 1 <= chunk_bytes <= _AES_MAX_CHUNK_BYTES:
            raise DecryptionError("ciphertext header is invalid")
        context_hash = sha256(associated_data).digest()
        total = 0
        counter = 0
        while True:
            length_raw = _read_exact(source, _AES_LENGTH.size, "record length")
            (length,) = _AES_LENGTH.unpack(length_raw)
            if length > chunk_bytes:
                raise DecryptionError("ciphertext chunk length exceeds its envelope limit")
            encrypted = _read_exact(
                source,
                length + _AES_TAG_BYTES,
                "encrypted chunk",
            )
            try:
                plaintext = self._aesgcm.decrypt(
                    nonce_prefix + counter.to_bytes(4, "big"),
                    encrypted,
                    _chunk_aad(header, context_hash, counter, length),
                )
            except self._invalid_tag_cls as exc:
                raise DecryptionError("ciphertext failed authentication") from exc
            if length == 0:
                if source.read(1):
                    raise DecryptionError("ciphertext has trailing data")
                return total
            destination.write(plaintext)
            total += len(plaintext)
            counter += 1
            if counter >= 2**32:
                raise DecryptionError("ciphertext chunk counter overflow")


def _chunk_aad(
    header: bytes,
    context_hash: bytes,
    counter: int,
    plaintext_length: int,
) -> bytes:
    return header + context_hash + counter.to_bytes(4, "big") + plaintext_length.to_bytes(4, "big")


def _read_exact(source: IO[bytes], size: int, label: str) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = source.read(remaining)
        if not chunk:
            raise DecryptionError(f"ciphertext {label} is truncated")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


__all__ = [
    "ChunkedAesGcmCipher",
    "Cipher",
    "CipherError",
    "CipherUnavailableError",
    "DecryptionError",
    "FernetCipher",
]

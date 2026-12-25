"""Unit tests for the API-key lifecycle helpers."""

from __future__ import annotations

import hashlib

import pytest

from backend.modules.api_keys.service import (
    generate_plaintext,
    hash_key,
)

pytestmark = pytest.mark.unit


class TestGeneratePlaintext:
    def test_shape(self) -> None:
        key = generate_plaintext()
        assert key.startswith("exk_")
        # 4 (prefix) + 48 (body) = 52 chars.
        assert len(key) == 52
        # Body is lowercase hex.
        body = key[4:]
        assert all(c in "0123456789abcdef" for c in body)

    def test_uniqueness(self) -> None:
        # Two successive calls must not collide. CSPRNG output;
        # a collision would be astronomical odds but the test
        # catches a future refactor that swaps in `random`.
        keys = {generate_plaintext() for _ in range(50)}
        assert len(keys) == 50


class TestHashKey:
    def test_matches_sha256(self) -> None:
        plain = "exk_0123456789abcdef"
        assert hash_key(plain) == hashlib.sha256(plain.encode()).hexdigest()

    def test_deterministic(self) -> None:
        plain = generate_plaintext()
        assert hash_key(plain) == hash_key(plain)

    def test_different_plaintexts_hash_differently(self) -> None:
        a = generate_plaintext()
        b = generate_plaintext()
        assert hash_key(a) != hash_key(b)

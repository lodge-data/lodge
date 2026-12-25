"""Integration tests for the signed-URL verify endpoint.

The endpoint is unauthenticated by design — the token IS the
capability. These tests confirm that: (1) a valid token redeems
the bytes, (2) a tampered signature returns 403, (3) an expired
token returns 403, (4) a token for a missing key returns 403
(presence oracle guard).
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from backend.config import settings
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.signing import make_download_token

pytestmark = pytest.mark.integration


def _signing_secret() -> str:
    return settings.object_storage_signing_key or settings.secret_key


class TestSignedUrlRedeem:
    def test_valid_token_returns_bytes(self, client: TestClient) -> None:
        backend = get_object_storage()
        backend.put("test-objs/hello.txt", b"hello from signed url")
        token = make_download_token(
            "test-objs/hello.txt",
            secret=_signing_secret(),
            expires_in_seconds=60,
        )
        res = client.get(f"/api/objects/{token}")
        assert res.status_code == 200, res.text
        assert res.content == b"hello from signed url"
        # Cleanup so the test dir doesn't grow.
        backend.delete("test-objs/hello.txt")

    def test_tampered_signature_returns_403(self, client: TestClient) -> None:
        token = make_download_token("x", secret=_signing_secret(), expires_in_seconds=60)
        parts = token.split(".")
        # Flip the last char of the sig.
        last = parts[-1]
        flipped_char = "A" if last[-1] != "A" else "B"
        bad = ".".join([*parts[:-1], last[:-1] + flipped_char])
        res = client.get(f"/api/objects/{bad}")
        assert res.status_code == 403

    def test_expired_token_returns_403(self, client: TestClient) -> None:
        token = make_download_token(
            "expired-key",
            secret=_signing_secret(),
            expires_in_seconds=1,
            now=time.time() - 3600,  # minted an hour ago with 1s TTL
        )
        res = client.get(f"/api/objects/{token}")
        assert res.status_code == 403

    def test_missing_key_returns_403_not_404(self, client: TestClient) -> None:
        # Valid signature over a key that was never written —
        # 403 (same as invalid token) so the endpoint doesn't
        # double as a presence oracle.
        token = make_download_token(
            "ghost-key",
            secret=_signing_secret(),
            expires_in_seconds=60,
        )
        res = client.get(f"/api/objects/{token}")
        assert res.status_code == 403

    def test_malformed_token_returns_403(self, client: TestClient) -> None:
        res = client.get("/api/objects/not-a-valid-token")
        assert res.status_code == 403

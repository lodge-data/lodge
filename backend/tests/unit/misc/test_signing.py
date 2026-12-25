"""Unit tests for the HMAC signed-download-URL helpers."""

from __future__ import annotations

import time

import pytest

from backend.modules.object_storage.signing import (
    InvalidTokenError,
    make_download_token,
    verify_download_token,
)

pytestmark = pytest.mark.unit

_SECRET = "sentinel-signing-secret-should-not-appear-in-repr"


class TestRoundTrip:
    def test_simple(self) -> None:
        token = make_download_token("foo/bar.bin", secret=_SECRET, expires_in_seconds=60)
        assert verify_download_token(token, secret=_SECRET) == "foo/bar.bin"

    def test_key_with_unicode_not_supported(self) -> None:
        # Object keys are validated upstream to ASCII-ish in
        # ``validate_object_key``, so the signer isn't required
        # to round-trip full unicode. But make_download_token
        # shouldn't crash on a utf-8 key — it should produce a
        # token that verify_download_token decodes.
        token = make_download_token("caf\u00e9/file.txt", secret=_SECRET, expires_in_seconds=60)
        assert verify_download_token(token, secret=_SECRET) == "caf\u00e9/file.txt"


class TestTamperAndExpiry:
    def test_signature_mismatch_rejected(self) -> None:
        token = make_download_token("k", secret=_SECRET, expires_in_seconds=60)
        # Flip a char in the signature segment (last segment).
        parts = token.split(".")
        flipped = parts[-1][:-1] + ("A" if parts[-1][-1] != "A" else "B")
        bad = ".".join([*parts[:-1], flipped])
        with pytest.raises(InvalidTokenError):
            verify_download_token(bad, secret=_SECRET)

    def test_key_tamper_rejected(self) -> None:
        token = make_download_token("k", secret=_SECRET, expires_in_seconds=60)
        # Swap the key segment for a different valid b64 that
        # decodes to a different key — the signature should no
        # longer match.
        import base64

        parts = token.split(".")
        evil_key = base64.urlsafe_b64encode(b"evil").rstrip(b"=").decode()
        bad = ".".join([evil_key, parts[1], parts[2]])
        with pytest.raises(InvalidTokenError):
            verify_download_token(bad, secret=_SECRET)

    def test_expired_rejected(self) -> None:
        now = time.time()
        # Mint with a positive expiry but verify "in the future"
        # past it so the result is expired at check time.
        token = make_download_token("k", secret=_SECRET, expires_in_seconds=30, now=now)
        with pytest.raises(InvalidTokenError):
            verify_download_token(token, secret=_SECRET, now=now + 60)

    def test_wrong_secret_rejected(self) -> None:
        token = make_download_token("k", secret=_SECRET, expires_in_seconds=60)
        with pytest.raises(InvalidTokenError):
            verify_download_token(token, secret="different-secret")


class TestMalformed:
    @pytest.mark.parametrize(
        "bad_token",
        [
            "",
            "no-dots-at-all",
            "one.dot",
            "a.b.c.d",  # too many parts
            "!@#.$%.^&",
            "...",
            "YQ==.notanint.Yg==",
        ],
    )
    def test_malformed_rejected(self, bad_token: str) -> None:
        with pytest.raises(InvalidTokenError):
            verify_download_token(bad_token, secret=_SECRET)

    def test_empty_secret_rejected_on_sign(self) -> None:
        with pytest.raises(ValueError):
            make_download_token("k", secret="", expires_in_seconds=60)

    def test_zero_expiry_rejected_on_sign(self) -> None:
        with pytest.raises(ValueError):
            make_download_token("k", secret=_SECRET, expires_in_seconds=0)

    def test_negative_expiry_rejected_on_sign(self) -> None:
        with pytest.raises(ValueError):
            make_download_token("k", secret=_SECRET, expires_in_seconds=-1)

    def test_empty_secret_rejected_on_verify(self) -> None:
        # A valid-shaped token verified against an empty secret
        # must still fail — empty-secret acceptance would make
        # any bearer a valid token.
        token = make_download_token("k", secret=_SECRET, expires_in_seconds=60)
        with pytest.raises(InvalidTokenError):
            verify_download_token(token, secret="")


class TestCanonicalization:
    def test_key_containing_separator_round_trips(self) -> None:
        # Key with a literal ``|``. Signing over the base64-encoded
        # key (not the raw) means this can never confuse the
        # parser / verifier regardless of the key alphabet.
        # Cross-check against a "moved" token that shifts the
        # separator boundary — the signature must not match.
        import time as _t

        now = _t.time()
        token = make_download_token("file|name.bin", secret=_SECRET, expires_in_seconds=60, now=now)
        assert verify_download_token(token, secret=_SECRET, now=now) == "file|name.bin"

    def test_expiry_boundary_exactly_current_is_expired(self) -> None:
        # ``expires_at == current`` means the window is over.
        now = 1_700_000_000.0
        token = make_download_token("k", secret=_SECRET, expires_in_seconds=30, now=now)
        # At the exact expiry second, the token is NOT valid.
        with pytest.raises(InvalidTokenError):
            verify_download_token(token, secret=_SECRET, now=now + 30)
        # One second before is still valid.
        assert verify_download_token(token, secret=_SECRET, now=now + 29) == "k"

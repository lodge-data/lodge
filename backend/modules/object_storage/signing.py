"""HMAC-signed capability tokens for local-backend download URLs.

Tokens encode ``(key, expires_at_unix)`` plus a signature so a
holder can redeem them at a verification endpoint to download
the object without further authentication. The S3 backend uses
the provider's own presigned-URL mechanism; this module is only
for the local filesystem backend.

Threat model:
- Token forgery: prevented by HMAC-SHA256 with a server-held
  secret. An attacker cannot construct a valid token for a key
  they don't have a legitimate URL for.
- Token theft / replay: constrained by the embedded expiry.
  Tokens are bearer credentials — anyone holding one can
  download until it expires. Keep expiry short (default 300s).
- Tamper: even a single bit flipped in the encoded key or
  timestamp changes the signature and the verifier rejects.
- Downgrade attack (swapping the signing algorithm, varying
  the field separator): not applicable — the token format is
  a fixed three-part layout and the verifier enforces it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

# Field separator inside the pre-signature payload. We sign over
# ``<b64url(key)> SEP <expires_at>`` — because the key component
# is b64url-encoded (alphabet = ``[A-Za-z0-9_-]``) and the expiry
# is a pure integer, ``|`` cannot appear inside either half, so
# no canonicalization collision is possible even if the raw key
# contained ``|``. Signing over the raw key would be ambiguous
# if the key is ever permitted to contain the separator (the
# validator does NOT reserve it — any future key-alphabet
# expansion would silently break the signature semantics).
_SEP = "|"

# Max clock skew tolerated between the signer and the verifier.
# The expiry is an absolute unix timestamp; we compare against
# the verifier's clock. Zero skew tolerance keeps the rule crisp.
_CLOCK_SKEW_SECONDS = 0


class InvalidTokenError(Exception):
    """Raised by :func:`verify_download_token` when a token is
    malformed, signature-invalid, or expired. Callers should
    surface a 403 rather than a 401 so no information leaks
    about whether the key exists or whether the signature is
    what failed."""


def _b64url_encode(data: bytes) -> str:
    """Base64url without padding — URL-safe + tolerates no-pad
    variant some signers emit."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(token: str) -> bytes:
    """Re-pad + decode. Rejects non-ascii input before decoding
    to avoid Python's surrogate-escape weirdness."""
    if not token.isascii():
        raise InvalidTokenError("token contains non-ascii")
    padding = (-len(token)) % 4
    return base64.urlsafe_b64decode(token + "=" * padding)


def make_download_token(
    key: str,
    *,
    secret: str,
    expires_in_seconds: int,
    now: float | None = None,
) -> str:
    """Produce a signed capability for ``key`` valid for
    ``expires_in_seconds`` seconds.

    Layout: ``<b64url(key)>.<expires_at_unix>.<b64url(sig)>``
    where sig = HMAC-SHA256(secret, "<key>|<expires_at>").

    Using a dotted layout (not dashes) keeps the token safely
    passable through URL path segments without escaping.
    """
    if expires_in_seconds <= 0:
        raise ValueError("expires_in_seconds must be positive")
    if not secret:
        raise ValueError("signing secret must not be empty")
    if not isinstance(key, str):
        raise ValueError("key must be a string")
    current = int(now if now is not None else time.time())
    expires_at = current + expires_in_seconds
    key_b64 = _b64url_encode(key.encode("utf-8"))
    # Sign over the ENCODED key (not the raw one) so the
    # separator can never appear inside the key half of the
    # payload — eliminates any future canonicalization concern
    # if the key-validator alphabet expands.
    payload = f"{key_b64}{_SEP}{expires_at}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()
    return ".".join(
        [
            key_b64,
            str(expires_at),
            _b64url_encode(sig),
        ]
    )


def verify_download_token(
    token: str,
    *,
    secret: str,
    now: float | None = None,
) -> str:
    """Validate a token and return the embedded key.

    Raises :class:`InvalidTokenError` on any failure — malformed
    shape, unknown key encoding, bad signature, or expired. The
    comparison uses :func:`hmac.compare_digest` to avoid timing
    attacks that could distinguish "wrong signature" from "key
    doesn't exist".
    """
    if not secret:
        raise InvalidTokenError("signing secret missing")
    parts = token.split(".")
    if len(parts) != 3:
        raise InvalidTokenError("malformed token")
    key_b64, exp_str, sig_b64 = parts
    try:
        key_bytes = _b64url_decode(key_b64)
        expires_at = int(exp_str)
        supplied_sig = _b64url_decode(sig_b64)
    except InvalidTokenError:
        raise
    except Exception as e:
        # ``binascii.Error`` is raised by base64 on garbage input;
        # ValueError on a non-integer expires_at. Collapse all
        # decode-path failures to InvalidTokenError so no surprise
        # leaks out of the verifier as a 500.
        raise InvalidTokenError("token decode failed") from e
    try:
        key = key_bytes.decode("utf-8", errors="strict") if key_bytes else ""
    except UnicodeDecodeError as e:
        raise InvalidTokenError("token decode failed") from e
    # Sign over the encoded key (must match the signer side).
    payload = f"{key_b64}{_SEP}{expires_at}".encode("utf-8")
    expected_sig = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(expected_sig, supplied_sig) or not hmac.compare_digest(
        _b64url_encode(expected_sig), sig_b64
    ):
        raise InvalidTokenError("signature mismatch")
    current = int(now if now is not None else time.time())
    # ``<=`` not ``<`` — a token whose ``expires_at`` equals the
    # current second is past its valid window. Matches the
    # semantic "valid for N seconds from mint".
    if expires_at <= current - _CLOCK_SKEW_SECONDS:
        raise InvalidTokenError("token expired")
    return key


__all__ = [
    "InvalidTokenError",
    "make_download_token",
    "verify_download_token",
]

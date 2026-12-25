"""Shared capability-token helpers.

The api-key and read-only-embed surfaces both ship
plaintext-once + SHA-256-hash-stored capability tokens. The
generation + hashing primitives are identical; only the prefix
and entropy budget differ. Centralizing them here means a
future fix to the CSPRNG choice or hash algorithm lands once
across every token surface.

Threat model is the same in both consumers:
  - Plaintext is shown ONCE at issue time. The DB stores only
    the SHA-256 hex digest.
  - Verify uses :func:`hmac.compare_digest` against the stored
    hash to defeat timing oracles.
  - The leading prefix (``exk_``, ``exemb_``, etc.) signals
    namespace at a glance so an operator who accidentally
    grep'd a token in logs can revoke the right one.
"""

from __future__ import annotations

import hashlib
import secrets


def generate_plaintext(*, prefix: str, random_bytes: int) -> str:
    """CSPRNG-backed token plaintext with a stable prefix.

    ``random_bytes`` is the number of CSPRNG bytes drawn —
    ``secrets.token_hex`` returns 2 hex chars per byte, so the
    final string is ``len(prefix) + 2 * random_bytes`` chars.

    Callers should pin enough entropy that brute force is
    infeasible at the rate-limiter cap. 24 bytes (192 bits) is
    the floor used by both the embed and api-key surfaces. 16
    bytes (128 bits) is the absolute minimum for a
    capability-bearing string."""
    if random_bytes < 16:
        raise ValueError(f"random_bytes must be >= 16 (128 bits); got {random_bytes}")
    body = secrets.token_hex(random_bytes)
    return f"{prefix}{body}"


def hash_token(plaintext: str) -> str:
    """SHA-256 hex digest of a plaintext token. Returns a
    64-char lowercase hex string. Comparisons MUST go through
    :func:`hmac.compare_digest` to avoid timing leaks during
    verify; this helper only computes the digest."""
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


__all__ = ["generate_plaintext", "hash_token"]

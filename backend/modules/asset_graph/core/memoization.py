"""Materialization memoization — skip recompute when nothing changed.

The scheduler + backfill can call
:func:`compute_signature` before dispatching an asset's compute.
If the signature equals the signature recorded on the last
successful materialization (stored under
``asset_materializations.metadata["memo_signature"]``), the
compute is skipped and a cache-hit marker is recorded so the
admin UI + analytics can distinguish a skipped-as-cached run
from a skipped-as-upstream-failed run.

The signature is a deterministic SHA-256 hash over:

- The asset key (guards against accidentally hashing two assets
  into the same bucket).
- Every direct upstream's last materialization timestamp
  (ISO-8601, UTC). Timestamps equal → upstream data unchanged.
- The partition key, if the asset is partitioned.
- An optional ``code_version`` string the asset author can bump
  to force a recompute (e.g., after changing the compute logic
  in a way the timestamp diff can't see).

Scope: the pure hashing + comparison helpers. The scheduler-side
integration ("read last sig, compute new sig, skip if equal,
record new sig after a successful compute") lands in a later
pass — keeping this primitive narrow lets it ship with unit
tests only, and downstream callers can opt in one at a time.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone
from typing import Optional

from backend.modules.asset_graph.core.types import AssetKey


def _iso(dt: datetime) -> str:
    """Canonical ISO string for hashing. Normalize to UTC so a
    naive DB read and an aware runtime ``now`` produce the same
    hash for equal instants (same TZ-coercion convention as the
    freshness policy)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


def compute_signature(
    key: AssetKey,
    *,
    upstream_timestamps: dict[AssetKey, Optional[datetime]],
    partition_key: Optional[str] = None,
    code_version: Optional[str] = None,
) -> str:
    """Deterministic signature over an asset's materialization
    inputs. Equal inputs → equal signature → skip recompute.

    ``upstream_timestamps`` maps each direct upstream key to the
    upstream's last materialization time (or None if never
    materialized). The map is sorted by key before hashing so
    Python dict iteration order can't affect the result.

    A ``None`` upstream timestamp is hashed as a distinct token
    (not the same as "missing from the map") so an asset whose
    upstream has never materialized produces a different
    signature from one whose upstream was never declared.
    """
    # The serialization is line-delimited, so an input that
    # contains ``\n`` could forge a collision with a different
    # (key, upstream, partition) combination. AssetKey is regex-
    # validated at registration time and safe, but partition_key
    # and code_version are free-form strings the caller controls
    # (custom PartitionSpec subclasses, author-bumped versions).
    # Reject delimiter characters up front rather than let a
    # future caller create a silent cache hit.
    if partition_key is not None and ("\n" in partition_key or ":" in partition_key):
        raise ValueError(f"partition_key must not contain newline or ':'; got {partition_key!r}")
    if code_version is not None and ("\n" in code_version or ":" in code_version):
        raise ValueError(f"code_version must not contain newline or ':'; got {code_version!r}")
    h = hashlib.sha256()
    h.update(f"key:{key}\n".encode())
    if partition_key is not None:
        h.update(f"partition:{partition_key}\n".encode())
    if code_version is not None:
        h.update(f"code:{code_version}\n".encode())
    for up_key in sorted(upstream_timestamps):
        ts = upstream_timestamps[up_key]
        stamp = _iso(ts) if ts is not None else "<null>"
        h.update(f"up:{up_key}={stamp}\n".encode())
    return h.hexdigest()


def should_rerun(*, current: str, last: Optional[str]) -> bool:
    """Return True when the asset must re-run. ``last`` is the
    signature persisted from the previous successful run (None
    if the asset has never materialized or the metadata was
    missing the key — both cases force a rerun).

    Signatures are compared with constant-time comparison to
    avoid a timing side-channel. Not a security-critical check
    here (signatures aren't secrets), but the standard library's
    :func:`hmac.compare_digest` also handles length-mismatches
    cleanly, saving a `len()` check."""
    if last is None:
        return True
    # Use hmac.compare_digest for defensive parity with every
    # other place in the codebase that compares hashes.
    return not hmac.compare_digest(current, last)


__all__ = ["compute_signature", "should_rerun"]

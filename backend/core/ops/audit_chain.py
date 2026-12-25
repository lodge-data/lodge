"""Audit log hash-chain integrity.

Every row in ``audit_log`` carries ``prev_hash`` + ``row_hash``
where ``row_hash = SHA-256(prev_hash || canonical_row_json)``.
A tampered row (mutated payload, deleted row, inserted row) is
detectable by walking the chain: the recomputed hash at the
tamper site won't match what the next row's ``prev_hash``
points at.

This is a *detection* guarantee, not a *prevention* one — the
DB can still be mutated by someone with SQL access. But any
tamper is now observable by an admin running verify. That's
what compliance regimes (45 CFR 164.312(b), SOC2 CC7.2) care
about: "can you prove the log hasn't been altered?"

### Canonical serialization

The row is hashed as a sorted-keys JSON object over these
fields in lexical order:

- ``actor_email``, ``actor_user_id``, ``created_at``,
  ``details`` (already JSONB, re-serialized sorted),
  ``event_type``, ``id``, ``ip_address``, ``outcome``,
  ``target_id``, ``target_type``, ``tenant_id``,
  ``user_agent``.

``user_agent`` and ``ip_address`` are included so an attacker
can't rewrite them without invalidating the chain. Any
nullable field serializes as JSON null when absent.

``updated_at`` (from ``TimestampMixin``) is intentionally
**excluded** — the column has no semantic payload of its own,
and any tamper to a hashed field already breaks the chain via
the next row's ``prev_hash``. Bumping ``updated_at`` alone
leaves nothing to detect.

### Concurrency

Multiple uvicorn workers can insert concurrently. Before
reading the previous row's hash we take a
``pg_advisory_xact_lock`` keyed on a fixed constant —
serializes the read-then-insert across processes without
touching any sibling row. The lock is tx-scoped and releases
automatically on commit/rollback.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ops.audit_chain_verification import (
    VerifyResult as VerifyResult,
)
from backend.core.ops.audit_chain_verification import (
    verify_chain as verify_chain,
)
from backend.models.audit.chain_watermarks import (  # noqa: F401  # registers SQLModel metadata
    AuditChainWatermark,
)
from backend.models.audit.logs import AuditLog

logger = logging.getLogger(__name__)


# Application-defined constant fed into pg_advisory_xact_lock so
# every writer process serializes on the same lock key.
# ``hashtext(...)`` → int4 is deterministic in Postgres.
_CHAIN_LOCK_SQL = text("SELECT pg_advisory_xact_lock(hashtext('audit_log_chain'))")


def canonicalize_row(row: AuditLog) -> bytes:
    """Canonical JSON serialization of an audit row. Stable
    across Python versions (sorted keys, fixed separators, UTC
    ISO-8601 timestamps).

    Used for both hashing at insert time and verification at
    read time — MUST be byte-exact-equal between the two.
    """

    # Nullable fields serialize as JSON null when absent so
    # presence/absence is preserved.
    def _ts(dt: Optional[datetime]) -> Optional[str]:
        if dt is None:
            return None
        # Coerce naive timestamps to UTC. Postgres returns
        # tz-aware when the column is ``TIMESTAMPTZ``, but the
        # SQLModel attribute can round-trip naive in some
        # dialects; normalize so the hash is driver-agnostic.
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()

    payload: dict[str, Any] = {
        "actor_email": row.actor_email,
        "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
        "created_at": _ts(row.created_at),
        # ``details`` is JSONB; re-serialize sorted so Python
        # dict-insertion-order variance can't shift the hash.
        "details": row.details or {},
        "event_type": row.event_type,
        "id": str(row.id),
        "ip_address": row.ip_address,
        "outcome": row.outcome,
        "target_id": row.target_id,
        "target_type": row.target_type,
        "tenant_id": str(row.tenant_id) if row.tenant_id else None,
        "user_agent": row.user_agent,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def compute_row_hash(prev_hash: Optional[str], row: AuditLog) -> str:
    """SHA-256 hex of ``prev_hash || canonical(row)``.

    ``prev_hash`` is the caller-supplied previous link — for
    the first row in the chain it is ``None``. We feed an empty
    byte string in that case so the first hash is still well-
    defined.
    """
    h = hashlib.sha256()
    if prev_hash:
        # Lowercase hex expected.
        h.update(prev_hash.encode("ascii"))
    h.update(canonicalize_row(row))
    return h.hexdigest()


def normalize_row_timestamps_for_hash(row: AuditLog) -> None:
    """Normalize timestamp fields to aware UTC before hashing a new row.

    The database column is ``TIMESTAMPTZ``. If we strip timezone info before
    insert, Postgres interprets the naive value in the session timezone and the
    instant changes. Hash the same UTC instant that verification will read back.
    """

    if row.created_at.tzinfo is None:
        row.created_at = row.created_at.replace(tzinfo=timezone.utc)
    else:
        row.created_at = row.created_at.astimezone(timezone.utc)
    if row.updated_at.tzinfo is None:
        row.updated_at = row.updated_at.replace(tzinfo=timezone.utc)
    else:
        row.updated_at = row.updated_at.astimezone(timezone.utc)


def get_latest_hash(session: Session) -> Optional[str]:
    """Return the most recent row's ``row_hash``, or ``None`` when
    the table is empty. Caller MUST be holding the chain lock
    (or accept a potential race under concurrent writers)."""
    row = get_latest_chain_head(session)
    return row.row_hash if row is not None else None


def get_latest_chain_head(session: Session) -> Optional[AuditLog]:
    """Return the current chain head row.

    Caller MUST be holding the chain lock. The same ordering is used by
    ``verify_chain`` so appends and verification agree on the chain order.
    """
    stmt = select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(1)
    return session.scalars(stmt).first()


def assign_append_timestamp(row: AuditLog, previous: Optional[AuditLog]) -> None:
    """Stamp ``row`` so append order and verification order match.

    Audit events are created before they acquire the chain lock. Under
    concurrency that can give multiple pending rows timestamps that do not
    reflect their final append order. Stamp inside the lock and force monotonic
    microsecond progress when clocks tie or move backwards.
    """

    now = datetime.now(timezone.utc)
    if previous is not None:
        previous_created_at = previous.created_at
        if previous_created_at.tzinfo is None:
            previous_created_at = previous_created_at.replace(tzinfo=timezone.utc)
        else:
            previous_created_at = previous_created_at.astimezone(timezone.utc)
        if now <= previous_created_at:
            now = previous_created_at + timedelta(microseconds=1)
    row.created_at = now
    row.updated_at = now


def acquire_chain_lock(session: Session) -> None:
    """Serialize audit-chain writers across uvicorn workers.

    Tx-scoped: releases automatically on commit/rollback. Cheap
    (~microseconds) under contention since writers are
    infrequent.
    """
    session.execute(_CHAIN_LOCK_SQL)


def _watermark_hmac(total_rows: int, latest_hash: Optional[str]) -> str:
    """HMAC-SHA256 of the watermark fields keyed on the application
    secret. Stored in ``audit_chain_watermark.signature`` so an
    attacker with raw SQL UPDATE access to the table cannot forge
    a consistent (count, hash, signature) triple without also
    knowing ``LODGE_SECRET_KEY``.

    The canonical message uses ``|`` as a separator and renders
    ``None`` latest_hash as the empty string — both fields fit in
    the printable ASCII range so a delimiter conflict isn't
    possible. The hash output is hex (lowercase) so the column
    type ``VARCHAR(128)`` is plenty.
    """
    import hmac

    from backend.config import settings

    msg = f"{total_rows}|{latest_hash or ''}".encode("utf-8")
    key = settings.secret_key.encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def advance_chain_watermark(session: Session, new_row_hash: str) -> None:
    """Bump the singleton watermark to track the just-inserted row.

    Caller MUST be holding the chain lock — the watermark UPDATE
    races with concurrent appenders otherwise, and a stale read
    would let two writers both think they were the last to advance
    (resulting in total_rows off by one).

    Re-signs the row (HMAC over total_rows + latest_hash keyed on
    ``LODGE_SECRET_KEY``) so a verifier reading a watermark row
    that doesn't match the recomputed signature can detect SQL-
    level tampering even when the (count, hash) appear self-
    consistent.

    No-op (logged at warning) when the watermark row is missing —
    the migration creates it, but a database that skipped 0100
    shouldn't crash the audit-write path. The compliance-evidence
    verifier surfaces the missing-watermark state separately so the
    operator notices.
    """
    from datetime import datetime, timezone

    from backend.models.audit.chain_watermarks import (
        WATERMARK_ROW_ID,
    )

    row = session.get(AuditChainWatermark, WATERMARK_ROW_ID)
    if row is None:
        logger.warning(
            "audit_chain_watermark singleton missing — migration 0100 "
            "may not have run. Skipping watermark advance.",
        )
        return
    row.total_rows = row.total_rows + 1
    row.latest_hash = new_row_hash
    row.signature = _watermark_hmac(row.total_rows, row.latest_hash)
    row.updated_at = datetime.now(timezone.utc)
    session.add(row)


def reset_chain_watermark(
    session: Session,
    *,
    total_rows: int,
    latest_hash: Optional[str],
) -> None:
    """Reset the signed watermark after an evidence-gated chain rebuild."""
    from datetime import datetime, timezone

    from backend.models.audit.chain_watermarks import WATERMARK_ROW_ID

    row = session.get(AuditChainWatermark, WATERMARK_ROW_ID)
    if row is None:
        raise RuntimeError("audit_chain_watermark singleton is missing")
    row.total_rows = total_rows
    row.latest_hash = latest_hash
    row.signature = _watermark_hmac(total_rows, latest_hash)
    row.updated_at = datetime.now(timezone.utc)
    session.add(row)


@dataclass(frozen=True)
class _WatermarkSnapshot:
    """Watermark values copied out of the ORM row at read time.

    A copy, not the live ``AuditChainWatermark`` object: a writer in the same
    session mutates that object in place on every append, so comparing against
    it after a walk would compare against a later head than the one read.
    """

    total_rows: int
    latest_hash: Optional[str]


def _load_watermark(session: Session) -> tuple[Optional[_WatermarkSnapshot], Optional[str]]:
    """Load the watermark and say why it can't be trusted, if it can't.

    The error is ``None`` when the row is absent (callers decide whether that
    matters), ``"unsigned"`` when it was never signed, and ``"signature
    mismatch"`` when its HMAC doesn't verify.
    """
    import hmac

    from backend.models.audit.chain_watermarks import WATERMARK_ROW_ID

    watermark = session.get(AuditChainWatermark, WATERMARK_ROW_ID)
    if watermark is None:
        return None, None
    snapshot = _WatermarkSnapshot(
        total_rows=watermark.total_rows,
        latest_hash=watermark.latest_hash,
    )
    if watermark.signature is None:
        return snapshot, "unsigned"
    expected_signature = _watermark_hmac(snapshot.total_rows, snapshot.latest_hash)
    if not hmac.compare_digest(expected_signature, watermark.signature):
        return snapshot, "signature mismatch"
    return snapshot, None


def read_signed_chain_watermark(session: Session) -> Optional[tuple[int, Optional[str]]]:
    """Return ``(total_rows, latest_hash)`` when the watermark's signature verifies.

    ``None`` when the row is missing, unsigned, or its HMAC does not match, so a
    caller never trusts counts an attacker could have rewritten with raw SQL.
    """
    watermark, error = _load_watermark(session)
    if watermark is None or error is not None:
        return None
    return watermark.total_rows, watermark.latest_hash


def validate_chain_watermark(
    session: Session,
    *,
    total_rows: int,
    latest_hash: Optional[str],
    require_signed: bool = False,
) -> Optional[str]:
    """Return an integrity error when the persisted chain head is inconsistent."""
    watermark, error = _load_watermark(session)
    return _watermark_issue(
        watermark,
        error,
        total_rows=total_rows,
        latest_hash=latest_hash,
        require_signed=require_signed,
    )


def _watermark_issue(
    watermark: Optional[_WatermarkSnapshot],
    error: Optional[str],
    *,
    total_rows: int,
    latest_hash: Optional[str],
    require_signed: bool,
) -> Optional[str]:
    """Compare an already-loaded watermark against a walked chain head."""
    if watermark is None:
        return "audit_chain_watermark singleton is missing" if require_signed else None
    if error == "signature mismatch" or (error == "unsigned" and require_signed):
        return f"audit_chain_watermark {'is unsigned' if error == 'unsigned' else error}"
    if watermark.total_rows != total_rows or watermark.latest_hash != latest_hash:
        return (
            "audit_chain_watermark head mismatch: "
            f"walked {total_rows} rows with head {latest_hash!r}; "
            f"watermark expects {watermark.total_rows} rows with head "
            f"{watermark.latest_hash!r}"
        )

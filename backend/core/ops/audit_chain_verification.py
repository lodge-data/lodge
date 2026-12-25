"""Streaming column-projection verification for the audit log hash chain."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import func as _func
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.models.audit.logs import AuditLog


@dataclass(frozen=True)
class VerifyResult:
    """Outcome of :func:`verify_chain`.

    ``total_rows`` / ``verified_rows`` = chain length + count
    up to the first tamper. ``first_tamper_id`` points at the
    row whose stored hash disagrees with the recomputation.
    When ``ok=True`` every row verified.

    ``status`` distinguishes ``"verified"`` (the entire chain
    walked cleanly AND matches the watermark), ``"tampered"`` (a
    row's hash didn't match — see ``first_tamper_*`` for the
    pointer), and ``"truncated"`` (the chain walked cleanly but
    the watermark says there should be more rows or a different
    head, indicating tail deletion).
    """

    ok: bool
    total_rows: int
    verified_rows: int
    first_tamper_id: Optional[uuid.UUID]
    first_tamper_reason: Optional[str]
    status: str = "verified"


def verify_chain(session: Session, *, batch_size: int = 1000) -> VerifyResult:
    """Walk the full audit log in insertion order, recomputing each row's hash.

    Streams lightweight column tuples via ``yield_per`` rather than hydrating
    full SQLModel ORM instances, keeping memory O(batch_size) and avoiding
    per-row ORM instrumentation overhead on large audit tables.
    """
    import backend.core.ops.audit_chain as audit_chain

    watermark, watermark_error = audit_chain._load_watermark(session)
    row_limit = watermark.total_rows if watermark is not None and watermark_error is None else None
    stmt = (
        sa_select(
            col(AuditLog.id),
            col(AuditLog.created_at),
            col(AuditLog.actor_email),
            col(AuditLog.actor_user_id),
            col(AuditLog.details),
            col(AuditLog.event_type),
            col(AuditLog.ip_address),
            col(AuditLog.outcome),
            col(AuditLog.target_id),
            col(AuditLog.target_type),
            col(AuditLog.tenant_id),
            col(AuditLog.user_agent),
            col(AuditLog.prev_hash),
            col(AuditLog.row_hash),
        )
        .order_by(col(AuditLog.created_at).asc(), col(AuditLog.id).asc())
        .execution_options(yield_per=batch_size)
    )
    prev_hash: Optional[str] = None
    verified = 0
    tamper: Optional[VerifyResult] = None
    rows = session.execute(stmt)
    try:
        for row in rows:
            if row_limit is not None and verified >= row_limit:
                break
            tamper = _row_tamper_result(session, row, prev_hash, verified, audit_chain)
            if tamper is not None:
                break
            prev_hash = row.row_hash
            verified += 1
    finally:
        rows.close()
    if tamper is not None:
        return tamper

    watermark_issue = audit_chain._watermark_issue(
        watermark,
        watermark_error,
        total_rows=verified,
        latest_hash=prev_hash,
        require_signed=False,
    )
    if watermark_issue is not None:
        status = "tampered" if "signature mismatch" in watermark_issue else "truncated"
        return VerifyResult(
            ok=False,
            status=status,
            total_rows=verified,
            verified_rows=verified,
            first_tamper_id=None,
            first_tamper_reason=watermark_issue,
        )
    return VerifyResult(
        ok=True,
        status="verified",
        total_rows=verified,
        verified_rows=verified,
        first_tamper_id=None,
        first_tamper_reason=None,
    )


def _row_tamper_result(
    session: Session,
    row: Any,
    prev_hash: Optional[str],
    verified: int,
    audit_chain: Any,
) -> Optional[VerifyResult]:
    """Return a ``tampered`` result when ``row`` breaks the chain, else ``None``."""
    if row.prev_hash != prev_hash:
        reason = f"prev_hash mismatch: expected {prev_hash!r}, stored {row.prev_hash!r}"
    elif row.row_hash != audit_chain.compute_row_hash(prev_hash, row):
        reason = "row_hash mismatch: stored hash doesn't match recomputed canonical payload"
    else:
        return None
    remaining = _count_remaining_from(session, row)
    return VerifyResult(
        ok=False,
        status="tampered",
        total_rows=verified + remaining,
        verified_rows=verified,
        first_tamper_id=row.id,
        first_tamper_reason=reason,
    )


def _count_remaining_from(session: Session, start_row: Any) -> int:
    """Count rows at and after ``start_row`` in chain order."""
    stmt = (
        select(_func.count())
        .select_from(AuditLog)
        .where(
            (AuditLog.created_at > start_row.created_at)
            | ((AuditLog.created_at == start_row.created_at) & (AuditLog.id >= start_row.id))
        )
    )
    return int(session.execute(stmt).scalar() or 0)


__all__ = ["VerifyResult", "verify_chain"]

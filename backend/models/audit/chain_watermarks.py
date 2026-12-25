"""Single-row anchor table for the audit-chain head.

The hash chain in :mod:`backend.core.ops.audit_chain` defends against
mutations and middle-row deletions: any tamper inside the visible
chain is detected because the next row's ``prev_hash`` won't match
the rebuilt hash. The chain alone CANNOT detect tail truncation —
deleting the last N rows leaves the remaining N-N rows internally
consistent, and the verifier walks them to the end without noticing
the missing tail.

This table records the head as observed at the most recent
authorized write. Every chain-aware insert advances both fields in
the same advisory-locked transaction. The verifier compares the
walked chain against the stored watermark: if the walked count is
LESS than ``total_rows`` or the walked head differs from
``latest_hash``, the tail has been truncated.

Single-row by convention — the table is keyed on a fixed UUID so
``UPDATE`` on the existing row is the only legitimate write path.
The migration creates the row with id ``00000000-0000-0000-0000-
000000000001`` and backfills from the existing audit log.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime
from sqlmodel import Field, SQLModel

# Singleton row id. Hardcoded so callers can ``session.get(...)``
# without scanning the table; the migration writes exactly this row
# and there's never a second one.
WATERMARK_ROW_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


class AuditChainWatermark(SQLModel, table=True):
    """Persistent record of the chain head as of the last authorized
    write. See module docstring for the tamper-detection contract.

    Not :class:`UUIDMixin` because the singleton id is constant —
    overriding the default-factory keeps the row reachable by id.
    Not :class:`TimestampMixin` because we only care about
    ``updated_at``; the row is created exactly once at migration time
    and never deleted.
    """

    __tablename__ = "audit_chain_watermark"

    id: uuid.UUID = Field(default=WATERMARK_ROW_ID, primary_key=True)
    # Total number of audit_log rows present at the last advance.
    # Compared against the verifier's walked count to detect tail
    # truncation.
    total_rows: int = Field(default=0)
    # ``row_hash`` of the most recently inserted audit_log row, or
    # ``None`` when the chain is empty (no audit events ever written).
    latest_hash: Optional[str] = Field(default=None, max_length=128)
    # HMAC-SHA256 of ``f"{total_rows}|{latest_hash or ''}"`` keyed on
    # ``LODGE_SECRET_KEY``. Defends against an attacker with raw
    # SQL access who deletes the tail AND updates this row to match
    # — they'd need the secret to forge a valid signature. ``None``
    # is permitted ONLY for rows backfilled by migration 0100; the
    # very next ``advance_chain_watermark`` call rewrites it. The
    # verifier treats ``None`` as legacy / not-yet-signed and emits
    # a warning instead of "truncated", so an existing deployment
    # doesn't flip to red on the first read after the migration.
    signature: Optional[str] = Field(default=None, max_length=128)
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

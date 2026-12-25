"""Deliberate ``audit_log`` tampering for tests.

Migration 0887 refuses DELETE, TRUNCATE, and hashed-column UPDATE on
``audit_log`` unless the transaction set ``lodge.audit_chain_repair``. Tests
that simulate tampering, or reset the table, open the guard for exactly the
statements inside this block and close it again afterwards. Closing it matters:
the per-test session keeps one outer transaction, so a flag left on would also
cover the code under test and hide whether it opens the guard itself.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ops.audit_chain_maintenance import (
    CHAIN_REPAIR_SETTING,
    allow_chain_rewrites,
)
from backend.models.audit.chain_watermarks import WATERMARK_ROW_ID, AuditChainWatermark

_CLOSE_GUARD_SQL = text(f"SELECT set_config('{CHAIN_REPAIR_SETTING}', '', true)")


@contextmanager
def audit_chain_tampering(session: Session) -> Iterator[None]:
    """Let the enclosed statements delete or rewrite ``audit_log`` rows.

    ORM changes must be flushed (or committed) inside the block, because the
    trigger checks the flag when the statement reaches the database.
    """
    allow_chain_rewrites(session)
    yield
    session.execute(_CLOSE_GUARD_SQL)


def reset_audit_chain(session: Session) -> None:
    """Empty ``audit_log`` and zero the watermark, then commit."""
    with audit_chain_tampering(session):
        session.execute(text("DELETE FROM audit_log"))
    watermark = session.get(AuditChainWatermark, WATERMARK_ROW_ID) or AuditChainWatermark(
        id=WATERMARK_ROW_ID, total_rows=0
    )
    watermark.total_rows = 0
    watermark.latest_hash = None
    watermark.signature = None
    watermark.updated_at = datetime.now(timezone.utc)
    session.add(watermark)
    session.commit()

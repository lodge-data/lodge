"""Shared steps of a destructive resolution reset: checkpoints, tenant scope, compaction."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col

from backend.core.db.owner_operations import maintenance_connection


def compact_reset_tables(
    session: Session,
    *,
    checkpoint: Callable[[], None] | None,
) -> None:
    session.commit()
    # VACUUM and CHECKPOINT need the schema owner and cannot run in a
    # transaction, so they use the owner's autocommit maintenance connection.
    with maintenance_connection() as connection:
        for statement in (
            "CHECKPOINT",
            "VACUUM (FULL, ANALYZE) entity_resolution_decisions",
            "VACUUM (ANALYZE) entity_resolution_candidates",
            "VACUUM (ANALYZE) entity_resolution_checkpoints",
        ):
            if checkpoint is not None:
                checkpoint()
            connection.execute(text(statement))


def reset_checkpoint(callback: Callable[[], None] | None) -> None:
    """Give the caller (a cancellable worker) a chance to stop between steps."""

    if callback is not None:
        callback()


def where_tenant(statement: Any, model: Any, tenant_id: uuid.UUID | None) -> Any:
    """``statement`` limited to ``tenant_id``'s rows, NULL meaning tenantless."""

    column = col(model.tenant_id)
    return statement.where(column.is_(None) if tenant_id is None else column == tenant_id)


__all__ = ["compact_reset_tables", "reset_checkpoint", "where_tenant"]

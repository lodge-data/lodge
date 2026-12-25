"""Dispatch metadata the ``entities`` asset reads: the backing execution id,
the requested chunk window, and the operator-cancel check."""

from __future__ import annotations

import uuid
from typing import Any, Callable, Mapping

from sqlmodel import col, select

from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus


def asset_graph_execution_id(metadata: Mapping[str, Any]) -> uuid.UUID | None:
    raw = (metadata or {}).get("asset_graph_execution_id")
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def requested_chunk_tokens(metadata: Mapping[str, Any]) -> int | None:
    """The per-batch re-chunk window a dispatcher requested via ``metadata``.

    The foundry batch runner threads ``{"max_chunk_tokens": N}`` through the
    ``entities`` dispatch; the sensor path passes no such key, so this returns
    None and the extractor falls back to the ``extraction_chunk_size_tokens``
    setting. A non-positive or unparseable value is treated as "unset" so a
    malformed metadata blob never shrinks the window to zero."""
    raw = (metadata or {}).get("max_chunk_tokens")
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def cancel_checker(
    session: Any,
    execution_id: uuid.UUID | None,
    *,
    document_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> Callable[[], bool] | None:
    if execution_id is None:
        return None

    def _should_cancel() -> bool:
        stmt = (
            select(AssetGraphExecution.status)
            .where(col(AssetGraphExecution.id) == execution_id)
            .where(col(AssetGraphExecution.asset_key) == "entities")
            .where(col(AssetGraphExecution.partition_key) == str(document_id))
        )
        if tenant_id is None:
            stmt = stmt.where(col(AssetGraphExecution.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(AssetGraphExecution.tenant_id) == tenant_id)
        status = session.execute(stmt).scalar_one_or_none()
        return status == AssetGraphExecutionStatus.CANCELLED

    return _should_cancel


__all__ = ["asset_graph_execution_id", "cancel_checker", "requested_chunk_tokens"]

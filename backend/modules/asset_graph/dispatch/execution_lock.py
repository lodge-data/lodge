"""Canonical serialization key and lock for asset execution queue rows."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.asset_graph.core.types import AssetKey


def execution_dedupe_key(
    asset_key: AssetKey,
    partition_key: Optional[str],
    tenant_id: Optional[uuid.UUID],
) -> str:
    branch_id = current_project_branch_id()
    return (
        f"{tenant_id or 'legacy'}\x1f{branch_id or 'main'}\x1f{asset_key}\x1f{partition_key or ''}"
    )


def lock_execution_dedupe(session: Session, dedupe_key: str) -> None:
    """Serialize every execution lookup before acquiring its row lock."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:dedupe_key, 0))"),
            {"dedupe_key": dedupe_key},
        )


__all__ = ["execution_dedupe_key", "lock_execution_dedupe"]

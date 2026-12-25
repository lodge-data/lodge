"""Tracking table for the one-shot blocknote → docx migration.

Persisted as a SQLModel so the script + tests use the same shape;
migration 0186 builds the table.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Literal, Optional

from sqlmodel import Field, SQLModel

DocumentWorkspaceMigrationStatus = Literal["pending", "succeeded", "failed"]
DocumentWorkspaceMigrationPath = Literal["source_bytes", "pandoc"]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DocumentWorkspaceMigrationState(SQLModel, table=True):
    """Per-workspace record of the BlockNote → docx migration.

    Rows are created lazily by ``migrate_blocknote_to_docx.py`` on the
    first attempt for a workspace. ``status`` advances from pending →
    succeeded (or failed). Re-runs skip ``succeeded`` rows and retry
    ``failed`` ones with the prior error preserved for diagnostics.
    """

    __tablename__ = "document_workspace_migration_state"

    workspace_id: uuid.UUID = Field(primary_key=True)
    status: str = Field(max_length=16)
    path: Optional[str] = Field(default=None, max_length=32)
    attempted_at: datetime = Field(
        default_factory=_utcnow,
        sa_column_kwargs={"nullable": False},
    )
    succeeded_at: Optional[datetime] = Field(default=None)
    error: Optional[str] = Field(default=None)

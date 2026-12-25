"""The data version of a project's cached reads.

``read_cache_changes`` is written by statement-level triggers
(``backend.migrations.read_version_triggers``) on every table an entity read
reads: one row per project and transaction that changed any of them. A project's
version is ``(max(id), count(*))`` over its rows (``modules/ontology/read_cache``);
any committed write moves it. The log is compacted by replacing a project's rows
with one new row, which also moves the version.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Column, DateTime, Identity, Index, text
from sqlalchemy.dialects.postgresql import UUID
from sqlmodel import Field, SQLModel


class ReadCacheChange(SQLModel, table=True):
    """One transaction's change to a project's cached-read inputs."""

    __tablename__ = "read_cache_changes"
    __table_args__ = (
        Index("ix_read_cache_changes_project", "project_id", "id"),
        Index("uq_read_cache_changes_project_xact", "project_id", "xact_id", unique=True),
    )

    id: Optional[int] = Field(
        default=None, sa_column=Column(BigInteger, Identity(always=False), primary_key=True)
    )
    project_id: uuid.UUID = Field(sa_column=Column(UUID(as_uuid=True), nullable=False))
    xact_id: int = Field(
        sa_column=Column(
            BigInteger, nullable=False, server_default=text("(pg_current_xact_id()::text)::bigint")
        )
    )
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    )


__all__ = ["ReadCacheChange"]

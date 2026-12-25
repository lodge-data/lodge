"""File-as-first-class for delta-aware DataTable storage.

Until now ``data_table_transactions``
implicitly owned exactly one parquet via ``parquet_object_key`` —
fine when every commit was a full snapshot, but broken the moment
we wanted append/upsert deltas (a single transaction needs to
register multiple files: a delete-vector AND a new-rows file, for
upsert).

This module declares :class:`DataTableFile`, modelled directly on
DuckLake's ``ducklake_data_file`` table (see
``~/references/ducklake/src/storage/ducklake_metadata_manager.cpp``
around line 183), with a few Iceberg additions where DuckLake is
thin (``content`` discriminator for delete files, ``equality_ids``
for forward-compat with merge-on-read).

Lifecycle: a file is "live at transaction S" iff
``begin_transaction_id <= S AND
(end_transaction_id IS NULL OR end_transaction_id > S)``. Snapshots
close every prior file by setting their ``end_transaction_id``;
appends close nothing; upserts close the row-bearing file via a
position-delete sibling rather than touching ``end_transaction_id``.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

CONTENT_DATA = "data"
CONTENT_DELETE = "delete"
ALLOWED_CONTENT_KINDS = frozenset({CONTENT_DATA, CONTENT_DELETE})


class DataTableFile(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One parquet file backing (some of) a DataTable's rows.

    Active at snapshot S iff ``begin_transaction_id <= S AND
    (end_transaction_id IS NULL OR end_transaction_id > S)``. The
    read path planner unions every active file's contents and (when
    ``content == "delete"``) applies position-delete vectors before
    answering a query.
    """

    __tablename__ = "data_table_files"
    __table_args__ = (
        # Hot lookup: list active files for table T at snapshot S.
        Index(
            "ix_data_table_files_active",
            "datatable_id",
            "begin_transaction_id",
            "end_transaction_id",
        ),
        CheckConstraint(
            "content IN ('data', 'delete')",
            name="ck_data_table_files_content",
        ),
    )

    datatable_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_tables.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    content: str = Field(max_length=16)
    parquet_object_key: str = Field(max_length=512)
    # BigInteger throughout: an append-heavy DataTable accumulates
    # files (and their row counts) past 2^31 over time even with
    # compaction; cheap to size up now, painful later.
    row_count: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    size_bytes: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    begin_transaction_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_table_transactions.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    end_transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("data_table_transactions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    file_order: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    row_id_start: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    equality_ids: Optional[list[int]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    metadata_json: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )


class DataTableStats(ProjectBranchMixin, SQLModel, table=True):
    """Per-DataTable rolling counters.

    Updated atomically with each commit so reads of "how many rows"
    don't have to scan files. Mirrors DuckLake's
    ``ducklake_table_stats`` (see
    ``~/references/ducklake/src/storage/ducklake_metadata_manager.cpp``
    around line 188); ``next_row_id`` is the row-id allocator that
    lets multi-file appends assign ``row_id_start`` without a
    Postgres sequence per table.
    """

    __tablename__ = "data_table_stats"

    # FK + PK both expressed via sa_column; passing primary_key on
    # the Field at the same time as sa_column raises in SQLModel.
    datatable_id: uuid.UUID = Field(
        sa_column=Column(
            "datatable_id",
            ForeignKey("data_tables.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
    )
    tenant_id: Optional[uuid.UUID] = Field(default=None, index=True)
    record_count: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    next_row_id: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    total_size_bytes: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    active_file_count: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    # TimestampMixin is omitted — this is mutable hot-path state, no
    # benefit to per-row created_at. updated_at would only be useful
    # for a sanity probe; the transaction log is the audit surface.

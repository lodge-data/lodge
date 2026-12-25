"""Per-transaction commit ledger for DataTables.

Every materialization of a DataTable
(manual upload, connector resync, future append/upsert) writes a
Parquet snapshot to object storage and records a transaction row
pointing at it. Postgres remains the live query path for now —
the transactional ledger is the foundation for time-travel reads,
branching, and the eventual Parquet-as-source-of-truth
flip when the live projection becomes a query cache.

The ledger is append-only and supports branch-aware time-travel reads.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Column, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

# Allowed values for `transaction_type`. Snapshot is today's
# DROP+CREATE-equivalent (full replacement). Append + upsert are
# wired in later; the column type is widened here so a future
# migration doesn't need to touch the schema.
TRANSACTION_TYPE_SNAPSHOT = "snapshot"
TRANSACTION_TYPE_APPEND = "append"
TRANSACTION_TYPE_UPSERT = "upsert"
ALLOWED_TRANSACTION_TYPES = frozenset(
    {TRANSACTION_TYPE_SNAPSHOT, TRANSACTION_TYPE_APPEND, TRANSACTION_TYPE_UPSERT}
)


class DataTableTransaction(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One materialization event for a DataTable.

    Every committed transaction owns a Parquet blob in object
    storage at ``parquet_object_key`` containing the rows that
    landed in this commit. Snapshot transactions hold the
    full table; append/upsert hold only the delta.

    ``parent_transaction_id`` linearises the history — null on
    the first transaction, otherwise the prior commit on the same
    DataTable. Branching introduces fan-out by allowing
    multiple children of the same parent, which is why the FK
    points to a sibling commit rather than a contiguous integer.

    ``idempotency_key`` is unique per (datatable, key) so a
    connector retry that re-emits the same logical commit
    short-circuits at the partial unique index. Snapshot
    transactions seed it with the source bytes' content_hash;
    append/upsert seed it with a deterministic
    source-cursor digest.
    """

    __tablename__ = "data_table_transactions"
    __table_args__ = (
        # Hot lookup: "what's the latest transaction for this
        # datatable" — covered by descending committed_at scan.
        Index(
            "ix_data_table_transactions_datatable_committed",
            "datatable_id",
            "committed_at",
        ),
        # Idempotency contract: a connector retry that re-emits
        # the same logical commit collapses to a no-op at the DB
        # layer. Partial so legacy rows without a key (theoretical
        # — we always set one) don't collide.
        UniqueConstraint(
            "datatable_id",
            "idempotency_key",
            "project_branch_id",
            name="uq_dtt_datatable_idempotency",
            postgresql_nulls_not_distinct=True,
        ),
    )

    datatable_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_tables.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    parent_transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("data_table_transactions.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    transaction_type: str = Field(max_length=16)
    # Engine-specific storage reference for this commit's data. For native
    # (Parquet-snapshot) tables this is the object-storage key of the data
    # blob. For ``storage_format == "iceberg"`` tables it is a scheme-qualified
    # ``iceberg://{namespace}/{table}`` reference that is NOT an object key and
    # is never fetched: Iceberg reads resolve the physical table from
    # ``(project_id, datatable_id)`` and pin ``iceberg_snapshot_id``. The
    # ``iceberg://`` scheme makes the value self-identifying so a consumer that
    # expects a real key fails loudly rather than silently. (Field name retained
    # for native back-compat; engine readers dispatch on ``storage_format``.)
    parquet_object_key: str = Field(max_length=512)
    row_count: int = Field(default=0)
    # Full logical table size after this commit. Older rows may be NULL; the
    # history API reconstructs native snapshot/append/upsert totals when it can.
    effective_row_count: Optional[int] = Field(
        default=None,
        sa_column=Column(BigInteger, nullable=True),
    )
    committed_at: datetime = Field(nullable=False)  # type: ignore[call-overload]
    committed_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    schema_snapshot: list[dict] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False),
    )
    idempotency_key: str = Field(max_length=128, index=True)
    #: ``snapshot_fingerprint`` of a snapshot's rows; lets an identical re-commit
    #: keep this transaction instead of writing a new one. NULL for appends,
    #: upserts and snapshots written before fingerprints existed.
    content_fingerprint: Optional[str] = Field(default=None, max_length=64)
    # Operator-set commit message ("pre-Q1 review"). Optional.
    message: Optional[str] = Field(default=None, sa_column=Column(Text))
    # Iceberg snapshot id this commit produced, for ``storage_format ==
    # "iceberg"`` tables. NULL on native (Parquet-snapshot) transactions.
    # Time-travel reads map a Lodge ``transaction_id`` to this Iceberg
    # snapshot to pin the scan. BIGINT — Iceberg snapshot ids are 64-bit.
    iceberg_snapshot_id: Optional[int] = Field(
        default=None,
        sa_column=Column(BigInteger, nullable=True),
    )
    # Optional object-storage key for the exact rows committed by this
    # transaction when the table engine's primary pointer is not itself a row
    # blob. Native transactions already use ``parquet_object_key`` for this.
    # Iceberg append transactions set this to a small append-delta parquet so
    # live consumers can incrementally update without scanning the
    # full Iceberg snapshot.
    delta_object_key: Optional[str] = Field(default=None, max_length=512)


class DataTableTransactionRead(SQLModel):
    """API read shape. Internal-only fields are dropped:

    - ``tenant_id``: scoping concern; clients only ever see their
      own tenant's data, no need to surface the id.
    - ``parquet_object_key``: bucket-internal storage path. Surfacing
      it would let a curious caller enumerate the object-storage
      namespace layout even when bucket policy is otherwise
      restrictive.
    - ``idempotency_key``: when the snapshot path seeded it from the
      content_hash, this would leak the SHA-256 of every commit's
      bytes. A user could submit known bytes and compare hashes to
      probe whether the same dataset exists in another readable
      project — a tenant-information-leak in multi-project setups.
    """

    id: uuid.UUID
    datatable_id: uuid.UUID
    parent_transaction_id: Optional[uuid.UUID] = None
    transaction_type: str
    row_count: Optional[int] = None
    effective_row_count: Optional[int] = None
    is_current: bool = False
    committed_at: datetime
    committed_by: Optional[uuid.UUID] = None
    schema_snapshot: list[dict]
    message: Optional[str] = None
    created_at: datetime

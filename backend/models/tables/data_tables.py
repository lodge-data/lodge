"""Data table model for tracking uploaded structured data."""

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import field_validator
from sqlalchemy import Column, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ArchiveMixin, TenantMixin, TimestampMixin, UUIDMixin

# Storage engine for a DataTable's row data. ``native`` is the hand-rolled
# Parquet-snapshot + position-delete format (the original engine). ``iceberg``
# routes writes/reads through the Apache Iceberg table format. The discriminator
# lets both engines coexist during the migration; new tables pick their engine
# at creation (see ``create_table_from_dataframe``), existing rows stay native.
STORAGE_FORMAT_NATIVE = "native"
STORAGE_FORMAT_ICEBERG = "iceberg"


class DataTable(UUIDMixin, TimestampMixin, TenantMixin, ArchiveMixin, SQLModel, table=True):
    """Tracks a user-uploaded or connector-synced structured data table.

    Each DataTable corresponds to a real Postgres table with a sanitized name
    scoped to the project: data_{project_id_short}_{table_name}.
    """

    __tablename__ = "data_tables"
    __table_args__ = (
        Index(
            "uq_data_tables_project_content_hash",
            "project_id",
            "content_hash",
            "project_branch_id",
            unique=True,
            postgresql_where=text("content_hash IS NOT NULL AND archived_at IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    display_name: str = Field(max_length=256)
    pg_table_name: str = Field(max_length=128, unique=True)
    columns: list[dict] = Field(default_factory=list, sa_column=Column(JSONB))
    row_count: int = Field(default=0)
    source_filename: str = Field(default="", max_length=512)
    #: Which Lodge surface created the table, set server-side at creation and
    #: never from caller-supplied names: ``upload`` for a file a person uploaded
    #: (``POST /api/tables/upload`` or promoting a Library file) and
    #: ``pipeline_function`` for inline pipeline
    #: function outputs. NULL means any other producer. Writes that replace a
    #: table's rows on behalf of one producer check this, never the filename.
    producer_kind: Optional[str] = Field(default=None, max_length=32)
    #: The producing instance within ``producer_kind``; for pipeline function
    #: outputs, ``"<definition_id>:<node_key>"``.
    producer_ref: Optional[str] = Field(default=None, max_length=256)
    status: str = Field(default="active", max_length=32)
    # Source lineage so the future tables admin view can group by connector.
    connector_config_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="connector_configs.id", index=True
    )
    source_path: Optional[str] = Field(default=None, max_length=2048)
    # Optional Document linkage so a DataTable surfaces in unified listings.
    document_id: Optional[uuid.UUID] = Field(default=None, foreign_key="documents.id")
    # Operator-pinned canonical column list. When set, every new schema
    # snapshot is compared against this; drift triggers an event and
    # surfaces on the table's info page. NULL means "no expectations
    # declared yet" — no drift signal.
    expected_schema: Optional[list[dict]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    # Operator-supplied per-column type
    # overrides applied on the *next* transaction. Shape:
    # {"column_name": "BIGINT" | "DOUBLE PRECISION" | "BOOLEAN" |
    # "TIMESTAMP" | "TEXT"}. Inference (`_detect_pg_type`) happens
    # first; overrides win when present and the column dtype can
    # be coerced cleanly. NULL / empty dict means "no overrides
    # — use inferred types as-is", which is the legacy behaviour.
    schema_overrides: Optional[dict] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    # Object-storage key for the datatable's parquet
    # archive. ``None`` for tables that haven't been archived
    # (the default, and every live table). When set, the
    # parquet blob at this key contains a point-in-time snapshot
    # of the rows in ``pg_table_name``. Reading rows back from the
    # archive (tiered-read layer) is handled elsewhere; today the
    # column is the audit / cold-storage signal that operators
    # inspect before hard-deleting the backing table.
    archived_parquet_key: Optional[str] = Field(default=None, max_length=512)
    # SHA-256 hex of the parsed source bytes
    # for ingest idempotency. A connector retry that re-emits the same
    # bytes hits the unique partial index ``(project_id, content_hash)
    # WHERE content_hash IS NOT NULL AND archived_at IS NULL`` and
    # short-circuits at the worker before re-running the COPY.
    # ``None`` for rows ingested before the async worker landed.
    content_hash: Optional[str] = Field(default=None, max_length=64, index=True)
    # Pointer to the most recent committed
    # transaction (Parquet snapshot) for this DataTable. NULL on rows
    # that predate transactional storage; populated on every
    # materialization via the new commit_snapshot helper. The live
    # Postgres projection is a cache of the rows referenced by this
    # transaction's parquet blob — time-travel reads pivot off this
    # column to find the "current" transaction and walk backwards via
    # parent_transaction_id. ON DELETE SET NULL so a transaction
    # cleanup never leaves the pointer dangling at a missing row.
    live_transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey(
                "data_table_transactions.id",
                ondelete="SET NULL",
                # Break the create/drop ordering cycle with
                # data_table_transactions.datatable_id. ``use_alter``
                # tells SQLAlchemy to add this FK via a post-create
                # ALTER TABLE so metadata.create_all + drop_all can
                # sort tables. Production migrations stay correct
                # because the FK still gets created; only the order
                # in which SQLAlchemy emits CREATE statements changes.
                use_alter=True,
                # Matches the auto-generated name Postgres assigned
                # in migration 0160's add_column inline FK so the
                # in-memory metadata's drop_all targets the same
                # constraint that exists on a migrated dev/prod DB.
                name="data_tables_live_transaction_id_fkey",
            ),
            nullable=True,
        ),
    )
    # Optional default merge key for ``commit_upsert``. Stored
    # as a list of column names — Lodge's column ids are positional
    # today (stable ids are not yet available), so name-keying is the
    # stable interface. NULL means "no default" — every upsert call
    # has to pass ``key_columns=`` explicitly.
    pk_columns: Optional[list[str]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    # Storage engine discriminator (``native`` | ``iceberg``). Defaults to
    # ``native`` so every existing row and every table created while the
    # Iceberg engine is disabled keeps the original behaviour. New tables are
    # stamped ``iceberg`` only when ``iceberg_enabled`` AND
    # ``new_table_storage_format == "iceberg"``.
    storage_format: str = Field(default=STORAGE_FORMAT_NATIVE, max_length=16)


class DataTableRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID] = None
    display_name: str
    columns: list[dict]
    column_count: Optional[int] = None
    row_count: Optional[int] = None
    source_filename: str
    status: str
    connector_config_id: Optional[uuid.UUID] = None
    source_path: Optional[str] = None
    document_id: Optional[uuid.UUID] = None
    expected_schema: Optional[list[dict]] = None
    schema_overrides: Optional[dict] = None
    # Surface the archive stamp so operator tooling can
    # check "has this been archived?" via the read endpoint
    # before invoking the destructive DELETE /api/tables/{id}.
    archived_parquet_key: Optional[str] = None
    content_hash: Optional[str] = None
    live_transaction_id: Optional[uuid.UUID] = None
    storage_format: str = STORAGE_FORMAT_NATIVE
    iceberg_maintenance: Optional[dict[str, Any]] = None
    archived_at: Optional[datetime] = None

    # Hide Lodge-internal columns (``__row_id`` today; future
    # plumbing columns layer on the same prefix convention) from
    # every user-facing read of a DataTable. The column still exists
    # in the underlying Parquet + Postgres metadata; this is purely
    # a presentation filter so spreadsheet bind dialogs, agent
    # context, and admin tools don't render plumbing as user data.
    @field_validator("columns", mode="before")
    @classmethod
    def _hide_internal_columns(cls, value: Any) -> Any:
        if not isinstance(value, list):
            return value
        from backend.core.tables.ingestion.core import is_internal_column

        return [
            c for c in value if not (isinstance(c, dict) and is_internal_column(c.get("name", "")))
        ]

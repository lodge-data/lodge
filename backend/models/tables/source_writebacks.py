"""One attempt to write a value edited in Lodge back to the source cell it came from.

A row is appended for every source cell an edit reaches, whatever happened:
the cell was written, the write was refused because the source changed, the
source was overwritten under the mapping's "Lodge edit wins" policy, or the
value could not be written and the edit was kept in Lodge only. The last kind
is the list of values that currently differ from their source; a retry plans
the record's current value against this mapping again.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, Column, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

#: The source cell now holds the Lodge value.
STATUS_WRITTEN = "written"
#: The source holds a value Lodge has not read; nothing was written anywhere.
STATUS_CONFLICT_REFUSED = "conflict_refused"
#: The source had changed and was overwritten ("Lodge edit wins").
STATUS_OVERWRITTEN = "overwritten"
#: The value could not be written; the edit was refused.
STATUS_REFUSED = "refused"
#: The value could not be written; the edit was kept in Lodge only.
STATUS_NOT_WRITTEN = "not_written"
#: The source takes the edit once a setup step is done (an edit permission, a
#: reconnect, a column to pick): the edit is kept in Lodge and written then.
STATUS_QUEUED = "queued"
#: Edits not yet in their source: retried by a person, or written automatically.
OPEN_STATUSES = (STATUS_NOT_WRITTEN, STATUS_QUEUED)
SOURCE_WRITEBACK_STATUSES = frozenset(
    {
        STATUS_WRITTEN,
        STATUS_CONFLICT_REFUSED,
        STATUS_OVERWRITTEN,
        STATUS_REFUSED,
        STATUS_NOT_WRITTEN,
        STATUS_QUEUED,
    }
)


class SourceWriteback(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """The audit record of one source-cell write-back attempt."""

    __tablename__ = "source_writebacks"
    __table_args__ = (
        Index("ix_source_writebacks_project_created", "project_id", "created_at"),
        Index("ix_source_writebacks_entity", "entity_id", "property_name"),
        Index(
            "ix_source_writebacks_open",
            "mapping_id",
            "created_at",
            postgresql_where=text("status = 'not_written' AND resolved_at IS NULL"),
        ),
        # The queue the scheduler writes once its source takes the edits.
        Index(
            "ix_source_writebacks_queued",
            "project_id",
            "mapping_id",
            postgresql_where=text("status = 'queued' AND resolved_at IS NULL"),
        ),
        # Each foreign key is indexed so deleting its target finds the rows.
        *(
            Index(
                f"ix_source_writebacks_{column}",
                column,
                postgresql_where=text(f"{column} IS NOT NULL"),
            )
            for column in ("source_datatable_id", "connector_id", "actor_id", "resolved_by")
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    #: The branch the edit was made on; ``None`` for Main.
    project_branch_id: Optional[uuid.UUID] = Field(default=None)
    mapping_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="SET NULL"), index=True
        ),
    )
    entity_id: Optional[uuid.UUID] = Field(default=None)
    property_name: str = Field(max_length=256)
    #: The connector-synced table the source cell was read into, when one was found.
    source_datatable_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("data_tables.id", ondelete="SET NULL")),
    )
    source_row_id: Optional[str] = Field(default=None, max_length=128)
    source_column: Optional[str] = Field(default=None, max_length=256)
    connector_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("connector_configs.id", ondelete="SET NULL")),
    )
    connector_type: Optional[str] = Field(default=None, max_length=64)
    #: Plain words for where the cell is ("Site Log / Open Work, F12").
    location: Optional[str] = Field(default=None, sa_column=Column(Text))
    #: The value Lodge last read from the source.
    read_value: Any = Field(default=None, sa_column=Column(JSONB))
    #: The value the edit set in Lodge.
    lodge_value: Any = Field(default=None, sa_column=Column(JSONB))
    #: The value written to (or meant for) the source cell.
    source_value: Any = Field(default=None, sa_column=Column(JSONB))
    #: The source's own value when it differed from ``read_value``.
    source_current_value: Any = Field(default=None, sa_column=Column(JSONB))
    status: str = Field(max_length=32)
    reason: Optional[str] = Field(default=None, sa_column=Column(Text))
    operation_run_id: Optional[uuid.UUID] = Field(default=None)
    #: No person triggered the edit (a rule, a pipeline, a system run): a later
    #: write of it, from the queue or a merge, uses the connection unattended.
    background: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default=text("false"))
    )
    actor_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL")),
    )
    resolved_at: Optional[datetime] = Field(default=None)
    resolved_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL")),
    )


__all__ = [
    "OPEN_STATUSES",
    "SOURCE_WRITEBACK_STATUSES",
    "STATUS_QUEUED",
    "STATUS_CONFLICT_REFUSED",
    "STATUS_NOT_WRITTEN",
    "STATUS_OVERWRITTEN",
    "STATUS_REFUSED",
    "STATUS_WRITTEN",
    "SourceWriteback",
]

"""The exact graph input each function-backed ontology operation run evaluated."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DDL, CheckConstraint, Column, DateTime, ForeignKey, Index, Text, event, text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow

INPUT_SNAPSHOT_TABLE = "ontology_operation_input_snapshots"

#: Every column except ownership and access labels is frozen. A branch merge relabels
#: a promoted run's snapshot to Main and a project tenant move re-stamps
#: ``tenant_id``; nothing else may change. Stated as a whitelist so a column
#: added later is frozen without editing this function. The schema contract also
#: requires the trigger's column list to cover every immutable column.
INPUT_SNAPSHOT_IMMUTABLE_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reject_ontology_operation_input_snapshot_rewrite()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF (to_jsonb(NEW) - ARRAY['tenant_id', 'project_branch_id', 'own_access_tuple_id',
                            'access_tuple_id', 'access_parent_resolved',
                            'access_origin_known'])
        IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['tenant_id', 'project_branch_id',
                            'own_access_tuple_id', 'access_tuple_id',
                            'access_parent_resolved', 'access_origin_known'])
    THEN
        RAISE EXCEPTION 'ontology_operation_input_snapshots content is immutable'
            USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END;
$$
"""
INPUT_SNAPSHOT_IMMUTABLE_TRIGGER_SQL = """
CREATE TRIGGER trg_ontology_operation_input_snapshot_immutable
BEFORE UPDATE OF id, project_id, operation_run_id, sha256, snapshot, created_at
ON ontology_operation_input_snapshots
FOR EACH ROW EXECUTE FUNCTION reject_ontology_operation_input_snapshot_rewrite()
"""


class OntologyOperationInputSnapshot(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One run's graph input, as the exact canonical JSON the function received.

    ``snapshot`` holds the canonical bytes the run's ``graph_snapshot_sha256``
    was computed over, so verification hashes the stored value directly and no
    JSON normalization can change what was recorded. The run keeps only a
    compact index; the snapshot never counts against the run result bound.
    """

    __tablename__ = INPUT_SNAPSHOT_TABLE
    __table_args__ = (
        Index(
            "uq_ontology_operation_input_snapshot_run",
            "operation_run_id",
            unique=True,
        ),
        Index(
            "ix_ontology_operation_input_snapshots_project_branch_id",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_ontology_operation_input_snapshot_sha256",
        ),
        CheckConstraint(
            "jsonb_typeof(snapshot::jsonb) = 'object'",
            name="ck_ontology_operation_input_snapshot_object",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    # NULL belongs to Main; a UUID belongs to that project branch.
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    operation_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_operation_runs.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    sha256: str = Field(max_length=64)
    snapshot: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=text("now()"),
        ),
    )


# Schema built from metadata (tests, fresh installs) carries the same guard the
# migration installs.
event.listen(
    SQLModel.metadata.tables[INPUT_SNAPSHOT_TABLE],
    "after_create",
    DDL(INPUT_SNAPSHOT_IMMUTABLE_FUNCTION_SQL),
)
event.listen(
    SQLModel.metadata.tables[INPUT_SNAPSHOT_TABLE],
    "after_create",
    DDL(INPUT_SNAPSHOT_IMMUTABLE_TRIGGER_SQL),
)


__all__ = [
    "INPUT_SNAPSHOT_IMMUTABLE_FUNCTION_SQL",
    "INPUT_SNAPSHOT_IMMUTABLE_TRIGGER_SQL",
    "INPUT_SNAPSHOT_TABLE",
    "OntologyOperationInputSnapshot",
]

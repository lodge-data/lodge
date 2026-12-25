"""The append-only history of each ontology operation type's policy."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import DDL, CheckConstraint, Column, DateTime, ForeignKey, Index, event, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow

OPERATION_TYPE_REVISION_TABLE = "ontology_operation_type_revisions"

#: Every column except the ownership labels is frozen. A branch merge relabels
#: a promoted operation type's revisions to Main and a project tenant move
#: re-stamps ``tenant_id``; nothing else may change. Stated as a whitelist so a
#: column added later is frozen without editing this function.
OPERATION_TYPE_REVISION_IMMUTABLE_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reject_ontology_operation_type_revision_rewrite()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF (to_jsonb(NEW) - 'tenant_id' - 'project_branch_id')
        IS DISTINCT FROM (to_jsonb(OLD) - 'tenant_id' - 'project_branch_id')
    THEN
        RAISE EXCEPTION 'ontology_operation_type_revisions content is immutable'
            USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END;
$$
"""
OPERATION_TYPE_REVISION_IMMUTABLE_TRIGGER_SQL = """
CREATE TRIGGER trg_ontology_operation_type_revision_immutable
BEFORE UPDATE ON ontology_operation_type_revisions
FOR EACH ROW EXECUTE FUNCTION reject_ontology_operation_type_revision_rewrite()
"""

#: The digest a revision records: SHA-256 of the definition's canonical
#: ``jsonb`` text. Postgres computes it, so the value is reproducible from the
#: stored column alone (``jsonb`` normalizes key order, whitespace and number
#: spelling) and the migration backfill and the application agree byte for byte.
DEFINITION_SHA256_SQL = "encode(sha256(convert_to(({definition})::text, 'UTF8')), 'hex')"


class OntologyOperationTypeRevision(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One version of an operation type's policy-relevant definition.

    Operation types are edited in place; this row is what an earlier proposal,
    approval or execution ran under. Revision 1 is written when the type is
    created and revision N+1 whenever its captured definition changes. Rows
    are never updated (a trigger refuses it, apart from the ownership labels)
    and the application never deletes one: only the operation type's or the
    project's deletion removes them.
    """

    __tablename__ = OPERATION_TYPE_REVISION_TABLE
    __table_args__ = (
        Index(
            "uq_ontology_operation_type_revision_number",
            "operation_type_id",
            "revision",
            unique=True,
        ),
        Index(
            "ix_ontology_operation_type_revisions_project_branch_id",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        CheckConstraint(
            "revision >= 1",
            name="ck_ontology_operation_type_revision_number",
        ),
        CheckConstraint(
            "definition_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_ontology_operation_type_revision_sha256",
        ),
        CheckConstraint(
            "jsonb_typeof(definition) = 'object'",
            name="ck_ontology_operation_type_revision_object",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    # NULL belongs to Main; a UUID belongs to that project branch. Always the
    # operation type row's own label, which a merge relabels together.
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    operation_type_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_operation_type_definitions.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    revision: int = Field(nullable=False)
    definition: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    definition_sha256: str = Field(max_length=64)
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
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
    SQLModel.metadata.tables[OPERATION_TYPE_REVISION_TABLE],
    "after_create",
    DDL(OPERATION_TYPE_REVISION_IMMUTABLE_FUNCTION_SQL),
)
event.listen(
    SQLModel.metadata.tables[OPERATION_TYPE_REVISION_TABLE],
    "after_create",
    DDL(OPERATION_TYPE_REVISION_IMMUTABLE_TRIGGER_SQL),
)


__all__ = [
    "DEFINITION_SHA256_SQL",
    "OPERATION_TYPE_REVISION_IMMUTABLE_FUNCTION_SQL",
    "OPERATION_TYPE_REVISION_IMMUTABLE_TRIGGER_SQL",
    "OPERATION_TYPE_REVISION_TABLE",
    "OntologyOperationTypeRevision",
]

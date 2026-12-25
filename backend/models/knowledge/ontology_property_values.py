"""Typed, indexed property values for entities and relationship edges.

A DERIVED INDEX of ``entities.properties`` / ``entity_relationships.properties``
JSONB (which stay the display model): one row per (target, property), with the
raw string preserved verbatim and the parsed value in exactly one typed column.
Rebuildable at any time by ``sync_entity_property_values`` /
``sync_relationship_property_values`` - the same function is the extraction
write hook, the merge re-sync, the rebind hook, and the backfill.

Why a sidecar table instead of JSONB GIN: numeric/date range filters over
values stored as dirty verbatim strings ("1,200 students", "c. 1871") are
impossible without parsing, and per-key expression indexes cannot be
pre-created for an open vocabulary. Once values are parsed, the typed columns
+ partial indexes make "state = WI across all types" and
"founded_year between 1850 and 1900" index scans at any corpus size.

Parse failures are parked, never dropped: ``parse_status='unparsed'`` keeps
the raw string filterable as text while the typed columns stay NULL.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import Column, Date, DateTime, ForeignKey, Numeric, Text, text
from sqlmodel import Field, Index, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

PROPERTY_VALUE_TARGET_ENTITY = "entity"
PROPERTY_VALUE_TARGET_RELATIONSHIP = "relationship"

PARSE_STATUS_PARSED = "parsed"
PARSE_STATUS_UNPARSED = "unparsed"


#: Carried by the ordered number/date indexes so a ``(value, id)``-ordered scan
#: (the facet-summary refresh) is index-only: the row's entity and branch, and
#: every column the record-access policies read. Migration 0751.
_RANGE_SCAN_INCLUDE = ["entity_id", "project_branch_id", "relationship_id", "access_tuple_id"]


class OntologyPropertyValue(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    __tablename__ = "ontology_property_values"
    __table_args__ = (
        Index(
            "ix_ontology_prop_values_project_property_branch",
            "project_id",
            "property_name",
            "project_branch_id",
        ),
        # Unique on (target, property) ONLY - not tenant-leading - for the same
        # reason as ix_entity_ts_refs_entity_property: a leading nullable
        # tenant_id would let duplicates accumulate, and the target FK is
        # already tenant-scoped.
        Index(
            "ix_ontology_prop_values_entity_property",
            "entity_id",
            "property_name",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("entity_id IS NOT NULL"),
        ),
        Index(
            "ix_ontology_prop_values_relationship_property",
            "relationship_id",
            "property_name",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("relationship_id IS NOT NULL"),
        ),
        # Branch-visible filter probes require heap reads for branch/value checks.
        Index(
            "ix_ontology_prop_values_text_exact_short",
            "project_id",
            "tenant_id",
            "property_name",
            "value_text",
            "entity_id",
            "project_branch_id",
            postgresql_where=text(
                "value_text IS NOT NULL AND entity_id IS NOT NULL "
                "AND octet_length(value_text) <= 512"
            ),
        ),
        Index(
            "ix_ontology_prop_values_relationship_text_exact_short",
            "project_id",
            "tenant_id",
            "property_name",
            "value_text",
            "relationship_id",
            "project_branch_id",
            postgresql_where=text(
                "value_text IS NOT NULL AND relationship_id IS NOT NULL "
                "AND octet_length(value_text) <= 512"
            ),
        ),
        Index(
            "ix_ontology_prop_values_text",
            "project_id",
            "tenant_id",
            "property_name",
            text("md5(value_text)"),
            postgresql_where=text("value_text IS NOT NULL"),
        ),
        Index(
            "ix_ontology_prop_values_number",
            "project_id",
            "tenant_id",
            "property_name",
            "value_number",
            "id",
            postgresql_include=_RANGE_SCAN_INCLUDE,
            postgresql_where=text("value_number IS NOT NULL"),
        ),
        Index(
            "ix_ontology_prop_values_date",
            "project_id",
            "tenant_id",
            "property_name",
            "value_date",
            "id",
            postgresql_include=_RANGE_SCAN_INCLUDE,
            postgresql_where=text("value_date IS NOT NULL"),
        ),
        Index(
            "ix_ontology_prop_values_boolean",
            "project_id",
            "tenant_id",
            "property_name",
            "value_boolean",
            postgresql_where=text("value_boolean IS NOT NULL"),
        ),
        Index(
            "ix_ontology_property_values_instant",
            "project_id",
            "tenant_id",
            "property_name",
            "value_timestamp",
            postgresql_where=text("value_timestamp IS NOT NULL"),
        ),
        Index("ix_ontology_prop_values_branch", "project_branch_id"),
    )

    # Redeclared without the mixins' single-column indexes, which the
    # migrations never built (no tenant_id index; the branch index is
    # declared above under its migrated name).
    tenant_id: Optional[uuid.UUID] = Field(default=None)
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="project_branches.id", ondelete="CASCADE"
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    target_kind: str = Field(max_length=16)
    entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    relationship_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_relationships.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    property_name: str = Field(max_length=128)
    # One of entity_type_definitions.PROPERTY_TYPES.
    value_type: str = Field(default="string", max_length=16)
    # Verbatim as extracted/stored in the JSONB display model. Never lost.
    raw_text: str = Field(sa_column=Column(Text, nullable=False))
    value_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    value_number: Optional[float] = Field(default=None, sa_column=Column(Numeric))
    value_boolean: Optional[bool] = Field(default=None)
    value_date: Optional[date] = Field(default=None, sa_column=Column(Date))
    #: The instant behind ``value_date`` when the value carried a time of
    #: day. ``value_date`` keeps the day for the day-granular filters; this
    #: keeps the time so ordering by the property is exact.
    value_timestamp: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    parse_status: str = Field(default=PARSE_STATUS_PARSED, max_length=16)


__all__ = [
    "OntologyPropertyValue",
    "PROPERTY_VALUE_TARGET_ENTITY",
    "PROPERTY_VALUE_TARGET_RELATIONSHIP",
    "PARSE_STATUS_PARSED",
    "PARSE_STATUS_UNPARSED",
]

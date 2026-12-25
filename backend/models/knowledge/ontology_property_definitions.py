"""Project-level canonical property definitions.

The cross-entity-set property vocabulary: ``state`` means the same typed thing
on a parish, a diocese, and a school, so filtering "state = WI" composes across
types. Per-type attachments stay in ``EntityTypeDefinition.properties`` /
``RelationshipTypeDefinition.properties`` (inline ``{name, type, ...}`` lists)
and reference these rows by ``name``; the type-definition services create the
canonical row on first use so there is never double entry.

``aliases`` are raw extracted KEY surfaces bound here by operators (mirrors
``type_aliases`` / ``predicate_aliases``: the resolver proposes, the operator's
bind writes). ``value_aliases`` canonicalize VALUES for enum-like properties
("Wisconsin" -> "WI").
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class OntologyPropertyDefinition(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    __tablename__ = "ontology_property_definitions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "name",
            name="uq_ontology_property_def_name",
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    name: str = Field(max_length=64)
    display_name: Optional[str] = Field(default=None, max_length=128)
    # One of entity_type_definitions.PROPERTY_TYPES; a json entity property is
    # cataloged here as string, since it has no facet form.
    value_type: str = Field(default="string", max_length=16)
    enum_values: list[str] = Field(default_factory=list, sa_column=Column(JSONB))
    # Raw extracted key surfaces operators bound to this property.
    aliases: list[str] = Field(default_factory=list, sa_column=Column(JSONB))
    # Canonical value mapping for enum-like properties ("Wisconsin" -> "WI").
    value_aliases: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB))
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    deprecated_at: Optional[datetime] = Field(default=None)
    created_by: Optional[uuid.UUID] = Field(default=None)


__all__ = ["OntologyPropertyDefinition"]

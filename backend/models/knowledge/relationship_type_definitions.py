"""Project-scoped relationship type definitions.

Pairs with :class:`backend.models.knowledge.entity_type_definitions.EntityTypeDefinition`
inside the same project ontology registry. A relationship type
declares:

  - ``name`` — stable identifier (snake_case)
  - ``display_name`` — human-readable label
  - ``from_entity_type`` / ``to_entity_type`` — names of entity
    types in the same project registry, or ``"*"`` for "any type"
  - ``cardinality`` — one_to_one | one_to_many | many_to_one |
    many_to_many
  - ``properties`` — JSONB list (same shape as entity-type
    properties; the validator is shared)

Reference-by-string (not FK) intentional: matches the existing
``Entity.entity_type`` shape + lets the entity-type library
survive renaming/deprecation without cascading mutations into
the relationship row's stored ``from``/``to``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

# Cardinality values — closed set, mirrored in the migration's
# CHECK constraint. Wildcard ``"*"`` lives only in
# ``from_entity_type`` / ``to_entity_type`` (any type), not
# here — cardinality always has an exact value.
CARDINALITY_ONE_TO_ONE = "one_to_one"
CARDINALITY_ONE_TO_MANY = "one_to_many"
CARDINALITY_MANY_TO_ONE = "many_to_one"
CARDINALITY_MANY_TO_MANY = "many_to_many"

CARDINALITIES: tuple[str, ...] = (
    CARDINALITY_ONE_TO_ONE,
    CARDINALITY_ONE_TO_MANY,
    CARDINALITY_MANY_TO_ONE,
    CARDINALITY_MANY_TO_MANY,
)


# Wildcard for "any entity type" in from/to slots. Mirrors the
# existing ``DEFAULT_RELATIONSHIP_TYPES`` convention from
# ``backend.models.knowledge.entities`` (e.g. the ``related_to`` type uses
# ``"*"`` on both sides).
ENTITY_TYPE_WILDCARD = "*"


class RelationshipTypeDefinition(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One canonical relationship type in a project's ontology registry."""

    __tablename__ = "relationship_type_definitions"
    __table_args__ = (
        Index(
            "uq_relationship_type_def_project_name",
            "tenant_id",
            "project_id",
            "name",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_relationship_type_def_project",
            "tenant_id",
            "project_id",
        ),
        Index(
            "ix_relationship_type_def_inference",
            "tenant_id",
            "project_id",
            "inference_enabled",
            "deprecated_at",
        ),
        CheckConstraint(
            "from_type_project_id IS NULL OR from_type_project_id <> project_id",
            name="ck_relationship_type_def_foreign_from",
        ),
        CheckConstraint(
            "to_type_project_id IS NULL OR to_type_project_id <> project_id",
            name="ck_relationship_type_def_foreign_to",
        ),
        CheckConstraint(
            "NOT identifies_same_entity OR (from_type_project_id IS NULL AND "
            "to_type_project_id IS NOT NULL AND from_entity_type <> '*' AND to_entity_type <> '*')",
            name="ck_relationship_identity_endpoints",
        ),
        CheckConstraint(
            "cardinality IN ('one_to_one','one_to_many','many_to_one','many_to_many')",
            name="ck_relationship_type_def_cardinality",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    name: str = Field(max_length=64)
    display_name: str = Field(max_length=128)
    description: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    from_entity_type: str = Field(max_length=64)
    to_entity_type: str = Field(max_length=64)
    # The project that owns the entity type on each side; NULL is this project.
    # The entity type is still referenced by name inside that project.
    from_type_project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=True),
    )
    to_type_project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=True),
    )
    identifies_same_entity: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default="false")
    )
    cardinality: str = Field(max_length=32)
    properties: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    predicate_aliases: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
        description=(
            "Normalized surface predicates that resolve to this type "
            "(operator-governed; the predicate-resolver model proposes "
            "additions, it never writes them)."
        ),
    )
    qualifier_discriminators: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
        description=(
            "Property names whose values split edge identity: two "
            "assertions of this type between the same entities are "
            "distinct edges when any discriminator value differs "
            "(e.g. ['start'] keeps employment episodes apart)."
        ),
    )
    inference_enabled: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default="false"),
    )
    inference_policy: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    deprecated_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = [
    "CARDINALITIES",
    "CARDINALITY_MANY_TO_MANY",
    "CARDINALITY_MANY_TO_ONE",
    "CARDINALITY_ONE_TO_MANY",
    "CARDINALITY_ONE_TO_ONE",
    "ENTITY_TYPE_WILDCARD",
    "RelationshipTypeDefinition",
]

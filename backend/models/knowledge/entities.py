"""Entity and relationship models for the ontology layer."""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlmodel import Field, SQLModel, String

from backend.models.base import (
    ArchiveMixin,
    ProjectBranchMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
)
from backend.models.knowledge.entity_indexes import entity_indexes

ARCHIVE_REASON_MERGE = "merge"
ARCHIVE_REASON_USER = "user"
# A cleanup archived the row because the last sheet row or document that listed
# it left. A later sync that lists the record again brings it back.
ARCHIVE_REASON_SOURCE_REMOVED = "source_removed"


class Entity(UUIDMixin, TimestampMixin, TenantMixin, ArchiveMixin, SQLModel, table=True):
    """A resolved entity in the project's knowledge graph.

    Grows as documents are ingested. Each entity accumulates aliases,
    properties, and source references across all mentions.
    """

    __tablename__ = "entities"
    __table_args__ = entity_indexes()

    tenant_id: Optional[uuid.UUID] = Field(default=None)
    archived_at: Optional[datetime] = Field(default=None)
    # Why the row is archived; NULL while it is live (a trigger keeps it so).
    # Only ``ARCHIVE_REASON_MERGE`` rows come back when a split releases them.
    archived_reason: Optional[str] = Field(default=None)
    # What activation folded onto this survivor from each member, so a split
    # removes exactly that (``revision_derived_survivors``).
    fold_provenance: Optional[dict] = Field(
        default=None, sa_column=Column(JSONB(none_as_null=True))
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    entity_type: str = Field(max_length=64)
    canonical_name: str = Field(max_length=512)
    aliases: list[str] = Field(default_factory=list, sa_column=Column(ARRAY(String)))
    properties: dict = Field(default_factory=dict, sa_column=Column(JSONB))
    mention_count: int = Field(default=1)
    source_documents: list[str] = Field(default_factory=list, sa_column=Column(ARRAY(String)))
    context_summary: str = Field(default="", sa_column=Column(Text))
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_projection_runs.id", ondelete="SET NULL"),
            index=True,
        ),
    )
    source_asset_kind: Optional[str] = Field(default=None, max_length=64)
    source_asset_id: Optional[uuid.UUID] = Field(default=None)
    source_mapping_id: Optional[uuid.UUID] = Field(default=None)
    source_materialization_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_materializations.id", ondelete="SET NULL"),
            # Indexed: the FK is enforced on delete, so without it removing one
            # materialization sequentially scans this table (migration 0403).
            index=True,
        ),
    )
    source_identity_key: Optional[str] = Field(default=None, max_length=128)
    source_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    output_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    projector_id: Optional[str] = Field(default=None, max_length=160)
    write_scope: Optional[str] = Field(default=None, max_length=256)
    confidence: Optional[float] = Field(default=None, sa_column=Column(Float))
    review_status: str = Field(default="accepted", max_length=32)
    # NULL belongs to Main; a UUID belongs to that project branch.
    project_branch_id: Optional[uuid.UUID] = Field(default=None)
    # Valid-time interval: when this entity existed or held in the world, as
    # declared by its type's ``time_binding`` (two date properties) and
    # re-derived whenever the entity's properties are synced. NULL means
    # unbounded on that side, so a type without a binding stays timeless and
    # every pre-existing row keeps its meaning without backfill. Same
    # predicate as ``EntityRelationship``: an ``as_of`` read keeps a row when
    # (valid_from IS NULL OR valid_from <= t) AND (valid_to IS NULL OR valid_to >= t).
    valid_from: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    valid_to: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class EntityRelationship(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """A relationship between two entities."""

    __tablename__ = "entity_relationships"
    __table_args__ = (
        # ix_entity_relationships_project_id, ix_entity_relationships_project_tenant
        # and ix_entity_relationships_tenant_id were dropped (0617): the first
        # two are key prefixes of the index below, which answers project
        # counts and the projects FK cascade with the same plan, and nothing
        # reads relationships by tenant alone.
        # ``project_branch_id`` is INCLUDEd for the network source digest
        # (0863), whose count and ``max(updated_at)`` filter on the owning
        # branch; without it the digest read every project row from the heap.
        Index(
            "ix_entity_relationships_project_tenant_updated",
            "project_id",
            "tenant_id",
            "updated_at",
            postgresql_include=["project_branch_id"],
        ),
        Index(
            "ix_entity_relationships_project_tenant_id",
            "project_id",
            "tenant_id",
            "id",
        ),
        Index(
            "ix_entity_relationships_project_tenant_audit_cover",
            "project_id",
            "tenant_id",
            postgresql_include=["source_locator", "projector_id"],
        ),
        Index(
            "ix_entity_relationships_project_tenant_endpoints_type",
            "project_id",
            "tenant_id",
            "from_entity_id",
            "to_entity_id",
            "relationship_type",
        ),
        Index(
            "ix_entity_relationships_project_tenant_type_from_accepted",
            "project_id",
            "tenant_id",
            "relationship_type",
            "from_entity_id",
            postgresql_include=[
                "id",
                "to_entity_id",
                "updated_at",
                "valid_from",
                "valid_to",
                "project_branch_id",
            ],
            postgresql_where=text("review_status = 'accepted'"),
        ),
        Index(
            "ix_entity_relationships_project_tenant_type_to_accepted",
            "project_id",
            "tenant_id",
            "relationship_type",
            "to_entity_id",
            postgresql_include=[
                "id",
                "from_entity_id",
                "updated_at",
                "valid_from",
                "valid_to",
                "project_branch_id",
            ],
            postgresql_where=text("review_status = 'accepted'"),
        ),
        # The manual-asserted candidate arm (see revision_relationship_candidates);
        # partial, so it holds only the rare manually asserted edges.
        Index(
            "ix_entity_relationships_project_tenant_type_from_manual",
            "project_id",
            "tenant_id",
            "relationship_type",
            "from_entity_id",
            postgresql_where=text("review_status = 'manual_asserted'"),
        ),
        # The manual-asserted candidate arm (see revision_relationship_candidates);
        # partial, so it holds only the rare manually asserted edges.
        Index(
            "ix_entity_relationships_project_tenant_type_to_manual",
            "project_id",
            "tenant_id",
            "relationship_type",
            "to_entity_id",
            postgresql_where=text("review_status = 'manual_asserted'"),
        ),
        Index(
            "ix_entity_relationships_test_run_id",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
    )

    tenant_id: Optional[uuid.UUID] = Field(default=None)
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    from_entity_id: uuid.UUID = Field(foreign_key="entities.id", index=True)
    to_entity_id: uuid.UUID = Field(foreign_key="entities.id", index=True)
    relationship_type: str = Field(max_length=64)
    properties: dict = Field(default_factory=dict, sa_column=Column(JSONB))
    source_chunk_id: Optional[uuid.UUID] = Field(default=None)
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_projection_runs.id", ondelete="SET NULL"),
            index=True,
        ),
    )
    source_asset_kind: Optional[str] = Field(default=None, max_length=64)
    source_asset_id: Optional[uuid.UUID] = Field(default=None)
    source_materialization_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_materializations.id", ondelete="SET NULL"),
            # Indexed: the FK is enforced on delete, so without it removing one
            # materialization sequentially scans this table (migration 0403).
            index=True,
        ),
    )
    source_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    output_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    projector_id: Optional[str] = Field(default=None, max_length=160)
    write_scope: Optional[str] = Field(default=None, max_length=256)
    confidence: Optional[float] = Field(default=None, sa_column=Column(Float))
    review_status: str = Field(default="accepted", max_length=32)
    # NULL belongs to Main; a UUID belongs to that project branch.
    project_branch_id: Optional[uuid.UUID] = Field(default=None)
    # Valid-time interval: when this relationship held in the world (not when
    # Lodge recorded it -- graph revisions/lineage cover recorded time). NULL
    # means unbounded on that side, so a fully-NULL interval is timeless and
    # every pre-existing row keeps its current meaning without backfill. An
    # ``as_of`` query keeps a row when
    # (valid_from IS NULL OR valid_from <= t) AND (valid_to IS NULL OR valid_to >= t).
    valid_from: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    valid_to: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    # The owning project of an endpoint that is not this edge's project; NULL
    # means the edge's own project. A database trigger stamps both from the
    # endpoint entities (revision 0840), so a writer cannot set or clear them.
    from_entity_project_id: Optional[uuid.UUID] = Field(default=None)
    to_entity_project_id: Optional[uuid.UUID] = Field(default=None)


class OntologySchema(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Per-project configuration of what entity/relationship types to extract.

    The active registry is project-scoped. This legacy JSONB table keeps
    ``entity_types`` / ``relationship_types``, JSONB lists of project-LOCAL
    definitions that are not in the registry.

    The "effective ontology" for a project is the union of its registry types
    and these local JSONB types, resolved at read time by
    ``backend.modules.ontology.project_ontology.extension.effective_ontology``.
    Admin UIs render each entry with a "project" or "local" badge. A project
    never references another project's types: a reader of the owning project
    uses them directly (``GET /api/ontology/catalog``).
    """

    __tablename__ = "ontology_schemas"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "project_branch_id",
            name="uq_ontology_schema_project_branch",
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    entity_types: list[dict] = Field(default_factory=list, sa_column=Column(JSONB))
    relationship_types: list[dict] = Field(default_factory=list, sa_column=Column(JSONB))


# Default schema for new projects
DEFAULT_ENTITY_TYPES = [
    {"name": "person", "properties": ["role", "title", "affiliation", "department"]},
    {"name": "organization", "properties": ["type", "location", "sector"]},
    {"name": "place", "properties": ["type", "region", "address"]},
    {"name": "event", "properties": ["date", "type", "participants"]},
    {"name": "theme", "properties": ["description", "domain"]},
]

DEFAULT_RELATIONSHIP_TYPES = [
    {"name": "works_at", "from_type": "person", "to_type": "organization"},
    {"name": "located_in", "from_type": "organization", "to_type": "place"},
    {"name": "participated_in", "from_type": "person", "to_type": "event"},
    {"name": "affiliated_with", "from_type": "person", "to_type": "organization"},
    {"name": "related_to", "from_type": "*", "to_type": "*"},
]


# Read schemas for API responses
class EntityRead(SQLModel):
    id: uuid.UUID
    entity_type: str
    canonical_name: str
    aliases: list[str]
    properties: dict
    mention_count: int
    source_documents: list[str]
    context_summary: str


class EntityRelationshipRead(SQLModel):
    id: uuid.UUID
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    relationship_type: str
    properties: dict
    valid_from: Optional[datetime] = None
    valid_to: Optional[datetime] = None

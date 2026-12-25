"""Row-bundled tabular relationship observations."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    DDL,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Field, SQLModel


class TabularRelationshipBundle(SQLModel, table=True):
    """One bounded chunk of relationship observations emitted by a source row.

    The bundle deliberately has no foreign key to row outputs created by the
    materialization transaction (entity or projection rows). The idempotent
    bundle can commit concurrently, while logical readers expose it only after
    its matching entity contribution and projection exist. A failed batch
    therefore leaves no visible partial graph and can be replayed safely.
    """

    __tablename__ = "tabular_relationship_bundles"
    __table_args__ = (
        # Compaction finds a layered member's rows by label (layered Main).
        Index(
            "ix_tabular_relationship_bundles_branch_label",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        Index(
            "ix_tabular_bundle_graph_freshness",
            "project_id",
            "tenant_id",
            "updated_at",
            "project_branch_id",
        ),
        CheckConstraint(
            "branch_scope_id = coalesce(project_branch_id, "
            "'00000000-0000-0000-0000-000000000000'::uuid)",
            name="ck_tabular_relationship_bundle_branch_scope",
        ),
        CheckConstraint(
            "cardinality(relationship_ids) = cardinality(target_entity_ids) "
            "AND cardinality(relationship_ids) = cardinality(evidence_ids) "
            "AND cardinality(relationship_ids) = cardinality(mapping_ordinals) "
            "AND cardinality(relationship_ids) = cardinality(valid_from_values) "
            "AND cardinality(relationship_ids) = cardinality(valid_to_values)",
            name="ck_tabular_relationship_bundle_parallel_arrays",
        ),
        UniqueConstraint(
            "branch_scope_id",
            "mapping_id",
            "row_key",
            "chunk_ordinal",
            name="uq_tabular_relationship_bundle_source_row",
        ),
        CheckConstraint("chunk_ordinal >= 0", name="ck_tabular_relationship_bundle_chunk"),
        CheckConstraint(
            "access_tuple_ids IS NULL OR cardinality(access_tuple_ids) = "
            "cardinality(relationship_ids)",
            name="ck_tabular_relationship_bundle_access_slots",
        ),
        Index(
            "ix_tabular_relationship_bundle_unresolved",
            "project_id",
            postgresql_where=text("NOT access_resolved"),
        ),
        Index(
            "ix_tabular_relationship_bundle_outgoing",
            "project_id",
            "tenant_id",
            "project_branch_id",
            "source_entity_id",
        ),
        # One incoming index per side of the label (migration 0621): Main's
        # base arm reads only Main's bundles of an entity, branches the rest.
        # Every row is in exactly one, so a write maintains one GIN as before.
        Index(
            "ix_tabular_relationship_bundle_incoming_base",
            "target_entity_ids",
            postgresql_using="gin",
            postgresql_with={"gin_pending_list_limit": 64},
            postgresql_where=text("project_branch_id IS NULL"),
        ),
        Index(
            "ix_tabular_relationship_bundle_incoming_branch",
            "target_entity_ids",
            postgresql_using="gin",
            postgresql_with={"gin_pending_list_limit": 64},
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        Index(
            "ix_tabular_relationship_bundle_relationship_ids",
            "relationship_ids",
            postgresql_using="gin",
            postgresql_with={"gin_pending_list_limit": 64},
        ),
        Index("ix_tabular_relationship_bundle_mapping", "mapping_id"),
        # ix_tabular_relationship_bundle_projection (projection_run_id) was
        # dropped (0617): the column has no foreign key and no query filters
        # on it, so the index only cost every bundle write an entry.
    )

    branch_scope_id: uuid.UUID = Field(
        sa_column=Column(PG_UUID(as_uuid=True), primary_key=True, nullable=False)
    )
    bundle_id: uuid.UUID = Field(
        sa_column=Column(PG_UUID(as_uuid=True), primary_key=True, nullable=False)
    )
    created_at: datetime = Field(nullable=False)
    updated_at: datetime = Field(nullable=False)
    tenant_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(PG_UUID(as_uuid=True), nullable=True),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    project_branch_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    mapping_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    projection_run_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(PG_UUID(as_uuid=True), nullable=True),
    )
    relationship_projection_run_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(PG_UUID(as_uuid=True), nullable=True),
    )
    source_entity_id: uuid.UUID = Field(sa_column=Column(PG_UUID(as_uuid=True), nullable=False))
    row_key: str = Field(sa_column=Column(Text, nullable=False))
    chunk_ordinal: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    relationship_ids: list[uuid.UUID] = Field(
        sa_column=Column(ARRAY(PG_UUID(as_uuid=True)), nullable=False)
    )
    target_entity_ids: list[uuid.UUID] = Field(
        sa_column=Column(ARRAY(PG_UUID(as_uuid=True)), nullable=False)
    )
    evidence_ids: list[uuid.UUID] = Field(
        sa_column=Column(ARRAY(PG_UUID(as_uuid=True)), nullable=False)
    )
    mapping_ordinals: list[int] = Field(sa_column=Column(ARRAY(SmallInteger), nullable=False))
    valid_from_values: list[datetime | None] = Field(
        sa_column=Column(ARRAY(DateTime(timezone=True)), nullable=False)
    )
    valid_to_values: list[datetime | None] = Field(
        sa_column=Column(ARRAY(DateTime(timezone=True)), nullable=False)
    )
    # Access stamps are computed by the database on every write (migration
    # 0721): the source endpoint's requirement, one combined requirement per
    # observation slot (NULL when every slot is open), and whether every
    # endpoint was present when stamped. Values supplied by writers are ignored.
    access_tuple_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(PG_UUID(as_uuid=True), nullable=True),
    )
    access_tuple_ids: list[uuid.UUID] | None = Field(
        default=None,
        sa_column=Column(ARRAY(PG_UUID(as_uuid=True)), nullable=True),
    )
    access_resolved: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=text("false")),
    )


RELATIONSHIP_EDGES_VIEW_SQL = """
CREATE OR REPLACE VIEW ontology_relationship_edges AS
SELECT
    relationship.id, relationship.created_at, relationship.updated_at,
    relationship.tenant_id, relationship.project_id,
    relationship.from_entity_id, relationship.to_entity_id,
    relationship.relationship_type, relationship.properties::jsonb,
    relationship.source_chunk_id, relationship.projection_run_id,
    relationship.source_asset_kind, relationship.source_asset_id,
    relationship.source_materialization_id, relationship.source_locator,
    relationship.output_locator, relationship.projector_id,
    relationship.write_scope, relationship.confidence,
    relationship.review_status, relationship.project_branch_id,
    relationship.valid_from, relationship.valid_to
FROM entity_relationships relationship
WHERE NOT EXISTS (
    SELECT 1
    FROM tabular_relationship_bundles bundle
    WHERE relationship.id = ANY(bundle.relationship_ids)
)
UNION ALL
SELECT
    observation.relationship_id,
    bundle.created_at,
    bundle.updated_at,
    bundle.tenant_id,
    bundle.project_id,
    bundle.source_entity_id,
    observation.target_entity_id,
    mapping.mapping_config->'relationship_mappings'->observation.mapping_ordinal
        ->>'relationship_type',
    jsonb_build_object(
        '_tabular',
        jsonb_build_object(
            'mapping_id', bundle.mapping_id::text,
            'row_key', bundle.row_key,
            'relationship_key', 'bundled:' || observation.evidence_id::text,
            'projector_key', 'tabular_relationship_join'
        )
    ),
    NULL::uuid,
    bundle.relationship_projection_run_id,
    projection.source_asset_kind,
    projection.source_asset_id,
    projection.source_materialization_id,
    projection.source_locator,
    NULL::jsonb,
    projection.projector_id,
    projection.write_scope,
    NULL::double precision,
    'accepted'::varchar(32),
    bundle.project_branch_id,
    observation.valid_from,
    observation.valid_to
FROM tabular_relationship_bundles bundle
JOIN entity_tabular_contributions source_row
  ON source_row.project_id = bundle.project_id
 AND source_row.tenant_id IS NOT DISTINCT FROM bundle.tenant_id
 AND source_row.project_branch_id IS NOT DISTINCT FROM bundle.project_branch_id
 AND source_row.mapping_id = bundle.mapping_id
 AND source_row.entity_id = bundle.source_entity_id
 AND source_row.row_key = bundle.row_key
 AND source_row.relationship_id IS NULL
JOIN ontology_projection_runs projection
  ON projection.id = bundle.relationship_projection_run_id
JOIN tabular_ontology_mappings mapping
  ON mapping.id = bundle.mapping_id
CROSS JOIN LATERAL (
    SELECT
        relationship_id,
        -- UUID text is 36 characters: select the target paired with the
        -- smallest evidence UUID without accumulating an array per edge.
        substring(min(evidence_id::text || target_entity_id::text) from 37)::uuid
            AS target_entity_id,
        min(evidence_id::text)::uuid AS evidence_id,
        min(mapping_ordinal) AS mapping_ordinal,
        CASE WHEN bool_or(valid_from IS NULL) THEN NULL ELSE min(valid_from) END AS valid_from,
        CASE WHEN bool_or(valid_to IS NULL) THEN NULL ELSE max(valid_to) END AS valid_to
    FROM tabular_relationship_bundles chunk
    CROSS JOIN LATERAL unnest(
        chunk.relationship_ids,
        chunk.target_entity_ids,
        chunk.evidence_ids,
        chunk.mapping_ordinals,
        chunk.valid_from_values,
        chunk.valid_to_values,
        chunk.access_tuple_ids
    ) AS bundled_observation(
        relationship_id,
        target_entity_id,
        evidence_id,
        mapping_ordinal,
        valid_from,
        valid_to,
        access_tuple_id
    )
    -- Per-slot access (migration 0721): as visible as a physical edge.
    WHERE ((SELECT NOT row_security_active('public.tabular_relationship_bundles')) OR
          ((bundled_observation.access_tuple_id IS NULL
            OR bundled_observation.access_tuple_id = ANY (ARRAY(
                SELECT tuple_id FROM public.principal_visible_tuples)))
          AND bundled_observation.relationship_id <> ALL (ARRAY(
              SELECT public.lodge_access_held_ids('relationship')))
          AND bundled_observation.target_entity_id <> ALL (ARRAY(
              SELECT public.lodge_access_held_ids('entity')))))
      AND chunk.branch_scope_id = bundle.branch_scope_id
      AND chunk.mapping_id = bundle.mapping_id
      AND chunk.row_key = bundle.row_key
      AND chunk.project_id = bundle.project_id
      AND chunk.tenant_id IS NOT DISTINCT FROM bundle.tenant_id
      AND chunk.project_branch_id IS NOT DISTINCT FROM bundle.project_branch_id
      AND chunk.source_entity_id = bundle.source_entity_id
    GROUP BY relationship_id
) observation
WHERE bundle.chunk_ordinal = 0
  -- Keep the unique endpoint lookup after the observation fold. A join or
  -- EXISTS can be reordered to repeat that fold for every entity in the project.
  AND (
    SELECT true FROM entities target_entity
    WHERE target_entity.id = observation.target_entity_id
      AND target_entity.project_id = bundle.project_id
      AND target_entity.tenant_id IS NOT DISTINCT FROM bundle.tenant_id
      AND target_entity.project_branch_id IS NOT DISTINCT FROM bundle.project_branch_id
  )
"""

event.listen(SQLModel.metadata, "after_create", DDL(RELATIONSHIP_EDGES_VIEW_SQL))
event.listen(
    SQLModel.metadata,
    "before_drop",
    DDL("DROP VIEW IF EXISTS ontology_relationship_edges"),
)


__all__ = ["RELATIONSHIP_EDGES_VIEW_SQL", "TabularRelationshipBundle"]

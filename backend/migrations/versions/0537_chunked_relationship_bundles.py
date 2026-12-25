"""Preserve every relationship observation across bounded bundle chunks.

Revision ID: 0537
Revises: 0536
"""

from __future__ import annotations

from alembic import op

revision = "0537"
down_revision = "0536"
branch_labels = None
depends_on = None

_BUNDLES = "tabular_relationship_bundles"
_BUNDLE_UNIQUE = "uq_tabular_relationship_bundle_source_row"
_BUNDLE_CHUNK_CHECK = "ck_tabular_relationship_bundle_chunk"
_OBSERVATIONS = "tabular_materialization_run_relationship_observations"
_OBSERVATIONS_PK = "tabular_materialization_run_relationship_observations_pkey"
_OLD_OBSERVATIONS_KEY = "run_id, generation, mapping_id, row_key, relationship_id"
_NEW_OBSERVATIONS_KEY = _OLD_OBSERVATIONS_KEY + ", target_entity_id, evidence_id, mapping_ordinal"

_RELATIONSHIP_EDGES_VIEW_SQL = """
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
        chunk.valid_to_values
    ) AS bundled_observation(
        relationship_id,
        target_entity_id,
        evidence_id,
        mapping_ordinal,
        valid_from,
        valid_to
    )
    WHERE chunk.branch_scope_id = bundle.branch_scope_id
      AND chunk.mapping_id = bundle.mapping_id
      AND chunk.row_key = bundle.row_key
      AND chunk.project_id = bundle.project_id
      AND chunk.tenant_id IS NOT DISTINCT FROM bundle.tenant_id
      AND chunk.project_branch_id IS NOT DISTINCT FROM bundle.project_branch_id
      AND chunk.source_entity_id = bundle.source_entity_id
    GROUP BY relationship_id
) observation
WHERE bundle.chunk_ordinal = 0
  AND (
    SELECT true FROM entities target_entity
    WHERE target_entity.id = observation.target_entity_id
      AND target_entity.project_id = bundle.project_id
      AND target_entity.tenant_id IS NOT DISTINCT FROM bundle.tenant_id
      AND target_entity.project_branch_id IS NOT DISTINCT FROM bundle.project_branch_id
  )
"""


def upgrade() -> None:
    # PostgreSQL installs this constant default without rewriting existing rows.
    # Every pre-migration bundle is the sole chunk for its source row.
    op.execute(f"ALTER TABLE {_BUNDLES} ADD COLUMN chunk_ordinal integer DEFAULT 0 NOT NULL")
    op.drop_constraint(_BUNDLE_UNIQUE, _BUNDLES, type_="unique")
    op.create_unique_constraint(
        _BUNDLE_UNIQUE,
        _BUNDLES,
        ["branch_scope_id", "mapping_id", "row_key", "chunk_ordinal"],
    )
    op.create_check_constraint(_BUNDLE_CHUNK_CHECK, _BUNDLES, "chunk_ordinal >= 0")

    # A relationship ID can have multiple exact observations. Keeping target,
    # evidence and mapping ordinal in the key prevents later observations from
    # replacing earlier provenance before bundle publication.
    op.drop_constraint(_OBSERVATIONS_PK, _OBSERVATIONS, type_="primary")
    op.execute(f"ALTER TABLE {_OBSERVATIONS} ADD PRIMARY KEY ({_NEW_OBSERVATIONS_KEY})")

    op.execute(_RELATIONSHIP_EDGES_VIEW_SQL)


def downgrade() -> None:
    # Removing chunk identity would collapse valid relationship observations,
    # and migration 0521 intentionally does not retain its superseded view SQL.
    raise RuntimeError("0537 cannot be downgraded without losing relationship observations")

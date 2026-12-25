"""Allow bundled views to resolve stable source-row contributions on reruns.

Revision ID: 0521
Revises: 0520
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from backend.models.knowledge.tabular_relationship_assertions import (
    RELATIONSHIP_EVIDENCE_VIEW_SQL,
)

revision: str = "0521"
down_revision: Union[str, None] = "0520"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Keep historical migrations independent of the current model. Revision 0537
# changes this view to fold several chunks for one source row.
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
        (array_agg(target_entity_id ORDER BY evidence_id))[1] AS target_entity_id,
        (array_agg(evidence_id ORDER BY evidence_id))[1] AS evidence_id,
        min(mapping_ordinal) AS mapping_ordinal,
        CASE WHEN bool_or(valid_from IS NULL) THEN NULL ELSE min(valid_from) END AS valid_from,
        CASE WHEN bool_or(valid_to IS NULL) THEN NULL ELSE max(valid_to) END AS valid_to
    FROM unnest(
        bundle.relationship_ids,
        bundle.target_entity_ids,
        bundle.evidence_ids,
        bundle.mapping_ordinals,
        bundle.valid_from_values,
        bundle.valid_to_values
    ) AS bundled_observation(
        relationship_id,
        target_entity_id,
        evidence_id,
        mapping_ordinal,
        valid_from,
        valid_to
    )
    GROUP BY relationship_id
) observation
JOIN entities target_entity
  ON target_entity.id = observation.target_entity_id
 AND target_entity.project_id = bundle.project_id
 AND target_entity.tenant_id IS NOT DISTINCT FROM bundle.tenant_id
 AND target_entity.project_branch_id IS NOT DISTINCT FROM bundle.project_branch_id
"""


def upgrade() -> None:
    """Refresh both bundled read views after removing run-local source coupling."""

    op.execute(RELATIONSHIP_EVIDENCE_VIEW_SQL)
    op.execute(RELATIONSHIP_EDGES_VIEW_SQL)


def downgrade() -> None:
    """The previous view definitions are restored by the next upgrade path."""

    raise RuntimeError("cannot downgrade 0521 without restoring bundled view definitions")

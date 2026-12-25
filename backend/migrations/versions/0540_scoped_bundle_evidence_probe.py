"""Use the existing scoped bundle index during legacy evidence suppression.

Revision ID: 0540
Revises: 0539
"""

from alembic import op

revision = "0540"
down_revision = "0539"
branch_labels = None
depends_on = None

# Frozen deployment SQL: later model edits must not change this revision.
RELATIONSHIP_EVIDENCE_VIEW_SQL = """
CREATE OR REPLACE VIEW ontology_relationship_evidence AS
SELECT
    c.id, c.created_at, c.updated_at, c.tenant_id, c.project_id,
    c.project_branch_id, c.source_asset_kind, c.source_asset_id,
    c.source_materialization_id, c.source_locator, c.contribution_key,
    c.relationship_type, c.relationship_properties, c.evidence_locator,
    c.evidence_summary, c.from_entity_id, c.to_entity_id, c.relationship_id,
    c.status, c.projection_run_id, c.output_locator, c.projector_id,
    c.write_scope, c.confidence, c.review_status, c.polarity
FROM ontology_relationship_contributions c
WHERE strpos(coalesce(c.projector_id, ''), 'tabular_relationship_join:') <> 1
   OR NOT EXISTS (
        SELECT 1
        FROM tabular_relationship_assertions compact
        JOIN entity_tabular_contributions source_row
          ON source_row.id = compact.entity_tabular_contribution_id
        WHERE compact.relationship_id = c.relationship_id
          AND compact.contribution_key = c.contribution_key
          AND source_row.project_id = c.project_id
          AND source_row.tenant_id IS NOT DISTINCT FROM c.tenant_id
          AND source_row.mapping_id::text = split_part(c.projector_id, ':', 2)
          AND source_row.row_key = c.evidence_locator->>'row_key'
          AND compact.project_branch_id IS NOT DISTINCT FROM source_row.project_branch_id
          AND source_row.project_branch_id IS NOT DISTINCT FROM c.project_branch_id
    )
  AND NOT EXISTS (
        SELECT 1
        FROM tabular_relationship_bundles bundle
        CROSS JOIN LATERAL unnest(
            bundle.relationship_ids,
            bundle.evidence_ids
        ) AS bundled(relationship_id, evidence_id)
        WHERE bundled.relationship_id = c.relationship_id
          AND ('bundled:' || bundled.evidence_id::text) = c.contribution_key
          AND bundle.project_id = c.project_id
          AND bundle.tenant_id IS NOT DISTINCT FROM c.tenant_id
          AND bundle.project_branch_id IS NOT DISTINCT FROM c.project_branch_id
          AND bundle.branch_scope_id = coalesce(
              c.project_branch_id, '00000000-0000-0000-0000-000000000000'::uuid
          )
          AND strpos(c.contribution_key, 'bundled:') = 1
          AND bundle.mapping_id = CASE
              WHEN split_part(c.projector_id, ':', 2)
                  ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
              THEN split_part(c.projector_id, ':', 2)::uuid
          END
          AND bundle.row_key = c.evidence_locator->>'row_key'
    )
UNION ALL
SELECT
    compact.evidence_id, source_row.created_at, source_row.updated_at,
    source_row.tenant_id, source_row.project_id, source_row.project_branch_id,
    source_row.source_asset_kind, source_row.source_asset_id,
    source_row.source_materialization_id, source_row.source_locator,
    compact.contribution_key, relationship.relationship_type,
    jsonb_build_object(
        '_tabular',
        jsonb_strip_nulls(jsonb_build_object(
            'mapping_id', source_row.mapping_id::text,
            'datatable_id', source_row.datatable_id::text,
            'row_key', source_row.row_key,
            'relationship_key', compact.contribution_key,
            'projector_key', 'tabular_relationship_join',
            'join_table_id', compact.join_table_id::text
        ))
    ),
    jsonb_strip_nulls(
        jsonb_build_object(
            'row_key', source_row.row_key,
            'identity', source_row.identity_values,
            'transaction_id', source_row.source_transaction_id
        )
        || CASE
            WHEN jsonb_array_length(compact.source_columns) = 1
            THEN jsonb_build_object(
                'cell', jsonb_build_object(
                    'row_key', source_row.row_key,
                    'column', compact.source_columns->>0
                )
            )
            WHEN jsonb_array_length(compact.source_columns) > 1
            THEN jsonb_build_object('columns', compact.source_columns)
            ELSE '{}'::jsonb
        END
    ),
    NULL::text, relationship.from_entity_id, relationship.to_entity_id,
    compact.relationship_id, 'active'::varchar(32), source_row.projection_run_id,
    NULL::jsonb,
    ('tabular_relationship_join:' || source_row.mapping_id::text)::varchar(160),
    ('tabular_relationship_join:' || source_row.mapping_id::text)::varchar(256),
    source_row.confidence, source_row.review_status, 'asserted'::varchar(32)
FROM tabular_relationship_assertions compact
JOIN entity_tabular_contributions source_row
  ON source_row.id = compact.entity_tabular_contribution_id
JOIN entity_relationships relationship
  ON relationship.id = compact.relationship_id
 AND relationship.project_id = source_row.project_id
 AND relationship.tenant_id IS NOT DISTINCT FROM source_row.tenant_id
 AND relationship.project_branch_id IS NOT DISTINCT FROM source_row.project_branch_id
WHERE compact.project_branch_id IS NOT DISTINCT FROM source_row.project_branch_id
UNION ALL
SELECT
    bundled.evidence_id, source_row.created_at, source_row.updated_at,
    source_row.tenant_id, source_row.project_id, source_row.project_branch_id,
    source_row.source_asset_kind, source_row.source_asset_id,
    source_row.source_materialization_id, source_row.source_locator,
    ('bundled:' || bundled.evidence_id::text),
    relationship_mapping.config->>'relationship_type',
    jsonb_build_object(
        '_tabular',
        jsonb_build_object(
            'mapping_id', source_row.mapping_id::text,
            'datatable_id', source_row.datatable_id::text,
            'row_key', source_row.row_key,
            'relationship_key', 'bundled:' || bundled.evidence_id::text,
            'projector_key', 'tabular_relationship_join'
        )
    ),
    jsonb_strip_nulls(
        jsonb_build_object(
            'row_key', source_row.row_key,
            'identity', source_row.identity_values,
            'transaction_id', source_row.source_transaction_id
        )
        || CASE
            WHEN jsonb_array_length(relationship_mapping.config->'source_columns') = 1
            THEN jsonb_build_object(
                'cell', jsonb_build_object(
                    'row_key', source_row.row_key,
                    'column', relationship_mapping.config->'source_columns'->>0
                )
            )
            WHEN jsonb_array_length(relationship_mapping.config->'source_columns') > 1
            THEN jsonb_build_object('columns', relationship_mapping.config->'source_columns')
            ELSE '{}'::jsonb
        END
    ),
    NULL::text, bundle.source_entity_id, bundled.target_entity_id,
    bundled.relationship_id, 'active'::varchar(32), source_row.projection_run_id,
    NULL::jsonb,
    ('tabular_relationship_join:' || source_row.mapping_id::text)::varchar(160),
    ('tabular_relationship_join:' || source_row.mapping_id::text)::varchar(256),
    source_row.confidence, source_row.review_status, 'asserted'::varchar(32)
FROM tabular_relationship_bundles bundle
JOIN entity_tabular_contributions source_row
  ON source_row.project_id = bundle.project_id
 AND source_row.tenant_id IS NOT DISTINCT FROM bundle.tenant_id
 AND source_row.project_branch_id IS NOT DISTINCT FROM bundle.project_branch_id
 AND source_row.mapping_id = bundle.mapping_id
 AND source_row.entity_id = bundle.source_entity_id
 AND source_row.row_key = bundle.row_key
 AND source_row.relationship_id IS NULL
JOIN tabular_ontology_mappings mapping
  ON mapping.id = bundle.mapping_id
CROSS JOIN LATERAL unnest(
    bundle.relationship_ids,
    bundle.target_entity_ids,
    bundle.evidence_ids,
    bundle.mapping_ordinals
) AS bundled(
    relationship_id,
    target_entity_id,
    evidence_id,
    mapping_ordinal
)
CROSS JOIN LATERAL (
    SELECT mapping.mapping_config->'relationship_mappings'->bundled.mapping_ordinal AS config
) relationship_mapping
WHERE bundle.project_branch_id IS NOT DISTINCT FROM source_row.project_branch_id
"""

_SCOPED_MAPPING = """          AND bundle.branch_scope_id = coalesce(
              c.project_branch_id, '00000000-0000-0000-0000-000000000000'::uuid
          )
          AND strpos(c.contribution_key, 'bundled:') = 1
          AND bundle.mapping_id = CASE
              WHEN split_part(c.projector_id, ':', 2)
                  ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
              THEN split_part(c.projector_id, ':', 2)::uuid
          END"""
_LEGACY_MAPPING = "          AND bundle.mapping_id::text = split_part(c.projector_id, ':', 2)"


def upgrade() -> None:
    # Replacing a view needs an exclusive catalog lock. A live graph reader
    # must finish naturally; fail promptly rather than queue behind it.
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute(RELATIONSHIP_EVIDENCE_VIEW_SQL)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    if RELATIONSHIP_EVIDENCE_VIEW_SQL.count(_SCOPED_MAPPING) != 1:
        raise RuntimeError("Cannot identify scoped bundle evidence predicate")
    op.execute(RELATIONSHIP_EVIDENCE_VIEW_SQL.replace(_SCOPED_MAPPING, _LEGACY_MAPPING))

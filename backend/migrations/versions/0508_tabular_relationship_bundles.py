"""Add row-bundled tabular relationship observations.

Revision ID: 0508
Revises: 0507
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0508"
down_revision = "0507"
branch_labels = None
depends_on = None

TABLE = "tabular_relationship_bundles"
EVIDENCE_VIEW = "ontology_relationship_evidence"
COMPACT_EVIDENCE_VIEW = "ontology_relationship_evidence_compact"
RELATIONSHIP_EDGES_VIEW = "ontology_relationship_edges"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("branch_scope_id", sa.Uuid(), nullable=False),
        sa.Column("bundle_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("mapping_id", sa.Uuid(), nullable=False),
        sa.Column("projection_run_id", sa.Uuid(), nullable=True),
        sa.Column("relationship_projection_run_id", sa.Uuid(), nullable=True),
        sa.Column("source_entity_id", sa.Uuid(), nullable=False),
        sa.Column("row_key", sa.Text(), nullable=False),
        sa.Column("relationship_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("target_entity_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("evidence_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("mapping_ordinals", postgresql.ARRAY(sa.SmallInteger()), nullable=False),
        sa.Column(
            "valid_from_values",
            postgresql.ARRAY(sa.DateTime(timezone=True)),
            nullable=False,
        ),
        sa.Column(
            "valid_to_values",
            postgresql.ARRAY(sa.DateTime(timezone=True)),
            nullable=False,
        ),
        sa.CheckConstraint(
            "branch_scope_id = coalesce(project_branch_id, "
            "'00000000-0000-0000-0000-000000000000'::uuid)",
            name="ck_tabular_relationship_bundle_branch_scope",
        ),
        sa.CheckConstraint(
            "cardinality(relationship_ids) = cardinality(target_entity_ids) "
            "AND cardinality(relationship_ids) = cardinality(evidence_ids) "
            "AND cardinality(relationship_ids) = cardinality(mapping_ordinals) "
            "AND cardinality(relationship_ids) = cardinality(valid_from_values) "
            "AND cardinality(relationship_ids) = cardinality(valid_to_values)",
            name="ck_tabular_relationship_bundle_parallel_arrays",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_branch_id"],
            ["project_branches.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["mapping_id"],
            ["tabular_ontology_mappings.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("branch_scope_id", "bundle_id"),
        sa.UniqueConstraint(
            "branch_scope_id",
            "mapping_id",
            "row_key",
            name="uq_tabular_relationship_bundle_source_row",
        ),
    )
    op.create_index(
        "ix_tabular_relationship_bundle_outgoing",
        TABLE,
        ["project_id", "tenant_id", "project_branch_id", "source_entity_id"],
    )
    op.create_index(
        "ix_tabular_relationship_bundle_incoming",
        TABLE,
        ["target_entity_ids"],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_tabular_relationship_bundle_relationship_ids",
        TABLE,
        ["relationship_ids"],
        postgresql_using="gin",
    )
    op.create_index("ix_tabular_relationship_bundle_mapping", TABLE, ["mapping_id"])
    op.create_index("ix_tabular_relationship_bundle_projection", TABLE, ["projection_run_id"])
    op.execute(f"ALTER VIEW {EVIDENCE_VIEW} RENAME TO {COMPACT_EVIDENCE_VIEW}")
    op.execute(
        f"""
        CREATE VIEW {EVIDENCE_VIEW} AS
        SELECT legacy.*
        FROM {COMPACT_EVIDENCE_VIEW} legacy
        WHERE strpos(coalesce(legacy.projector_id, ''), 'tabular_relationship_join:') <> 1
           OR NOT EXISTS (
                SELECT 1
                FROM {TABLE} bundle
                CROSS JOIN LATERAL unnest(
                    bundle.relationship_ids,
                    bundle.evidence_ids
                ) AS observation(relationship_id, evidence_id)
                WHERE observation.relationship_id = legacy.relationship_id
                  AND ('bundled:' || observation.evidence_id::text)
                        = legacy.contribution_key
                  AND bundle.project_id = legacy.project_id
                  AND bundle.tenant_id IS NOT DISTINCT FROM legacy.tenant_id
                  AND bundle.project_branch_id
                        IS NOT DISTINCT FROM legacy.project_branch_id
                  AND bundle.mapping_id::text = split_part(legacy.projector_id, ':', 2)
                  AND bundle.row_key = legacy.evidence_locator->>'row_key'
            )
        UNION ALL
        SELECT
            observation.evidence_id,
            source_row.created_at,
            source_row.updated_at,
            source_row.tenant_id,
            source_row.project_id,
            source_row.project_branch_id,
            source_row.source_asset_kind,
            source_row.source_asset_id,
            source_row.source_materialization_id,
            source_row.source_locator,
            ('bundled:' || observation.evidence_id::text),
            relationship_mapping.config->>'relationship_type',
            jsonb_build_object(
                '_tabular',
                jsonb_build_object(
                    'mapping_id', source_row.mapping_id::text,
                    'datatable_id', source_row.datatable_id::text,
                    'row_key', source_row.row_key,
                    'relationship_key', 'bundled:' || observation.evidence_id::text,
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
                    THEN jsonb_build_object(
                        'columns', relationship_mapping.config->'source_columns'
                    )
                    ELSE '{{}}'::jsonb
                END
            ),
            NULL::text,
            bundle.source_entity_id,
            observation.target_entity_id,
            observation.relationship_id,
            'active'::varchar(32),
            source_row.projection_run_id,
            NULL::jsonb,
            ('tabular_relationship_join:' || source_row.mapping_id::text)::varchar(160),
            ('tabular_relationship_join:' || source_row.mapping_id::text)::varchar(256),
            source_row.confidence,
            source_row.review_status,
            'asserted'::varchar(32)
        FROM {TABLE} bundle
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
        ) AS observation(
            relationship_id,
            target_entity_id,
            evidence_id,
            mapping_ordinal
        )
        JOIN entities target_entity
          ON target_entity.id = observation.target_entity_id
         AND target_entity.project_id = bundle.project_id
         AND target_entity.tenant_id IS NOT DISTINCT FROM bundle.tenant_id
         AND target_entity.project_branch_id IS NOT DISTINCT FROM bundle.project_branch_id
        CROSS JOIN LATERAL (
            SELECT mapping.mapping_config->'relationship_mappings'
                ->observation.mapping_ordinal AS config
        ) relationship_mapping
        """
    )
    op.execute(
        f"""
        CREATE VIEW {RELATIONSHIP_EDGES_VIEW} AS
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
            FROM {TABLE} bundle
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
        FROM {TABLE} bundle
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
                (array_agg(target_entity_id ORDER BY evidence_id))[1]
                    AS target_entity_id,
                (array_agg(evidence_id ORDER BY evidence_id))[1] AS evidence_id,
                min(mapping_ordinal) AS mapping_ordinal,
                CASE WHEN bool_or(valid_from IS NULL)
                    THEN NULL ELSE min(valid_from) END AS valid_from,
                CASE WHEN bool_or(valid_to IS NULL)
                    THEN NULL ELSE max(valid_to) END AS valid_to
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
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {TABLE})")):
        raise RuntimeError(
            "cannot downgrade 0508 while bundled relationship evidence exists; "
            "re-materialize affected mappings in compact or dual mode first"
        )
    op.execute(f"DROP VIEW {RELATIONSHIP_EDGES_VIEW}")
    op.execute(f"DROP VIEW {EVIDENCE_VIEW}")
    op.execute(f"ALTER VIEW {COMPACT_EVIDENCE_VIEW} RENAME TO {EVIDENCE_VIEW}")
    op.drop_index("ix_tabular_relationship_bundle_projection", table_name=TABLE)
    op.drop_index("ix_tabular_relationship_bundle_mapping", table_name=TABLE)
    op.drop_index("ix_tabular_relationship_bundle_relationship_ids", table_name=TABLE)
    op.drop_index("ix_tabular_relationship_bundle_incoming", table_name=TABLE)
    op.drop_index("ix_tabular_relationship_bundle_outgoing", table_name=TABLE)
    op.drop_table(TABLE)

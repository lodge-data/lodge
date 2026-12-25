"""Add the compact ledger for row-backed tabular relationship assertions.

Revision ID: 0506
Revises: 0505
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0506"
down_revision = "0505"
branch_labels = None
depends_on = None

TABLE = "tabular_relationship_assertions"
EVIDENCE_VIEW = "ontology_relationship_evidence"


def upgrade() -> None:
    # The table starts empty deliberately. Existing generic contribution rows
    # remain readable through the compatibility read path, avoiding a blocking
    # rewrite of the largest ontology ledger during deploy.
    op.create_table(
        TABLE,
        sa.Column("branch_scope_id", sa.Uuid(), nullable=False),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("assertion_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_id", sa.Uuid(), nullable=False),
        sa.Column("contribution_key", sa.Text(), nullable=False),
        sa.Column("entity_tabular_contribution_id", sa.Uuid(), nullable=False),
        sa.Column("relationship_id", sa.Uuid(), nullable=False),
        sa.Column("join_table_id", sa.Uuid(), nullable=True),
        sa.Column("source_columns", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity_tabular_contribution_id"],
            ["entity_tabular_contributions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["relationship_id"],
            ["entity_relationships.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "branch_scope_id = coalesce(project_branch_id, "
            "'00000000-0000-0000-0000-000000000000'::uuid)",
            name="ck_tabular_relationship_assertion_branch_scope",
        ),
        sa.PrimaryKeyConstraint("branch_scope_id", "assertion_id"),
    )
    op.create_index(
        "ix_tabular_rel_assertion_relationship",
        TABLE,
        ["relationship_id"],
    )
    op.create_index(
        "ix_tabular_rel_assertion_project_branch",
        TABLE,
        ["project_branch_id"],
    )
    op.create_index(
        "ix_tabular_rel_assertion_entity_contribution",
        TABLE,
        ["entity_tabular_contribution_id"],
    )
    op.execute(
        f"""
        CREATE VIEW {EVIDENCE_VIEW} AS
        SELECT
            c.id,
            c.created_at,
            c.updated_at,
            c.tenant_id,
            c.project_id,
            c.project_branch_id,
            c.source_asset_kind,
            c.source_asset_id,
            c.source_materialization_id,
            c.source_locator,
            c.contribution_key,
            c.relationship_type,
            c.relationship_properties,
            c.evidence_locator,
            c.evidence_summary,
            c.from_entity_id,
            c.to_entity_id,
            c.relationship_id,
            c.status,
            c.projection_run_id,
            c.output_locator,
            c.projector_id,
            c.write_scope,
            c.confidence,
            c.review_status,
            c.polarity
FROM ontology_relationship_contributions c
WHERE strpos(coalesce(c.projector_id, ''), 'tabular_relationship_join:') <> 1
   OR NOT EXISTS (
                SELECT 1
                FROM {TABLE} compact
                JOIN entity_tabular_contributions source_row
                  ON source_row.id = compact.entity_tabular_contribution_id
                WHERE compact.relationship_id = c.relationship_id
                  AND compact.contribution_key = c.contribution_key
                  AND source_row.project_id = c.project_id
                  AND source_row.tenant_id IS NOT DISTINCT FROM c.tenant_id
                  AND source_row.mapping_id::text = split_part(c.projector_id, ':', 2)
                  AND source_row.row_key = c.evidence_locator->>'row_key'
                  AND compact.project_branch_id
                        IS NOT DISTINCT FROM source_row.project_branch_id
                  AND source_row.project_branch_id IS NOT DISTINCT FROM c.project_branch_id
    )
        UNION ALL
        SELECT
            compact.evidence_id AS id,
            source_row.created_at,
            source_row.updated_at,
            source_row.tenant_id,
            source_row.project_id,
            source_row.project_branch_id,
            source_row.source_asset_kind,
            source_row.source_asset_id,
            source_row.source_materialization_id,
            source_row.source_locator,
            compact.contribution_key,
            relationship.relationship_type,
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
            ) AS relationship_properties,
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
                    ELSE '{{}}'::jsonb
                END
            ) AS evidence_locator,
            NULL::text AS evidence_summary,
            relationship.from_entity_id,
            relationship.to_entity_id,
            compact.relationship_id,
            'active'::varchar(32) AS status,
            source_row.projection_run_id,
            NULL::jsonb AS output_locator,
            ('tabular_relationship_join:' || source_row.mapping_id::text)::varchar(160)
                AS projector_id,
            ('tabular_relationship_join:' || source_row.mapping_id::text)::varchar(256)
                AS write_scope,
            source_row.confidence,
            source_row.review_status,
            'asserted'::varchar(32) AS polarity
        FROM {TABLE} compact
        JOIN entity_tabular_contributions source_row
          ON source_row.id = compact.entity_tabular_contribution_id
        JOIN entity_relationships relationship
          ON relationship.id = compact.relationship_id
         AND relationship.project_id = source_row.project_id
         AND relationship.tenant_id IS NOT DISTINCT FROM source_row.tenant_id
         AND relationship.project_branch_id IS NOT DISTINCT FROM source_row.project_branch_id
        WHERE compact.project_branch_id IS NOT DISTINCT FROM source_row.project_branch_id
        """
    )


def downgrade() -> None:
    compact_only_assertions_exist = bool(
        op.get_bind().scalar(
            sa.text(
                f"""
                SELECT EXISTS (
                    SELECT 1
                    FROM {TABLE} compact
                    JOIN entity_tabular_contributions source_row
                      ON source_row.id = compact.entity_tabular_contribution_id
                    WHERE NOT EXISTS (
                        SELECT 1
                        FROM ontology_relationship_contributions generic
                        WHERE generic.project_id = source_row.project_id
                          AND generic.tenant_id IS NOT DISTINCT FROM source_row.tenant_id
                          AND generic.project_branch_id
                                IS NOT DISTINCT FROM source_row.project_branch_id
                          AND generic.relationship_id = compact.relationship_id
                          AND generic.contribution_key = compact.contribution_key
                          AND generic.status = 'active'
                    )
                )
                """
            )
        )
    )
    if compact_only_assertions_exist:
        raise RuntimeError(
            "cannot downgrade 0506 while compact-only relationship evidence exists; "
            "restore dual generic evidence before downgrading"
        )
    op.execute(f"DROP VIEW IF EXISTS {EVIDENCE_VIEW}")
    op.drop_index("ix_tabular_rel_assertion_entity_contribution", table_name=TABLE)
    op.drop_index("ix_tabular_rel_assertion_project_branch", table_name=TABLE)
    op.drop_index("ix_tabular_rel_assertion_relationship", table_name=TABLE)
    op.drop_table(TABLE)

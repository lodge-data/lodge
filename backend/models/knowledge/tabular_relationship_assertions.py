"""Compact row-backed assertions for tabular ontology relationships."""

from __future__ import annotations

import uuid

from sqlalchemy import DDL, CheckConstraint, Column, ForeignKey, Index, Text, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Field, SQLModel


class TabularRelationshipAssertion(SQLModel, table=True):
    """One exact tabular row assertion supporting a canonical relationship.

    Source, projection, mapping, row, and audit fields live on the referenced
    immutable entity contribution. This table stores only the relationship-
    specific cells and bindings instead of multiplying that evidence by every
    relationship emitted from the row.
    """

    __tablename__ = "tabular_relationship_assertions"
    __table_args__ = (
        CheckConstraint(
            "branch_scope_id = coalesce(project_branch_id, "
            "'00000000-0000-0000-0000-000000000000'::uuid)",
            name="ck_tabular_relationship_assertion_branch_scope",
        ),
        Index("ix_tabular_rel_assertion_relationship", "relationship_id"),
        Index(
            "ix_tabular_rel_assertion_branch_relationship",
            "branch_scope_id",
            "relationship_id",
            postgresql_include=(
                "assertion_id",
                "entity_tabular_contribution_id",
                "project_branch_id",
            ),
        ),
        Index("ix_tabular_rel_assertion_project_branch", "project_branch_id"),
        Index(
            "ix_tabular_rel_assertion_entity_contribution",
            "entity_tabular_contribution_id",
            "assertion_id",
            postgresql_include=(
                "branch_scope_id",
                "relationship_id",
                "project_branch_id",
            ),
        ),
    )

    # Main uses UUID(int=0); branches use their project_branch_id. Keeping the
    # scope outside assertion_id lets branch promotion retain the deterministic
    # assertion identity while Main and a working branch coexist.
    branch_scope_id: uuid.UUID = Field(
        sa_column=Column(PG_UUID(as_uuid=True), primary_key=True, nullable=False)
    )
    project_branch_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    assertion_id: uuid.UUID = Field(
        sa_column=Column(PG_UUID(as_uuid=True), primary_key=True, nullable=False)
    )
    evidence_id: uuid.UUID = Field(sa_column=Column(PG_UUID(as_uuid=True), nullable=False))
    contribution_key: str = Field(sa_column=Column(Text, nullable=False))
    entity_tabular_contribution_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_tabular_contributions.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    relationship_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_relationships.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    join_table_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(PG_UUID(as_uuid=True), nullable=True),
    )
    source_columns: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False),
    )


# Production creates this view in migration 0504. The metadata hooks keep the
# repository's create_all-based test schema behaviorally identical.
# A legacy contribution row ``c`` is superseded when a compact assertion or a
# bundled observation carries the same relationship and key for the same
# mapping row. Both predicates are shared with the per-run evidence counter
# (``backend.modules.ontology.projection.evidence_counts``) so the view and
# the counter cannot drift.
LEGACY_ROW_COMPACTED_SQL = """EXISTS (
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
    )"""

LEGACY_ROW_BUNDLED_SQL = """EXISTS (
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
    )"""


#: A bundled slot is as readable as a physical edge (migration 0721).
_SLOT_VISIBLE = """  AND ((SELECT NOT row_security_active('public.tabular_relationship_bundles')) OR
      ((bundled.access_tuple_id IS NULL OR bundled.access_tuple_id = ANY (ARRAY(
          SELECT tuple_id FROM public.principal_visible_tuples)))
      AND bundled.relationship_id <> ALL (ARRAY(
          SELECT public.lodge_access_held_ids('relationship')))
      AND bundled.target_entity_id <> ALL (ARRAY(
          SELECT public.lodge_access_held_ids('entity')))))
"""


def relationship_evidence_select_sql(*, bundle_bounds: str = "", slot_access: bool = False) -> str:
    """The evidence view's SELECT; ``bundle_bounds`` is builder-owned SQL that
    narrows the bundled arm before it unnests (the view itself binds none).

    ``slot_access`` applies each bundle slot's access requirement (migration
    0721), as the installed view does. The default keeps the frozen text
    migration 0521 installed.
    """
    slot_column, slot_alias, slot_visible = (
        (",\n    bundle.access_tuple_ids", ",\n    access_tuple_id", _SLOT_VISIBLE)
        if slot_access
        else ("", "", "")
    )

    return f"""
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
   OR NOT {LEGACY_ROW_COMPACTED_SQL}
  AND NOT {LEGACY_ROW_BUNDLED_SQL}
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
            ELSE '{{}}'::jsonb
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
            ELSE '{{}}'::jsonb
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
    bundle.mapping_ordinals{slot_column}
) AS bundled(
    relationship_id,
    target_entity_id,
    evidence_id,
    mapping_ordinal{slot_alias}
)
CROSS JOIN LATERAL (
    SELECT mapping.mapping_config->'relationship_mappings'->bundled.mapping_ordinal AS config
) relationship_mapping
WHERE bundle.project_branch_id IS NOT DISTINCT FROM source_row.project_branch_id
{slot_visible}{bundle_bounds}"""


RELATIONSHIP_EVIDENCE_VIEW_SQL = (
    "\nCREATE OR REPLACE VIEW ontology_relationship_evidence AS"
    + relationship_evidence_select_sql()
)

event.listen(SQLModel.metadata, "after_create", DDL(RELATIONSHIP_EVIDENCE_VIEW_SQL))
event.listen(
    SQLModel.metadata,
    "before_drop",
    DDL("DROP VIEW IF EXISTS ontology_relationship_evidence"),
)


__all__ = [
    "LEGACY_ROW_BUNDLED_SQL",
    "LEGACY_ROW_COMPACTED_SQL",
    "RELATIONSHIP_EVIDENCE_VIEW_SQL",
    "TabularRelationshipAssertion",
    "relationship_evidence_select_sql",
]

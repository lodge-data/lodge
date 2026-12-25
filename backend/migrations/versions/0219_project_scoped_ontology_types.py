"""project scoped ontology types

Revision ID: 0219
Revises: 0218
Create Date: 2026-05-24 09:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0219"
down_revision = "0218"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    return any(col["name"] == column for col in sa.inspect(bind).get_columns(table))


def upgrade() -> None:
    if not _has_column("entity_type_definitions", "project_id"):
        op.add_column("entity_type_definitions", sa.Column("project_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            "entity_type_definitions_project_id_fkey",
            "entity_type_definitions",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )
    if not _has_column("relationship_type_definitions", "project_id"):
        op.add_column(
            "relationship_type_definitions",
            sa.Column("project_id", sa.Uuid(), nullable=True),
        )
        op.create_foreign_key(
            "relationship_type_definitions_project_id_fkey",
            "relationship_type_definitions",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )
    if not _has_column("entity_resolution_rules", "project_id"):
        op.add_column(
            "entity_resolution_rules",
            sa.Column("project_id", sa.Uuid(), nullable=True),
        )
        op.create_foreign_key(
            "entity_resolution_rules_project_id_fkey",
            "entity_resolution_rules",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )
    if not _has_column("ontology_snapshots", "project_id"):
        op.add_column("ontology_snapshots", sa.Column("project_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            "ontology_snapshots_project_id_fkey",
            "ontology_snapshots",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )

    op.drop_index(
        "uq_relationship_type_def_tenant_name",
        table_name="relationship_type_definitions",
    )
    op.drop_index("ix_relationship_type_def_tenant", table_name="relationship_type_definitions")
    op.drop_index("ix_relationship_type_def_inference", table_name="relationship_type_definitions")
    op.drop_index("uq_entity_type_def_tenant_name", table_name="entity_type_definitions")
    op.drop_index("ix_entity_type_def_tenant", table_name="entity_type_definitions")
    op.drop_index("uq_entity_resolution_scope", table_name="entity_resolution_rules")
    op.drop_index("ix_entity_resolution_tenant_type", table_name="entity_resolution_rules")
    op.drop_index("ix_ontology_snapshots_tenant_captured", table_name="ontology_snapshots")

    op.execute(
        """
        INSERT INTO entity_type_definitions (
            id, tenant_id, project_id, name, display_name, description, properties,
            icon, color, deprecated_at, created_at, updated_at, created_by
        )
        SELECT
            gen_random_uuid(), e.tenant_id, p.id, e.name, e.display_name, e.description,
            e.properties, e.icon, e.color, e.deprecated_at, e.created_at, e.updated_at,
            e.created_by
        FROM entity_type_definitions e
        JOIN projects p ON (
            (e.tenant_id IS NULL AND p.tenant_id IS NULL)
            OR e.tenant_id = p.tenant_id
        )
        WHERE e.project_id IS NULL
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO relationship_type_definitions (
            id, tenant_id, project_id, name, display_name, description,
            from_entity_type, to_entity_type, cardinality, properties,
            inference_enabled, inference_policy, deprecated_at, created_at,
            updated_at, created_by
        )
        SELECT
            gen_random_uuid(), r.tenant_id, p.id, r.name, r.display_name, r.description,
            r.from_entity_type, r.to_entity_type, r.cardinality, r.properties,
            r.inference_enabled, r.inference_policy, r.deprecated_at, r.created_at,
            r.updated_at, r.created_by
        FROM relationship_type_definitions r
        JOIN projects p ON (
            (r.tenant_id IS NULL AND p.tenant_id IS NULL)
            OR r.tenant_id = p.tenant_id
        )
        WHERE r.project_id IS NULL
        ON CONFLICT DO NOTHING
        """
    )
    op.execute("DELETE FROM relationship_type_definitions WHERE project_id IS NULL")
    op.execute("DELETE FROM entity_type_definitions WHERE project_id IS NULL")
    op.alter_column("relationship_type_definitions", "project_id", nullable=False)
    op.alter_column("entity_type_definitions", "project_id", nullable=False)
    op.execute(
        """
        INSERT INTO entity_resolution_rules (
            id, tenant_id, project_id, entity_type_name, rule_kind, match_property,
            enabled, description, created_at, updated_at, created_by
        )
        SELECT
            gen_random_uuid(), r.tenant_id, p.id, r.entity_type_name, r.rule_kind,
            r.match_property, r.enabled, r.description, r.created_at, r.updated_at,
            r.created_by
        FROM entity_resolution_rules r
        JOIN projects p ON (
            (r.tenant_id IS NULL AND p.tenant_id IS NULL)
            OR r.tenant_id = p.tenant_id
        )
        WHERE r.project_id IS NULL
        ON CONFLICT DO NOTHING
        """
    )
    op.execute("DELETE FROM entity_resolution_rules WHERE project_id IS NULL")
    op.alter_column("entity_resolution_rules", "project_id", nullable=False)
    op.execute(
        """
        INSERT INTO ontology_snapshots (
            id, tenant_id, project_id, label, snapshot, entity_type_count,
            relationship_type_count, captured_at, captured_by
        )
        SELECT
            gen_random_uuid(), s.tenant_id, p.id, s.label, s.snapshot,
            s.entity_type_count, s.relationship_type_count, s.captured_at,
            s.captured_by
        FROM ontology_snapshots s
        JOIN projects p ON (
            (s.tenant_id IS NULL AND p.tenant_id IS NULL)
            OR s.tenant_id = p.tenant_id
        )
        WHERE s.project_id IS NULL
        """
    )
    op.execute("DELETE FROM ontology_snapshots WHERE project_id IS NULL")
    op.alter_column("ontology_snapshots", "project_id", nullable=False)

    op.create_index(
        "uq_entity_type_def_project_name",
        "entity_type_definitions",
        ["tenant_id", "project_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_entity_type_def_project",
        "entity_type_definitions",
        ["tenant_id", "project_id"],
    )
    op.create_index(
        "uq_relationship_type_def_project_name",
        "relationship_type_definitions",
        ["tenant_id", "project_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_relationship_type_def_project",
        "relationship_type_definitions",
        ["tenant_id", "project_id"],
    )
    op.create_index(
        "ix_relationship_type_def_inference",
        "relationship_type_definitions",
        ["tenant_id", "project_id", "inference_enabled", "deprecated_at"],
    )
    op.create_index(
        "ix_entity_resolution_tenant_type",
        "entity_resolution_rules",
        ["tenant_id", "project_id", "entity_type_name"],
    )
    op.create_index(
        "uq_entity_resolution_scope",
        "entity_resolution_rules",
        ["tenant_id", "project_id", "entity_type_name", "rule_kind", "match_property"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_ontology_snapshots_project_captured",
        "ontology_snapshots",
        ["tenant_id", "project_id", sa.text("captured_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("uq_entity_resolution_scope", table_name="entity_resolution_rules")
    op.drop_index("ix_entity_resolution_tenant_type", table_name="entity_resolution_rules")
    op.drop_index("ix_ontology_snapshots_project_captured", table_name="ontology_snapshots")
    op.drop_index("ix_relationship_type_def_inference", table_name="relationship_type_definitions")
    op.drop_index("ix_relationship_type_def_project", table_name="relationship_type_definitions")
    op.drop_index(
        "uq_relationship_type_def_project_name",
        table_name="relationship_type_definitions",
    )
    op.drop_index("ix_entity_type_def_project", table_name="entity_type_definitions")
    op.drop_index("uq_entity_type_def_project_name", table_name="entity_type_definitions")
    op.create_index(
        "uq_entity_type_def_tenant_name",
        "entity_type_definitions",
        ["tenant_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index("ix_entity_type_def_tenant", "entity_type_definitions", ["tenant_id"])
    op.create_index(
        "uq_relationship_type_def_tenant_name",
        "relationship_type_definitions",
        ["tenant_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_relationship_type_def_tenant",
        "relationship_type_definitions",
        ["tenant_id"],
    )
    op.create_index(
        "ix_relationship_type_def_inference",
        "relationship_type_definitions",
        ["tenant_id", "inference_enabled", "deprecated_at"],
    )
    op.create_index(
        "uq_entity_resolution_scope",
        "entity_resolution_rules",
        ["tenant_id", "entity_type_name", "rule_kind", "match_property"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_entity_resolution_tenant_type",
        "entity_resolution_rules",
        ["tenant_id", "entity_type_name"],
    )
    op.create_index(
        "ix_ontology_snapshots_tenant_captured",
        "ontology_snapshots",
        ["tenant_id", sa.text("captured_at DESC")],
    )
    op.drop_constraint(
        "ontology_snapshots_project_id_fkey",
        "ontology_snapshots",
        type_="foreignkey",
    )
    op.drop_constraint(
        "entity_resolution_rules_project_id_fkey",
        "entity_resolution_rules",
        type_="foreignkey",
    )
    op.drop_constraint(
        "relationship_type_definitions_project_id_fkey",
        "relationship_type_definitions",
        type_="foreignkey",
    )
    op.drop_constraint(
        "entity_type_definitions_project_id_fkey",
        "entity_type_definitions",
        type_="foreignkey",
    )
    op.drop_column("relationship_type_definitions", "project_id")
    op.drop_column("entity_type_definitions", "project_id")
    op.drop_column("entity_resolution_rules", "project_id")
    op.drop_column("ontology_snapshots", "project_id")

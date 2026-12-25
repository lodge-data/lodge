"""Add verified subject identities and mandatory row-scope policy."""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0472"
down_revision: Union[str, None] = "0471"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "principal_subject_bindings",
        *_base_columns(),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("namespace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("namespace_name", sa.String(length=80), nullable=False),
        sa.Column("normalized_value", sa.String(length=512), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="manual"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("verified_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("justification", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "source IN ('manual', 'external_id', 'import', 'scim')",
            name="ck_principal_subject_binding_source",
        ),
        sa.CheckConstraint(
            "length(btrim(normalized_value)) > 0",
            name="ck_principal_subject_binding_value_present",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["namespace_id"], ["identity_namespaces.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["verified_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "user_id",
            "namespace_id",
            "normalized_value",
            name="uq_principal_subject_binding_identity",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_principal_subject_binding_lookup",
        "principal_subject_bindings",
        ["tenant_id", "user_id", "namespace_id", "active"],
    )
    op.create_index(
        "ix_principal_subject_binding_namespace_value",
        "principal_subject_bindings",
        ["namespace_id", "normalized_value"],
    )
    op.create_index(
        "ix_principal_subject_bindings_tenant_id", "principal_subject_bindings", ["tenant_id"]
    )

    op.create_table(
        "subject_identity_rules",
        *_base_columns(),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("property_name", sa.String(length=256), nullable=True),
        sa.Column("namespace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("namespace_name", sa.String(length=80), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.CheckConstraint(
            "source_kind IN ('property', 'identifier_claim')",
            name="ck_subject_identity_rule_source_kind",
        ),
        sa.CheckConstraint(
            "(source_kind = 'property' AND property_name IS NOT NULL) OR "
            "(source_kind = 'identifier_claim' AND property_name IS NULL)",
            name="ck_subject_identity_rule_property_shape",
        ),
        sa.CheckConstraint(
            "property_name IS NULL OR length(btrim(property_name)) > 0",
            name="ck_subject_identity_rule_property_present",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["namespace_id"], ["identity_namespaces.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "entity_type",
            "namespace_id",
            name="uq_subject_identity_rule_type_namespace",
        ),
    )
    op.create_index(
        "ix_subject_identity_rule_project_type",
        "subject_identity_rules",
        ["project_id", "entity_type", "active"],
    )
    op.create_index(
        "ix_subject_identity_rule_namespace", "subject_identity_rules", ["namespace_id"]
    )
    op.create_index("ix_subject_identity_rules_tenant_id", "subject_identity_rules", ["tenant_id"])

    op.create_table(
        "subject_assignments",
        *_base_columns(),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_kind", sa.String(length=32), nullable=False, server_default="entity"),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("namespace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("namespace_name", sa.String(length=80), nullable=False),
        sa.Column("normalized_value", sa.String(length=512), nullable=False),
        sa.Column("origin", sa.String(length=32), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("parent_assignment_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_edge_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint("target_kind = 'entity'", name="ck_subject_assignment_target_kind"),
        sa.CheckConstraint(
            "origin IN ('rule', 'derived', 'reconciled', 'import')",
            name="ck_subject_assignment_origin",
        ),
        sa.CheckConstraint(
            "length(btrim(normalized_value)) > 0",
            name="ck_subject_assignment_value_present",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["namespace_id"], ["identity_namespaces.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["rule_id"], ["subject_identity_rules.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["parent_assignment_id"], ["subject_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["source_edge_id"], ["asset_edges.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "target_kind",
            "target_id",
            "namespace_id",
            "normalized_value",
            "project_branch_id",
            name="uq_subject_assignment_target_value",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_subject_assignment_target",
        "subject_assignments",
        ["target_kind", "target_id", "namespace_id", "project_branch_id"],
    )
    op.create_index(
        "ix_subject_assignment_scope_lookup",
        "subject_assignments",
        ["tenant_id", "project_id", "namespace_id", "normalized_value"],
    )
    op.create_index("ix_subject_assignment_rule", "subject_assignments", ["rule_id"])
    op.create_index("ix_subject_assignment_parent", "subject_assignments", ["parent_assignment_id"])
    op.create_index("ix_subject_assignment_source_edge", "subject_assignments", ["source_edge_id"])
    op.create_index(
        "ix_subject_assignments_project_branch_id",
        "subject_assignments",
        ["project_branch_id"],
    )
    op.create_index("ix_subject_assignments_tenant_id", "subject_assignments", ["tenant_id"])

    op.create_table(
        "subject_scope_policies",
        *_base_columns(),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("namespace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("namespace_name", sa.String(length=80), nullable=False),
        sa.Column("blocks_read", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("blocks_write", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("blocks_export", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("blocks_embed", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("blocks_agent", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("blocks_aggregate", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.CheckConstraint(
            "blocks_read OR blocks_write OR blocks_export OR blocks_embed OR "
            "blocks_agent OR blocks_aggregate",
            name="ck_subject_scope_policy_has_dimension",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["role_id"], ["role_definitions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["namespace_id"], ["identity_namespaces.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "role_id",
            "entity_type",
            name="uq_subject_scope_policy_role_type",
        ),
    )
    op.create_index(
        "ix_subject_scope_policy_project_type",
        "subject_scope_policies",
        ["project_id", "entity_type", "active"],
    )
    op.create_index("ix_subject_scope_policy_role", "subject_scope_policies", ["role_id"])
    op.create_index("ix_subject_scope_policy_namespace", "subject_scope_policies", ["namespace_id"])
    op.create_index("ix_subject_scope_policies_tenant_id", "subject_scope_policies", ["tenant_id"])

    op.create_table(
        "subject_reconciliation_runs",
        *_base_columns(),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("progress_phase", sa.String(length=64), nullable=False, server_default="queued"),
        sa.Column("progress_completed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("progress_total", sa.Integer(), nullable=True),
        sa.Column("assignments_created", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("assignments_removed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "progress_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'cancelling', 'cancelled', 'succeeded', 'failed')",
            name="ck_subject_reconciliation_run_status",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_subject_reconciliation_run_project_created",
        "subject_reconciliation_runs",
        ["project_id", "created_at"],
    )
    op.create_index(
        "ix_subject_reconciliation_run_status", "subject_reconciliation_runs", ["status"]
    )
    op.create_index(
        "ix_subject_reconciliation_runs_tenant_id", "subject_reconciliation_runs", ["tenant_id"]
    )
    op.create_index(
        "uq_subject_reconciliation_run_active_project",
        "subject_reconciliation_runs",
        ["project_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running', 'cancelling')"),
    )

    # Authorization assignments may never outlive the identity evidence that
    # produced them. Registry writes immediately rebuild property-derived rows;
    # less common direct entity writers fail closed until reconciliation.
    op.execute(
        """
        CREATE FUNCTION invalidate_changed_entity_subject_assignments()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          DELETE FROM subject_assignments assignment
          USING subject_identity_rules rule
          WHERE assignment.rule_id = rule.id
            AND assignment.target_kind = 'entity'
            AND assignment.target_id = NEW.id
            AND rule.source_kind = 'property'
            AND (
              OLD.entity_type IS DISTINCT FROM NEW.entity_type
              OR (OLD.properties -> rule.property_name)::jsonb
                   IS DISTINCT FROM (NEW.properties -> rule.property_name)::jsonb
            );
          RETURN NEW;
        END;
        $$;

        CREATE TRIGGER trg_entities_invalidate_subject_assignments
        AFTER UPDATE OF entity_type, properties ON entities
        FOR EACH ROW EXECUTE FUNCTION invalidate_changed_entity_subject_assignments();
        """
    )
    # Identifier claims are already normalized. Maintain their assignments in
    # the same transaction so new valid claims become usable immediately and
    # revoked/changed claims can never leave stale access behind.
    op.execute(
        """
        CREATE FUNCTION rebuild_identifier_claim_subject_assignments(
          claim_entity_id uuid,
          claim_namespace_id uuid,
          claim_project_id uuid,
          claim_tenant_id uuid,
          claim_entity_type text
        ) RETURNS void LANGUAGE plpgsql AS $$
        BEGIN
          IF claim_entity_id IS NULL THEN
            RETURN;
          END IF;
          DELETE FROM subject_assignments assignment
          USING subject_identity_rules rule
          WHERE assignment.rule_id = rule.id
            AND assignment.target_kind = 'entity'
            AND assignment.target_id = claim_entity_id
            AND rule.source_kind = 'identifier_claim'
            AND rule.namespace_id = claim_namespace_id;

          INSERT INTO subject_assignments (
            id, tenant_id, created_at, updated_at, project_id, project_branch_id,
            target_kind, target_id, namespace_id, namespace_name,
            normalized_value, origin, rule_id
          )
          SELECT DISTINCT ON (rule.id, claim.normalized_value)
            gen_random_uuid(), rule.tenant_id, now(), now(), rule.project_id,
            claim.project_branch_id,
            'entity', claim_entity_id, rule.namespace_id, rule.namespace_name,
            claim.normalized_value, 'rule', rule.id
          FROM subject_identity_rules rule
          JOIN entity_identifier_claims claim
            ON claim.project_id = rule.project_id
           AND claim.tenant_id IS NOT DISTINCT FROM rule.tenant_id
           AND claim.entity_id = claim_entity_id
           AND claim.entity_type_name = rule.entity_type
           AND claim.namespace_id = rule.namespace_id
           AND claim.revoked_at IS NULL
           AND claim.validation_status = 'valid'
          WHERE rule.project_id = claim_project_id
            AND rule.tenant_id IS NOT DISTINCT FROM claim_tenant_id
            AND rule.entity_type = claim_entity_type
            AND rule.source_kind = 'identifier_claim'
            AND rule.namespace_id = claim_namespace_id
            AND rule.active IS TRUE
          ON CONFLICT (
            target_kind, target_id, namespace_id, normalized_value, project_branch_id
          )
          DO NOTHING;
        END;
        $$;

        CREATE FUNCTION sync_identifier_claim_subject_assignments()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP IN ('UPDATE', 'DELETE') THEN
            PERFORM rebuild_identifier_claim_subject_assignments(
              OLD.entity_id, OLD.namespace_id, OLD.project_id,
              OLD.tenant_id, OLD.entity_type_name
            );
          END IF;
          IF TG_OP IN ('INSERT', 'UPDATE') THEN
            PERFORM rebuild_identifier_claim_subject_assignments(
              NEW.entity_id, NEW.namespace_id, NEW.project_id,
              NEW.tenant_id, NEW.entity_type_name
            );
          END IF;
          IF TG_OP = 'DELETE' THEN
            RETURN OLD;
          END IF;
          RETURN NEW;
        END;
        $$;

        CREATE TRIGGER trg_identifier_claims_sync_subject_assignments
        AFTER INSERT OR UPDATE OF entity_id, entity_type_name, namespace_id,
          normalized_value, validation_status, revoked_at, project_branch_id OR DELETE
        ON entity_identifier_claims
        FOR EACH ROW EXECUTE FUNCTION sync_identifier_claim_subject_assignments();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_identifier_claims_sync_subject_assignments "
        "ON entity_identifier_claims"
    )
    op.execute("DROP FUNCTION IF EXISTS sync_identifier_claim_subject_assignments()")
    op.execute(
        "DROP FUNCTION IF EXISTS rebuild_identifier_claim_subject_assignments"
        "(uuid, uuid, uuid, uuid, text)"
    )
    op.execute("DROP TRIGGER IF EXISTS trg_entities_invalidate_subject_assignments ON entities")
    op.execute("DROP FUNCTION IF EXISTS invalidate_changed_entity_subject_assignments()")
    op.drop_table("subject_reconciliation_runs")
    op.drop_table("subject_scope_policies")
    op.drop_table("subject_assignments")
    op.drop_table("subject_identity_rules")
    op.drop_table("principal_subject_bindings")

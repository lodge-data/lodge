"""Maintain identifier subject assignments once per insert statement.

Revision ID: 0504
Revises: 0503
"""

from __future__ import annotations

from alembic import op

revision = "0504"
down_revision = "0503"
branch_labels = None
depends_on = None


def _create_valid_indexes_concurrently(replacements: dict[str, str]) -> None:
    bind = op.get_bind()
    for name, definition in replacements.items():
        invalid = bind.exec_driver_sql(
            """
            SELECT EXISTS (
              SELECT 1
              FROM pg_class index_relation
              JOIN pg_namespace namespace ON namespace.oid = index_relation.relnamespace
              JOIN pg_index index_state ON index_state.indexrelid = index_relation.oid
              WHERE namespace.nspname = current_schema()
                AND index_relation.relname = %s
                AND index_state.indrelid = 'entity_identifier_claims'::regclass
                AND (NOT index_state.indisvalid OR NOT index_state.indisready)
            )
            """,
            (name,),
        ).scalar_one()
        if invalid:
            op.execute(f"DROP INDEX CONCURRENTLY {name}")
        op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} {definition}")
        valid = bind.exec_driver_sql(
            """
            SELECT EXISTS (
              SELECT 1
              FROM pg_class index_relation
              JOIN pg_namespace namespace ON namespace.oid = index_relation.relnamespace
              JOIN pg_index index_state ON index_state.indexrelid = index_relation.oid
              WHERE namespace.nspname = current_schema()
                AND index_relation.relname = %s
                AND index_state.indrelid = 'entity_identifier_claims'::regclass
                AND index_state.indisvalid
                AND index_state.indisready
            )
            """,
            (name,),
        ).scalar_one()
        if not valid:
            raise RuntimeError(f"identifier claim replacement index is invalid: {name}")


def upgrade() -> None:
    with op.get_context().autocommit_block():
        replacements = {
            "ix_entity_identifier_claims_contribution_nonnull": """
                ON entity_identifier_claims (ontology_entity_contribution_id)
                WHERE ontology_entity_contribution_id IS NOT NULL""",
            "ix_entity_identifier_claims_tabular_contribution_nonnull": """
                ON entity_identifier_claims (entity_tabular_contribution_id)
                WHERE entity_tabular_contribution_id IS NOT NULL""",
            "ix_entity_identifier_claims_branch_nonnull": """
                ON entity_identifier_claims (project_branch_id)
                WHERE project_branch_id IS NOT NULL""",
        }
        _create_valid_indexes_concurrently(replacements)
        for statement in (
            "DROP INDEX CONCURRENTLY IF EXISTS ix_entity_identifier_claims_entity",
            "DROP INDEX CONCURRENTLY IF EXISTS ix_entity_identifier_claims_contribution",
            """DROP INDEX CONCURRENTLY IF EXISTS
            ix_entity_identifier_claims_tabular_contribution""",
            "DROP INDEX CONCURRENTLY IF EXISTS ix_entity_identifier_claims_test_run_id",
        ):
            op.execute(statement)
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """
        DROP TRIGGER trg_identifier_claims_sync_subject_assignments
        ON entity_identifier_claims;

        CREATE OR REPLACE FUNCTION rebuild_identifier_claim_subject_assignments(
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
          SELECT DISTINCT ON (
            rule.id, claim.normalized_value, claim.project_branch_id
          )
            gen_random_uuid(), rule.tenant_id, now(), now(), rule.project_id,
            claim.project_branch_id, 'entity', claim_entity_id,
            rule.namespace_id, rule.namespace_name, claim.normalized_value,
            'rule', rule.id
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
          ORDER BY rule.id, claim.normalized_value, claim.project_branch_id,
            claim.created_at DESC, claim.id DESC
          ON CONFLICT (
            target_kind, target_id, namespace_id, normalized_value, project_branch_id
          )
          DO NOTHING;
        END;
        $$;

        CREATE FUNCTION insert_identifier_claim_subject_assignments()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          DELETE FROM subject_assignments assignment
          USING subject_identity_rules rule, (
            SELECT DISTINCT
              claim.entity_id, claim.namespace_id, claim.project_id,
              claim.tenant_id, claim.entity_type_name
            FROM new_identifier_claims claim
            WHERE claim.entity_id IS NOT NULL
          ) affected
          WHERE assignment.rule_id = rule.id
            AND assignment.target_kind = 'entity'
            AND assignment.target_id = affected.entity_id
            AND rule.source_kind = 'identifier_claim'
            AND rule.namespace_id = affected.namespace_id
            AND rule.project_id = affected.project_id
            AND rule.tenant_id IS NOT DISTINCT FROM affected.tenant_id
            AND rule.entity_type = affected.entity_type_name;

          INSERT INTO subject_assignments (
            id, tenant_id, created_at, updated_at, project_id, project_branch_id,
            target_kind, target_id, namespace_id, namespace_name,
            normalized_value, origin, rule_id
          )
          SELECT DISTINCT ON (
            rule.id, claim.entity_id, claim.normalized_value, claim.project_branch_id
          )
            gen_random_uuid(), rule.tenant_id, now(), now(), rule.project_id,
            claim.project_branch_id, 'entity', claim.entity_id, rule.namespace_id,
            rule.namespace_name, claim.normalized_value, 'rule', rule.id
          FROM (
            SELECT DISTINCT
              inserted.entity_id, inserted.namespace_id, inserted.project_id,
              inserted.tenant_id, inserted.entity_type_name
            FROM new_identifier_claims inserted
            WHERE inserted.entity_id IS NOT NULL
          ) affected
          JOIN subject_identity_rules rule
            ON rule.project_id = affected.project_id
           AND rule.tenant_id IS NOT DISTINCT FROM affected.tenant_id
           AND rule.entity_type = affected.entity_type_name
           AND rule.namespace_id = affected.namespace_id
          JOIN entity_identifier_claims claim
            ON claim.project_id = affected.project_id
           AND claim.tenant_id IS NOT DISTINCT FROM affected.tenant_id
           AND claim.entity_id = affected.entity_id
           AND claim.entity_type_name = affected.entity_type_name
           AND claim.namespace_id = affected.namespace_id
           AND claim.revoked_at IS NULL
           AND claim.validation_status = 'valid'
          WHERE rule.source_kind = 'identifier_claim'
            AND rule.active IS TRUE
          ORDER BY rule.id, claim.entity_id, claim.normalized_value,
            claim.project_branch_id, claim.created_at DESC, claim.id DESC
          ON CONFLICT (
            target_kind, target_id, namespace_id, normalized_value, project_branch_id
          )
          DO NOTHING;
          RETURN NULL;
        END;
        $$;

        CREATE TRIGGER trg_identifier_claims_insert_subject_assignments
        AFTER INSERT ON entity_identifier_claims
        REFERENCING NEW TABLE AS new_identifier_claims
        FOR EACH STATEMENT
        EXECUTE FUNCTION insert_identifier_claim_subject_assignments();

        CREATE TRIGGER trg_identifier_claims_sync_subject_assignments
        AFTER UPDATE OF entity_id, entity_type_name, namespace_id,
          normalized_value, validation_status, revoked_at, project_branch_id OR DELETE
        ON entity_identifier_claims
        FOR EACH ROW EXECUTE FUNCTION sync_identifier_claim_subject_assignments();
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TRIGGER trg_identifier_claims_sync_subject_assignments
        ON entity_identifier_claims;
        DROP TRIGGER trg_identifier_claims_insert_subject_assignments
        ON entity_identifier_claims;
        DROP FUNCTION insert_identifier_claim_subject_assignments();

        CREATE TRIGGER trg_identifier_claims_sync_subject_assignments
        AFTER INSERT OR UPDATE OF entity_id, entity_type_name, namespace_id,
          normalized_value, validation_status, revoked_at, project_branch_id OR DELETE
        ON entity_identifier_claims
        FOR EACH ROW EXECUTE FUNCTION sync_identifier_claim_subject_assignments();
        """
    )
    with op.get_context().autocommit_block():
        _create_valid_indexes_concurrently(
            {
                "ix_entity_identifier_claims_entity": """
                    ON entity_identifier_claims (tenant_id, entity_id)""",
                "ix_entity_identifier_claims_contribution": """
                    ON entity_identifier_claims (ontology_entity_contribution_id)""",
                "ix_entity_identifier_claims_tabular_contribution": """
                    ON entity_identifier_claims (entity_tabular_contribution_id)""",
                "ix_entity_identifier_claims_test_run_id": """
                    ON entity_identifier_claims (project_branch_id)""",
            }
        )
        for statement in (
            """DROP INDEX CONCURRENTLY IF EXISTS
            ix_entity_identifier_claims_contribution_nonnull""",
            """DROP INDEX CONCURRENTLY IF EXISTS
            ix_entity_identifier_claims_tabular_contribution_nonnull""",
            "DROP INDEX CONCURRENTLY IF EXISTS ix_entity_identifier_claims_branch_nonnull",
        ):
            op.execute(statement)

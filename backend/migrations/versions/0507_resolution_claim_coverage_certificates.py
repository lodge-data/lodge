"""Cache exact claim coverage behind transaction-safe project generations.

Revision ID: 0507
Revises: 0506
"""

from __future__ import annotations

from alembic import op

revision = "0507"
down_revision = "0506"
branch_labels = None
depends_on = None

_INPUT_TABLES = (
    "entities",
    "entity_identifier_claims",
    "ontology_entity_contributions",
    "tabular_ontology_mappings",
    "ontology_projection_runs",
    "project_branch_changes",
)

_STATEMENT_UPDATE_TABLES = tuple(
    table_name for table_name in _INPUT_TABLES if table_name != "ontology_projection_runs"
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE entity_resolution_claim_coverage_generations (
          project_id uuid PRIMARY KEY
            REFERENCES projects(id) ON DELETE CASCADE,
          generation bigint NOT NULL DEFAULT 0,
          updated_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE entity_resolution_claim_coverage_certificates (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          project_id uuid NOT NULL
            REFERENCES projects(id) ON DELETE CASCADE,
          project_branch_id uuid NULL
            REFERENCES project_branches(id) ON DELETE CASCADE,
          tenant_id uuid NULL,
          entity_type_name varchar(64) NOT NULL,
          namespace_id uuid NOT NULL
            REFERENCES identity_namespaces(id) ON DELETE CASCADE,
          namespace_name varchar(255) NOT NULL,
          generation bigint NOT NULL,
          claim_count bigint NOT NULL,
          entity_count bigint NOT NULL,
          certified_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_resolution_claim_coverage_certificate
            UNIQUE NULLS NOT DISTINCT (
              project_id, project_branch_id, tenant_id,
              entity_type_name, namespace_id, namespace_name
            )
        );

        CREATE FUNCTION bump_resolution_claim_coverage_generation_new()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          INSERT INTO entity_resolution_claim_coverage_generations (
            project_id, generation, updated_at
          )
          SELECT DISTINCT project_id, 1, now()
          FROM new_claim_coverage_rows
          WHERE project_id IS NOT NULL
          ON CONFLICT (project_id) DO UPDATE
          SET generation =
                entity_resolution_claim_coverage_generations.generation + 1,
              updated_at = now();
          RETURN NULL;
        END;
        $$;

        CREATE FUNCTION bump_resolution_claim_coverage_generation_old()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          INSERT INTO entity_resolution_claim_coverage_generations (
            project_id, generation, updated_at
          )
          SELECT DISTINCT project_id, 1, now()
          FROM old_claim_coverage_rows
          WHERE project_id IS NOT NULL
          ON CONFLICT (project_id) DO UPDATE
          SET generation =
                entity_resolution_claim_coverage_generations.generation + 1,
              updated_at = now();
          RETURN NULL;
        END;
        $$;

        CREATE FUNCTION bump_resolution_claim_coverage_generation_update()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          INSERT INTO entity_resolution_claim_coverage_generations (
            project_id, generation, updated_at
          )
          SELECT project_id, 1, now()
          FROM (
            SELECT project_id FROM old_claim_coverage_rows
            UNION
            SELECT project_id FROM new_claim_coverage_rows
          ) changed_projects
          WHERE project_id IS NOT NULL
          ON CONFLICT (project_id) DO UPDATE
          SET generation =
                entity_resolution_claim_coverage_generations.generation + 1,
              updated_at = now();
          RETURN NULL;
        END;
        $$;

        CREATE FUNCTION bump_resolution_claim_coverage_generation_projection_update()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          INSERT INTO entity_resolution_claim_coverage_generations (
            project_id, generation, updated_at
          )
          SELECT DISTINCT project_id, 1, now()
          FROM (VALUES (OLD.project_id), (NEW.project_id)) changed(project_id)
          WHERE project_id IS NOT NULL
          ON CONFLICT (project_id) DO UPDATE
          SET generation =
                entity_resolution_claim_coverage_generations.generation + 1,
              updated_at = now();
          RETURN NULL;
        END;
        $$;
        """
    )
    for table_name in _INPUT_TABLES:
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_claim_coverage_insert
            AFTER INSERT ON {table_name}
            REFERENCING NEW TABLE AS new_claim_coverage_rows
            FOR EACH STATEMENT
            EXECUTE FUNCTION bump_resolution_claim_coverage_generation_new();

            CREATE TRIGGER trg_{table_name}_claim_coverage_delete
            AFTER DELETE ON {table_name}
            REFERENCING OLD TABLE AS old_claim_coverage_rows
            FOR EACH STATEMENT
            EXECUTE FUNCTION bump_resolution_claim_coverage_generation_old();
            """
        )
    for table_name in _STATEMENT_UPDATE_TABLES:
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_claim_coverage_update
            AFTER UPDATE ON {table_name}
            REFERENCING OLD TABLE AS old_claim_coverage_rows
                        NEW TABLE AS new_claim_coverage_rows
            FOR EACH STATEMENT
            EXECUTE FUNCTION bump_resolution_claim_coverage_generation_update();
            """
        )
    op.execute(
        """
        CREATE TRIGGER trg_ontology_projection_runs_claim_coverage_update
        AFTER UPDATE OF project_id, project_branch_id
        ON ontology_projection_runs
        FOR EACH ROW
        WHEN (
          OLD.project_id IS DISTINCT FROM NEW.project_id
          OR OLD.project_branch_id IS DISTINCT FROM NEW.project_branch_id
        )
        EXECUTE FUNCTION
          bump_resolution_claim_coverage_generation_projection_update();
        """
    )


def downgrade() -> None:
    for table_name in reversed(_INPUT_TABLES):
        for operation in ("delete", "update", "insert"):
            op.execute(f"DROP TRIGGER trg_{table_name}_claim_coverage_{operation} ON {table_name}")
    op.execute(
        """
        DROP FUNCTION bump_resolution_claim_coverage_generation_update();
        DROP FUNCTION IF EXISTS
          bump_resolution_claim_coverage_generation_projection_update();
        DROP FUNCTION bump_resolution_claim_coverage_generation_old();
        DROP FUNCTION bump_resolution_claim_coverage_generation_new();
        DROP TABLE entity_resolution_claim_coverage_certificates;
        DROP TABLE entity_resolution_claim_coverage_generations;
        """
    )

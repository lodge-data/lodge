"""Bump claim-coverage generations without a shared row lock.

The generation counter was one row per project, updated by statement
triggers on every claim-affecting table. A long transaction that touched
any of those tables (a materialization run inserting branch changes for
hundreds of thousands of entities) held that row's lock until it committed,
so every other writer that fired the same trigger -- creating a mapping,
recording a branch change -- queued behind it for the run's whole duration.

Generations are now append-only: each bump inserts a row drawn from one
sequence, and readers take the project's maximum. Inserts never wait on
one another. The certificate writer prunes superseded rows for its project.

Revision ID: 0511
Revises: 0510
"""

from __future__ import annotations

from alembic import op

revision = "0511"
down_revision = "0510"
branch_labels = None
depends_on = None

_CHANGED_ROWS = (
    "(SELECT project_id FROM old_claim_coverage_rows "
    "UNION SELECT project_id FROM new_claim_coverage_rows) changed"
)
_PROJECTION_ROWS = "(VALUES (OLD.project_id), (NEW.project_id)) AS changed(project_id)"

# One row per project per statement: project ids are deduplicated BEFORE the
# sequence is drawn, because nextval() is volatile and a DISTINCT over it
# would keep one row per changed source row.
_BUMP_BODY = """
          INSERT INTO entity_resolution_claim_coverage_generations (
            project_id, generation, updated_at
          )
          SELECT changed.project_id,
                 nextval('resolution_claim_coverage_generation_seq'),
                 now()
          FROM (
            SELECT DISTINCT project_id FROM {source} WHERE project_id IS NOT NULL
          ) changed;
          RETURN NULL;
"""


def upgrade() -> None:
    op.execute(
        """
        CREATE SEQUENCE resolution_claim_coverage_generation_seq AS bigint;
        SELECT setval(
          'resolution_claim_coverage_generation_seq',
          GREATEST(
            (SELECT COALESCE(MAX(generation), 0) FROM entity_resolution_claim_coverage_generations),
            1
          )
        );
        ALTER TABLE entity_resolution_claim_coverage_generations
          DROP CONSTRAINT entity_resolution_claim_coverage_generations_pkey,
          ALTER COLUMN generation DROP DEFAULT,
          ADD PRIMARY KEY (project_id, generation);
        """
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION bump_resolution_claim_coverage_generation_new()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
{_BUMP_BODY.format(source="new_claim_coverage_rows")}
        END;
        $$;
        CREATE OR REPLACE FUNCTION bump_resolution_claim_coverage_generation_old()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
{_BUMP_BODY.format(source="old_claim_coverage_rows")}
        END;
        $$;
        CREATE OR REPLACE FUNCTION bump_resolution_claim_coverage_generation_update()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
{_BUMP_BODY.format(source=_CHANGED_ROWS)}
        END;
        $$;
        CREATE OR REPLACE FUNCTION bump_resolution_claim_coverage_generation_projection_update()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
{_BUMP_BODY.format(source=_PROJECTION_ROWS)}
        END;
        $$;
        """
    )


_LEGACY_BUMP = """
          INSERT INTO entity_resolution_claim_coverage_generations (
            project_id, generation, updated_at
          )
          SELECT DISTINCT project_id, 1, now()
          FROM {source}
          WHERE project_id IS NOT NULL
          ON CONFLICT (project_id) DO UPDATE
          SET generation =
                entity_resolution_claim_coverage_generations.generation + 1,
              updated_at = now();
          RETURN NULL;
"""


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM entity_resolution_claim_coverage_generations g
        WHERE generation < (
          SELECT MAX(generation) FROM entity_resolution_claim_coverage_generations
          WHERE project_id = g.project_id
        );
        ALTER TABLE entity_resolution_claim_coverage_generations
          DROP CONSTRAINT entity_resolution_claim_coverage_generations_pkey,
          ADD PRIMARY KEY (project_id),
          ALTER COLUMN generation SET DEFAULT 0;
        """
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION bump_resolution_claim_coverage_generation_new()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
{_LEGACY_BUMP.format(source="new_claim_coverage_rows")}
        END;
        $$;
        CREATE OR REPLACE FUNCTION bump_resolution_claim_coverage_generation_old()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
{_LEGACY_BUMP.format(source="old_claim_coverage_rows")}
        END;
        $$;
        CREATE OR REPLACE FUNCTION bump_resolution_claim_coverage_generation_update()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
{_LEGACY_BUMP.format(source=_CHANGED_ROWS)}
        END;
        $$;
        CREATE OR REPLACE FUNCTION bump_resolution_claim_coverage_generation_projection_update()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
{_LEGACY_BUMP.format(source=_PROJECTION_ROWS)}
        END;
        $$;
        DROP SEQUENCE resolution_claim_coverage_generation_seq;
        """
    )

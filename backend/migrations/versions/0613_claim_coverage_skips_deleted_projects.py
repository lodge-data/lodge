"""Claim-coverage bumps skip projects that no longer exist.

Deleting a project row cascades to entities, identifier claims, mappings,
projection runs, contributions and branch changes. Each cascaded DELETE (and
each ON DELETE SET NULL update, such as a claim losing its entity) fires the
statement triggers that bump the project's claim-coverage generation. The bump
inserted a generations row for the project being deleted, whose foreign key
then failed, so ``DELETE FROM projects`` raised and no project with ontology
data could be deleted.

A deleted project has no coverage to invalidate, so the bump now inserts only
for projects that still exist. The compaction guard from migration 0603 is
kept on the update function.

Revision ID: 0613
Revises: 0612
"""

from __future__ import annotations

from alembic import op

revision = "0613"
down_revision = "0612"
branch_labels = None
depends_on = None

_COMPACTION_GUARD = (
    "IF current_setting('lodge.main_compaction', true) = 'on' THEN RETURN NULL; END IF;"
)
_LIVE_PROJECT = "WHERE EXISTS (SELECT 1 FROM projects WHERE projects.id = changed.project_id)"

# name -> (source of changed project ids, guarded by compaction, can see a
# deleted project). Inserted rows passed their own project FK check before an
# AFTER STATEMENT trigger runs, so the insert bump needs no filter.
_FUNCTIONS = {
    "bump_resolution_claim_coverage_generation_new": ("new_claim_coverage_rows", False, False),
    "bump_resolution_claim_coverage_generation_old": ("old_claim_coverage_rows", False, True),
    "bump_resolution_claim_coverage_generation_update": (
        "(SELECT project_id FROM old_claim_coverage_rows "
        "UNION SELECT project_id FROM new_claim_coverage_rows) changed",
        True,
        True,
    ),
    "bump_resolution_claim_coverage_generation_projection_update": (
        "(VALUES (OLD.project_id), (NEW.project_id)) AS changed(project_id)",
        False,
        True,
    ),
}


def coverage_functions(*, live_projects_only: bool) -> str:
    """The four bump functions; ``live_projects_only=False`` is the 0603 state."""

    statements = []
    for name, (source, guarded, sees_deleted) in _FUNCTIONS.items():
        # Project ids are deduplicated before nextval() is drawn (see 0511).
        statements.append(
            f"""
CREATE OR REPLACE FUNCTION {name}()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
{_COMPACTION_GUARD if guarded else ""}
  INSERT INTO entity_resolution_claim_coverage_generations (
    project_id, generation, updated_at
  )
  SELECT changed.project_id,
         nextval('resolution_claim_coverage_generation_seq'),
         now()
  FROM (
    SELECT DISTINCT project_id FROM {source} WHERE project_id IS NOT NULL
  ) changed
  {_LIVE_PROJECT if live_projects_only and sees_deleted else ""};
  RETURN NULL;
END;
$$;"""
        )
    return "\n".join(statements)


def upgrade() -> None:
    # Replacing a function takes no table lock.
    op.execute(coverage_functions(live_projects_only=True))


def downgrade() -> None:
    op.execute(coverage_functions(live_projects_only=False))

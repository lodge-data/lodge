"""Skip claim coverage bumps when compaction purges merged branch history.

Revision ID: 0622b
Revises: 0622a
"""

from __future__ import annotations

from alembic import op

revision = "0622b"
down_revision = "0622a"
branch_labels = None
depends_on = None


def _coverage_function(*, skip_compaction: bool) -> str:
    guard = (
        "IF current_setting('lodge.main_compaction', true) = 'on' THEN RETURN NULL; END IF;"
        if skip_compaction
        else ""
    )
    return f"""
CREATE OR REPLACE FUNCTION bump_resolution_claim_coverage_generation_old()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  {guard}
  INSERT INTO entity_resolution_claim_coverage_generations (
    project_id, generation, updated_at
  )
  SELECT changed.project_id,
         nextval('resolution_claim_coverage_generation_seq'),
         now()
  FROM (
    SELECT DISTINCT project_id FROM old_claim_coverage_rows WHERE project_id IS NOT NULL
  ) changed
  WHERE EXISTS (SELECT 1 FROM projects WHERE projects.id = changed.project_id);
  RETURN NULL;
END;
$$;
"""


def upgrade() -> None:
    op.execute(_coverage_function(skip_compaction=True))


def downgrade() -> None:
    op.execute(_coverage_function(skip_compaction=False))

"""Main compaction: run table, cursor phase, and relabel-aware triggers.

Compaction relabels a merged member's rows from the member's label to NULL
(docs/architecture/project-branch-layered-main.md). The rows are Main before and after, so
triggers that treat a label change as a content change do work nobody needs.
A compaction transaction sets ``lodge.main_compaction = on`` (transaction
local, ``set_config(..., true)``) and these triggers honour it:

- ``trg_identifier_claims_sync_subject_assignments`` no longer lists
  ``project_branch_id``. A new ``trg_identifier_claims_relabel_subject_assignments``
  keeps the per-row rebuild for every other label change (merge promotion,
  eviction to the residual branch, restore), whose results are unchanged.
  Compaction relabels the derived assignments in the same transaction.
- ``bump_resolution_claim_coverage_generation_update`` returns without bumping,
  so compaction does not invalidate a project's claim coverage every batch.
- ``lodge_refresh_entity_search_terms_bulk_update`` returns at once: a label
  change never changed a search term (the table has no label column).

Revision ID: 0603
Revises: 0602
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.migrations.idempotent_ddl import (
    add_column_if_missing,
    create_index_if_missing,
    create_table_if_missing,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0603"
down_revision = "0602"
branch_labels = None
depends_on = None

TABLE = "project_main_compaction_runs"
COMPACTING = "current_setting('lodge.main_compaction', true) = 'on'"

_CLAIM_COLUMNS = (
    "entity_id, entity_type_name, namespace_id, normalized_value, validation_status, revoked_at"
)

CLAIM_TRIGGERS = f"""
DROP TRIGGER IF EXISTS trg_identifier_claims_sync_subject_assignments ON entity_identifier_claims;
DROP TRIGGER IF EXISTS trg_identifier_claims_relabel_subject_assignments
  ON entity_identifier_claims;
CREATE TRIGGER trg_identifier_claims_sync_subject_assignments
AFTER UPDATE OF {_CLAIM_COLUMNS} OR DELETE
ON entity_identifier_claims
FOR EACH ROW EXECUTE FUNCTION sync_identifier_claim_subject_assignments();
CREATE TRIGGER trg_identifier_claims_relabel_subject_assignments
AFTER UPDATE OF project_branch_id ON entity_identifier_claims
FOR EACH ROW
WHEN (
  OLD.project_branch_id IS DISTINCT FROM NEW.project_branch_id
  AND NOT coalesce({COMPACTING}, false)
)
EXECUTE FUNCTION sync_identifier_claim_subject_assignments();
"""

CLAIM_TRIGGERS_DOWN = f"""
DROP TRIGGER IF EXISTS trg_identifier_claims_relabel_subject_assignments
  ON entity_identifier_claims;
DROP TRIGGER IF EXISTS trg_identifier_claims_sync_subject_assignments ON entity_identifier_claims;
CREATE TRIGGER trg_identifier_claims_sync_subject_assignments
AFTER UPDATE OF {_CLAIM_COLUMNS}, project_branch_id OR DELETE
ON entity_identifier_claims
FOR EACH ROW EXECUTE FUNCTION sync_identifier_claim_subject_assignments();
"""

_COVERAGE_BODY = """
  INSERT INTO entity_resolution_claim_coverage_generations (
    project_id, generation, updated_at
  )
  SELECT changed.project_id,
         nextval('resolution_claim_coverage_generation_seq'),
         now()
  FROM (
    SELECT DISTINCT project_id FROM (SELECT project_id FROM old_claim_coverage_rows
    UNION SELECT project_id FROM new_claim_coverage_rows) changed WHERE project_id IS NOT NULL
  ) changed;
  RETURN NULL;
"""


def _coverage_function(guarded: bool) -> str:
    guard = f"IF {COMPACTING} THEN RETURN NULL; END IF;" if guarded else ""
    return (
        "CREATE OR REPLACE FUNCTION bump_resolution_claim_coverage_generation_update() "
        "RETURNS trigger LANGUAGE plpgsql AS $$\nBEGIN\n"
        f"{guard}{_COVERAGE_BODY}END;\n$$;"
    )


_SEARCH_CHANGED = """(
old_entity.canonical_name IS DISTINCT FROM new_entity.canonical_name
OR old_entity.aliases IS DISTINCT FROM new_entity.aliases
OR old_entity.mention_count IS DISTINCT FROM new_entity.mention_count
OR old_entity.archived_at IS DISTINCT FROM new_entity.archived_at
OR old_entity.project_id IS DISTINCT FROM new_entity.project_id
OR old_entity.tenant_id IS DISTINCT FROM new_entity.tenant_id
)"""

_SEARCH_BODY = f"""
  DELETE FROM entity_search_terms AS search_term
  USING old_entities AS old_entity, new_entities AS new_entity
  WHERE old_entity.id = new_entity.id
    AND search_term.entity_id = new_entity.id
    AND {_SEARCH_CHANGED};

  INSERT INTO entity_search_terms (
    entity_id, project_id, tenant_id, search_text, term_kind,
    mention_count, archived_at
  )
  SELECT
    new_entity.id,
    new_entity.project_id,
    new_entity.tenant_id,
    term.search_text,
    term.term_kind,
    COALESCE(new_entity.mention_count, 0),
    new_entity.archived_at
  FROM old_entities AS old_entity
  JOIN new_entities AS new_entity ON new_entity.id = old_entity.id
  CROSS JOIN LATERAL (
    SELECT 'canonical'::text AS term_kind,
           nullif(trim(new_entity.canonical_name), '') AS search_text
    UNION
    SELECT 'alias'::text AS term_kind, nullif(trim(alias_value), '') AS search_text
    FROM unnest(COALESCE(new_entity.aliases, ARRAY[]::varchar[])) AS alias_value
  ) AS term
  WHERE {_SEARCH_CHANGED}
    AND new_entity.archived_at IS NULL
    AND term.search_text IS NOT NULL
  ON CONFLICT (entity_id, term_kind, search_text) DO UPDATE
  SET project_id = EXCLUDED.project_id,
      tenant_id = EXCLUDED.tenant_id,
      mention_count = EXCLUDED.mention_count,
      archived_at = EXCLUDED.archived_at;

  RETURN NULL;
"""


def _search_function(guarded: bool) -> str:
    guard = f"IF {COMPACTING} THEN RETURN NULL; END IF;" if guarded else ""
    return (
        "CREATE OR REPLACE FUNCTION lodge_refresh_entity_search_terms_bulk_update() "
        "RETURNS trigger LANGUAGE plpgsql AS $$\nBEGIN\n"
        f"{guard}{_SEARCH_BODY}END;\n$$;"
    )


COVERAGE_FUNCTION = _coverage_function(guarded=True)
SEARCH_FUNCTION = _search_function(guarded=True)


def _run_table() -> None:
    create_table_if_missing(
        op,
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(length=128), nullable=False, server_default="queued"),
        sa.Column(
            "progress",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        # RunLeaseMixin.
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatch_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatch_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("work_units_done", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("work_units_total", sa.BigInteger(), nullable=True),
        sa.Column("failure_kind", sa.String(length=32), nullable=True),
        sa.Column("blocked_reason", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["project_main_members.branch_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    create_index_if_missing(
        op, "ix_project_main_compaction_runs_branch", TABLE, ["branch_id", "created_at"]
    )
    create_index_if_missing(op, op.f(f"ix_{TABLE}_created_at"), TABLE, ["created_at"])
    create_index_if_missing(op, op.f(f"ix_{TABLE}_updated_at"), TABLE, ["updated_at"])
    create_index_if_missing(op, op.f(f"ix_{TABLE}_tenant_id"), TABLE, ["tenant_id"])
    create_index_if_missing(
        op,
        f"ix_{TABLE}_run_lease_active",
        TABLE,
        ["lease_expires_at"],
        postgresql_where=sa.text("status IN ('queued', 'running', 'stalled')"),
    )
    create_index_if_missing(
        op,
        f"ix_{TABLE}_run_dispatch_active",
        TABLE,
        ["dispatch_expires_at"],
        postgresql_where=sa.text("status IN ('queued')"),
    )


def upgrade() -> None:
    _run_table()
    add_column_if_missing(
        op,
        "project_main_compaction_cursors",
        sa.Column("revisiting", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    # The claim triggers replace each other as one step: the table is never
    # without its subject-assignment sync. Functions take no table lock.
    execute_with_lock_retries(op, [CLAIM_TRIGGERS, COVERAGE_FUNCTION, SEARCH_FUNCTION])


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(_search_function(guarded=False))
    op.execute(_coverage_function(guarded=False))
    op.execute(CLAIM_TRIGGERS_DOWN)
    op.drop_column("project_main_compaction_cursors", "revisiting")
    op.drop_table(TABLE)

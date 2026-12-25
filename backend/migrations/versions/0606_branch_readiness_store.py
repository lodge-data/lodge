"""Stored branch merge readiness and the change log that keeps it current.

``project_branch_readiness`` keeps, per branch, the last commit whose merge
readiness passed, with its watermark and conflicts; the next check re-evaluates
only what changed since (P8 in docs/architecture/project-branch-membership-merge.md).
``project_branch_readiness_log`` is appended by statement-level triggers on
``entities``, ``entity_relationships``, ``ontology_relationship_contributions``
and ``project_branch_changes`` (``backend/migrations/readiness_log_triggers.py``).

``ix_project_branch_commit_entries_superseded`` finds the entries a range of
delta commits retired (replaced or excluded) without reading the tree. Built
CONCURRENTLY; it holds only superseded entries.

Revision ID: 0606
Revises: 0605
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.idempotent_ddl import (
    create_index_if_missing,
    create_table_if_missing,
)
from backend.migrations.lock_retry import execute_with_lock_retries, trigger_steps
from backend.migrations.readiness_log_triggers import (
    LOGGED_TABLES,
    drop_statements,
    install_statements,
)

revision = "0606"
down_revision = "0605"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_table_if_missing(
        op,
        "project_branch_readiness",
        sa.Column(
            "branch_id",
            sa.Uuid(),
            sa.ForeignKey("project_branches.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "commit_id",
            sa.Uuid(),
            sa.ForeignKey("project_branch_commits.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("log_seq", sa.BigInteger(), nullable=False),
        sa.Column("snapshot", sa.Text(), nullable=False),
        sa.Column("own_xid", sa.BigInteger(), nullable=True),
        sa.Column(
            "conflicts",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "verified_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    create_table_if_missing(
        op,
        "project_branch_readiness_log",
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column(
            "xact_id",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("(pg_current_xact_id()::text)::bigint"),
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    create_index_if_missing(
        op,
        "ix_project_branch_readiness_log_project",
        "project_branch_readiness_log",
        ["project_id", "seq"],
    )
    create_index_if_missing(
        op,
        "ix_project_branch_readiness_log_xact",
        "project_branch_readiness_log",
        ["project_id", "xact_id"],
    )
    create_index_if_missing(
        op,
        "ix_project_branch_readiness_log_created",
        "project_branch_readiness_log",
        ["created_at"],
    )
    execute_with_lock_retries(op, trigger_steps(install_statements(LOGGED_TABLES)))
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_commit_entries_superseded",
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        table_name="project_branch_commit_entries",
        columns=["branch_id", "superseded_seq"],
        where=sa.text("superseded_seq IS NOT NULL"),
        expected_fragments=(
            "using btree (branch_id, superseded_seq)",
            "where (superseded_seq is not null)",
        ),
    )


def downgrade() -> None:
    drop_index_concurrently(op, "ix_project_branch_commit_entries_superseded")
    for statement in drop_statements(LOGGED_TABLES):
        op.execute(statement)
    op.drop_table("project_branch_readiness_log")
    op.drop_table("project_branch_readiness")

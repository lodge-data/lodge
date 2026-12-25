"""Version every input of a cached entity read.

``read_cache_changes`` holds one row per project and transaction that changed a
table an entity page or a cohort summary read reads, appended by statement-level
triggers (``backend/migrations/read_version_triggers.py``). The response cache
(``backend/modules/ontology/read_cache``) takes ``(max(id), count(*))`` of a
project's rows as its data version, so a stored response can never outlive a
write it did not see.

Revision ID: 0644
Revises: 0643
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.idempotent_ddl import (
    create_index_if_missing,
    create_table_if_missing,
)
from backend.migrations.lock_retry import execute_with_lock_retries, trigger_steps
from backend.migrations.read_version_triggers import (
    LOG_TABLE,
    drop_statements,
    install_statements,
)

revision = "0644"
down_revision = "0643"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_table_if_missing(
        op,
        LOG_TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "xact_id",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("(pg_current_xact_id()::text)::bigint"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    create_index_if_missing(op, "ix_read_cache_changes_project", LOG_TABLE, ["project_id", "id"])
    create_index_if_missing(
        op,
        "uq_read_cache_changes_project_xact",
        LOG_TABLE,
        ["project_id", "xact_id"],
        unique=True,
    )
    execute_with_lock_retries(op, trigger_steps(install_statements()))


def downgrade() -> None:
    for statement in drop_statements():
        op.execute(statement)
    op.drop_table(LOG_TABLE)

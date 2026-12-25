"""Keep scorer verdicts per pair content so re-runs score only what changed.

A cross-project identity run is re-queued whenever either project refreshes,
and every run used to send all of its pairs to M3 again: the only reuse was a
positional batch checkpoint (a resumed run rebuilds its batches, so it never
matched) and an opt-in on-disk log that production never enabled. One row per
(project, pair content digest) lets every later run of the project answer an
unchanged pair from its stored verdict.

Revision ID: 0941_resolution_pair_verdicts
Revises: 0940_branch_uses_main_deployment
"""

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0941_resolution_pair_verdicts"
down_revision = "0940_branch_uses_main_deployment"
branch_labels = None
depends_on = None

_TABLE = "entity_resolution_pair_verdicts"


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE {_TABLE} (
            tenant_id uuid,
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            content_digest varchar(64) NOT NULL CHECK (content_digest ~ '^[0-9a-f]{{64}}$'),
            outcome varchar(32) NOT NULL,
            confidence double precision NOT NULL CHECK (confidence BETWEEN 0 AND 1),
            producer_run_id uuid REFERENCES entity_resolution_runs(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (project_id, content_digest)
        );
        CREATE INDEX ix_entity_resolution_pair_verdicts_tenant_id ON {_TABLE} (tenant_id);
    """)
    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)

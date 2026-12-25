"""Add self-serve organization data exports.

An organization administrator can ask for an archive of every row and every
original file the organization holds. The archive is built by a worker; this
table is its durable run, progress, download and expiry record.

Revision ID: 0956_tenant_data_exports
Revises: 0955_email_change_requests
"""

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0956_tenant_data_exports"
down_revision = "0955_email_change_requests"
branch_labels = None
depends_on = None

_TABLE = "tenant_data_exports"
_ACTIVE = "status IN ('queued', 'running', 'stalled')"


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE {_TABLE} (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            requested_by uuid REFERENCES users(id) ON DELETE SET NULL,
            status varchar(32) NOT NULL DEFAULT 'queued',
            stage varchar(128) NOT NULL DEFAULT 'queued',
            error text,
            archive_key varchar(512),
            archive_bytes bigint,
            table_count integer NOT NULL DEFAULT 0,
            row_count bigint NOT NULL DEFAULT 0,
            file_count integer NOT NULL DEFAULT 0,
            unreadable_count integer NOT NULL DEFAULT 0,
            notification varchar(16) NOT NULL DEFAULT 'pending',
            started_at timestamptz,
            completed_at timestamptz,
            expires_at timestamptz,
            expired_at timestamptz,
            cancel_requested_at timestamptz,
            cancel_requested_by uuid REFERENCES users(id) ON DELETE SET NULL,
            lease_token uuid,
            lease_expires_at timestamptz,
            heartbeat_at timestamptz,
            progress_at timestamptz,
            deadline_at timestamptz,
            first_claimed_at timestamptz,
            last_dispatched_at timestamptz,
            dispatch_expires_at timestamptz,
            dispatch_count integer NOT NULL DEFAULT 0,
            attempt_count integer NOT NULL DEFAULT 0,
            work_units_done bigint NOT NULL DEFAULT 0,
            work_units_total bigint,
            failure_kind varchar(32),
            blocked_reason varchar(200),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL
        );
        CREATE INDEX ix_tenant_data_exports_tenant_created ON {_TABLE} (tenant_id, created_at);
        CREATE INDEX ix_tenant_data_exports_requested_by ON {_TABLE} (requested_by);
        CREATE INDEX ix_tenant_data_exports_cancel_requested_by ON {_TABLE} (cancel_requested_by)
            WHERE cancel_requested_by IS NOT NULL;
        CREATE UNIQUE INDEX uq_tenant_data_exports_one_active ON {_TABLE} (tenant_id)
            WHERE {_ACTIVE};
        CREATE INDEX ix_tenant_data_exports_expiry ON {_TABLE} (expires_at)
            WHERE archive_key IS NOT NULL;
        CREATE INDEX ix_tenant_data_exports_run_lease_active ON {_TABLE} (lease_expires_at)
            WHERE {_ACTIVE};
        CREATE INDEX ix_tenant_data_exports_run_dispatch_active ON {_TABLE} (dispatch_expires_at)
            WHERE status IN ('queued');
    """)
    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)

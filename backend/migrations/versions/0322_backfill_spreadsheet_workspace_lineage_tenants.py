"""Backfill source-bound workspace lineage tenant scope.

Some source-bound workspace create routes persisted the workspace before
lineage and then emitted source edges using the workspace row's nullable
``tenant_id``. Those edges exist, but tenant-scoped lineage reads filter them
out. Backfill affected workspace tenants from their projects and repair
workspace-touching lineage edges to the same tenant.

Revision ID: 0322
Revises: 0321
"""

from alembic import op

revision = "0322"
down_revision = "0321"
branch_labels = None
depends_on = None

_WORKSPACE_TABLES = (
    ("spreadsheet_workspaces", "spreadsheet_workspace"),
    ("analysis_workspaces", "analysis_workspace"),
    ("network_workspaces", "network_workspace"),
)


def upgrade() -> None:
    for table_name, asset_kind in _WORKSPACE_TABLES:
        _backfill_workspace_tenant(table_name)
        _dedupe_workspace_edges(table_name, asset_kind, endpoint="downstream")
        _dedupe_workspace_edges(table_name, asset_kind, endpoint="upstream")
        _backfill_workspace_edges(table_name, asset_kind, endpoint="downstream")
        _backfill_workspace_edges(table_name, asset_kind, endpoint="upstream")


def downgrade() -> None:
    pass


def _backfill_workspace_tenant(table_name: str) -> None:
    op.execute(
        f"""
        UPDATE {table_name} workspace
        SET tenant_id = p.tenant_id
        FROM projects p
        WHERE workspace.project_id = p.id
          AND workspace.tenant_id IS DISTINCT FROM p.tenant_id
        """
    )


def _dedupe_workspace_edges(table_name: str, asset_kind: str, *, endpoint: str) -> None:
    id_column = f"{endpoint}_id"
    kind_column = f"{endpoint}_kind"
    op.execute(
        f"""
        DELETE FROM asset_edges stale
        USING asset_edges current, {table_name} workspace, projects p
        WHERE stale.{kind_column} = '{asset_kind}'
          AND stale.{id_column} = workspace.id
          AND p.id = workspace.project_id
          AND stale.tenant_id IS DISTINCT FROM p.tenant_id
          AND current.tenant_id IS NOT DISTINCT FROM p.tenant_id
          AND current.upstream_kind = stale.upstream_kind
          AND current.upstream_id = stale.upstream_id
          AND current.downstream_kind = stale.downstream_kind
          AND current.downstream_id = stale.downstream_id
          AND current.edge_type = stale.edge_type
          AND current.locator IS NOT DISTINCT FROM stale.locator
          AND current.downstream_locator IS NOT DISTINCT FROM stale.downstream_locator
        """
    )


def _backfill_workspace_edges(table_name: str, asset_kind: str, *, endpoint: str) -> None:
    id_column = f"{endpoint}_id"
    kind_column = f"{endpoint}_kind"
    op.execute(
        f"""
        UPDATE asset_edges ae
        SET tenant_id = p.tenant_id
        FROM {table_name} workspace
        JOIN projects p ON p.id = workspace.project_id
        WHERE ae.{kind_column} = '{asset_kind}'
          AND ae.{id_column} = workspace.id
          AND ae.tenant_id IS DISTINCT FROM p.tenant_id
        """
    )

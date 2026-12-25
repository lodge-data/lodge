from __future__ import annotations

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable


def make_datatable(project: Project, suffix: str = "tx") -> DataTable:
    """Build a DataTable with tenant_id matching the project so
    commit_snapshot copies a non-null tenant onto the transaction
    row. Without this, transactions land tenant=NULL and silently
    bypass tenant-scoped queries in any future tenant-strict test."""
    return DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name=f"tx_{suffix}",
        pg_table_name=f"data_{project.id.hex[:8]}_tx_{suffix}",
        columns=[{"name": "x", "type": "BIGINT"}],
        row_count=0,
        source_filename=f"{suffix}.csv",
        status="active",
    )

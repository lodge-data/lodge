import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project

router = APIRouter()


class AdminDataTableRow(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    display_name: str
    pg_table_name: str
    columns: list[dict]
    row_count: int
    source_filename: str
    source_path: Optional[str]
    connector_config_id: Optional[uuid.UUID]
    connector_display_name: Optional[str]
    status: str
    created_at: datetime


@router.get("/tables", response_model=list[AdminDataTableRow])
def list_all_data_tables(
    _admin: AuthUser = Depends(require_system_admin),
) -> list[AdminDataTableRow]:
    """List every DataTable across every project, with project + connector
    names joined in. Powers the admin Tables view.
    """
    from backend.models.connectors.configs import ConnectorConfig
    from backend.models.tables.data_tables import DataTable

    with get_session() as session:
        rows = session.exec(
            select(
                DataTable,
                Project.name,
                ConnectorConfig.display_name,
            )
            .join(Project, Project.id == DataTable.project_id)  # type: ignore[arg-type]
            .outerjoin(
                ConnectorConfig,
                ConnectorConfig.id == DataTable.connector_config_id,  # type: ignore[arg-type]
            )
            .order_by(col(DataTable.created_at).desc())
        ).all()
        # Filter Lodge-internal columns from the admin
        # surface too. Admins are humans, not the LLM, but
        # ``__row_id`` is plumbing -- showing it here just clutters
        # the table list.
        from backend.core.tables.ingestion.core import is_internal_column

        def _visible_columns(cols: Any) -> list[dict]:
            return [
                c
                for c in (cols or [])
                if isinstance(c, dict) and not is_internal_column(c.get("name", ""))
            ]

        return [
            AdminDataTableRow(
                id=dt.id,
                project_id=dt.project_id,
                project_name=project_name,
                display_name=dt.display_name,
                pg_table_name=dt.pg_table_name,
                columns=_visible_columns(dt.columns),
                row_count=dt.row_count,
                source_filename=dt.source_filename,
                source_path=dt.source_path,
                connector_config_id=dt.connector_config_id,
                connector_display_name=connector_name,
                status=dt.status,
                created_at=dt.created_at,
            )
            for dt, project_name, connector_name in rows
        ]


__all__ = ["router"]

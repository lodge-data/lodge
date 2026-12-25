from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable


def make_coingecko_connector(
    session: Session, project: Project, *, coin_ids: list[str], display_name: str
) -> ConnectorConfig:
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coingecko",
        display_name=display_name,
        credentials_encrypted=encrypt_credentials({}),
        status="active",
        config_json={"coin_ids": coin_ids},
    )
    session.add(connector)
    session.commit()
    session.refresh(connector)
    return connector


def make_datatable(
    session: Session, project: Project, *, name: str, connector_id: uuid.UUID | None = None
) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "id", "type": "TEXT"}],
        connector_config_id=connector_id,
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table

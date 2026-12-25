from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.core.ingestion.tracker import record_processed
from backend.core.security.sql_safety import quote_ident
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.transforms.execution.sql import execute_sql_transform
from backend.models.assets.edges import AssetEdge
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE, DataTable
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind, get_kind
from backend.modules.lineage import LineageDirection, walk_lineage
from backend.modules.object_storage.local import LocalFilesystemBackend

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _native_tables(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    storage = LocalFilesystemBackend(tmp_path / "table-storage")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: storage)
    monkeypatch.setattr(
        "backend.core.tables.ingestion.core.resolve_new_table_storage_format",
        lambda: STORAGE_FORMAT_NATIVE,
    )


def _edges(
    session: Session,
    *,
    upstream_kind: AssetKind,
    upstream_id: uuid.UUID,
    downstream_kind: AssetKind,
    downstream_id: uuid.UUID,
) -> list[AssetEdge]:
    return list(
        session.exec(
            select(AssetEdge)
            .where(AssetEdge.upstream_kind == upstream_kind.value)
            .where(AssetEdge.upstream_id == upstream_id)
            .where(AssetEdge.downstream_kind == downstream_kind.value)
            .where(AssetEdge.downstream_id == downstream_id)
        ).all()
    )


def test_connector_asset_kind_is_registered_but_hidden_from_gallery() -> None:
    info = get_kind(AssetKind.CONNECTOR)

    assert info.table_name == "connector_configs"
    assert info.name_column == "display_name"
    assert info.gallery_visible is False
    assert info.creatable is False


def test_connector_sync_datatable_emits_connector_root_edge(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    table = create_table_from_dataframe(
        db_session,
        project.id,
        "F5Bot source",
        pd.DataFrame([{"id": 1, "label": "fresh"}]),
        source_filename="f5bot.csv",
        connector_config_id=connector.id,
        source_path="gmail/f5bot.csv",
    )

    edges = _edges(
        db_session,
        upstream_kind=AssetKind.CONNECTOR,
        upstream_id=connector.id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=table.id,
    )
    assert len(edges) == 1
    assert edges[0].edge_type == "produces"
    assert edges[0].edge_metadata["source"] == "connector_sync"


def test_connector_sync_document_emits_connector_root_edge(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    doc = record_processed(
        db_session,
        source_path="gmail/message-1",
        title="F5Bot alert",
        mime_type="text/plain",
        project_id=project.id,
        content_hash="abc123",
        chunk_count=1,
        connector_config_id=connector.id,
        snapshot_on_complete=False,
    )

    edges = _edges(
        db_session,
        upstream_kind=AssetKind.CONNECTOR,
        upstream_id=connector.id,
        downstream_kind=AssetKind.DOCUMENT,
        downstream_id=doc.id,
    )
    assert len(edges) == 1
    assert edges[0].edge_type == "produces"
    assert edges[0].edge_metadata["source"] == "connector_sync"


def test_transform_output_lineage_walk_reaches_connector_root(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    source = create_table_from_dataframe(
        db_session,
        project.id,
        "Connector source",
        pd.DataFrame([{"id": 1, "label": "fresh"}]),
        source_filename="source.csv",
        connector_config_id=connector.id,
        source_path="gmail/source.csv",
    )
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Parsed F5Bot",
        kind="sql",
        source_code=f"SELECT id, label FROM {quote_ident(source.pg_table_name)}",
        inputs=[
            {
                "kind": "datatable",
                "id": str(source.id),
                "name": "source",
            }
        ],
    )
    db_session.add(transform)
    db_session.commit()
    db_session.refresh(transform)

    result = execute_sql_transform(db_session, transform)
    output = db_session.get(DataTable, result.output_datatable_id)
    assert output is not None

    lineage = walk_lineage(
        db_session,
        asset_kind=AssetKind.DATATABLE,
        asset_id=output.id,
        direction=LineageDirection.UPSTREAM,
        depth=3,
        tenant_id=project.tenant_id,
    )
    nodes = {(node.kind, node.id): node.depth for node in lineage.nodes}

    assert nodes[(AssetKind.CONNECTOR, connector.id)] == 2
    assert nodes[(AssetKind.DATATABLE, source.id)] == 1
    assert nodes[(AssetKind.TRANSFORM, transform.id)] == 1

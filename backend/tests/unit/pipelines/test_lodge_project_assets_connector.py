from __future__ import annotations

import asyncio

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.lodge_project_assets import LodgeProjectAssetsSource
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.unit


def test_project_assets_source_reports_matching_project_assets(
    db_session: Session,
    project: Project,
    session_factory,
) -> None:
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="lodge_project_assets",
        display_name="Project asset monitor",
        credentials_encrypted="{}",
        status="active",
        config_json={
            "lookback_days": 30,
            "query_terms": ["GLP-1", "semaglutide"],
        },
    )
    document = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title="GLP-1 semaglutide trial evidence.pdf",
        source_path="uploads/glp-semaglutide-trial.pdf",
        mime_type="application/pdf",
        processing_status="complete",
        chunk_count=0,
    )
    file_asset = FileAsset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Unrelated budget workbook",
        filename="budget.xlsx",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=128,
        blob_key="files/test/budget.xlsx",
    )
    datatable = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Semaglutide outcome mentions",
        pg_table_name="data_semaglutide_outcome_mentions",
        columns=[{"name": "drug", "type": "TEXT"}],
        row_count=3,
    )
    db_session.add(connector)
    db_session.add(document)
    db_session.add(file_asset)
    db_session.add(datatable)
    db_session.commit()
    db_session.refresh(connector)

    source = LodgeProjectAssetsSource(
        credentials={},
        config={
            "lookback_days": 30,
            "query_terms": ["GLP-1", "semaglutide"],
        },
    )
    source.bind_runtime(session_factory=session_factory, connector=connector)
    stream = source.streams()[0]

    async def _collect() -> list[dict]:
        return [
            record.data
            async for record in stream.read_records(sync_mode=SyncMode.INCREMENTAL)
        ]

    inventory_rows = asyncio.run(_collect())

    matching_names = {
        row["display_name"] for row in inventory_rows if row["matches_query"]
    }
    assert matching_names == {
        "GLP-1 semaglutide trial evidence.pdf",
        "Semaglutide outcome mentions",
    }
    assert any(row["display_name"] == "Unrelated budget workbook" for row in inventory_rows)
    assert {row["issue_type"] for row in source._tables["review_items"]} == {
        "asset_candidate_for_processing"
    }
    assert {
        row["subject"] for row in source._tables["review_items"]
    } == matching_names


def test_project_assets_source_can_passthrough_largest_matching_datatable(
    db_session: Session,
    project: Project,
    session_factory,
) -> None:
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="lodge_project_assets",
        display_name="Incoming table monitor",
        credentials_encrypted="{}",
        status="active",
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)
    small = create_table_from_dataframe(
        db_session,
        project.id,
        display_name="Small incoming table",
        df=pd.DataFrame([{"entity": "A"}]),
        source_filename="small.csv",
        physical_name_hint="small incoming table",
    )
    large = create_table_from_dataframe(
        db_session,
        project.id,
        display_name="Large incoming table",
        df=pd.DataFrame([{"entity": "A"}, {"entity": "B"}, {"entity": "C"}]),
        source_filename="large.csv",
        physical_name_hint="large incoming table",
    )

    source = LodgeProjectAssetsSource(
        credentials={},
        config={
            "lookback_days": 30,
            "query_terms": ["datatable"],
            "include_documents": False,
            "include_files": False,
            "include_datatables": True,
            "datatable_passthrough": "largest_matching",
        },
    )
    preview = asyncio.run(
        source.preview_sync(
            session_factory=session_factory,
            connector=connector,
            streams=source.streams(),
        )
    )

    assert preview["passthrough_datatables"] == [
        {
            "id": str(large.id),
            "rows": 3,
            "display_name": "Large incoming table",
            "source_path": "large.csv",
            "mode": "passthrough",
        }
    ]
    assert str(small.id) not in {
        item["id"] for item in preview["passthrough_datatables"]
    }


def test_project_assets_source_advertises_streaming_inventory_capability() -> None:
    spec = LodgeProjectAssetsSource.spec()

    assert spec.features["supports_streaming"] is True
    assert spec.features["trigger_modes"] == ["stream", "manual"]

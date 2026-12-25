"""Datatable resilience tests for lineage bundle export."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import CitationSource, record_citations
from backend.tests.api.apps.lineage_bundle_export_helpers import (
    open_bundle,
    seed_document_with_chunks,
)

if TYPE_CHECKING:
    import pandas as pd

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestBundleExportDatatableResilience:
    def _seed_datatable_without_storage(
        self,
        session: Session,
        project: Project,
        *,
        display_name: str,
        suffix: str,
    ) -> DataTable:
        pg_table_name = f"data_{project.id.hex[:8]}_{suffix}"
        datatable = DataTable(
            project_id=project.id,
            display_name=display_name,
            pg_table_name=pg_table_name,
            columns=[{"name": "id", "type": "integer"}, {"name": "value", "type": "text"}],
            # Rows are declared but no storage tier holds them.
            row_count=3,
            source_filename=f"{suffix}.csv",
            status="active",
        )
        session.add(datatable)
        session.commit()
        session.refresh(datatable)
        return datatable

    def _seed_datatable_parquet_only(
        self,
        session: Session,
        project: Project,
        *,
        display_name: str,
        suffix: str,
        df: "pd.DataFrame",
    ) -> DataTable:
        from backend.core.tables.ingestion.core import (
            create_table_from_dataframe,
            sanitize_and_deduplicate_columns,
        )

        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())
        datatable = create_table_from_dataframe(
            session=session,
            project_id=project.id,
            display_name=display_name,
            df=df,
            source_filename=f"{suffix}.csv",
        )
        session.refresh(datatable)
        datatable.pg_table_name = f"data_{project.id.hex[:8]}_{suffix}_missing"
        session.add(datatable)
        session.commit()
        session.refresh(datatable)
        return datatable

    def test_serializes_from_parquet_when_live_pg_table_is_gone(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        import pandas as pd

        df = pd.DataFrame({"id": [1, 2, 3], "value": ["alpha", "beta", "gamma"]})
        datatable = self._seed_datatable_parquet_only(
            db_session, project, display_name="parquet_only", suffix="parquet_only", df=df
        )

        res = admin_client.get(f"/api/assets/datatable/{datatable.id}/lineage-bundle.zip")

        assert res.status_code == 200, res.text
        manifest, files = open_bundle(res.content)
        entry = next(asset for asset in manifest["assets"] if asset["id"] == str(datatable.id))
        assert entry["error"] is None
        assert entry["content_path"] == f"datatable/{datatable.id}.csv"
        csv_text = files[f"datatable/{datatable.id}.csv"].decode("utf-8")
        assert "id,value" in csv_text.splitlines()[0]
        assert "1,alpha" in csv_text
        assert "2,beta" in csv_text
        assert "3,gamma" in csv_text

    def test_no_storage_tier_emits_error_stub_not_500(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        datatable = self._seed_datatable_without_storage(
            db_session, project, display_name="ghost table", suffix="ghost"
        )

        res = admin_client.get(f"/api/assets/datatable/{datatable.id}/lineage-bundle.zip")

        assert res.status_code == 200, res.text
        manifest, _files = open_bundle(res.content)
        entry = next(asset for asset in manifest["assets"] if asset["id"] == str(datatable.id))
        assert entry["error"] is not None
        assert entry["content_path"] == f"datatable/{datatable.id}.error.txt"

    def test_broken_neighbor_does_not_cascade_to_origin(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        good = seed_document_with_chunks(db_session, project, "origin.txt", "real content")
        ghost = self._seed_datatable_without_storage(
            db_session, project, display_name="ghost", suffix="ghost2"
        )
        record_citations(
            db_session,
            target_kind=AssetKind.DOCUMENT,
            target_id=good.id,
            sources=[
                CitationSource(
                    kind=AssetKind.DATATABLE,
                    id=ghost.id,
                    edge_type="cites",
                )
            ],
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_USER_DIRECT,
                user_id=admin_user.id,
            ),
            expected_project_id=project.id,
        )
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{good.id}/lineage-bundle.zip")

        assert res.status_code == 200, res.text
        manifest, files = open_bundle(res.content)
        assert f"document/{good.id}.txt" in files
        assert b"real content" in files[f"document/{good.id}.txt"]
        ghost_entry = next(asset for asset in manifest["assets"] if asset["id"] == str(ghost.id))
        assert ghost_entry["error"] is not None
        assert ghost_entry["content_path"] == f"datatable/{ghost.id}.error.txt"

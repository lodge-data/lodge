"""Spreadsheet workspace API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.tabular.spreadsheet_workspace_helpers import *  # noqa: F403


class TestSpreadsheetWorkspaceLineage:
    """Lineage redesign: a spreadsheet seeded from a DataTable
    must emit DATATABLE -> SPREADSHEET_WORKSPACE so the workspace is
    visible downstream of its backing table in lineage queries."""

    def test_datatable_seed_emits_lineage_edge(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="src",
            df=pd.DataFrame({"a": [1, 2], "b": [3, 4]}),
            source_filename="src.csv",
        )
        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Bound",
                "data_source_kind": "datatable",
                "data_source_id": str(dt.id),
            },
        )
        assert res.status_code == 201, res.text
        ws_id = uuid.UUID(res.json()["id"])

        edges = list(
            db_session.scalars(
                select(AssetEdge).where(
                    AssetEdge.upstream_id == dt.id,
                    AssetEdge.downstream_id == ws_id,
                )
            ).all()
        )
        assert len(edges) == 1
        assert edges[0].upstream_kind == AssetKind.DATATABLE.value
        assert edges[0].downstream_kind == AssetKind.SPREADSHEET_WORKSPACE.value
        assert edges[0].edge_type == "derived_from"
        assert edges[0].tenant_id == project.tenant_id

        lineage = admin_client.get(
            f"/api/assets/{AssetKind.SPREADSHEET_WORKSPACE.value}/{ws_id}/lineage",
            params={"direction": "upstream", "depth": 1},
        )
        assert lineage.status_code == 200, lineage.text
        body = lineage.json()
        assert {(node["kind"], node["id"]) for node in body["nodes"]} == {
            (AssetKind.SPREADSHEET_WORKSPACE.value, str(ws_id)),
            (AssetKind.DATATABLE.value, str(dt.id)),
        }
        assert [
            (edge["upstream_kind"], edge["upstream_id"], edge["downstream_kind"])
            for edge in body["edges"]
        ] == [
            (
                AssetKind.DATATABLE.value,
                str(dt.id),
                AssetKind.SPREADSHEET_WORKSPACE.value,
            )
        ]

    def test_blank_workspace_emits_no_edge(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Empty",
                "data_source_kind": "blank",
            },
        )
        ws_id = uuid.UUID(res.json()["id"])
        edges = list(
            db_session.scalars(select(AssetEdge).where(AssetEdge.downstream_id == ws_id)).all()
        )
        assert edges == []

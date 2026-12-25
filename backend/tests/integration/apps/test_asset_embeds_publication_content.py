"""Integration tests for read-only embed tokens."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.integration.apps.asset_embeds_helpers import *  # noqa: F403


class TestEmbedSurfacesPublicationContent:
    """The embed redeem response must carry the publication's
    actual content (``payload`` + ``source_type``), not just its
    citation metadata. Without this, the embed page can only
    describe the publication ("this is a Network Dataset by
    Smith et al.") instead of rendering it.

    Sanitization invariant: the embed response strips
    tenancy-correlating keys (project_id, tenant_id,
    published_by, ...) from every level of the payload — the
    publish adapters for ``document_workspace`` and ``transform``
    embed ``project_id`` inside the snapshot for citation-trace
    purposes, which is fine for an authenticated reader but
    leaks under an unauth embed visitor.
    """



    def test_redeem_includes_transform_embed_payload(
        self, db_session: Session, project: Project
    ) -> None:
        transform_uuid = str(uuid.uuid4())
        output_uuid = str(uuid.uuid4())
        pub = PublishedDataset(
            id=uuid.uuid4(),
            project_id=project.id,
            source_type="transform",
            source_id=None,
            source_name_at_publish="Cleaned orders transform",
            published_by=project.owner_id,
            visibility="org",
            label="Embeddable transform",
            payload={
                "schema_version": 1,
                "source_type": "transform",
                "transform_id": transform_uuid,
                "project_id": str(project.id),
                "display_name": "Cleaned orders",
                "description": "Normalize order events",
                "kind": "sql",
                "source_code": "select * from {{ orders }} where status = 'paid'",
                "inputs": [
                    {"slot": "orders", "asset_kind": "datatable", "asset_id": str(uuid.uuid4())}
                ],
                "output": {"asset_kind": "datatable", "asset_id": output_uuid},
                "schedule_cron": "*/15 * * * *",
                "auto_rerun_on_upstream": True,
                "tests": [
                    {
                        "name": "paid orders only",
                        "description": "filters failed rows",
                        "fixture_inputs": ["orders"],
                        "expected_row_count": 12,
                        "last_outcome": "passed",
                    }
                ],
            },
        )
        db_session.add(pub)
        db_session.commit()
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            promotion_label="Dataset",
            promotion_url="https://github.com/joinlodge/network-data",
        )
        db_session.commit()
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)

        res = client.get(f"/api/embeds/{issued.plaintext}")

        assert res.status_code == 200
        body = res.json()
        assert body["source_type"] == "transform"
        assert body["promotion"] == {
            "label": "Dataset",
            "url": "https://github.com/joinlodge/network-data",
        }
        payload = body["payload"]
        assert payload["display_name"] == "Cleaned orders"
        assert payload["source_code"].startswith("select *")
        assert payload["tests"][0]["name"] == "paid orders only"
        assert "transform_id" not in res.text
        assert "asset_id" not in res.text
        assert transform_uuid not in res.text
        assert output_uuid not in res.text

    def test_redeem_includes_spreadsheet_embed_payload(
        self, db_session: Session, project: Project
    ) -> None:
        workspace_uuid = str(uuid.uuid4())
        data_source_uuid = str(uuid.uuid4())
        pub = PublishedDataset(
            id=uuid.uuid4(),
            project_id=project.id,
            source_type="spreadsheet",
            source_id=None,
            source_name_at_publish="Revenue workbook",
            published_by=project.owner_id,
            visibility="org",
            label="Embeddable spreadsheet",
            payload={
                "schema_version": 1,
                "source_type": "spreadsheet",
                "workspace_id": workspace_uuid,
                "project_id": str(project.id),
                "name": "Revenue workbook",
                "description": "Public workbook snapshot",
                "data_source_kind": "datatable",
                "data_source_id": data_source_uuid,
                "state_json": {
                    "sheetOrder": ["sheet1"],
                    "sheets": {
                        "sheet1": {
                            "id": "sheet1",
                            "name": "Revenue",
                            "cellData": {
                                "0": {"0": {"v": "Month"}, "1": {"v": "ARR"}},
                                "1": {"0": {"v": "May"}, "1": {"v": 125000}},
                            },
                        }
                    },
                },
            },
        )
        db_session.add(pub)
        db_session.commit()
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)

        res = client.get(f"/api/embeds/{issued.plaintext}")

        assert res.status_code == 200
        body = res.json()
        assert body["source_type"] == "spreadsheet"
        payload = body["payload"]
        assert payload["name"] == "Revenue workbook"
        assert payload["state_json"]["sheets"]["sheet1"]["cellData"]["1"]["1"]["v"] == 125000
        assert "workspace_id" not in res.text
        assert "data_source_id" not in res.text
        assert workspace_uuid not in res.text
        assert data_source_uuid not in res.text

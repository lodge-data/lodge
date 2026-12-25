"""Tests for transform version restore and workspace listing behavior."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.documents.collab_documents import CollabDocument
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind, list_project_assets
from backend.tests.api.pipelines.transform_versions_api_helpers import seed_transform_via_api, versions_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestWorkspaceListing:
    def test_transform_appears_in_workspace_listing(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        transform_id = uuid.UUID(body["id"])

        results = list_project_assets(db_session, project.id)
        kinds = {r.kind for r in results}
        assert AssetKind.TRANSFORM in kinds
        transform_row = next(r for r in results if r.id == transform_id)
        assert transform_row.name == body["display_name"]
        assert transform_row.kind == AssetKind.TRANSFORM
        assert transform_row.size_metric is None


class TestRestore:
    def test_restore_reverts_content(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        transform_id = body["id"]
        admin_client.patch(
            f"/api/transforms/{transform_id}",
            json={"source_code": "SELECT 'edited_v2'"},
        )
        admin_client.patch(
            f"/api/transforms/{transform_id}",
            json={"source_code": "SELECT 'edited_v3'"},
        )

        list_res = admin_client.get(f"/api/transforms/{transform_id}/versions").json()
        v1 = next(r for r in list_res if r["version_number"] == 1)

        res = admin_client.post(f"/api/transforms/{transform_id}/versions/{v1['id']}/restore")
        assert res.status_code == 200, res.text
        restored = res.json()
        assert restored["source_code"] == "SELECT 1"
        assert restored["version"] == 4

        versions = versions_for(db_session, uuid.UUID(transform_id))
        labels = [v.label for v in versions]
        assert any(label == "restored_from_v1" for label in labels)

    def test_restore_resets_transform_realtime_state_and_fences_stale_tokens(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        transform_id = body["id"]
        session_res = admin_client.post(
            "/api/realtime/sessions",
            json={
                "asset_kind": "transform",
                "asset_id": transform_id,
                "doc_key": "source_code",
                "mode": "write",
            },
        )
        assert session_res.status_code == 200, session_res.text
        collab_id = session_res.json()["collab_document_id"]
        stale_token = session_res.json()["token"]
        store_res = admin_client.post(
            f"/api/internal/realtime/documents/{collab_id}/store",
            json={
                "token": stale_token,
                "ydoc_state_hex": "00cc",
                "materialized_text": "SELECT 'stale realtime'",
            },
        )
        assert store_res.status_code == 200, store_res.text
        admin_client.patch(
            f"/api/transforms/{transform_id}",
            json={"source_code": "SELECT 'edited_v2'"},
        )
        v1 = next(
            r
            for r in admin_client.get(f"/api/transforms/{transform_id}/versions").json()
            if r["version_number"] == 1
        )

        res = admin_client.post(f"/api/transforms/{transform_id}/versions/{v1['id']}/restore")

        assert res.status_code == 200, res.text
        collab = db_session.get(CollabDocument, uuid.UUID(collab_id))
        assert collab is not None
        db_session.refresh(collab)
        assert collab.ydoc_state is None
        assert collab.materialized_text == "SELECT 1"
        assert collab.materialized_json["source_code"] == "SELECT 1"
        assert collab.schema_version == 2
        assert collab.last_checkpoint_version_id is not None

        stale_store = admin_client.post(
            f"/api/internal/realtime/documents/{collab_id}/store",
            json={
                "token": stale_token,
                "ydoc_state_hex": "00dd",
                "materialized_text": "SELECT 'stale overwrite'",
            },
        )
        assert stale_store.status_code == 409
        transform = db_session.get(Transform, uuid.UUID(transform_id))
        assert transform is not None
        db_session.refresh(transform)
        assert transform.source_code == "SELECT 1"

        fresh_session = admin_client.post(
            "/api/realtime/sessions",
            json={
                "asset_kind": "transform",
                "asset_id": transform_id,
                "doc_key": "source_code",
                "mode": "write",
            },
        )
        assert fresh_session.status_code == 200, fresh_session.text
        load_res = admin_client.post(
            f"/api/internal/realtime/documents/{collab_id}/load",
            json={"token": fresh_session.json()["token"]},
        )
        assert load_res.status_code == 200, load_res.text
        assert load_res.json()["ydoc_state"] is None
        assert load_res.json()["materialized_text"] == "SELECT 1"

    def test_restore_emits_domain_event(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        transform_id = body["id"]
        admin_client.patch(
            f"/api/transforms/{transform_id}",
            json={"source_code": "SELECT 'edited'"},
        )
        list_res = admin_client.get(f"/api/transforms/{transform_id}/versions").json()
        v1 = next(r for r in list_res if r["version_number"] == 1)

        res = admin_client.post(f"/api/transforms/{transform_id}/versions/{v1['id']}/restore")
        assert res.status_code == 200

        events = list(
            db_session.scalars(
                select(DomainEvent)
                .where(col(DomainEvent.verb) == "asset.restored")
                .where(col(DomainEvent.asset_id) == uuid.UUID(transform_id))
            )
        )
        assert len(events) == 1
        assert events[0].asset_kind == "transform"
        assert events[0].payload["version_number"] == 1

    def test_restore_non_admin_403(
        self,
        admin_client: TestClient,
        project: Project,
        normal_user,
    ) -> None:
        import backend.core.auth.tokens as tokens

        body = seed_transform_via_api(admin_client, project)
        transform_id = body["id"]
        list_res = admin_client.get(f"/api/transforms/{transform_id}/versions").json()
        v_id = list_res[0]["id"]

        non_admin_token = tokens.issue_token_pair(normal_user).access_token
        admin_client.headers.update({"Authorization": f"Bearer {non_admin_token}"})

        res = admin_client.post(f"/api/transforms/{transform_id}/versions/{v_id}/restore")
        assert res.status_code in (403, 404)

    def test_restore_cross_asset_url_swap_404(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        a = seed_transform_via_api(admin_client, project, display_name="ra")
        b = seed_transform_via_api(admin_client, project, display_name="rb")
        b_versions = admin_client.get(f"/api/transforms/{b['id']}/versions").json()
        b_v_id = b_versions[0]["id"]
        res = admin_client.post(f"/api/transforms/{a['id']}/versions/{b_v_id}/restore")
        assert res.status_code == 404

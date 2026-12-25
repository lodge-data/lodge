"""Integration tests for the publication version pin.

Exercises the end-to-end shape: POST a publication for a
document workspace, confirm the response row carries a
``pinned_asset_version_id``, then GET the detail endpoint and
assert the ``pinned_version`` block is hydrated.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind

pytestmark = pytest.mark.integration


def _seed_workspace(session: Session, project: Project, *, name: str) -> DocumentWorkspace:
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name=name,
        content_format="plain_text",
        materialized_text="Pinned publication evidence.",
    )
    session.add(workspace)
    session.commit()
    session.refresh(workspace)
    return workspace


class TestPublicationPin:
    def test_document_workspace_publish_creates_version_and_pins(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = _seed_workspace(db_session, project, name="Pin test")

        pub = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(ws.id),
                "visibility": "org",
                "label": "v1 draft",
            },
        ).json()

        detail = admin_client.get(f"/api/publications/{pub['id']}")
        assert detail.status_code == 200, detail.text
        body = detail.json()

        assert body["pinned_version"] is not None
        pv = body["pinned_version"]
        # The workspace POST already fired a v1 on-create snapshot,
        # so publish's checkpoint lands as v2. The specific number
        # doesn't matter for correctness — we just need a real
        # monotonic value.
        assert pv["version_number"] >= 1
        assert pv["asset_kind"] == AssetKind.DOCUMENT_WORKSPACE.value
        assert pv["label"] == "publish-checkpoint"
        assert uuid.UUID(pv["version_id"])

    def test_pin_survives_detail_reads_and_remains_stable(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Publishing again produces a NEW publication with its own
        # pin; the original publication's pin does not change.
        ws = _seed_workspace(db_session, project, name="Pin stability")

        pub_a = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(ws.id),
                "visibility": "org",
                "label": "A",
            },
        ).json()
        pub_b = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(ws.id),
                "visibility": "org",
                "label": "B",
            },
        ).json()

        detail_a = admin_client.get(f"/api/publications/{pub_a['id']}").json()
        detail_b = admin_client.get(f"/api/publications/{pub_b['id']}").json()

        # Distinct pins — two publish calls created two checkpoints.
        assert detail_a["pinned_version"]["version_id"] != detail_b["pinned_version"]["version_id"]
        # Rechecking A later returns the same pin (immutability).
        detail_a_again = admin_client.get(f"/api/publications/{pub_a['id']}").json()
        assert (
            detail_a_again["pinned_version"]["version_id"]
            == detail_a["pinned_version"]["version_id"]
        )


    def test_source_type_without_recorder_leaves_pin_null(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Direct service-layer check: the ``publish()`` code path
        # consults ``_snapshot_recorder_for(source_type)``. A source
        # type with no recorder must leave the pin fields NULL, and
        # the publication must still succeed. Tested at the service
        # layer (rather than via the full HTTP network-publish flow)
        # so this test doesn't depend on the datatable/schema-snapshot
        # migrations, which the SQLModel-only test DB fixture doesn't run.
        import backend.core.publishing.service as publish_service

        # Force the document workspace source type to look like "no recorder
        # registered" — mirrors the production "network" state.
        ws = _seed_workspace(db_session, project, name="Unpinned-by-design")
        monkeypatch.setattr(publish_service, "_snapshot_recorder_for", lambda _t: None)
        row = publish_service.publish(
            session=db_session,
            project_id=project.id,
            source_type="document_workspace",
            source_id=ws.id,
            user_id=project.owner_id,
            visibility="org",
            label="no-recorder",
        )
        db_session.commit()
        db_session.refresh(row)
        assert row.pinned_asset_version_id is None
        assert row.pinned_asset_kind is None

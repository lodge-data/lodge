"""Tests for asset lineage corrections."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.tests.api.apps.asset_lineage_helpers import seed_document, seed_project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestCitationCorrectionsEndpoint:
    """Lineage redesign: POST /api/citations/{edge_id}/corrections.

    The endpoint snapshots the current edge state into
    ``asset_edge_corrections`` so admin review can mine the
    "agent claimed X, user said it's wrong" signal. The edge
    itself stays unchanged in v1 — this is the disagreement
    attestation, not the source-replace UX.
    """

    def test_creates_correction_with_edge_snapshot(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        a = seed_document(db_session, project, "corr-source.txt")
        b = seed_document(db_session, project, "corr-target.txt")
        edge = record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="quotes_from",
            locator={"paragraph_id": 17},
        )
        db_session.commit()

        res = admin_client.post(
            f"/api/citations/{edge.id}/corrections",
            json={"note": "wrong paragraph — should be paragraph 19"},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["edge_id"] == str(edge.id)
        assert body["note"] == "wrong paragraph — should be paragraph 19"

        # Confirm the correction snapshotted the current edge state.
        from backend.models.assets.edge_corrections import AssetEdgeCorrection

        rows = list(
            db_session.scalars(
                select(AssetEdgeCorrection).where(AssetEdgeCorrection.edge_id == edge.id)
            ).all()
        )
        assert len(rows) == 1
        c = rows[0]
        assert c.previous_downstream_kind == "document"
        assert c.previous_downstream_id == b.id
        assert c.previous_locator == {"paragraph_id": 17}
        assert c.tenant_id == edge.tenant_id

    def test_correction_without_note_is_allowed(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """A bare 'this is wrong' (no note) is still a valid
        disagreement attestation. The note is optional context;
        the row's existence is the load-bearing signal."""
        a = seed_document(db_session, project, "nonote-a.txt")
        b = seed_document(db_session, project, "nonote-b.txt")
        edge = record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="quotes_from",
        )
        db_session.commit()

        res = admin_client.post(
            f"/api/citations/{edge.id}/corrections",
            json={},
        )
        assert res.status_code == 201, res.text
        assert res.json()["note"] is None

    def test_unknown_edge_id_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.post(
            f"/api/citations/{uuid.uuid4()}/corrections",
            json={"note": "n/a"},
        )
        assert res.status_code == 404

    def test_oversize_note_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """The note field is bounded so a malicious / runaway client
        can't dump megabytes into the audit log."""
        a = seed_document(db_session, project, "big-a.txt")
        b = seed_document(db_session, project, "big-b.txt")
        edge = record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="quotes_from",
        )
        db_session.commit()

        res = admin_client.post(
            f"/api/citations/{edge.id}/corrections",
            json={"note": "x" * 4001},
        )
        assert res.status_code == 422

    def test_non_owner_cannot_file_correction(
        self,
        user_client: TestClient,
        admin_user: User,
        db_session: Session,
    ) -> None:
        """The correction is gated by ``verify_project_access`` on
        the citing (downstream) asset. A user who doesn't own that
        project gets 404 (consistent with other lineage endpoints —
        don't reveal the existence of edges in projects they can't
        reach)."""
        theirs = seed_project(db_session, admin_user, "corr-theirs")
        a = seed_document(db_session, theirs, "corr-foreign-a.txt")
        b = seed_document(db_session, theirs, "corr-foreign-b.txt")
        edge = record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="quotes_from",
        )
        db_session.commit()

        res = user_client.post(
            f"/api/citations/{edge.id}/corrections",
            json={"note": "wrong"},
        )
        assert res.status_code == 404

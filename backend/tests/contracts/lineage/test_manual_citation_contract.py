"""Tests for POST /api/citations — user-driven citation authoring.

Covers happy path, registry validation, self-citation rejection,
cross-project rejection, missing-asset 404s, and non-owner access
control. The endpoint is the thin HTTP wrapper around
record_citations; these tests pin the contract (auth surface,
status codes, edge fields written) rather than re-testing the
underlying service.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, AssetEdge
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_document(session: Session, project: Project, title: str) -> Document:
    if project.tenant_id is None:
        project.tenant_id = uuid.uuid4()
        session.add(project)
        session.flush()
    doc = Document(
        project_id=project.id,
        title=title,
        source_path=f"/seed/{title}",
        chunk_count=0,
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


def _seed_project(session: Session, owner: User, name: str) -> Project:
    project = Project(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name=name,
        description="x",
        owner_id=owner.id,
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


class TestPostCitation:
    def test_happy_path_creates_user_direct_edge(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        citing = _seed_document(db_session, project, "citer.txt")
        cited = _seed_document(db_session, project, "source.txt")

        res = admin_client.post(
            "/api/citations",
            json={
                "citing_asset": {
                    "kind": AssetKind.DOCUMENT.value,
                    "id": str(citing.id),
                },
                "cited_asset": {
                    "kind": AssetKind.DOCUMENT.value,
                    "id": str(cited.id),
                },
                "edge_type": "cites",
            },
        )

        assert res.status_code == 201, res.text
        body = res.json()
        assert body["edge_type"] == "cites"
        assert body["emitter_kind"] == EMITTER_KIND_USER_DIRECT
        assert body["upstream_id"] == str(cited.id)
        assert body["downstream_id"] == str(citing.id)
        assert body["created_by"] == str(admin_user.id)

        edge = db_session.exec(select(AssetEdge).where(AssetEdge.id == uuid.UUID(body["id"]))).one()
        assert edge.emitter_kind == EMITTER_KIND_USER_DIRECT
        assert edge.upstream_id == cited.id
        assert edge.downstream_id == citing.id
        assert edge.tenant_id == project.tenant_id

    def test_locators_persisted(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        citing = _seed_document(db_session, project, "with-citing-loc.txt")
        cited = _seed_document(db_session, project, "with-cited-loc.txt")

        res = admin_client.post(
            "/api/citations",
            json={
                "citing_asset": {
                    "kind": AssetKind.DOCUMENT.value,
                    "id": str(citing.id),
                },
                "cited_asset": {
                    "kind": AssetKind.DOCUMENT.value,
                    "id": str(cited.id),
                },
                "edge_type": "quotes_from",
                "citing_locator": {"paragraph_id": 3},
                "cited_locator": {"paragraph_id": 7},
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["locator"] == {"paragraph_id": 7}
        assert body["edge_metadata"]["target_locator"] == {"paragraph_id": 3}
        assert body["edge_metadata"]["provenance_envelope"]["input_assets"][0]["locator"] == {
            "paragraph_id": 7
        }
        assert body["edge_metadata"]["provenance_envelope"]["output_assets"][0]["locator"] == {
            "paragraph_id": 3
        }

    def test_malformed_locator_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        citing = _seed_document(db_session, project, "bad-citing-loc.txt")
        cited = _seed_document(db_session, project, "bad-cited-loc.txt")

        res = admin_client.post(
            "/api/citations",
            json={
                "citing_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(citing.id)},
                "cited_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(cited.id)},
                "edge_type": "quotes_from",
                "cited_locator": {"start_offset": 40, "end_offset": 10},
            },
        )

        assert res.status_code == 400
        assert "end_offset" in res.json()["detail"]

    def test_locator_chunk_must_belong_to_cited_asset(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        citing = _seed_document(db_session, project, "chunk-citer.txt")
        cited = _seed_document(db_session, project, "chunk-source.txt")
        other = _seed_document(db_session, project, "other-chunk-source.txt")
        chunk = DocumentChunk(document_id=other.id, chunk_index=0, content="not cited")
        db_session.add(chunk)
        db_session.commit()
        db_session.refresh(chunk)

        res = admin_client.post(
            "/api/citations",
            json={
                "citing_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(citing.id)},
                "cited_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(cited.id)},
                "edge_type": "quotes_from",
                "cited_locator": {"chunk_id": str(chunk.id)},
            },
        )

        assert res.status_code == 400
        assert "does not belong" in res.json()["detail"]

    def test_self_citation_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project, "narcissist.txt")
        res = admin_client.post(
            "/api/citations",
            json={
                "citing_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(doc.id)},
                "cited_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(doc.id)},
                "edge_type": "cites",
            },
        )
        assert res.status_code == 400
        assert "self-citation" in res.json()["detail"].lower()

    def test_unknown_edge_type_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        citing = _seed_document(db_session, project, "a.txt")
        cited = _seed_document(db_session, project, "b.txt")
        res = admin_client.post(
            "/api/citations",
            json={
                "citing_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(citing.id)},
                "cited_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(cited.id)},
                "edge_type": "definitely_not_a_real_edge_type",
            },
        )
        assert res.status_code == 400
        assert "edge type" in res.json()["detail"].lower()

    def test_non_citation_edge_type_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        citing = _seed_document(db_session, project, "a.txt")
        cited = _seed_document(db_session, project, "b.txt")
        res = admin_client.post(
            "/api/citations",
            json={
                "citing_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(citing.id)},
                "cited_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(cited.id)},
                "edge_type": "derived_from",
            },
        )
        assert res.status_code == 400

    def test_missing_citing_asset_is_404(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        cited = _seed_document(db_session, project, "exists.txt")
        res = admin_client.post(
            "/api/citations",
            json={
                "citing_asset": {
                    "kind": AssetKind.DOCUMENT.value,
                    "id": str(uuid.uuid4()),
                },
                "cited_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(cited.id)},
                "edge_type": "cites",
            },
        )
        assert res.status_code == 404

    def test_missing_cited_asset_is_404(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        citing = _seed_document(db_session, project, "citer.txt")
        res = admin_client.post(
            "/api/citations",
            json={
                "citing_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(citing.id)},
                "cited_asset": {
                    "kind": AssetKind.DOCUMENT.value,
                    "id": str(uuid.uuid4()),
                },
                "edge_type": "cites",
            },
        )
        assert res.status_code == 404

    def test_cross_project_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        other_project = _seed_project(db_session, admin_user, "other")
        citing = _seed_document(db_session, project, "citer.txt")
        cited = _seed_document(db_session, other_project, "cited.txt")
        res = admin_client.post(
            "/api/citations",
            json={
                "citing_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(citing.id)},
                "cited_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(cited.id)},
                "edge_type": "cites",
            },
        )
        assert res.status_code == 400
        assert "same project" in res.json()["detail"].lower()

    def test_non_owner_cannot_cite(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        citing = _seed_document(db_session, project, "secret.txt")
        cited = _seed_document(db_session, project, "also-secret.txt")
        res = user_client.post(
            "/api/citations",
            json={
                "citing_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(citing.id)},
                "cited_asset": {"kind": AssetKind.DOCUMENT.value, "id": str(cited.id)},
                "edge_type": "cites",
            },
        )
        assert res.status_code == 404


class TestMutateCitation:
    def test_patch_updates_owned_citation(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        citing = _seed_document(db_session, project, "patch-citer.txt")
        cited = _seed_document(db_session, project, "patch-source.txt")
        replacement = _seed_document(db_session, project, "replacement-source.txt")
        edge = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=cited.id,
            downstream_kind=AssetKind.DOCUMENT.value,
            downstream_id=citing.id,
            edge_type="cites",
            locator={"paragraph_id": 1},
            edge_metadata={"target_locator": {"paragraph_id": 2}},
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            created_by=admin_user.id,
        )
        db_session.add(edge)
        db_session.commit()
        db_session.refresh(edge)

        res = admin_client.patch(
            f"/api/citations/{edge.id}",
            json={
                "cited_asset": {
                    "kind": AssetKind.DOCUMENT.value,
                    "id": str(replacement.id),
                },
                "edge_type": "quotes_from",
                "cited_locator": {"paragraph_id": 7},
                "citing_locator": None,
            },
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["upstream_id"] == str(replacement.id)
        assert body["edge_type"] == "quotes_from"
        assert body["locator"] == {"paragraph_id": 7}
        assert body["edge_metadata"] is None

        db_session.refresh(edge)
        assert edge.upstream_id == replacement.id
        assert edge.edge_type == "quotes_from"
        assert edge.locator == {"paragraph_id": 7}
        assert edge.edge_metadata is None

    def test_patch_rejects_other_users_citation(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        citing = _seed_document(db_session, project, "other-user-citer.txt")
        cited = _seed_document(db_session, project, "other-user-source.txt")
        edge = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=cited.id,
            downstream_kind=AssetKind.DOCUMENT.value,
            downstream_id=citing.id,
            edge_type="cites",
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            created_by=admin_user.id,
        )
        db_session.add(edge)
        db_session.commit()
        db_session.refresh(edge)

        res = user_client.patch(
            f"/api/citations/{edge.id}",
            json={"edge_type": "quotes_from"},
        )

        assert res.status_code in {403, 404}

    def test_patch_rejects_system_edge(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        citing = _seed_document(db_session, project, "system-citer.txt")
        cited = _seed_document(db_session, project, "system-source.txt")
        edge = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=cited.id,
            downstream_kind=AssetKind.DOCUMENT.value,
            downstream_id=citing.id,
            edge_type="cites",
            created_by=admin_user.id,
        )
        db_session.add(edge)
        db_session.commit()
        db_session.refresh(edge)

        res = admin_client.patch(
            f"/api/citations/{edge.id}",
            json={"edge_type": "quotes_from"},
        )

        assert res.status_code == 403

    def test_patch_redacts_cross_project_cited_asset(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        other_project = _seed_project(db_session, admin_user, "patch-other-project")
        citing = _seed_document(db_session, project, "cross-project-citer.txt")
        cited = _seed_document(db_session, project, "cross-project-source.txt")
        other_source = _seed_document(db_session, other_project, "hidden-source.txt")
        edge = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=cited.id,
            downstream_kind=AssetKind.DOCUMENT.value,
            downstream_id=citing.id,
            edge_type="cites",
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            created_by=admin_user.id,
        )
        db_session.add(edge)
        db_session.commit()
        db_session.refresh(edge)

        res = admin_client.patch(
            f"/api/citations/{edge.id}",
            json={
                "cited_asset": {
                    "kind": AssetKind.DOCUMENT.value,
                    "id": str(other_source.id),
                },
            },
        )

        assert res.status_code == 404
        assert res.json()["detail"] == "Cited asset not found"

    def test_delete_removes_owned_citation(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        citing = _seed_document(db_session, project, "delete-citer.txt")
        cited = _seed_document(db_session, project, "delete-source.txt")
        edge = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=cited.id,
            downstream_kind=AssetKind.DOCUMENT.value,
            downstream_id=citing.id,
            edge_type="cites",
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            created_by=admin_user.id,
        )
        db_session.add(edge)
        db_session.commit()
        db_session.refresh(edge)

        res = admin_client.delete(f"/api/citations/{edge.id}")

        assert res.status_code == 204, res.text
        assert db_session.get(AssetEdge, edge.id) is None

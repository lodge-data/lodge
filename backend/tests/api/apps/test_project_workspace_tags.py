from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.assets.tags import AssetTag
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.api.apps.project_workspace_test_helpers import seed_workspace_assets
from backend.tests.support.acting_person import acting_as

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestWorkspaceTagFilter:
    def test_tag_filter_narrows_response(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        # Tag the document with "keep"; nothing else has it.
        doc = db_session.scalars(
            __import__("sqlmodel").select(Document).where(Document.project_id == project.id)
        ).first()
        assert doc is not None
        with acting_as(project.owner_id, project.tenant_id):
            db_session.add(
                AssetTag(
                    project_id=project.id,
                    asset_kind="document",
                    asset_id=doc.id,
                    label="keep",
                )
            )
            db_session.commit()

        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"tag": "keep"},
        )
        assert response.status_code == 200
        body = response.json()
        kinds = {a["kind"] for a in body["assets"]}
        assert kinds == {"document"}
        # Each asset descriptor now carries a tags list.
        assert body["assets"][0]["tags"][0]["label"] == "keep"

    def test_unknown_tag_returns_empty(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"tag": "no-such-label"},
        )
        body = response.json()
        assert body["assets"] == []
        assert body["total"] == 0


def seed_tagged_workspace_assets(session: Session, project: Project) -> None:
    """Seed one asset of each of a few kinds and tag them in a way that
    exercises the label-count grouping: two documents share "pii" and
    "draft"; one entity has "pii" only; one datatable has nothing."""
    doc1 = Document(
        project_id=project.id,
        title="doc1",
        source_path="/seed/doc1.txt",
        chunk_count=1,
    )
    doc2 = Document(
        project_id=project.id,
        title="doc2",
        source_path="/seed/doc2.txt",
        chunk_count=1,
    )
    ent = Entity(
        project_id=project.id,
        entity_type="person",
        canonical_name="Bob",
        mention_count=1,
    )
    dt = DataTable(
        project_id=project.id,
        display_name="t1",
        pg_table_name=f"data_{project.id.hex[:8]}_t1",
        row_count=1,
    )
    session.add_all([doc1, doc2, ent, dt])
    session.commit()
    with acting_as(project.owner_id, project.tenant_id):
        session.add_all(
            [
                AssetTag(
                    project_id=project.id, asset_kind="document", asset_id=doc1.id, label="pii"
                ),
                AssetTag(
                    project_id=project.id, asset_kind="document", asset_id=doc1.id, label="draft"
                ),
                AssetTag(
                    project_id=project.id, asset_kind="document", asset_id=doc2.id, label="pii"
                ),
                AssetTag(
                    project_id=project.id, asset_kind="document", asset_id=doc2.id, label="draft"
                ),
                AssetTag(project_id=project.id, asset_kind="entity", asset_id=ent.id, label="pii"),
            ]
        )
        session.commit()


class TestWorkspaceTagFacets:
    def test_groups_labels_with_correct_counts(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_tagged_workspace_assets(db_session, project)

        response = admin_client.get(f"/api/projects/{project.id}/workspace")
        assert response.status_code == 200
        body = response.json()
        facets = {f["label"]: f["count"] for f in body["tag_facets"]}
        assert facets == {"pii": 3, "draft": 2}

    def test_sorted_alphabetically(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_tagged_workspace_assets(db_session, project)
        response = admin_client.get(f"/api/projects/{project.id}/workspace")
        labels = [f["label"] for f in response.json()["tag_facets"]]
        assert labels == sorted(labels)

    def test_ignores_tag_filter_itself(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """Applying ?tag=pii must not hide "draft" from the facet list —
        otherwise the user can't find the chip to uncheck pii."""
        seed_tagged_workspace_assets(db_session, project)
        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"tag": "pii"},
        )
        facets = {f["label"]: f["count"] for f in response.json()["tag_facets"]}
        assert "draft" in facets
        # And the count for draft is unchanged by the tag filter.
        assert facets["draft"] == 2

    def test_respects_kind_filter(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """Narrowing to entities only should drop document-only labels."""
        seed_tagged_workspace_assets(db_session, project)
        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"kind": "entity"},
        )
        facets = {f["label"]: f["count"] for f in response.json()["tag_facets"]}
        # Only the entity's tag survives, and its count drops to 1.
        assert facets == {"pii": 1}

    def test_empty_when_no_tags_exist(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        response = admin_client.get(f"/api/projects/{project.id}/workspace")
        assert response.json()["tag_facets"] == []

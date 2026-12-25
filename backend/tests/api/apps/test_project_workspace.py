from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.avatars import AssetAvatar
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.permissions import add_member
from backend.tests.api.apps.project_workspace_test_helpers import seed_workspace_assets

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestProjectWorkspaceEndpoint:
    def test_returns_every_asset_kind(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)

        response = admin_client.get(f"/api/projects/{project.id}/workspace")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["project_id"] == str(project.id)
        kinds = {a["kind"] for a in body["assets"]}
        assert kinds == {"entity", "document", "datatable", "transform"}

    def test_entity_assets_include_their_configured_type_mark(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        db_session.add(
            EntityTypeDefinition(
                project_id=project.id,
                tenant_id=project.tenant_id,
                name="person",
                display_name="Person",
                icon="user",
                color="#7c3aed",
            )
        )
        db_session.commit()

        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"kind": "entity"},
        )

        assert response.status_code == 200, response.text
        [entity] = response.json()["assets"]
        assert entity["entity_type"] == "person"
        assert entity["entity_type_icon"] == "user"
        assert entity["entity_type_color"] == "#7c3aed"

        detail = admin_client.get(
            f"/api/ontology/entities/{entity['id']}",
            params={"project_id": str(project.id)},
        )

        assert detail.status_code == 200, detail.text
        assert detail.json()["entity_type_icon"] == "user"
        assert detail.json()["entity_type_color"] == "#7c3aed"

    def test_entity_type_without_a_definition_has_no_mark(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)

        [entity] = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"kind": "entity"},
        ).json()["assets"]
        detail = admin_client.get(
            f"/api/ontology/entities/{entity['id']}",
            params={"project_id": str(project.id)},
        )

        assert detail.status_code == 200, detail.text
        assert detail.json()["entity_type_icon"] is None
        assert detail.json()["entity_type_color"] is None

    def test_facets_include_every_kind_with_counts(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)

        response = admin_client.get(f"/api/projects/{project.id}/workspace")

        body = response.json()
        facet_counts = {f["kind"]: f["count"] for f in body["facets"]}
        # Seeded: 1 entity, 1 document, 1 datatable, and 1 transform.
        assert facet_counts["entity"] == 1
        assert facet_counts["document"] == 1
        assert facet_counts["datatable"] == 1
        assert facet_counts["transform"] == 1

    def test_filter_by_kind(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)

        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params=[("kind", "entity"), ("kind", "document")],
        )

        body = response.json()
        kinds = {a["kind"] for a in body["assets"]}
        assert kinds == {"entity", "document"}
        # Total reflects the filter.
        assert body["total"] == 2

    def test_missing_project_is_404(self, admin_client: TestClient) -> None:
        random_id = uuid.uuid4()
        response = admin_client.get(f"/api/projects/{random_id}/workspace")
        assert response.status_code == 404

    def test_non_member_is_404(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # ``project`` is owned by admin_user. The user_client user is a
        # different, non-admin account — must be denied.
        seed_workspace_assets(db_session, project)

        response = user_client.get(f"/api/projects/{project.id}/workspace")
        assert response.status_code == 404

    def test_viewer_member_can_load_workspace(
        self,
        user_client: TestClient,
        project: Project,
        normal_user: User,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()

        response = user_client.get(f"/api/projects/{project.id}/workspace")

        assert response.status_code == 200, response.text
        assert response.json()["project_id"] == str(project.id)

    def test_pagination_parameters(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)

        page1 = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"limit": 2, "offset": 0},
        ).json()
        page2 = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"limit": 2, "offset": 2},
        ).json()

        ids1 = {a["id"] for a in page1["assets"]}
        ids2 = {a["id"] for a in page2["assets"]}
        assert len(ids1) == 2
        assert len(ids2) == 2
        assert ids1.isdisjoint(ids2)
        # Total is independent of the page size.
        assert page1["total"] == page2["total"] == 4

    def test_can_skip_expensive_summary_payloads(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)

        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={
                "limit": 2,
                "include_total": "false",
                "include_facets": "false",
                "include_tag_facets": "false",
                "include_asset_details": "false",
            },
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["assets"]) == 2
        assert body["total_exact"] is False
        assert body["total"] == 3
        assert body["facets"] == []
        assert body["tag_facets"] == []
        assert all(asset["tags"] == [] for asset in body["assets"])
        assert all(asset["thumbnail"] is None for asset in body["assets"])

    def test_lightweight_listing_can_include_avatars(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        entity = db_session.exec(select(Entity).where(Entity.project_id == project.id)).one()
        db_session.add(
            AssetAvatar(
                tenant_id=project.tenant_id,
                project_id=project.id,
                asset_kind="entity",
                asset_id=entity.id,
                object_key="asset-avatars/test/entity",
                content_type="image/png",
                size_bytes=4,
            )
        )
        db_session.commit()
        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"kind": "entity", "include_asset_details": "false", "include_avatars": "true"},
        )
        assert response.status_code == 200, response.text
        [asset] = response.json()["assets"]
        assert asset["avatar_url"] == f"/api/assets/entity/{entity.id}/avatar"
        assert asset["tags"] == []

    def test_can_skip_live_attachment_enrichment(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        seed_workspace_assets(db_session, project)

        def fail_live_lookup(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("live attachment enrichment should be skipped")

        monkeypatch.setattr(
            "backend.api.projects.workspace._live_attachment_map",
            fail_live_lookup,
        )

        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={
                "limit": 2,
                "include_total": "false",
                "include_facets": "false",
                "include_tag_facets": "false",
                "include_asset_details": "false",
                "include_live": "false",
            },
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["assets"]) == 2
        assert all(asset["live"] is None for asset in body["assets"])

    def test_search_index_failure_is_visible(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        seed_workspace_assets(db_session, project)

        class FailingSearchClient:
            def search(self, *args: object, **kwargs: object) -> dict[str, object]:
                raise RuntimeError("index unavailable")

        monkeypatch.setattr(
            "backend.core.clients.search.get_search_client",
            lambda: FailingSearchClient(),
        )

        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"q": "interview"},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["search_degraded"] is True
        assert body["search_warning"] == (
            "Search index unavailable; showing exact name matches only."
        )
        assert [asset["name"] for asset in body["assets"]] == ["interview-01.txt"]

    def test_unauthenticated_is_401(self, client: TestClient, project: Project) -> None:
        response = client.get(f"/api/projects/{project.id}/workspace")
        # `get_current_user` raises 401 without a valid cookie/JWT.
        assert response.status_code == 401

    def test_conversation_rows_do_not_break_workspace(
        self,
        admin_client: TestClient,
        project: Project,
        admin_user: User,
        db_session: Session,
    ) -> None:
        # Regression: ``AssetKind.CONVERSATION`` is registered with
        # ``gallery_visible=False`` and the ``conversations`` table has
        # no ``archived_at`` column. Earlier the facet-count UNION
        # iterated every project-scoped kind and crashed the whole
        # endpoint with ``UndefinedColumn`` whenever a conversation row
        # existed for the project.
        seed_workspace_assets(db_session, project)
        db_session.add(
            Conversation(
                project_id=project.id,
                user_id=admin_user.id,
                title="ad-hoc chat",
            )
        )
        db_session.commit()

        response = admin_client.get(f"/api/projects/{project.id}/workspace")

        assert response.status_code == 200, response.text
        body = response.json()
        conversation_kind = AssetKind.CONVERSATION.value
        assert conversation_kind not in {a["kind"] for a in body["assets"]}
        assert conversation_kind not in {f["kind"] for f in body["facets"]}

    def test_explicit_conversation_kind_filter_returns_empty(
        self,
        admin_client: TestClient,
        project: Project,
        admin_user: User,
        db_session: Session,
    ) -> None:
        # Even when the client deliberately asks ``?kind=conversation``,
        # the workspace endpoint must not run a UNION that touches
        # ``conversations.archived_at`` (the column doesn't exist).
        # ``_resolve_kinds`` drops non-gallery kinds from explicit
        # lists for exactly this reason.
        db_session.add(
            Conversation(
                project_id=project.id,
                user_id=admin_user.id,
                title="ad-hoc chat",
            )
        )
        db_session.commit()

        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"kind": AssetKind.CONVERSATION.value},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["assets"] == []
        assert body["total"] == 0


class TestWorkspaceWithNoAssets:
    def test_empty_project_returns_zero_assets(
        self,
        admin_client: TestClient,
        admin_user: User,
        db_session: Session,
    ) -> None:
        empty = Project(name="empty", owner_id=admin_user.id)
        db_session.add(empty)
        db_session.commit()
        db_session.refresh(empty)

        response = admin_client.get(f"/api/projects/{empty.id}/workspace")

        body = response.json()
        assert body["assets"] == []
        assert body["total"] == 0
        # Facet list is still populated with zero counts.
        assert all(f["count"] == 0 for f in body["facets"])

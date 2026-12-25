"""Endpoint integration tests for the project-level entity type library."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology import create_type_definition
from backend.tests.integration.ontology.entity_type_helpers import (
    bind_session,
    entity_type_body,
    make_app,
    project_params,
)

pytestmark = pytest.mark.integration


class TestEndpoint:
    def test_create_201(self, db_session: Session, admin_user: User, project: Project) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(
                project,
                name="person",
                display_name="Person",
                properties=[
                    {"name": "role", "type": "string", "temporal": True},
                ],
            ),
        )
        assert response.status_code == 201
        body = response.json()
        assert body["name"] == "person"
        assert body["display_name"] == "Person"
        assert body["properties"][0]["name"] == "role"

    def test_create_invalid_name_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(project, name="Person", display_name="Person"),
        )
        assert response.status_code == 422
        assert "must match" in str(response.json()["detail"]).lower()

    def test_create_invalid_property_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(
                project,
                name="publication",
                display_name="Publication",
                properties=[{"name": "y", "type": "binary"}],
            ),
        )
        assert response.status_code == 422

    def test_create_duplicate_409(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        body = entity_type_body(project, name="person", display_name="Person")
        first = client.post("/api/admin/entity-types", json=body)
        assert first.status_code == 201
        second = client.post("/api/admin/entity-types", json=body)
        assert second.status_code == 409

    def test_list_include_deprecated(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        created = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(project, name="x", display_name="X"),
        ).json()
        client.post(
            f"/api/admin/entity-types/{created['id']}/deprecate",
            params=project_params(project),
        )

        default = client.get("/api/admin/entity-types", params=project_params(project)).json()
        assert all(row["id"] != created["id"] for row in default)

        with_deprecated = client.get(
            "/api/admin/entity-types",
            params=project_params(project, include_deprecated=True),
        ).json()
        assert any(row["id"] == created["id"] for row in with_deprecated)

    def test_get_404_on_unknown(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.get(
            f"/api/admin/entity-types/{uuid.uuid4()}",
            params=project_params(project),
        )
        assert response.status_code == 404

    def test_patch_200(self, db_session: Session, admin_user: User, project: Project) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        created = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(project, name="person", display_name="Person"),
        ).json()
        response = client.patch(
            f"/api/admin/entity-types/{created['id']}",
            params=project_params(project),
            json={"display_name": "Researcher"},
        )
        assert response.status_code == 200
        assert response.json()["display_name"] == "Researcher"

    def test_patch_invalid_property_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        created = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(project, name="person", display_name="Person"),
        ).json()
        response = client.patch(
            f"/api/admin/entity-types/{created['id']}",
            params=project_params(project),
            json={"properties": [{"name": "x", "type": "bogus"}]},
        )
        assert response.status_code == 422

    def test_deprecate_undeprecate_cycle(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        created = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(project, name="person", display_name="Person"),
        ).json()
        deprecated = client.post(
            f"/api/admin/entity-types/{created['id']}/deprecate",
            params=project_params(project),
        )
        assert deprecated.status_code == 200
        assert deprecated.json()["deprecated_at"] is not None
        undeprecated = client.post(
            f"/api/admin/entity-types/{created['id']}/undeprecate",
            params=project_params(project),
        )
        assert undeprecated.status_code == 200
        assert undeprecated.json()["deprecated_at"] is None

    def test_delete_204(self, db_session: Session, admin_user: User, project: Project) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        created = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(project, name="person", display_name="Person"),
        ).json()
        deleted = client.delete(
            f"/api/admin/entity-types/{created['id']}",
            params=project_params(project),
        )
        assert deleted.status_code == 204
        assert (
            client.get(
                f"/api/admin/entity-types/{created['id']}",
                params=project_params(project),
            ).status_code
            == 404
        )

    def test_delete_unknown_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.delete(
            f"/api/admin/entity-types/{uuid.uuid4()}",
            params=project_params(project),
        )
        assert response.status_code == 404

    def test_cross_tenant_get_returns_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        tenant_a = uuid.uuid4()
        a_row = create_type_definition(
            db_session,
            tenant_id=tenant_a,
            project_id=project.id,
            name="a_secret",
            display_name="A Secret",
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.get(
            f"/api/admin/entity-types/{a_row.id}",
            params=project_params(project),
        )
        assert response.status_code == 404

    def test_cross_tenant_patch_returns_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        tenant_a = uuid.uuid4()
        a_row = create_type_definition(
            db_session,
            tenant_id=tenant_a,
            project_id=project.id,
            name="a_secret",
            display_name="A Secret",
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.patch(
            f"/api/admin/entity-types/{a_row.id}",
            params=project_params(project),
            json={"display_name": "Hijacked"},
        )
        assert response.status_code == 404
        db_session.refresh(a_row)
        assert a_row.display_name == "A Secret"

    def test_cross_tenant_delete_returns_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        tenant_a = uuid.uuid4()
        a_row = create_type_definition(
            db_session,
            tenant_id=tenant_a,
            project_id=project.id,
            name="a_secret",
            display_name="A Secret",
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.delete(
            f"/api/admin/entity-types/{a_row.id}",
            params=project_params(project),
        )
        assert response.status_code == 404
        db_session.refresh(a_row)
        assert a_row.id is not None

    def test_create_invalid_color_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(
                project,
                name="person",
                display_name="Person",
                color="garbage",
            ),
        )
        assert response.status_code == 422

    def test_create_valid_color_201(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(
                project,
                name="person",
                display_name="Person",
                color="#3b82f6",
            ),
        )
        assert response.status_code == 201
        assert response.json()["color"] == "#3b82f6"

    def test_create_defaults_stratum_world(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(project, name="person", display_name="Person"),
        )
        assert response.status_code == 201
        body = response.json()
        assert body["stratum"] == "world"
        assert body["parent_type"] is None

    def test_create_carries_stratum_and_parent(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        parent = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(project, name="organization", display_name="Org"),
        )
        assert parent.status_code == 201
        response = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(
                project,
                name="parish",
                display_name="Parish",
                stratum="world",
                parent_type="organization",
            ),
        )
        assert response.status_code == 201
        body = response.json()
        assert body["stratum"] == "world"
        assert body["parent_type"] == "organization"

    def test_update_clear_fields_removes_nullable_metadata(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="organization",
            display_name="Org",
        )
        child = create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="parish",
            display_name="Parish",
            parent_type="organization",
            icon="church",
            color="#3b82f6",
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.patch(
            f"/api/admin/entity-types/{child.id}",
            params=project_params(project),
            json={
                "stratum": "operational",
                "clear_fields": ["parent_type", "icon", "color"],
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["stratum"] == "operational"
        assert body["parent_type"] is None
        assert body["icon"] is None
        assert body["color"] is None

    def test_update_summary_card_round_trips_and_clears(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        row = create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="school",
            display_name="School",
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        card = {
            "fields": ["district", "level"],
            "stats": False,
            "links": [{"label": "Website", "href": "{website}"}],
        }
        response = client.patch(
            f"/api/admin/entity-types/{row.id}",
            params=project_params(project),
            json={"summary_card": card},
        )
        assert response.status_code == 200
        assert response.json()["summary_card"] == card

        cleared = client.patch(
            f"/api/admin/entity-types/{row.id}",
            params=project_params(project),
            json={"clear_fields": ["summary_card"]},
        )
        assert cleared.status_code == 200
        assert cleared.json()["summary_card"] == {}

    def test_update_summary_card_rejects_oversized_payload(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        row = create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="school",
            display_name="School",
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.patch(
            f"/api/admin/entity-types/{row.id}",
            params=project_params(project),
            json={"summary_card": {"fields": ["x" * 17_000]}},
        )
        assert response.status_code == 422

    def test_create_invalid_stratum_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(
                project,
                name="person",
                display_name="Person",
                stratum="galaxy",
            ),
        )
        assert response.status_code == 422

    def test_create_unknown_parent_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(
                project,
                name="parish",
                display_name="Parish",
                parent_type="organization",
            ),
        )
        assert response.status_code == 422

    def test_patch_updates_stratum_and_parent(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        client.post(
            "/api/admin/entity-types",
            json=entity_type_body(project, name="place", display_name="Place"),
        )
        created = client.post(
            "/api/admin/entity-types",
            json=entity_type_body(project, name="city", display_name="City"),
        ).json()
        response = client.patch(
            f"/api/admin/entity-types/{created['id']}",
            params=project_params(project),
            json={"parent_type": "place"},
        )
        assert response.status_code == 200
        assert response.json()["parent_type"] == "place"

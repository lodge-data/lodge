"""Endpoint integration tests for the project-level relationship type library."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    CARDINALITY_MANY_TO_ONE,
    CARDINALITY_ONE_TO_ONE,
)
from backend.models.projects.projects import Project
from backend.modules.ontology import create_relationship_type
from backend.tests.integration.ontology.relationship_type_helpers import (
    bind_session,
    make_app,
    project_params,
    relationship_type_body,
    seed_entity_types,
)

pytestmark = pytest.mark.integration


class TestEndpoint:
    def test_create_201(self, db_session: Session, admin_user: User, project: Project) -> None:
        seed_entity_types(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            names=["person", "organization"],
        )
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/relationship-types",
            json=relationship_type_body(
                project,
                name="works_at",
                display_name="Works At",
                from_entity_type="person",
                to_entity_type="organization",
                cardinality=CARDINALITY_MANY_TO_ONE,
            ),
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["from_entity_type"] == "person"
        assert body["cardinality"] == CARDINALITY_MANY_TO_ONE
        assert body["inference_enabled"] is False
        assert body["inference_policy"]["candidate_limit"] is None
        assert body["inference_policy"]["endpoint_limit"] is None

    def test_create_with_inference_policy_201(
        self,
        db_session: Session,
        admin_user: User,
        project: Project,
    ) -> None:
        seed_entity_types(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            names=["person", "organization"],
        )
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/relationship-types",
            json=relationship_type_body(
                project,
                name="works_at",
                display_name="Works At",
                from_entity_type="person",
                to_entity_type="organization",
                cardinality=CARDINALITY_MANY_TO_ONE,
                inference_enabled=True,
                inference_policy={
                    "candidate_limit": 7,
                    "confidence_threshold": 0.75,
                    "auto_accept": True,
                    "auto_accept_threshold": 0.95,
                },
            ),
        )

        assert response.status_code == 201
        body = response.json()
        assert body["inference_enabled"] is True
        assert body["inference_policy"]["candidate_limit"] == 7
        assert body["inference_policy"]["auto_accept_threshold"] == 0.95

    def test_patch_large_inference_limits_200(
        self,
        db_session: Session,
        admin_user: User,
        project: Project,
    ) -> None:
        seed_entity_types(
            db_session, tenant_id=project.tenant_id, project_id=project.id, names=["a"]
        )
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        created = client.post(
            "/api/admin/relationship-types",
            json=relationship_type_body(
                project,
                name="rel",
                display_name="Rel",
                from_entity_type="a",
                to_entity_type="*",
                cardinality=CARDINALITY_ONE_TO_ONE,
            ),
        ).json()

        response = client.patch(
            f"/api/admin/relationship-types/{created['id']}",
            params=project_params(project),
            json={
                "inference_policy": {
                    "endpoint_limit": 25_000,
                    "candidate_limit": 10_000,
                }
            },
        )

        assert response.status_code == 200
        body = response.json()
        assert body["inference_policy"]["endpoint_limit"] == 25_000
        assert body["inference_policy"]["candidate_limit"] == 10_000

    def test_create_unknown_from_type_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        seed_entity_types(
            db_session, tenant_id=project.tenant_id, project_id=project.id, names=["organization"]
        )
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/relationship-types",
            json=relationship_type_body(
                project,
                name="works_at",
                display_name="Works At",
                from_entity_type="ghost",
                to_entity_type="organization",
                cardinality=CARDINALITY_MANY_TO_ONE,
            ),
        )
        assert response.status_code == 422
        assert "from_entity_type" in response.json()["detail"]

    def test_create_unknown_cardinality_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        seed_entity_types(
            db_session, tenant_id=project.tenant_id, project_id=project.id, names=["a"]
        )
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/relationship-types",
            json=relationship_type_body(
                project,
                name="rel",
                display_name="Rel",
                from_entity_type="a",
                to_entity_type="*",
                cardinality="bogus",
            ),
        )
        assert response.status_code == 422

    def test_create_duplicate_409(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        body = relationship_type_body(
            project,
            name="related_to",
            display_name="Related",
            from_entity_type="*",
            to_entity_type="*",
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
        first = client.post("/api/admin/relationship-types", json=body)
        assert first.status_code == 201
        second = client.post("/api/admin/relationship-types", json=body)
        assert second.status_code == 409

    def test_get_one_404_unknown(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.get(
            f"/api/admin/relationship-types/{uuid.uuid4()}",
            params=project_params(project),
        )
        assert response.status_code == 404

    def test_cross_tenant_get_returns_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        tenant_a = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=tenant_a, project_id=project.id, names=["a"])
        a_row = create_relationship_type(
            db_session,
            tenant_id=tenant_a,
            project_id=project.id,
            name="a_secret",
            display_name="A",
            from_entity_type="a",
            to_entity_type="*",
            cardinality=CARDINALITY_ONE_TO_ONE,
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.get(
            f"/api/admin/relationship-types/{a_row.id}",
            params=project_params(project),
        )
        assert response.status_code == 404

    def test_cross_tenant_patch_returns_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        tenant_a = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=tenant_a, project_id=project.id, names=["a"])
        a_row = create_relationship_type(
            db_session,
            tenant_id=tenant_a,
            project_id=project.id,
            name="a_secret",
            display_name="A",
            from_entity_type="a",
            to_entity_type="*",
            cardinality=CARDINALITY_ONE_TO_ONE,
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.patch(
            f"/api/admin/relationship-types/{a_row.id}",
            params=project_params(project),
            json={"display_name": "Hijacked"},
        )
        assert response.status_code == 404
        db_session.refresh(a_row)
        assert a_row.display_name == "A"

    def test_cross_tenant_delete_returns_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        tenant_a = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=tenant_a, project_id=project.id, names=["a"])
        a_row = create_relationship_type(
            db_session,
            tenant_id=tenant_a,
            project_id=project.id,
            name="a_secret",
            display_name="A",
            from_entity_type="a",
            to_entity_type="*",
            cardinality=CARDINALITY_ONE_TO_ONE,
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.delete(
            f"/api/admin/relationship-types/{a_row.id}",
            params=project_params(project),
        )
        assert response.status_code == 404

    def test_deprecate_undeprecate_endpoint(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        seed_entity_types(
            db_session, tenant_id=project.tenant_id, project_id=project.id, names=["a"]
        )
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        created = client.post(
            "/api/admin/relationship-types",
            json=relationship_type_body(
                project,
                name="rel",
                display_name="Rel",
                from_entity_type="a",
                to_entity_type="*",
                cardinality=CARDINALITY_ONE_TO_ONE,
            ),
        ).json()
        deprecated = client.post(
            f"/api/admin/relationship-types/{created['id']}/deprecate",
            params=project_params(project),
        )
        assert deprecated.status_code == 200
        assert deprecated.json()["deprecated_at"] is not None
        undeprecated = client.post(
            f"/api/admin/relationship-types/{created['id']}/undeprecate",
            params=project_params(project),
        )
        assert undeprecated.status_code == 200
        assert undeprecated.json()["deprecated_at"] is None

    def test_delete_204(self, db_session: Session, admin_user: User, project: Project) -> None:
        seed_entity_types(
            db_session, tenant_id=project.tenant_id, project_id=project.id, names=["a"]
        )
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        created = client.post(
            "/api/admin/relationship-types",
            json=relationship_type_body(
                project,
                name="rel",
                display_name="Rel",
                from_entity_type="a",
                to_entity_type="*",
                cardinality=CARDINALITY_ONE_TO_ONE,
            ),
        ).json()
        deleted = client.delete(
            f"/api/admin/relationship-types/{created['id']}",
            params=project_params(project),
        )
        assert deleted.status_code == 204
        assert (
            client.get(
                f"/api/admin/relationship-types/{created['id']}",
                params=project_params(project),
            ).status_code
            == 404
        )

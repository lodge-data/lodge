"""Endpoint integration tests for ontology-aware autocomplete."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology import KIND_ENTITY_TYPE, KIND_PROPERTY
from backend.tests.integration.ontology.ontology_autocomplete_test_helpers import (
    bind_session,
    create_type_definition,
    make_app,
)

pytestmark = pytest.mark.integration


class TestEndpoint:
    def test_entity_type_200(self, db_session: Session, admin_user: User, project: Project) -> None:
        create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/ontology/autocomplete",
            params={"kind": KIND_ENTITY_TYPE, "q": "", "project_id": str(project.id)},
        )
        assert res.status_code == 200
        body = res.json()
        assert any(s["name"] == "person" for s in body["suggestions"])

    def test_unknown_kind_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/ontology/autocomplete",
            params={"kind": "bogus", "project_id": str(project.id)},
        )
        assert res.status_code == 422

    def test_property_without_entity_type_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/ontology/autocomplete",
            params={"kind": KIND_PROPERTY, "project_id": str(project.id)},
        )
        assert res.status_code == 422

    def test_property_unknown_entity_type_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/ontology/autocomplete",
            params={"kind": KIND_PROPERTY, "entity_type": "ghost", "project_id": str(project.id)},
        )
        assert res.status_code == 404

    def test_property_404_detail_does_not_echo_name(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        # /security guardrail: the 404 detail must NOT echo the
        # caller-supplied entity_type back. Doing so confirms to
        # a probing caller exactly which name was queried,
        # helping a dictionary attack on type-name space.
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        probed = "very_specific_secret_name"
        res = client.get(
            "/api/admin/ontology/autocomplete",
            params={"kind": KIND_PROPERTY, "entity_type": probed, "project_id": str(project.id)},
        )
        assert res.status_code == 404
        assert probed not in res.json()["detail"]

    def test_property_known_entity_type_200(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person",
            properties=[{"name": "email", "type": "string", "temporal": False}],
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/ontology/autocomplete",
            params={
                "kind": KIND_PROPERTY,
                "entity_type": "person",
                "q": "e",
                "project_id": str(project.id),
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert [s["name"] for s in body["suggestions"]] == ["email"]

    def test_cross_tenant_property_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        # Type belongs to tenant_a; admin caller has no
        # X-Tenant-Id header -> contextvar=None - must 404.
        tenant_a = project.id
        create_type_definition(
            db_session,
            tenant_id=tenant_a,
            name="a_secret",
            display_name="X",
            properties=[{"name": "x", "type": "string", "temporal": False}],
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/ontology/autocomplete",
            params={
                "kind": KIND_PROPERTY,
                "entity_type": "a_secret",
                "project_id": str(project.id),
            },
        )
        assert res.status_code == 404

    def test_limit_query_param(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        for i in range(5):
            create_type_definition(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=f"t_{i}",
                display_name=f"T{i}",
            )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/ontology/autocomplete",
            params={"kind": KIND_ENTITY_TYPE, "limit": 2, "project_id": str(project.id)},
        )
        assert res.status_code == 200
        assert len(res.json()["suggestions"]) == 2

    def test_limit_below_one_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/ontology/autocomplete",
            params={"kind": KIND_ENTITY_TYPE, "limit": 0, "project_id": str(project.id)},
        )
        # Pydantic ge=1 catches it before the service runs.
        assert res.status_code == 422

    def test_limit_above_max_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/ontology/autocomplete",
            params={"kind": KIND_ENTITY_TYPE, "limit": 9999, "project_id": str(project.id)},
        )
        # Pydantic le=200 catches it.
        assert res.status_code == 422

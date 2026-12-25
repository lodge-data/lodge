"""Endpoint-layer tests for the project ontology extension
surface."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.api.projects.ontology import router as project_ontology_router
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology import create_type_definition

pytestmark = pytest.mark.integration


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(project_ontology_router, prefix="/api")
    from backend.api.auth import get_current_user

    def _stub_user() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=True,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_user
    return app


def _make_project(
    db_session: Session,
    *,
    owner_id: uuid.UUID,
    tenant_id: uuid.UUID | None = None,
) -> Project:
    p = Project(name="Test", description="", owner_id=owner_id, tenant_id=tenant_id)
    db_session.add(p)
    db_session.commit()
    db_session.refresh(p)
    return p


class TestEffectiveEndpoint:
    def test_returns_combined_view(self, db_session: Session, admin_user: User) -> None:
        tenant = uuid.uuid4()
        project = _make_project(db_session, owner_id=admin_user.id, tenant_id=tenant)
        person = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        view = client.get(f"/api/projects/{project.id}/ontology/effective")
        assert view.status_code == 200
        body = view.json()
        assert body["project_id"] == str(project.id)
        names = [r["name"] for r in body["entity_types"]]
        assert "person" in names
        person_row = next(r for r in body["entity_types"] if r["name"] == "person")
        assert person_row["source"] == "project"
        assert person_row["library_id"] == str(person.id)


class TestLibraryRefsRemoved:
    """A reader of a project uses its types directly, so nothing is attached."""

    def test_library_ref_routes_are_gone(self, db_session: Session, admin_user: User) -> None:
        project = _make_project(db_session, owner_id=admin_user.id, tenant_id=uuid.uuid4())
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        base = f"/api/projects/{project.id}/ontology/library-refs"
        type_id = uuid.uuid4()
        assert client.get(base).status_code == 404
        for kind in ("entity-types", "relationship-types"):
            assert client.post(f"{base}/{kind}/{type_id}").status_code == 404
            assert client.delete(f"{base}/{kind}/{type_id}").status_code == 404

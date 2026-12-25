from __future__ import annotations

import uuid

from fastapi import FastAPI
from sqlmodel import Session

from backend.api.admin_ontology.owl import router as owl_router
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology import (
    build_graph as _build_graph,
)
from backend.modules.ontology import (
    create_relationship_type as _create_relationship_type,
)
from backend.modules.ontology import (
    create_type_definition as _create_type_definition,
)
from backend.modules.ontology import (
    list_relationship_types as _list_relationship_types,
)
from backend.modules.ontology import (
    list_type_definitions as _list_type_definitions,
)
from backend.modules.ontology import (
    parse_graph as _parse_graph,
)


def other_project(db_session: Session, project: Project) -> Project:
    row = Project(id=uuid.uuid4(), name="Other Project", owner_id=project.owner_id)
    db_session.add(row)
    db_session.flush()
    return row


def create_type_definition(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _create_type_definition(
        session,
        tenant_id=tenant_id,
        project_id=project_id or tenant_id,
        **kwargs,
    )


def create_relationship_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _create_relationship_type(
        session,
        tenant_id=tenant_id,
        project_id=project_id or tenant_id,
        **kwargs,
    )


def build_graph(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _build_graph(
        session,
        tenant_id=tenant_id,
        project_id=project_id or tenant_id,
        **kwargs,
    )


def parse_graph(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _parse_graph(
        session,
        tenant_id=tenant_id,
        project_id=project_id or tenant_id,
        **kwargs,
    )


def list_type_definitions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _list_type_definitions(
        session,
        tenant_id=tenant_id,
        project_id=project_id or tenant_id,
        **kwargs,
    )


def list_relationship_types(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _list_relationship_types(
        session,
        tenant_id=tenant_id,
        project_id=project_id or tenant_id,
        **kwargs,
    )


def bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(owl_router, prefix="/api")
    from backend.api.auth import get_current_user, require_admin

    def _stub_admin() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=True,
            principal_kind="user",
        )

    app.dependency_overrides[require_admin] = _stub_admin

    # Project-role gated now, so the same stub covers the

    # authenticated-user dependency these routes actually use.

    app.dependency_overrides[get_current_user] = _stub_admin
    return app


def seed_basic_library(
    db_session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
) -> None:
    create_type_definition(
        db_session,
        tenant_id=tenant_id,
        project_id=project_id,
        name="person",
        display_name="Person",
        description="A natural person.",
        properties=[
            {"name": "email", "type": "string", "required": True, "temporal": False},
            {"name": "year_of_birth", "type": "number", "temporal": False},
        ],
    )
    create_type_definition(
        db_session,
        tenant_id=tenant_id,
        project_id=project_id,
        name="organization",
        display_name="Organization",
        description="A company or institution.",
        properties=[
            {"name": "domain", "type": "url", "temporal": False},
        ],
    )
    db_session.commit()
    create_relationship_type(
        db_session,
        tenant_id=tenant_id,
        project_id=project_id,
        name="employed_by",
        display_name="Employed By",
        description="Person works for organization.",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
    )
    db_session.commit()

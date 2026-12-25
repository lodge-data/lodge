from __future__ import annotations

import uuid

from fastapi import FastAPI
from sqlmodel import Session

from backend.api.admin.ontology.relationship_types import router as relationship_types_router
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology import create_type_definition


def bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(relationship_types_router, prefix="/api")
    # Relationship-type routes gate on project role now, not the
    # system-admin flag, so the stub stands in for get_current_user.
    from backend.api.auth import get_current_user

    def _stub_admin() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=True,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_admin
    return app


def seed_entity_types(
    db_session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    names: list[str],
) -> None:
    for name in names:
        create_type_definition(
            db_session,
            tenant_id=tenant_id,
            project_id=project_id,
            name=name,
            display_name=name.title(),
        )
    db_session.commit()


def relationship_type_body(project: Project, **fields: object) -> dict[str, object]:
    return {"project_id": str(project.id), **fields}


def project_params(project: Project, **fields: object) -> dict[str, object]:
    return {"project_id": str(project.id), **fields}

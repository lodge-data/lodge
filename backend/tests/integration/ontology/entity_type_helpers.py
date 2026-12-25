from __future__ import annotations

from fastapi import FastAPI
from sqlmodel import Session

from backend.api.admin_entity.types import router as entity_types_router
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.projects.projects import Project


def bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(entity_types_router, prefix="/api")
    # The entity-type routes gate on project role now, not the system-admin
    # flag, so the stub has to stand in for get_current_user. is_admin stays
    # true here because effective_role resolves a system admin to project
    # admin, which is what these tests have always assumed.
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


def entity_type_body(project: Project, **fields: object) -> dict[str, object]:
    return {"project_id": str(project.id), **fields}


def project_params(project: Project, **fields: object) -> dict[str, object]:
    return {"project_id": str(project.id), **fields}

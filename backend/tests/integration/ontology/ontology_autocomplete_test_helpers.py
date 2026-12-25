"""Shared helpers for ontology autocomplete integration tests."""

from __future__ import annotations

import uuid

from fastapi import FastAPI
from sqlmodel import Session

from backend.api.admin_ontology.autocomplete import router as autocomplete_router
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.modules.ontology import create_relationship_type as _create_relationship_type
from backend.modules.ontology import create_type_definition as _create_type_definition
from backend.modules.ontology import suggest as _suggest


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


def suggest(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _suggest(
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
    app.include_router(autocomplete_router, prefix="/api")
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

    # authenticated-user dependency this route actually uses.

    app.dependency_overrides[get_current_user] = _stub_admin
    return app

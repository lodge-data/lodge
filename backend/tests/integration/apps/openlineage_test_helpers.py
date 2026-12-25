"""Helpers for OpenLineage integration tests."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import FastAPI
from sqlmodel import Session

from backend.api.admin.integrations.openlineage import router as openlineage_router
from backend.api.deps import set_session_factory
from backend.config import Settings
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project


class FakePoster:
    def __init__(
        self,
        *,
        status_code: Optional[int] = 200,
        error: Optional[str] = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self._status = status_code
        self._error = error

    def post(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[Optional[int], Optional[str]]:
        self.calls.append(
            {
                "url": url,
                "json_body": json_body,
                "headers": dict(headers),
                "timeout": timeout,
            }
        )
        return (self._status, self._error)


def bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(openlineage_router, prefix="/api")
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


def settings_for_test(
    *,
    enabled: bool = True,
    endpoint: str = "https://lineage.test",
    namespace: str = "lodge.test",
    producer: str = "https://github.com/lodge-data/lodge",
    api_key: str = "",
) -> Settings:
    return Settings(
        openlineage_enabled=enabled,
        openlineage_endpoint=endpoint,
        openlineage_namespace=namespace,
        openlineage_producer=producer,
        openlineage_api_key=api_key,
    )


def seed_entity(
    db_session: Session,
    admin_user: User,
    *,
    tenant_id: uuid.UUID | None = None,
) -> Entity:
    project = Project(
        id=uuid.uuid4(),
        name="P",
        description="",
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.flush()
    entity = Entity(
        project_id=project.id,
        tenant_id=tenant_id,
        entity_type="person",
        canonical_name="Alice",
    )
    db_session.add(entity)
    db_session.commit()
    return entity

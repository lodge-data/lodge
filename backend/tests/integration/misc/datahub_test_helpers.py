"""Helpers for DataHub integration tests."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import FastAPI
from sqlmodel import Session

from backend.api.admin.integrations.datahub import router as admin_datahub_router
from backend.api.deps import set_session_factory
from backend.config import Settings
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset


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
    app.include_router(admin_datahub_router, prefix="/api")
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


def seed_project(db_session: Session, owner: User) -> Project:
    project = Project(
        id=uuid.uuid4(),
        name="P",
        description="",
        owner_id=owner.id,
    )
    db_session.add(project)
    db_session.commit()
    return project


def seed_publication(
    db_session: Session,
    *,
    owner: User,
    project: Project,
    label: str = "Test Publication",
    citation_metadata: dict | None = None,
) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=uuid.uuid4(),
        source_name_at_publish="src",
        published_by=owner.id,
        visibility="org",
        label=label,
        description="Some description",
        payload={},
        citation_metadata=citation_metadata,
    )
    db_session.add(pub)
    db_session.commit()
    return pub


def settings(
    *,
    enabled: bool = True,
    gms_url: str = "https://datahub.test",
    token: str = "",
    env: str = "PROD",
    platform: str = "lodge",
) -> Settings:
    return Settings(
        datahub_enabled=enabled,
        datahub_gms_url=gms_url,
        datahub_token=token,
        datahub_env=env,
        datahub_platform_name=platform,
    )

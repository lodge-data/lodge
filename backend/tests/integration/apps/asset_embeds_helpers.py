"""Integration tests for read-only embed tokens."""

# ruff: noqa: F401

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.api.embeds import (
    admin_router as embeds_admin_router,
)
from backend.api.embeds import (
    public_router as embeds_public_router,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import _current_tenant_id
from backend.models.access.users import User
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.embeds import (
    EMBEDDABLE_KINDS,
    EmbedRedeemError,
    InvalidEmbedTokenError,
    issue_embed_token,
    redeem_embed_token,
    revoke_embed_token,
    verify_embed_token,
)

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
    app.include_router(embeds_admin_router, prefix="/api")
    app.include_router(embeds_public_router, prefix="/api")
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


def _seed_publication(
    db_session: Session,
    project: Project,
    *,
    label: str = "Embed test pub",
) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=None,
        source_name_at_publish="Embed test workspace",
        published_by=project.owner_id,
        visibility="org",
        label=label,
    )
    db_session.add(pub)
    db_session.commit()
    db_session.refresh(pub)
    return pub


__all__ = [name for name in globals() if not name.startswith("__")]

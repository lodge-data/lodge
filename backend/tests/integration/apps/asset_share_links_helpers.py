"""Integration tests for share links."""

# ruff: noqa: F401

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.api.share_links import (
    admin_router as share_links_admin_router,
)
from backend.api.share_links import (
    public_router as share_links_public_router,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import _current_tenant_id
from backend.models.access.users import User
from backend.models.assets.share_links import AssetShareLink
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.share_links import (
    SHAREABLE_KINDS,
    InvalidShareLinkError,
    ShareRedeemError,
    ShareWrongPasswordError,
    issue_share_link,
    redeem_share_link,
    revoke_share_link,
    verify_share_link,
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
    app.include_router(share_links_admin_router, prefix="/api")
    app.include_router(share_links_public_router, prefix="/api")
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


def _seed_publication(db_session: Session, project: Project) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=None,
        source_name_at_publish="Share test workspace",
        published_by=project.owner_id,
        visibility="org",
        label="Share test pub",
    )
    db_session.add(pub)
    db_session.commit()
    db_session.refresh(pub)
    return pub


def _seed_document(db_session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="share-target-doc",
        source_path="/share/test/doc",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


__all__ = [name for name in globals() if not name.startswith("__")]

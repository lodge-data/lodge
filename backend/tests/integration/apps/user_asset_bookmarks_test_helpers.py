"""Shared helpers for user asset bookmark integration tests."""

from __future__ import annotations

import uuid

from fastapi import FastAPI
from sqlmodel import Session

from backend.api.bookmarks import asset_router as bookmarks_asset_router
from backend.api.bookmarks import user_router as bookmarks_user_router
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset


def bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(bookmarks_user_router, prefix="/api")
    app.include_router(bookmarks_asset_router, prefix="/api")
    from backend.api.auth import get_current_user

    def _stub_user() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=authed_user.is_admin,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_user
    return app


def seed_publication(db_session: Session, project: Project) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=None,
        source_name_at_publish="Bookmark test workspace",
        published_by=project.owner_id,
        visibility="org",
        label="Bookmark test pub",
    )
    db_session.add(pub)
    db_session.commit()
    db_session.refresh(pub)
    return pub


def seed_document(db_session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="bookmark-target-doc",
        source_path="/bookmark/test/doc",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc

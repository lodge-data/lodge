from __future__ import annotations

import uuid

from fastapi import FastAPI
from sqlmodel import Session

from backend.api.asset_comments import (
    asset_router as asset_comments_asset_router,
)
from backend.api.asset_comments import (
    comment_router as asset_comments_comment_router,
)
from backend.api.deps import set_session_factory
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.tests.support.acting_person import sign_in


def bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(asset_comments_asset_router, prefix="/api")
    app.include_router(asset_comments_comment_router, prefix="/api")
    sign_in(app, authed_user)
    return app


def seed_publication(db_session: Session, project: Project) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=None,
        source_name_at_publish="Comment test workspace",
        published_by=project.owner_id,
        visibility="org",
        label="Comment test pub",
    )
    db_session.add(pub)
    db_session.commit()
    db_session.refresh(pub)
    return pub


def seed_document(db_session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="comment-target-doc",
        source_path="/comment/test/doc",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------

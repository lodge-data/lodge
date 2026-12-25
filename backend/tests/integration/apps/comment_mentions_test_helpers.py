"""Shared helpers for comment mention integration tests."""

from __future__ import annotations

import uuid

from fastapi import FastAPI
from sqlmodel import Session, select

from backend.api.asset_comments import asset_router as asset_comments_asset_router
from backend.api.asset_comments import comment_router as asset_comments_comment_router
from backend.api.deps import set_session_factory
from backend.core.auth.local import hash_password
from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.acting_person import sign_in


def make_user(session: Session, email: str, *, project: Project, is_admin: bool = False) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@", 1)[0],
        hashed_password=hash_password("password"),
        is_active=True,
        is_admin=is_admin,
        tenant_id=project.tenant_id,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def add_member(session: Session, *, project: Project, user: User, role: str = "viewer") -> None:
    session.add(
        ProjectMember(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=user.id,
            role_id=role_id_for_key(session, key=role, tenant_id=None),
            added_by=project.owner_id,
        )
    )
    session.commit()


def seed_document(session: Session, project: Project) -> Document:
    owner = session.get(User, project.owner_id)
    assert owner is not None
    owner.tenant_id = project.tenant_id
    doc = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="mention-target-doc",
        source_path="/mention/test/doc",
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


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


def count_notifications(session: Session, *, user_id: uuid.UUID, verb: str) -> int:
    stmt = (
        select(Notification)
        .join(DomainEvent, DomainEvent.id == Notification.event_id)
        .where(
            Notification.user_id == user_id,
            DomainEvent.verb == verb,
        )
    )
    return len(list(session.scalars(stmt)))

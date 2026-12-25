from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.permissions.role_lookup import role_id_for_key


def seed_publication(db_session: Session, project: Project) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=None,
        source_name_at_publish="Policy test pub",
        published_by=project.owner_id,
        visibility="org",
        label="Policy enforcement test",
    )
    db_session.add(pub)
    db_session.commit()
    db_session.refresh(pub)
    return pub


def seed_document(db_session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="policy-target",
        source_path="/policy/test/doc",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


def flag_ferpa(db_session: Session, project: Project) -> None:
    project.ferpa_protected = True
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)


def flag_itar(db_session: Session, project: Project) -> None:
    project.export_controls = {
        "classification": "ITAR",
        "justification": "test-fixture",
        "declared_at": datetime.now(timezone.utc).isoformat(),
    }
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)


def flag_ear(db_session: Session, project: Project) -> None:
    project.export_controls = {
        "classification": "EAR",
        "justification": "test-fixture",
    }
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)


def add_project_member(db_session: Session, project: Project, user: User) -> None:
    member = ProjectMember(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=user.id,
        role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
    )
    db_session.add(member)
    db_session.commit()


def client_for(client: TestClient, user: User) -> TestClient:
    pair = tokens.issue_token_pair(user)
    client.headers.update({"Authorization": f"Bearer {pair.access_token}"})
    return client


def auth_user_for(user: User, *, is_admin: bool = False) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.email,
        is_admin=is_admin,
        principal_kind="user",
    )

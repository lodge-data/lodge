"""Shared fixtures for asset lineage API tests."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.support.owner_privileges import schema_owner


def seed_project(session: Session, owner: User, name: str) -> Project:
    project = Project(
        id=uuid.uuid4(),
        tenant_id=DEFAULT_TEST_TENANT_ID,
        name=name,
        description="x",
        owner_id=owner.id,
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


def seed_document(session: Session, project: Project, title: str) -> Document:
    document = Document(
        project_id=project.id,
        title=title,
        source_path=f"/seed/{title}",
        chunk_count=0,
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


def seed_historical_edge(session: Session, *, tenant_id: uuid.UUID, **values) -> AssetEdge:
    """Seed retained legacy evidence that the current write API rejects.

    Read authorization must still hold for old cross-project or dangling edges.
    This fixture deliberately avoids weakening record_edge's endpoint guards.
    """
    edge = AssetEdge(tenant_id=tenant_id, **values)
    with schema_owner(session):
        session.add(edge)
        session.flush()
    return edge

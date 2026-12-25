"""Shared helpers for OAI-PMH integration tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.api.oai_pmh import router as oai_pmh_router
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.interop.oai_pmh import OAI_DC_NAMESPACE, OAI_NAMESPACE

# OAI-PMH XML uses two namespaces; map prefixes for ElementTree
# XPath. ``dc`` is the Dublin Core element namespace.
OAI_XML_NS = {
    "oai": OAI_NAMESPACE,
    "oai_dc": OAI_DC_NAMESPACE,
    "dc": "http://purl.org/dc/elements/1.1/",
}


def bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def make_app() -> FastAPI:
    app = FastAPI()
    app.include_router(oai_pmh_router, prefix="/api")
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
    description: str | None = "Some description.",
    citation_metadata: dict | None = None,
    visibility: str = "org",
    archived: bool = False,
    created_at: datetime | None = None,
) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=uuid.uuid4(),
        source_name_at_publish="src",
        published_by=owner.id,
        visibility=visibility,
        label=label,
        description=description,
        payload={},
        citation_metadata=citation_metadata,
        archived_at=(created_at or datetime.now(timezone.utc)) if archived else None,
    )
    if created_at is not None:
        pub.created_at = created_at
    db_session.add(pub)
    db_session.commit()
    return pub


def parse_xml(xml: str) -> ET.Element:
    return ET.fromstring(xml)


def make_client(db_session: Session) -> TestClient:
    bind_session(db_session)
    return TestClient(make_app())

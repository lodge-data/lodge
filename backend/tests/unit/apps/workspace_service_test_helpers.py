"""Shared helpers for workspace service unit tests."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform


def _make_user(session: Session) -> User:
    user = User(email=f"user-{uuid.uuid4()}@example.com", display_name="Tester")
    session.add(user)
    session.flush()
    return user


def _make_project(session: Session, owner_id: uuid.UUID) -> Project:
    project = Project(name=f"project-{uuid.uuid4().hex[:8]}", owner_id=owner_id)
    session.add(project)
    session.flush()
    return project


def _seed_heterogeneous_project(session: Session) -> tuple[Project, list[uuid.UUID]]:
    user = _make_user(session)
    project = _make_project(session, user.id)

    entity = Entity(
        project_id=project.id,
        entity_type="person",
        canonical_name="Alice",
        mention_count=7,
    )
    document = Document(
        project_id=project.id,
        title="interview-01.txt",
        source_path="/seed/interview-01.txt",
        chunk_count=3,
    )
    datatable = DataTable(
        project_id=project.id,
        display_name="survey_results",
        pg_table_name=f"data_{project.id.hex[:8]}_survey_results",
        row_count=120,
    )
    transform = Transform(
        project_id=project.id,
        display_name="pilot_analysis",
        kind="sql",
        source_code="select * from survey_results",
        inputs=[],
        created_by=user.id,
    )
    session.add_all([entity, document, datatable, transform])
    session.flush()

    ids = [entity.id, document.id, datatable.id, transform.id]
    return project, ids

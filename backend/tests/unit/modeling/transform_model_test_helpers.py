"""Shared helpers for transform model unit tests."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.transforms import Transform


def seed_transform(
    session: Session,
    project: Project,
    *,
    display_name: str = "Probe",
    kind: str = "sql",
    source_code: str = "SELECT 1",
    inputs: list[dict] | None = None,
    created_by: uuid.UUID | None = None,
) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=display_name,
        kind=kind,
        source_code=source_code,
        inputs=inputs or [],
        created_by=created_by,
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform

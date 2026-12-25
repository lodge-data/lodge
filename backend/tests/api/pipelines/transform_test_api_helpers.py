"""Shared fixtures for transform test API integration tests."""

from __future__ import annotations

import textwrap
import uuid

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.transforms import Transform

PYTHON_IDENTITY = textwrap.dedent(
    """
    def transform(inputs):
        return inputs["src"]
    """
).strip()


PYTHON_FILTER_EVENS = textwrap.dedent(
    """
    def transform(inputs):
        df = inputs["src"]
        return df[df["id"] % 2 == 0]
    """
).strip()


def seed_transform(
    db_session: Session,
    project: Project,
    *,
    kind: str = "python",
    source_code: str = PYTHON_IDENTITY,
    inputs: list[dict] | None = None,
) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=f"t-{uuid.uuid4().hex[:6]}",
        kind=kind,
        source_code=source_code,
        inputs=inputs if inputs is not None else [{"name": "src"}],
    )
    db_session.add(transform)
    db_session.commit()
    db_session.refresh(transform)
    return transform

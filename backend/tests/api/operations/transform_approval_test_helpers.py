"""Shared helpers for transform approval API tests."""

from __future__ import annotations

import uuid

from sqlmodel import Session, select

from backend.models.assets.versions import AssetVersion
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind
from backend.modules.versions import snapshot_transform


def seed_transform(
    db_session: Session,
    project: Project,
    *,
    display_name: str | None = None,
) -> Transform:
    """Seed a transform on the project and snapshot v1 so a
    version_id is available to propose against."""
    t = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=display_name or f"t-{uuid.uuid4().hex[:6]}",
        kind="sql",
        source_code="SELECT 1",
    )
    db_session.add(t)
    db_session.flush()
    snapshot_transform(db_session, t.id, label="created")
    db_session.commit()
    db_session.refresh(t)
    return t


def v1_id(db_session: Session, transform: Transform) -> uuid.UUID:
    """Resolve transform's v1 AssetVersion id."""
    row = db_session.scalars(
        select(AssetVersion).where(
            AssetVersion.asset_kind == AssetKind.TRANSFORM.value,
            AssetVersion.asset_id == transform.id,
            AssetVersion.version_number == 1,
        )
    ).one()
    return row.id

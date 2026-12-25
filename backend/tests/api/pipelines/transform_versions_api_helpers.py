"""Shared helpers for transform version API tests."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.assets.versions import AssetVersion
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind


def seed_transform_via_api(
    admin_client: TestClient,
    project: Project,
    *,
    display_name: str = "vt_seed",
    source_code: str = "SELECT 1",
    schedule_cron: str | None = None,
) -> dict:
    body = {
        "project_id": str(project.id),
        "display_name": display_name,
        "kind": "sql",
        "source_code": source_code,
    }
    if schedule_cron is not None:
        body["schedule_cron"] = schedule_cron
    res = admin_client.post("/api/transforms", json=body)
    assert res.status_code == 201, res.text
    return res.json()


def versions_for(session: Session, transform_id: uuid.UUID) -> list[AssetVersion]:
    return list(
        session.scalars(
            select(AssetVersion)
            .where(col(AssetVersion.asset_kind) == AssetKind.TRANSFORM.value)
            .where(col(AssetVersion.asset_id) == transform_id)
            .order_by(col(AssetVersion.version_number))
        )
    )

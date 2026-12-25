"""Admin API coverage for ontology projection policies."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _datatable(session: Session, project: Project) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Accounts",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "account_id", "type": "TEXT"}],
        row_count=1,
        source_filename="accounts.csv",
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def test_projection_policy_api_requires_admin(user_client: TestClient) -> None:
    response = user_client.get("/api/admin/ontology/projection-policies")

    assert response.status_code == 403


def test_admin_creates_updates_and_resolves_projection_policy(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(db_session, project)

    create = admin_client.post(
        "/api/admin/ontology/projection-policies",
        json={
            "project_id": str(project.id),
            "source_asset_kind": "datatable",
            "source_asset_id": str(table.id),
            "target_asset_key": "tabular_ontology",
            "mode": "pipeline_deferred",
            "checkpoint_asset_keys": ["tabular_ontology", "tabular_ontology"],
            "stage_order": ["not-a-stage"],
        },
    )

    assert create.status_code == 201, create.text
    created = create.json()
    assert created["mode"] == "terminal_only"
    assert created["checkpoint_asset_keys"] == ["tabular_ontology"]
    assert created["stage_order"] == list(DEFAULT_PROJECTION_STAGE_ORDER)

    effective = admin_client.get(
        "/api/admin/ontology/projection-policies/effective",
        params={
            "project_id": str(project.id),
            "source_asset_kind": "datatable",
            "source_asset_id": str(table.id),
            "target_asset_key": "tabular_ontology",
        },
    )
    assert effective.status_code == 200, effective.text
    body = effective.json()
    assert body["row_id"] == created["id"]
    assert body["mode"] == "terminal_only"
    assert body["dispatches_on_event"] is False

    update = admin_client.patch(
        f"/api/admin/ontology/projection-policies/{created['id']}",
        json={"mode": "immediate", "enabled": False},
    )
    assert update.status_code == 200, update.text
    assert update.json()["mode"] == "immediate"
    assert update.json()["enabled"] is False

    effective_after_update = admin_client.get(
        "/api/admin/ontology/projection-policies/effective",
        params={
            "source_asset_kind": "datatable",
            "source_asset_id": str(table.id),
        },
    )
    assert effective_after_update.status_code == 200, effective_after_update.text
    assert effective_after_update.json()["mode"] == "disabled"

    audits = list(
        db_session.scalars(
            select(AuditLog)
            .where(col(AuditLog.target_id) == created["id"])
            .order_by(col(AuditLog.created_at).asc())
        ).all()
    )
    assert [row.event_type for row in audits] == [
        "admin.ontology_projection_policy.create",
        "admin.ontology_projection_policy.update",
    ]


def test_duplicate_projection_policy_scope_conflicts(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(db_session, project)
    payload = {
        "project_id": str(project.id),
        "source_asset_kind": "datatable",
        "source_asset_id": str(table.id),
        "target_asset_key": "tabular_ontology",
        "mode": "manual",
    }

    first = admin_client.post("/api/admin/ontology/projection-policies", json=payload)
    second = admin_client.post("/api/admin/ontology/projection-policies", json=payload)

    assert first.status_code == 201, first.text
    assert second.status_code == 409, second.text

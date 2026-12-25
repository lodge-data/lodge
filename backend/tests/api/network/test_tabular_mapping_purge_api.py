"""API contract for mapping purge preview, confirmation, and cancellation."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.tabular_ontology import purge as purge_api
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.tabular_ontology_purge import (
    TabularOntologyMappingPurgeRun,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _retired_mapping(
    session: Session, project: Project
) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Old roster",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "name", "type": "TEXT"}],
    )
    session.add(table)
    session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="retired",
        name="Old normalized roster",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "person"},
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return table, mapping


def test_retired_mapping_is_listed_and_preview_is_dispatched(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _table, mapping = _retired_mapping(db_session, project)
    dispatched: list[str] = []
    monkeypatch.setattr(purge_api, "enqueue_tabular_mapping_purge_run", dispatched.append)

    listed = admin_client.get(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        params={"include_archived": "true"},
    )
    preview = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/purge-runs",
        json={"dry_run": True},
    )

    assert listed.status_code == 200
    assert any(row["id"] == str(mapping.id) for row in listed.json())
    assert preview.status_code == 200, preview.text
    assert preview.json()["dry_run"] is True
    assert preview.json()["status"] == "queued"
    assert dispatched == [preview.json()["id"]]
    refreshed = admin_client.get(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        params={"include_archived": "true"},
    )
    mapping_payload = next(row for row in refreshed.json() if row["id"] == str(mapping.id))
    assert mapping_payload["latest_purge_run"]["id"] == preview.json()["id"]


def test_destructive_purge_requires_exact_mapping_name_and_can_cancel(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _table, mapping = _retired_mapping(db_session, project)
    monkeypatch.setattr(
        purge_api,
        "enqueue_tabular_mapping_purge_run",
        lambda _run_id: None,
    )

    refused = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/purge-runs",
        json={"dry_run": False, "confirm_mapping_name": "wrong"},
    )
    missing_preview = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/purge-runs",
        json={"dry_run": False, "confirm_mapping_name": mapping.name},
    )
    preview = TabularOntologyMappingPurgeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        datatable_id=mapping.datatable_id,
        mapping_name=mapping.name,
        dry_run=True,
        status="completed",
        stage="completed",
        completed_at=utcnow(),
    )
    db_session.add(preview)
    db_session.commit()
    unknown_preview = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/purge-runs",
        json={
            "dry_run": False,
            "confirm_mapping_name": mapping.name,
            "preview_run_id": str(uuid.uuid4()),
        },
    )
    accepted = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/purge-runs",
        json={
            "dry_run": False,
            "confirm_mapping_name": mapping.name,
            "preview_run_id": str(preview.id),
        },
    )
    run_id = accepted.json()["id"]
    cancelled = admin_client.post(f"/api/ontology/tabular/mapping-purge-runs/{run_id}/cancel")

    assert refused.status_code == 409
    assert mapping.name in refused.json()["detail"]
    assert missing_preview.status_code == 409
    assert "completed purge preview" in missing_preview.json()["detail"]
    assert unknown_preview.status_code == 409
    assert "completed purge preview" in unknown_preview.json()["detail"]
    assert accepted.status_code == 200
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    stored = db_session.get(TabularOntologyMappingPurgeRun, uuid.UUID(run_id))
    assert stored is not None
    assert stored.preview_run_id == preview.id
    assert stored.cancel_requested_at is not None
    assert stored.cancel_requested_by is not None

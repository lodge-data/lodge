"""API contract for retiring a tabular ontology mapping."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.api.tabular_ontology import purge as purge_api
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _active_mapping(session: Session, project: Project) -> TabularOntologyMapping:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Roster",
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
        status="active",
        name="Roster people",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "person"},
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _retired_events(session: Session, mapping: TabularOntologyMapping) -> list[DomainEvent]:
    rows = session.scalars(
        select(DomainEvent).where(col(DomainEvent.verb) == "ontology.tabular.mapping.retired")
    ).all()
    return [row for row in rows if (row.payload or {}).get("mapping_id") == str(mapping.id)]


def test_retire_requires_exact_name_then_is_idempotent_and_unlocks_purge_preview(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mapping = _active_mapping(db_session, project)
    dispatched: list[str] = []
    monkeypatch.setattr(purge_api, "enqueue_tabular_mapping_purge_run", dispatched.append)
    url = f"/api/ontology/tabular/mappings/{mapping.id}/retire"

    blocked_preview = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/purge-runs", json={"dry_run": True}
    )
    wrong = admin_client.post(url, json={"confirm_mapping_name": "roster people"})
    db_session.expire_all()
    still_active = db_session.get(TabularOntologyMapping, mapping.id)

    assert blocked_preview.status_code == 409
    assert wrong.status_code == 409
    assert wrong.json()["detail"] == 'Type the exact mapping name to retire it: "Roster people"'
    assert still_active is not None and still_active.status == "active"

    retired = admin_client.post(url, json={"confirm_mapping_name": mapping.name})
    again = admin_client.post(url, json={"confirm_mapping_name": mapping.name})

    assert retired.status_code == 200, retired.text
    assert retired.json()["id"] == str(mapping.id)
    assert retired.json()["status"] == "retired"
    assert again.status_code == 200, again.text
    assert again.json()["status"] == "retired"
    db_session.expire_all()
    stored = db_session.get(TabularOntologyMapping, mapping.id)
    assert stored is not None and stored.status == "retired"
    events = _retired_events(db_session, mapping)
    assert len(events) == 1
    assert events[0].project_id == project.id
    assert events[0].actor_id is not None

    preview = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/purge-runs", json={"dry_run": True}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["status"] == "queued"
    assert dispatched == [preview.json()["id"]]


def test_retire_requires_ontology_management_authority(
    user_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    mapping = _active_mapping(db_session, project)

    denied = user_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/retire",
        json={"confirm_mapping_name": mapping.name},
    )

    assert denied.status_code == 403
    db_session.expire_all()
    stored = db_session.get(TabularOntologyMapping, mapping.id)
    assert stored is not None and stored.status == "active"
    assert _retired_events(db_session, mapping) == []


def test_retire_unknown_mapping_is_not_found(admin_client: TestClient) -> None:
    missing = admin_client.post(
        f"/api/ontology/tabular/mappings/{uuid.uuid4()}/retire",
        json={"confirm_mapping_name": "x"},
    )

    assert missing.status_code == 404

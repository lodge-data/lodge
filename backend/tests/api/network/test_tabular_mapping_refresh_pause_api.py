"""POST /ontology/tabular/mappings/{id}/pause and /resume."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.tabular_mapping.retirement import retire_tabular_mapping
from backend.tests.api.network.test_tabular_mapping_retire_api import _active_mapping

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _stored(session: Session, mapping_id: uuid.UUID) -> TabularOntologyMapping:
    session.expire_all()
    row = session.get(TabularOntologyMapping, mapping_id)
    assert row is not None
    return row


def test_pause_then_resume_round_trips_and_cancels_waiting_automatic_work(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    mapping = _active_mapping(db_session, project)
    waiting = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=db_session.get(DataTable, mapping.datatable_id),
        tenant_id=project.tenant_id,
        actor_id=None,
        trigger_kind="scheduled",
    )
    db_session.commit()

    paused = admin_client.post(f"/api/ontology/tabular/mappings/{mapping.id}/pause")
    again = admin_client.post(f"/api/ontology/tabular/mappings/{mapping.id}/pause")

    assert paused.status_code == 200, paused.text
    body = paused.json()
    assert body["id"] == str(mapping.id)
    assert body["status"] == "active"
    assert body["automatic_refresh_paused_at"] is not None
    assert body["automatic_refresh_paused_by"] is not None
    assert again.status_code == 200, again.text
    assert again.json()["automatic_refresh_paused_at"] == body["automatic_refresh_paused_at"]
    stored = _stored(db_session, mapping.id)
    assert stored.automatic_refresh_paused_at is not None
    assert stored.status == "active"
    run = db_session.get(TabularOntologyMaterializationRun, waiting.id)
    assert run is not None and run.status == "cancelled"

    resumed = admin_client.post(f"/api/ontology/tabular/mappings/{mapping.id}/resume")

    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["automatic_refresh_paused_at"] is None
    assert resumed.json()["automatic_refresh_paused_by"] is None
    assert _stored(db_session, mapping.id).automatic_refresh_paused_at is None


def test_pausing_a_retired_mapping_is_a_conflict(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    mapping = _active_mapping(db_session, project)
    retire_tabular_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        confirm_mapping_name=mapping.name,
    )
    db_session.commit()

    refused = admin_client.post(f"/api/ontology/tabular/mappings/{mapping.id}/pause")

    assert refused.status_code == 409
    assert "retired" in refused.json()["detail"]
    assert _stored(db_session, mapping.id).automatic_refresh_paused_at is None


@pytest.mark.parametrize("action", ["pause", "resume"])
def test_pause_and_resume_require_ontology_management_authority(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    action: str,
) -> None:
    mapping = _active_mapping(db_session, project)

    denied = user_client.post(f"/api/ontology/tabular/mappings/{mapping.id}/{action}")

    assert denied.status_code == 403
    assert _stored(db_session, mapping.id).automatic_refresh_paused_at is None


@pytest.mark.parametrize("action", ["pause", "resume"])
def test_pause_and_resume_of_an_unknown_mapping_is_not_found(
    admin_client: TestClient, action: str
) -> None:
    missing = admin_client.post(f"/api/ontology/tabular/mappings/{uuid.uuid4()}/{action}")

    assert missing.status_code == 404

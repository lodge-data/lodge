"""Closeout receipts agree before the worker publishes final run counters."""

import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from backend.models.assets.edges import EmitterEnvelope
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.materialization.completion_events import (
    _record_materialization_outputs,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import _datatable, _mapping


@pytest.mark.parametrize("old_count,failure_count", [(0, 0), (7, 2)])
def test_closeout_receipts_use_final_counts_before_run_terminalization(
    db_session: Session, project: Project, old_count: int, failure_count: int
) -> None:
    table = _datatable(db_session, project, name="Closeout counts", columns=[], row_count=20)
    mapping = _mapping(
        db_session, table, entity_type="account", identity_columns=["id"], name_column=None
    )
    run = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
        row_count=old_count,
        entity_count=old_count,
        relationship_count=old_count,
        failed_row_count=old_count,
    )
    db_session.add(run)
    db_session.flush()
    projection_id = uuid.uuid4()
    receipt = _record_materialization_outputs(
        db_session,
        run=run,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        projection_run=SimpleNamespace(id=projection_id),
        materialization_context={},
        lineage_emitter=EmitterEnvelope(),
        row_count=20,
        entity_count=18,
        relationship_count=36,
        failure_count=failure_count,
        materialization_status="completed_with_errors" if failure_count else "completed",
    )
    db_session.flush()
    db_session.refresh(receipt)
    event = db_session.exec(
        select(DomainEvent).where(
            DomainEvent.verb == "ontology.tabular.materialized",
            DomainEvent.asset_id == table.id,
        )
    ).one()
    expected = {
        "row_count": 20,
        "entity_count": 18,
        "relationship_count": 36,
        "failed_row_count": failure_count,
    }
    for payload in (receipt.metadata_json, event.payload):
        assert {key: payload[key] for key in expected} == expected
        assert payload["run_id"] == str(run.id)
        assert payload["ontology_projection_run_id"] == str(projection_id)
        assert payload["verification_basis"]["scope"] == (
            "partial_outputs" if failure_count else "mapping_snapshot"
        )
    assert event.payload["materialization_id"] == str(receipt.id)
    assert run.status == "running"
    assert run.row_count == run.entity_count == run.relationship_count == old_count
    assert run.failed_row_count == old_count

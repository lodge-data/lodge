"""Readiness evaluation carries canonical, scoped snapshot identity without publishing."""

import uuid

import pytest
from sqlmodel import select

from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.modules.events import bus
from backend.modules.managed_pipelines.ontology.readiness import prepare_table_requests
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.tests.unit.ontology.test_pipeline_ontology_readiness import _pipeline, _source_mapping


def test_readiness_uses_canonical_pinned_event_without_publishing(db_session, project, monkeypatch):
    table, _ = _source_mapping(db_session, project)
    run = _pipeline(db_session, project)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode="disabled",
        )
    )
    db_session.flush()
    captured = []
    build = bus.build_domain_event

    def capture(*args, **kwargs):
        event = build(*args, **kwargs)
        captured.append(event)
        return event

    monkeypatch.setattr(bus, "build_domain_event", capture)
    result = prepare_table_requests(db_session, run=run, table=table, node_key="publish")
    assert result[0]["status"] == "completed"
    assert len(captured) == 1
    event = captured[0]
    assert event.tenant_id == run.tenant_id and event.project_id == run.project_id
    assert event.asset_id == table.id and event.asset_kind == "datatable"
    payload = event.payload
    assert payload["materialization_event_schema"] == "lodge.materialization.event.v1"
    assert payload["producer_kind"] == "managed_pipeline"
    assert payload["producer_id"] == str(run.id)
    assert payload["materialization_role"] == "pipeline_ontology_readiness"
    assert payload["target_mode"] == "reference_existing"
    assert payload["target_asset_id"] == str(table.id)
    assert payload["transaction_id"] == str(table.live_transaction_id)
    assert payload["materialization_context"]["managed_pipeline_node_key"] == "publish"
    published = select(DomainEvent).where(DomainEvent.project_id == run.project_id)
    assert db_session.exec(published).all() == []


@pytest.mark.parametrize("field", ["tenant_id", "project_id", "project_branch_id"])
def test_readiness_rejects_foreign_source_before_policy_lookup(
    db_session, project, monkeypatch, field
):
    from types import SimpleNamespace

    from backend.modules.ontology.projection import policy_runner

    table, _ = _source_mapping(db_session, project)
    run = _pipeline(db_session, project)
    values = dict(
        id=table.id,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        project_branch_id=run.project_branch_id,
    )
    values[field] = uuid.uuid4()

    def unexpected(*args, **kwargs):
        pytest.fail("foreign source reached policy lookup")

    monkeypatch.setattr(policy_runner, "resolve_projection_policy", unexpected)
    with pytest.raises(ManagedPipelineValidationError, match="scope"):
        prepare_table_requests(
            db_session, run=run, table=SimpleNamespace(**values), node_key="publish"
        )

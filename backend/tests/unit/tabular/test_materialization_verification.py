"""Completion evidence distinguishes carried facts from changed facts."""

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.materialization.verification import (
    materialization_verification_basis,
)


@pytest.mark.parametrize(
    "mode", ["affected_identities", "indexed_identities", "new_identities", "direct_identities"]
)
def test_delta_verification_links_baseline_without_restamping_facts(mode):
    baseline, previous_source = uuid.uuid4(), uuid.uuid4()
    run = TabularOntologyMaterializationRun(
        project_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
        source_transaction_id=uuid.uuid4(),
        schema_fingerprint="schema",
        execution_options={
            "input_delta": {
                "selection_mode": mode,
                "baseline_run_id": str(baseline),
                "from_transaction_id": str(previous_source),
            }
        },
    )
    evidence = materialization_verification_basis(run, failure_count=0)
    assert evidence["method"] == "transaction_delta"
    assert evidence["scope"] == "mapping_snapshot"
    assert evidence["baseline_run_id"] == str(baseline)
    assert evidence["baseline_source_transaction_id"] == str(previous_source)
    assert evidence["source_transaction_id"] == str(run.source_transaction_id)
    # A worker may still be running when intermediate projection metadata is
    # persisted. There is no early timestamp for a reader to mistake for success.
    assert run.status == "running"
    assert "verified_at" not in evidence
    assert evidence["activation"] == "run.status=completed; verified_at=run.completed_at"
    assert materialization_verification_basis(run, failure_count=1)["scope"] == "partial_outputs"


def test_full_verification_does_not_inherit_stale_delta_metadata():
    run = TabularOntologyMaterializationRun(
        project_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
        schema_fingerprint="schema",
        execution_options={
            "input_delta": {
                "selection_mode": "full",
                "baseline_run_id": str(uuid.uuid4()),
            }
        },
    )
    evidence = materialization_verification_basis(run, failure_count=0)
    assert evidence["method"] == "full_reconciliation"
    assert evidence["baseline_run_id"] is None


def test_completion_events_verify_pinned_source_when_table_head_has_advanced(monkeypatch):
    from backend.modules.ontology.tabular_mapping.materialization import completion_events

    run = TabularOntologyMaterializationRun(
        project_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
        source_transaction_id=uuid.uuid4(),
        schema_fingerprint="schema",
    )
    table = SimpleNamespace(
        id=run.datatable_id, project_id=run.project_id, live_transaction_id=uuid.uuid4()
    )
    mapping = SimpleNamespace(id=run.mapping_id, project_id=run.project_id, version=1)
    records, events = [], []
    monkeypatch.setattr(completion_events, "record_edge", lambda *_args, **_kwargs: None)

    def record(_session, **values):
        records.append(values["metadata"])
        return SimpleNamespace(id=uuid.uuid4())

    monkeypatch.setattr(completion_events, "record_materialization", record)
    monkeypatch.setattr(
        completion_events, "publish_and_persist", lambda _session, event: events.append(event)
    )
    completion_events._record_materialization_outputs(
        MagicMock(info={}),
        run=run,
        mapping=mapping,
        datatable=table,
        tenant_id=None,
        actor_id=None,
        projection_run=SimpleNamespace(id=uuid.uuid4()),
        materialization_context={},
        lineage_emitter=None,
        row_count=0,
        entity_count=0,
        relationship_count=0,
        failure_count=0,
        materialization_status="completed",
    )
    for payload in [records[0], events[0].payload]:
        assert payload["transaction_id"] == str(run.source_transaction_id)
        assert payload["verification_basis"]["source_transaction_id"] == str(
            run.source_transaction_id
        )
        assert payload["verification_basis"]["run_id"] == str(run.id)

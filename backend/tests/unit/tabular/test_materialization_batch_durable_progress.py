from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.modules.ontology.tabular_mapping.materialization import batching, relationship_batching
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    MaterializedRowBatchWriter,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def test_persistence_progress_advances_only_after_phase_commit(monkeypatch) -> None:
    events: list[tuple[str, int | None, int | None] | tuple[str]] = []

    def persist(*_args, **kwargs):
        kwargs["progress_callback"]("persisting_identifier_claims", 0, 10_000)
        events.append(("write",))
        return {}

    monkeypatch.setattr(
        batching,
        "persist_materialized_row_inserts",
        persist,
    )

    def report(stage: str, done: int | None, total: int | None) -> None:
        events.append((stage, done, total))

    writer = MaterializedRowBatchWriter(
        session=MagicMock(),
        mapping=SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4()),
        datatable=SimpleNamespace(id=uuid.uuid4()),
        run=SimpleNamespace(
            id=uuid.uuid4(), lease_token=None, rows_total=1_450_000, execution_options={}
        ),
        validation=SimpleNamespace(
            aggregation="row_per_entity",
            property_provenance_mode="row",
        ),
        tenant_id=None,
        actor_id=None,
        projection_envelope=SimpleNamespace(project_branch_id=None),
        relationship_projection_envelope=SimpleNamespace(project_branch_id=None),
        property_provenance_emitter={},
        stage_timings_sec={},
        rows_total=1_450_000,
        progress_callback=report,
        phase_checkpoint=lambda: events.append(("commit",)),
    )
    result = MaterializedRows(
        pending_new_entity_values=[{"id": uuid.uuid4()}],
        row_count=10,
    )

    writer.drain(result)

    assert events == [
        ("persisting_entities", 0, 1_450_000),
        ("persisting_identifier_claims", 0, 10_000),
        ("write",),
        ("commit",),
        ("persisting_entities", 10, 1_450_000),
    ]
    assert events[1][1:] == (0, 10_000)


def test_nested_progress_preserves_stage_units_after_prior_drain(monkeypatch) -> None:
    events: list[tuple[str, int | None, int | None] | tuple[str]] = []

    def persist(*_args, **kwargs):
        kwargs["progress_callback"]("persisting_identifier_claims", 0, 10_000)
        events.append(("write",))
        return {}

    monkeypatch.setattr(batching, "persist_materialized_row_inserts", persist)

    def report(stage: str, done: int | None, total: int | None) -> None:
        events.append((stage, done, total))

    writer = MaterializedRowBatchWriter(
        session=MagicMock(),
        mapping=SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4()),
        datatable=SimpleNamespace(id=uuid.uuid4()),
        run=SimpleNamespace(
            id=uuid.uuid4(), lease_token=None, rows_total=1_450_000, execution_options={}
        ),
        validation=SimpleNamespace(
            aggregation="row_per_entity",
            property_provenance_mode="row",
        ),
        tenant_id=None,
        actor_id=None,
        projection_envelope=SimpleNamespace(project_branch_id=None),
        relationship_projection_envelope=SimpleNamespace(project_branch_id=None),
        property_provenance_emitter={},
        stage_timings_sec={},
        rows_total=1_450_000,
        progress_callback=report,
        phase_checkpoint=lambda: events.append(("commit",)),
    )

    first = MaterializedRows(
        pending_new_entity_values=[{"id": uuid.uuid4()}],
        row_count=10_000,
    )
    second = MaterializedRows(
        pending_new_entity_values=[{"id": uuid.uuid4()}],
        row_count=20_000,
    )

    writer.drain(first)
    writer.drain(second)

    assert events.count(("persisting_identifier_claims", 0, 10_000)) == 2
    assert all(
        event[2] == 1_450_000
        for event in events
        if len(event) == 3 and event[0] == "persisting_entities"
    )
    assert events[-1] == ("persisting_entities", 20_000, 1_450_000)


def test_relationship_drain_does_not_invoke_entity_insert_pipeline(monkeypatch) -> None:
    events: list[str] = []
    relationship_id = uuid.uuid4()

    class Scratch:
        generation = uuid.uuid4()

        def write_entities(self, _rows) -> None:
            events.append("scratch.entities")

        def write_key_sets(self, _entries):
            events.append("scratch.keys")
            return {}

        def write_deferred_edges(self, _rows) -> None:
            events.append("scratch.deferred")

    monkeypatch.setattr(
        relationship_batching,
        "stage_relationship_bundle_observations",
        lambda *_args, **_kwargs: events.append("bundle.stage"),
    )
    monkeypatch.setattr(
        batching,
        "persist_materialized_row_inserts",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("relationship-only drain invoked row insert pipeline")
        ),
    )

    writer = MaterializedRowBatchWriter(
        session=MagicMock(),
        mapping=SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4()),
        datatable=SimpleNamespace(id=uuid.uuid4()),
        run=SimpleNamespace(id=uuid.uuid4(), lease_token=None),
        validation=SimpleNamespace(aggregation="row_per_entity", property_provenance_mode="row"),
        tenant_id=None,
        actor_id=None,
        projection_envelope=SimpleNamespace(project_branch_id=None),
        relationship_projection_envelope=SimpleNamespace(project_branch_id=None),
        property_provenance_emitter={},
        stage_timings_sec={},
        rows_total=5,
        phase_checkpoint=lambda: events.append("commit"),
        scratch=Scratch(),
    )
    monkeypatch.setattr(
        writer,
        "_time",
        lambda name, operation, **_kwargs: (events.append(name), operation())[1],
    )
    monkeypatch.setattr(writer, "_persist_stage_timings", lambda: events.append("timings"))
    result = MaterializedRows(
        scratch=writer.scratch,
        relationship_ledger_mode="bundled",
        pending_relationship_ids={relationship_id},
        pending_tabular_relationship_bundle_values=[{"relationship_ids": [relationship_id]}],
    )

    writer.drain_relationship_batch(result)

    assert events == [
        "relationship_bundle_scratch_write",
        "bundle.stage",
        "run_scratch_write",
        "scratch.entities",
        "scratch.keys",
        "scratch.deferred",
        "timings",
        "phase_commit.relationship_bundles",
        "commit",
    ]
    assert not result.pending_tabular_relationship_bundle_values
    assert not result.pending_relationship_ids

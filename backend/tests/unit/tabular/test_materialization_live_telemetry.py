from __future__ import annotations

import uuid
from inspect import signature
from unittest.mock import MagicMock

import pytest

from backend.modules.ontology.entity_profiles.shared import EntityProfileMaterializationSummary
from backend.modules.ontology.inferred_relationships.contracts import (
    InferredRelationshipProjectionSummary,
)
from backend.modules.ontology.semantic_fact_lift.summary import SemanticFactLiftProjectionSummary
from backend.modules.ontology.tabular_mapping.materialization import completion
from backend.modules.ontology.tabular_mapping.materialization.cleanup_types import (
    StaleCleanupSummary,
)
from backend.modules.ontology.tabular_mapping.materialization.finalization import (
    _completion_progress_callback,
    _publish_stage,
)
from backend.workers.tabular_materialization import _set_materialization_application_name

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("checkpoint_enabled", [True, False])
def test_cleanup_call_site_persists_measurements_before_each_fence(
    monkeypatch, checkpoint_enabled: bool
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import finalization
    from backend.modules.ontology.tabular_mapping.materialization.cleanup_progress import (
        CleanupPageProgress,
    )
    from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings

    events = []
    sink = StageTimings()

    class CleanupFinished(Exception):
        pass

    def cleanup(_session, **kwargs):
        checkpoint = kwargs["phase_checkpoint"]
        if not checkpoint_enabled:
            assert checkpoint is None
            raise CleanupFinished
        observer = CleanupPageProgress(StageTimings(), None, kwargs["stage_timings_sink"])
        for count in (5000, 3):
            observer(count, 0, 0)
            checkpoint()
        raise CleanupFinished

    monkeypatch.setattr(finalization, "cleanup_stale_materialized_outputs", cleanup)
    arguments = {
        name: MagicMock()
        for name in signature(finalization.finalize_materialization_run).parameters
    }
    arguments.update(
        progress_callback=None,
        stage_timings_sec=sink,
        phase_checkpoint=(lambda: events.append("commit")) if checkpoint_enabled else None,
        persist_stage_timings=lambda: events.append(
            sink.item_counts["stale_cleanup.delete_relationship_outputs.scan_page"]
        ),
    )
    with pytest.raises(CleanupFinished):
        finalization.finalize_materialization_run(**arguments)
    assert events == ([5000, "commit", 5003, "commit"] if checkpoint_enabled else [])


def test_worker_application_tag_is_transaction_local() -> None:
    session = MagicMock()
    run_id = uuid.uuid4()

    _set_materialization_application_name(session, run_id, "entity_projection_columns")

    statement, values = session.execute.call_args.args
    assert "set_config('application_name', :name, true)" in str(statement)
    assert values["name"].startswith(f"materialization:{run_id}:")


def test_completed_finalize_stage_persists_before_phase_fence() -> None:
    events: list[str] = []

    _publish_stage(
        lambda stage, processed, total: events.append(f"report:{stage}:{processed}/{total}"),
        "entity_profiles",
        10,
        10,
        lambda: events.append("persist"),
        lambda: events.append("checkpoint"),
    )

    assert events == ["report:entity_profiles:10/10", "persist", "checkpoint"]


def test_completion_reports_each_write_window(monkeypatch: pytest.MonkeyPatch) -> None:
    session = MagicMock()
    run = MagicMock(
        lease_token=None,
        execution_options={},
        failures=[],
    )
    projection_run = MagicMock(metadata_json={})
    materialization = MagicMock(id=uuid.uuid4())
    monkeypatch.setattr(
        completion,
        "ensure_source_defined_resolution_contract_for_mapping",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(completion, "_mark_projection_stages", lambda *args, **kwargs: None)
    monkeypatch.setattr(completion, "complete_projection_run", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        completion,
        "_record_materialization_outputs",
        lambda *args, **kwargs: materialization,
    )

    events: list[str] = []
    completion.complete_tabular_materialization(
        session,
        run=run,
        mapping=MagicMock(),
        datatable=MagicMock(),
        tenant_id=None,
        actor_id=None,
        projection_run=projection_run,
        relationship_projection_envelope=MagicMock(),
        relationship_projection_enabled=True,
        profile_consolidation_deferred=False,
        profile_summary=EntityProfileMaterializationSummary(0, 0, 0),
        inference_summary=InferredRelationshipProjectionSummary(),
        semantic_fact_lift_summary=SemanticFactLiftProjectionSummary(),
        cleanup_summary=StaleCleanupSummary(0, 0, 0, 0, 0, [], [], {}),
        materialization_context={},
        lineage_emitter=MagicMock(),
        row_count=1,
        entity_count=1,
        relationship_count=0,
        identifier_claim_count=1,
        failure_count=0,
        failures=[],
        unresolved_target_count=0,
        unresolved_target_samples=[],
        projection_skipped_stages={},
        changed_entity_count=0,
        progress_callback=lambda stage, processed, total: events.append(
            f"{stage}:{processed}/{total}"
        ),
    )

    assert events == [
        "completion.source_resolution_contract:0/1",
        "completion.source_resolution_contract:1/1",
        "completion.mark_projection_stages:0/8",
        "completion.mark_projection_stages:8/8",
        "completion.flush_projection:0/1",
        "completion.flush_projection:1/1",
        "completion.record_outputs:0/1",
        "completion.record_outputs:1/1",
        "completion.flush_output_link:0/1",
        "completion.flush_output_link:1/1",
    ]


@pytest.mark.parametrize(
    "stage, should_commit",
    [("completion.record_outputs", False), ("completion.source_resolution_contract", True)],
)
def test_completion_fences_only_before_terminal_event(stage: str, should_commit: bool) -> None:
    events: list[str] = []
    callback = _completion_progress_callback(
        lambda stage, processed, total: events.append(f"report:{stage}:{processed}/{total}"),
        lambda: events.append("persist"),
        lambda: events.append("checkpoint"),
    )

    assert callback is not None
    callback(stage, 0, 1)
    callback(stage, 1, 1)

    assert events == [
        f"report:{stage}:0/1",
        f"report:{stage}:1/1",
    ] + (["persist", "checkpoint"] if should_commit else [])

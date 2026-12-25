"""Phase display is independent of source cursors and accumulated run work."""

import uuid
from unittest.mock import Mock

from backend.modules.ontology.projection.materialization_progress import MaterializationProgress


def test_phase_elapsed_accumulates_revisits_and_snapshot_is_throttled(monkeypatch):
    publish = Mock()
    monkeypatch.setattr(
        "backend.modules.ontology.projection.materialization_progress.record_progress", publish
    )
    monkeypatch.setattr(
        "backend.modules.ontology.projection.materialization_progress._read_owned_work_units",
        lambda *_args, **_kwargs: 0,
    )
    now = [0.0]
    progress = MaterializationProgress(
        Mock(), run_id=uuid.uuid4(), lease_token=uuid.uuid4(), clock=lambda: now[0]
    )
    progress.report("persisting_entities", 5, 10)
    now[0] = 1
    progress.report("persisting_entities", 6, 10)
    assert publish.call_count == 1
    now[0] = 10
    progress.report("cleaning_relationship_evidence", 100, None)
    snapshot = publish.call_args.kwargs["phase_progress"]
    assert snapshot["attempt_steps_seconds"] == {
        "persisting_entities": 10,
        "cleaning_relationship_evidence": 0,
    }
    assert snapshot["total"] is None
    assert snapshot["observed_at"].endswith("+00:00")
    now[0] = 15
    progress.report("persisting_entities", 0, 10)
    now[0] = 20
    progress.report("persisting_entities", 3, 10)
    snapshot = publish.call_args.kwargs["phase_progress"]
    assert snapshot["attempt_steps_seconds"] == {
        "persisting_entities": 15,
        "cleaning_relationship_evidence": 5,
    }
    assert snapshot["completed"] == 3


def test_fast_progress_callbacks_are_coalesced_but_completion_is_immediate(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.projection.materialization_progress._read_owned_work_units",
        lambda *_args, **_kwargs: 0,
    )
    published: list[tuple[str | None, int | None]] = []
    monkeypatch.setattr(
        "backend.modules.ontology.projection.materialization_progress.record_progress",
        lambda _factory, **values: published.append(
            (values.get("stage"), values.get("rows_processed"))
        ),
    )
    progress = MaterializationProgress(
        lambda: None,
        run_id=uuid.uuid4(),
        lease_token=uuid.uuid4(),
        clock=lambda: 0.0,
    )

    for rows_processed in range(100):
        progress.report("projecting_entities", rows_processed, 100)
    progress.report("projecting_entities", 100, 100)

    assert published == [
        ("projecting_entities", None),
        ("projecting_entities", None),
    ]


def test_stage_local_progress_keeps_run_work_units_monotonic(monkeypatch) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.projection.materialization_progress._read_owned_work_units",
        lambda *_args, **_kwargs: 0,
    )
    published: list[dict[str, object]] = []
    monkeypatch.setattr(
        "backend.modules.ontology.projection.materialization_progress.record_progress",
        lambda _factory, **values: published.append(values),
    )
    progress = MaterializationProgress(
        lambda: None,
        run_id=uuid.uuid4(),
        lease_token=uuid.uuid4(),
        clock=lambda: 0.0,
    )

    progress.report("projecting_entities", 41_000, 66_348)
    progress.report("persisting_identifier_claims", 0, 10_000)
    progress.report("persisting_identifier_claims", 10_000, 10_000)

    assert [
        (item["stage"], item["rows_processed"], item["rows_total"], item["work_units_done"])
        for item in published
    ] == [
        ("projecting_entities", None, None, 41_000),
        ("persisting_identifier_claims", None, None, 41_000),
        ("persisting_identifier_claims", None, None, 51_000),
    ]

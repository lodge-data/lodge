from __future__ import annotations

import pytest

from backend.modules.ontology.e2e_scale.progress import child_progress, emit_progress
from backend.scripts.ontology.ontology_e2e_scale_harness import _progress_jsonl_callback


def test_e2e_scale_child_progress_adds_parent_stage() -> None:
    events: list[dict] = []
    emit = child_progress(events.append, parent_stage="fixture")

    assert emit is not None
    emit({"stage": "fixture_sql", "status": "started"})

    assert events == [
        {
            "parent_stage": "fixture",
            "stage": "fixture_sql",
            "status": "started",
        }
    ]


def test_e2e_scale_emit_progress_ignores_missing_callback() -> None:
    emit_progress(None, stage="fixture", status="started")


def test_e2e_scale_harness_progress_jsonl_callback_writes_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    emit = _progress_jsonl_callback("progress-batch")

    emit({"stage": "fixture", "status": "started"})

    captured = capsys.readouterr()
    assert captured.out == ""
    assert '"event":"ontology_e2e_scale_progress"' in captured.err
    assert '"batch_tag":"progress-batch"' in captured.err
    assert '"stage":"fixture"' in captured.err
    assert '"status":"started"' in captured.err

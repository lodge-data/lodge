"""A finished step held for access keeps its work and is sealed again later."""

import uuid
from datetime import UTC, datetime
from unittest.mock import MagicMock

from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.managed_pipelines.errors import ManagedPipelineAccessRefreshing
from backend.modules.managed_pipelines.runs import access_wait, node_dispatch

_DONE = datetime(2026, 11, 11, 2, 49, 50, tzinfo=UTC)
_JOB = {"asset_kind": "ingestion_job", "asset_id": str(uuid.uuid4()), "role": "connector_sync_job"}
_TABLE = {"asset_kind": "datatable", "asset_id": str(uuid.uuid4()), "role": "connector_output"}


def _succeeded() -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        node_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key="sync_connector",
        node_type="connector_sync",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        completed_at=_DONE,
        counts={"processed_files": 6227},
        output_assets=[_JOB, _TABLE],
    )


def _resume(monkeypatch, node: ManagedPipelineRunNode, *, refreshing: bool) -> list:
    asked = []

    def table_held(_session, tables):
        asked.append(list(tables))
        return refreshing

    monkeypatch.setattr(access_wait, "table_held", table_held)
    access_wait.resume_access_waits(MagicMock(), {"sync_connector": node})
    return asked


def test_hold_keeps_outputs_and_resume_restores_the_finished_step(monkeypatch) -> None:
    node = _succeeded()
    access_wait.hold_for_access(node)
    assert node.status == ManagedPipelineRunStatus.RUNNING.value
    assert node.completed_at is None
    assert node.counts["phase"] == access_wait.ACCESS_WAIT_PHASE
    assert node.output_assets == [_JOB, _TABLE]
    assert access_wait.has_access_wait({"sync_connector": node})

    access_wait.hold_for_access(node)
    _resume(monkeypatch, node, refreshing=False)
    assert node.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert node.completed_at == _DONE
    assert node.counts == {"processed_files": 6227}
    assert not access_wait.has_access_wait({"sync_connector": node})


def test_resume_leaves_other_running_steps_alone(monkeypatch) -> None:
    node = _succeeded()
    node.status = ManagedPipelineRunStatus.RUNNING.value
    node.counts = {"phase": "processing_source_files"}
    assert _resume(monkeypatch, node, refreshing=False) == []
    assert node.status == ManagedPipelineRunStatus.RUNNING.value


def test_a_step_stays_held_without_resealing_while_its_tables_are_hidden(monkeypatch) -> None:
    node = _succeeded()
    access_wait.hold_for_access(node)
    assert _resume(monkeypatch, node, refreshing=True) == [[_TABLE["asset_id"]]]
    assert node.status == ManagedPipelineRunStatus.RUNNING.value
    assert node.counts["phase"] == access_wait.ACCESS_WAIT_PHASE


def test_reconciled_seal_holds_instead_of_failing(monkeypatch) -> None:
    node = _succeeded()

    def refreshing(*_args, **_kwargs):
        raise ManagedPipelineAccessRefreshing("Project access is still updating")

    import backend.modules.managed_pipelines.runtime.snapshot_capture as capture

    monkeypatch.setattr(capture, "seal_node_outputs", refreshing)
    monkeypatch.setattr(node_dispatch, "_resolved_definition_node", lambda *a: a[-2])
    session = MagicMock()
    node_dispatch.seal_reconciled_outputs(
        session,
        project=MagicMock(),
        run=MagicMock(),
        definition_nodes={"sync_connector": MagicMock()},
        run_nodes={"sync_connector": node},
        now=_DONE,
    )
    session.begin_nested.return_value.rollback.assert_called_once()
    assert node.status == ManagedPipelineRunStatus.RUNNING.value
    assert node.counts["phase"] == access_wait.ACCESS_WAIT_PHASE
    assert node.output_assets == [_JOB, _TABLE]
    assert not node.error_samples


def test_defer_returns_the_attempt_for_a_step_that_never_ran() -> None:
    node = _succeeded()
    node.status = ManagedPipelineRunStatus.RUNNING.value
    node.attempt_count = 2
    access_wait.defer_for_access(node)
    assert node.status == ManagedPipelineRunStatus.PENDING.value
    assert node.attempt_count == 1
    assert node.counts["phase"] == access_wait.ACCESS_WAIT_PHASE


def test_cancelling_a_held_step_keeps_the_job_but_no_unsealed_table() -> None:
    held = _succeeded()
    access_wait.hold_for_access(held)
    running = _succeeded()
    running.status = ManagedPipelineRunStatus.RUNNING.value
    running.counts = {"phase": "processing_source_files"}
    access_wait.release_held_for_cancel({"held": held, "running": running})
    assert held.output_assets == [_JOB]
    assert running.output_assets == [_JOB, _TABLE]

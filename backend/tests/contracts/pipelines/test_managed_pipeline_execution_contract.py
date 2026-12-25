from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from backend.models.pipelines import (
    ManagedPipelineRun,
    ManagedPipelineRunEventKind,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
)
from backend.modules.managed_pipelines.events.service import safe_progress_message
from backend.modules.managed_pipelines.graph.execution import (
    ExecutionNode,
    dependencies_ready,
    dependency_blocked_reason,
    node_input_fingerprint,
    topological_nodes,
)
from backend.modules.managed_pipelines.runs.execution import (
    _blocked_status_for_validation_error,
)
from backend.modules.managed_pipelines.runs.state import (
    build_error_sample,
    mark_node_failed,
    mark_node_skipped,
    node_transition_events,
    status_snapshot,
)
from backend.modules.managed_pipelines.runs.streaming import (
    PIPELINE_CHANGED_REASON,
    enqueue_next_advance,
    prepare_next_window,
    reached_terminal_limit,
    runtime_limits,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

pytestmark = pytest.mark.unit

NOW = datetime(2026, 5, 29, tzinfo=timezone.utc)


class _FakeSession:
    def __init__(self, definition: object | None = None) -> None:
        self.added: list[object] = []
        self.definition = definition

    def add(self, value: object) -> None:
        self.added.append(value)

    def get(self, _model: object, _id: object) -> object | None:
        return self.definition


def _execution_node(
    node_key: str,
    *,
    dependencies: list[dict[str, object]] | None = None,
    enabled: bool = True,
) -> ExecutionNode:
    return ExecutionNode(
        node_key=node_key,
        node_type="transform_run",
        config={"transform_id": node_key},
        dependencies=dependencies or [],
        enabled=enabled,
    )


def _run_node(
    node_key: str,
    *,
    status: str = ManagedPipelineRunStatus.PENDING.value,
    counts: dict[str, object] | None = None,
    output_assets: list[dict[str, object]] | None = None,
    error_samples: list[dict[str, object]] | None = None,
    skipped_reason: str | None = None,
) -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key=node_key,
        node_type="transform_run",
        status=status,
        counts=counts or {},
        output_assets=output_assets or [],
        error_samples=error_samples or [],
        skipped_reason=skipped_reason,
    )


def _run(*, aggregate_counts: dict[str, object] | None = None) -> ManagedPipelineRun:
    return ManagedPipelineRun(
        tenant_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        run_key=f"stream:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="stream",
        status=ManagedPipelineRunStatus.RUNNING.value,
        aggregate_counts=aggregate_counts or {},
        started_at=NOW,
    )


def test_topological_nodes_orders_dependencies_before_dependents() -> None:
    nodes = {
        "downstream": _execution_node(
            "downstream",
            dependencies=[{"node_key": "upstream"}],
        ),
        "upstream": _execution_node("upstream"),
    }

    ordered = topological_nodes(nodes)

    assert [node.node_key for node in ordered] == ["upstream", "downstream"]


def test_topological_nodes_rejects_dependency_cycles() -> None:
    nodes = {
        "a": _execution_node("a", dependencies=[{"node_key": "b"}]),
        "b": _execution_node("b", dependencies=[{"node_key": "a"}]),
    }

    with pytest.raises(ManagedPipelineValidationError, match="dependency cycle"):
        topological_nodes(nodes)


def test_dependency_contract_distinguishes_waiting_blocked_and_optional_failure() -> None:
    node = _execution_node("child", dependencies=[{"node_key": "parent"}])

    assert dependencies_ready(node, {"parent": _run_node("parent")}) is False
    assert dependency_blocked_reason(node, {"parent": _run_node("parent")}) is None

    failed_parent = _run_node("parent", status=ManagedPipelineRunStatus.FAILED.value)
    assert dependencies_ready(node, {"parent": failed_parent}) is False
    assert dependency_blocked_reason(node, {"parent": failed_parent}) == (
        "required dependency 'parent' ended as failed"
    )

    optional_child = _execution_node(
        "child",
        dependencies=[
            {
                "node_key": "parent",
                "required": False,
                "on_failure": "continue_downstream",
            }
        ],
    )
    assert dependencies_ready(optional_child, {"parent": failed_parent}) is True
    assert dependency_blocked_reason(optional_child, {"parent": failed_parent}) is None


def test_start_from_node_scope_ignores_outside_scope_dependencies() -> None:
    node = _execution_node("child", dependencies=[{"node_key": "parent"}])
    outside_scope_parent = _run_node(
        "parent",
        status=ManagedPipelineRunStatus.SKIPPED.value,
        skipped_reason="outside partial run scope",
    )

    assert dependencies_ready(node, {"parent": outside_scope_parent}) is False
    assert dependency_blocked_reason(node, {"parent": outside_scope_parent}) == (
        "required dependency 'parent' ended as skipped"
    )
    assert (
        dependencies_ready(
            node,
            {"parent": outside_scope_parent},
            ignore_outside_partial_scope=True,
        )
        is True
    )
    assert (
        dependency_blocked_reason(
            node,
            {"parent": outside_scope_parent},
            ignore_outside_partial_scope=True,
        )
        is None
    )


def test_node_input_fingerprint_changes_when_contract_inputs_change() -> None:
    node = _execution_node("step", dependencies=[{"node_key": "source"}])

    first = node_input_fingerprint(node, {"asset_id": "one"})
    second = node_input_fingerprint(node, {"asset_id": "two"})

    assert first != second
    assert first == node_input_fingerprint(node, {"asset_id": "one"})


def test_stream_window_completion_checkpoints_and_reopens_nodes() -> None:
    run = _run(aggregate_counts={"stream_windows_completed": 2})
    source = _run_node(
        "source",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        counts={"processed_files": 5},
        output_assets=[{"asset_kind": "datatable", "asset_id": str(uuid.uuid4())}],
    )
    analytics = _run_node(
        "analytics",
        status=ManagedPipelineRunStatus.SKIPPED.value,
        skipped_reason="no new rows",
        counts={"row_count": 10},
    )
    session = _FakeSession()

    reopened = prepare_next_window(
        session,
        run,
        {"source": source, "analytics": analytics},
        now=NOW,
        window_delay_seconds=0,
    )

    assert reopened is True
    assert run.status == ManagedPipelineRunStatus.RUNNING.value
    assert run.aggregate_counts["stream_windows_completed"] == 3
    assert run.aggregate_counts["stream_phase"] == "waiting_for_next_window"
    assert run.aggregate_counts["stream_window_delay_seconds"] == 1
    assert source.status == ManagedPipelineRunStatus.PENDING.value
    assert analytics.status == ManagedPipelineRunStatus.PENDING.value
    assert source.output_assets
    assert source.counts["stream_window"] == 4
    assert analytics.skipped_reason is None


def test_stream_runtime_limits_default_to_nonzero_window_delay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run()

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.streaming._stream_trigger_config",
        lambda session, run: {},
    )

    assert runtime_limits(_FakeSession(), run) == (None, None, 1)


def test_stream_runtime_limits_reject_zero_window_delay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run()

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.streaming._stream_trigger_config",
        lambda session, run: {"window_delay_seconds": 0},
    )

    assert runtime_limits(_FakeSession(), run) == (None, None, 1)


def test_stream_next_advance_uses_delayed_enqueue(monkeypatch: pytest.MonkeyPatch) -> None:
    run = _run()
    actor_id = uuid.uuid4()
    enqueued: dict[str, object] = {}

    def fake_enqueue(**kwargs: object) -> None:
        enqueued.update(kwargs)

    monkeypatch.setattr(
        "backend.workers.managed_pipelines.enqueue_managed_pipeline_advance",
        fake_enqueue,
    )

    enqueue_next_advance(run, actor_id, delay_seconds=3)

    assert enqueued == {
        "run_id": run.id,
        "actor_id": actor_id,
        "tenant_id": run.tenant_id,
        "delay_seconds": 3,
    }


def test_stream_terminal_limit_uses_completed_window_count(monkeypatch: pytest.MonkeyPatch) -> None:
    run = _run(aggregate_counts={"stream_windows_completed": 4})

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.streaming.runtime_limits",
        lambda session, run: (None, 5, 0),
    )

    assert (
        reached_terminal_limit(
            _FakeSession(),
            run,
            now=NOW,
            completed_windows=5,
        )
        == "configured live window count reached"
    )
    assert reached_terminal_limit(_FakeSession(), run, now=NOW) is None


def test_a_live_run_ends_at_a_window_once_its_pipeline_is_edited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run(aggregate_counts={"stream_windows_completed": 4})
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.streaming.runtime_limits",
        lambda session, run: (None, None, 0),
    )

    class Definition:
        active_version = 1

    assert reached_terminal_limit(_FakeSession(Definition()), run, now=NOW) is None
    Definition.active_version = 2
    assert (
        reached_terminal_limit(_FakeSession(Definition()), run, now=NOW) == PIPELINE_CHANGED_REASON
    )


def test_error_samples_keep_full_redacted_messages_and_event_payloads_stay_small() -> None:
    traceback = "Traceback password=secret Bearer abc.def.ghi"
    sample = build_error_sample(
        message=f"{'x' * 600} password=secret Bearer abc.def.ghi",
        traceback=traceback,
        kind="network",
        where="connector.py:10",
    )

    assert sample["message"] == "x" * 600 + " password=[REDACTED] Bearer [REDACTED]"
    assert "secret" not in sample["traceback"]
    assert "abc.def.ghi" not in sample["traceback"]
    assert "secret" not in sample["message"]
    assert "abc.def.ghi" not in sample["message"]
    assert sample["kind"] == "network"
    assert sample["where"] == "connector.py:10"

    node = _run_node("step")
    mark_node_failed(
        node,
        now=NOW,
        message=f"{'x' * 600} password=secret Bearer abc.def.ghi",
        kind="network",
    )
    before = {"step": ManagedPipelineRunStatus.RUNNING.value}

    [event] = node_transition_events(before, {"step": node})

    assert event.node_key == "step"
    assert event.kind == ManagedPipelineRunEventKind.NODE_FAILED.value
    assert event.payload == {
        "node_type": "transform_run",
        "attempt": 0,
        "message": "x" * 512,
        "kind": "network",
    }


def test_agent_blocked_goal_validation_maps_to_blocked_node_without_traceback() -> None:
    node = _run_node("agent_step")
    node.node_type = "agent_run"
    mark_node_failed(
        node,
        now=NOW,
        message="agent goal is not complete (status: blocked): missing incoming table",
        status=ManagedPipelineRunStatus.BLOCKED.value,
        kind="ManagedPipelineValidationError",
        where="node_key=agent_step",
    )
    before = {"agent_step": ManagedPipelineRunStatus.RUNNING.value}

    [event] = node_transition_events(before, {"agent_step": node})

    assert node.status == ManagedPipelineRunStatus.BLOCKED.value
    assert "traceback" not in node.error_samples[0]
    assert event.kind == ManagedPipelineRunEventKind.NODE_BLOCKED.value
    assert event.payload["message"] == (
        "agent goal is not complete (status: blocked): missing incoming table"
    )


def test_validation_failures_do_not_store_operator_facing_tracebacks() -> None:
    node = _run_node("agent_step")
    node.node_type = "agent_run"
    try:
        raise ManagedPipelineValidationError("deliverable was not render-verified")
    except ManagedPipelineValidationError as exc:
        mark_node_failed(
            node,
            now=NOW,
            message=str(exc),
            status=ManagedPipelineRunStatus.FAILED.value,
            exc=None,
            kind=type(exc).__name__,
            where="node_key=agent_step",
        )

    assert node.status == ManagedPipelineRunStatus.FAILED.value
    assert node.error_samples == [
        {
            "message": "deliverable was not render-verified",
            "kind": "ManagedPipelineValidationError",
            "where": "node_key=agent_step",
        }
    ]


def test_only_agent_blocked_goal_validation_uses_blocked_status() -> None:
    blocked_agent = ExecutionNode(
        node_key="agent_step",
        node_type="agent_run",
        config={},
        dependencies=[],
        enabled=True,
    )
    active_agent = ExecutionNode(
        node_key="agent_step",
        node_type="agent_run",
        config={},
        dependencies=[],
        enabled=True,
    )
    operation = ExecutionNode(
        node_key="operation_step",
        node_type="function_run",
        config={},
        dependencies=[],
        enabled=True,
    )

    assert (
        _blocked_status_for_validation_error(
            blocked_agent,
            ManagedPipelineValidationError(
                "agent goal is not complete (status: blocked): missing incoming table"
            ),
        )
        == ManagedPipelineRunStatus.BLOCKED.value
    )
    assert (
        _blocked_status_for_validation_error(
            blocked_agent,
            ManagedPipelineValidationError(
                "required document renderer is unavailable for this .docx pipeline step"
            ),
        )
        == ManagedPipelineRunStatus.BLOCKED.value
    )
    assert (
        _blocked_status_for_validation_error(
            active_agent,
            ManagedPipelineValidationError(
                "agent goal is not complete (status: active): still working"
            ),
        )
        is None
    )
    assert (
        _blocked_status_for_validation_error(
            operation,
            ManagedPipelineValidationError(
                "agent goal is not complete (status: blocked): missing incoming table"
            ),
        )
        is None
    )


def test_provider_request_progress_message_does_not_persist_query_text() -> None:
    assert (
        safe_progress_message("provider_request", "search for Jane Doe SSN 123-45-6789")
        == "Provider request in progress"
    )
    assert safe_progress_message("cache_hit", "Reused cached output") == "Reused cached output"


def test_node_transition_events_skip_unchanged_and_retry_reset_statuses() -> None:
    unchanged = _run_node("same", status=ManagedPipelineRunStatus.RUNNING.value)
    retried = _run_node("retry", status=ManagedPipelineRunStatus.PENDING.value)
    skipped = _run_node("skip")
    mark_node_skipped(skipped, now=NOW, reason="disabled")
    before = status_snapshot(
        {
            "same": unchanged,
            "retry": _run_node("retry", status=ManagedPipelineRunStatus.RUNNING.value),
            "skip": _run_node("skip", status=ManagedPipelineRunStatus.PENDING.value),
        }
    )

    events = node_transition_events(
        before,
        {"same": unchanged, "retry": retried, "skip": skipped},
    )

    assert [(event.node_key, event.kind, event.payload.get("reason")) for event in events] == [
        ("skip", ManagedPipelineRunEventKind.NODE_SKIPPED.value, "disabled")
    ]


def test_the_pipeline_transform_executor_forwards_live_window_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The dispatcher hands a live window's new rows to this executor; dropping the
    argument failed every incremental transform step."""

    import backend.modules.managed_pipelines.runs.execution as execution

    received: dict[str, object] = {}
    monkeypatch.setattr(
        execution._transform_runtime,
        "execute_transform",
        lambda _session, _transform, **kwargs: received.update(kwargs),
    )
    window = object()

    execution._execute_transform(None, None, incremental=window)  # type: ignore[arg-type]

    assert received["incremental"] is window

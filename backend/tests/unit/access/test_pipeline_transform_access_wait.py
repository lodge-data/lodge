"""A source or output hidden by classification defers the transform step."""

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import DBAPIError

from backend.core.transforms.errors import TransformAccessRefreshing, TransformExecutionError
from backend.core.transforms.input_resolution import resolve_transform_inputs
from backend.models.base import utcnow
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.managed_pipelines.errors import ManagedPipelineAccessRefreshing
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime import transform as runtime


def _dispatch(monkeypatch, execute, *, refreshing: bool):
    project = Project(id=uuid.uuid4(), name="Source refresh")
    source = uuid.uuid4()
    transform = Transform(
        project_id=project.id,
        display_name="Normalize source",
        kind="sql",
        source_code="SELECT * FROM source",
        updated_at=utcnow(),
        inputs=[{"kind": "datatable", "id": str(source), "name": "source"}],
    )
    run = ManagedPipelineRun(
        project_id=project.id,
        definition_id=uuid.uuid4(),
        definition_version=1,
        run_key="refresh",
        trigger_reason="manual",
    )
    node = ManagedPipelineRunNode(
        project_id=project.id,
        run_id=run.id,
        definition_id=run.definition_id,
        node_key="normalize",
        node_type="transform_run",
        status="pending",
    )
    definition = ExecutionNode(
        "normalize", "transform_run", {"transform_id": str(transform.id)}, [], True
    )
    session = MagicMock()
    session.get.side_effect = lambda model, _id: run if model is ManagedPipelineRun else None
    monkeypatch.setattr(runtime, "visible_scoped_row_or_none", lambda *_a: transform)
    monkeypatch.setattr(runtime._incremental, "incremental_requested", lambda *_a, **_k: False)
    monkeypatch.setattr(runtime._events, "emit_node_progress", lambda *_a, **_k: None)
    monkeypatch.setattr(runtime, "get_pipeline_run", lambda *_a, **_k: run)
    monkeypatch.setattr(runtime, "table_held", lambda *_a: refreshing)
    monkeypatch.setattr(
        "backend.core.transforms.direct_input.visible_scoped_row_or_none", lambda *_a: None
    )

    try:
        runtime.dispatch_transform_node(
            session,
            project=project,
            definition_node=definition,
            run_node=node,
            run_nodes={node.node_key: node},
            actor_id=None,
            now=utcnow(),
            execute_transform_fn=execute,
        )
    finally:
        assert not node.output_assets


@pytest.mark.parametrize("refreshing", [False, True])
@pytest.mark.parametrize("resolution_error", [False, True])
def test_actual_dispatch_preserves_real_errors(monkeypatch, refreshing, resolution_error):
    def execute(session, transform, **_kwargs):
        if resolution_error:
            resolve_transform_inputs(
                session, transform, require_names=True, error_cls=TransformExecutionError
            )
        raise TransformExecutionError("invalid SQL")

    expected = (
        ManagedPipelineAccessRefreshing
        if refreshing and resolution_error
        else TransformExecutionError
    )
    with pytest.raises(expected):
        _dispatch(monkeypatch, execute, refreshing=refreshing)


def test_hidden_output_defers_the_step(monkeypatch):
    def execute(session, transform, **_kwargs):
        raise TransformAccessRefreshing("output hidden while access updates")

    with pytest.raises(ManagedPipelineAccessRefreshing) as caught:
        _dispatch(monkeypatch, execute, refreshing=False)
    assert isinstance(caught.value.__cause__, TransformAccessRefreshing)


def _selection_refused(message: str) -> DBAPIError:
    original = SimpleNamespace(pgcode="55000", diag=SimpleNamespace(message_primary=message))
    return DBAPIError("SELECT lodge_table_selection_head(...)", {}, original)


def test_a_held_input_defers_the_step(monkeypatch):
    """A sync's transforms must not fail reading a table it has just written."""

    def execute(session, transform, **_kwargs):
        raise _selection_refused("Input access classification is still applying")

    with pytest.raises(ManagedPipelineAccessRefreshing):
        _dispatch(monkeypatch, execute, refreshing=False)


def test_another_prerequisite_error_still_fails_the_step(monkeypatch):
    def execute(session, transform, **_kwargs):
        raise _selection_refused("operation type revision is frozen")

    with pytest.raises(DBAPIError):
        _dispatch(monkeypatch, execute, refreshing=False)

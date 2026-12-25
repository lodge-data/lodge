"""A transform step takes its transform's write lock before it runs the transform.

Two pipelines can share one transform. Without the lock their runs swapped the
transform's inputs and rewrote its output together, and the later writer
failed on the row the first had just replaced.
"""

import uuid
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import PendingRollbackError

from backend.core import public_errors
from backend.models.base import utcnow
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs.state import unexpected_failure_message
from backend.modules.managed_pipelines.runtime import transform as runtime


class _Stop(Exception):
    pass


def test_the_write_lock_is_taken_after_the_running_mark_and_before_the_transform(monkeypatch):
    project = Project(id=uuid.uuid4(), name="Shared transform")
    transform = Transform(
        project_id=project.id,
        display_name="Master roster",
        kind="sql",
        source_code="SELECT 1",
        updated_at=utcnow(),
        inputs=[],
    )
    run = ManagedPipelineRun(
        project_id=project.id,
        definition_id=uuid.uuid4(),
        definition_version=1,
        run_key="shared",
        trigger_reason="interval",
    )
    node = ManagedPipelineRunNode(
        project_id=project.id,
        run_id=run.id,
        definition_id=run.definition_id,
        node_key="roster",
        node_type="transform_run",
        status="pending",
    )
    definition = ExecutionNode(
        "roster", "transform_run", {"transform_id": str(transform.id)}, [], True
    )
    order: list[str] = []
    session = MagicMock()
    session.get.side_effect = lambda model, _id: run if model is ManagedPipelineRun else None
    session.commit.side_effect = lambda: order.append("commit")

    monkeypatch.setattr(runtime, "visible_scoped_row_or_none", lambda *_a: transform)
    monkeypatch.setattr(runtime._incremental, "incremental_requested", lambda *_a, **_k: False)
    monkeypatch.setattr(runtime._events, "emit_node_progress", lambda *_a, **_k: None)
    monkeypatch.setattr(runtime, "get_pipeline_run", lambda *_a, **_k: run)

    def execute(_session, _transform, **_kwargs):
        order.append("transform")
        raise _Stop

    monkeypatch.setattr(
        runtime, "hold_transform_write", lambda _s, transform_id: order.append(str(transform_id))
    )
    with pytest.raises(_Stop):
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
    key = str(transform.id)
    # Marked running and committed, then locked, then run: the lock is held
    # by the transaction that writes the output.
    assert order.index("commit") < order.index(key) < order.index("transform")


def test_an_unexpected_step_error_is_told_in_plain_words():
    message = unexpected_failure_message(
        PendingRollbackError(
            "This Session's transaction has been rolled back due to a previous exception "
            "during flush. Original exception was: UPDATE statement on table 'data_tables' "
            "expected to update 1 row(s); 0 were matched."
        )
    )
    assert "data_tables" not in message and "Session" not in message
    assert message


def test_an_unexpected_error_written_for_people_is_kept():
    readable = "The roster sheet has no Email column."
    assert unexpected_failure_message(ValueError(readable)) == readable


@pytest.mark.parametrize(
    "exc", [RuntimeError(), KeyError("target_datatable_id"), AttributeError("'NoneType' object")]
)
def test_an_unexpected_error_with_nothing_for_a_person_says_something_went_wrong(exc):
    assert unexpected_failure_message(exc) == public_errors.INTERNAL


def test_an_unexpected_error_with_known_advice_keeps_it():
    advice = public_errors.advice_for_kind("TimeoutError")
    assert advice is not None
    assert unexpected_failure_message(TimeoutError("pool")) == advice


@pytest.mark.parametrize(
    ("module_path", "function_name", "kind"),
    [
        ("backend.core.transforms.sql.executor", "execute_sql_transform", "sql"),
        ("backend.core.transforms.execution.python", "execute_python_transform", "python"),
    ],
)
def test_every_run_of_a_transform_takes_its_write_lock(
    monkeypatch, module_path, function_name, kind
):
    """The API, scheduler and agents call the executors directly, not the pipeline."""
    import importlib

    from backend.core.ops import spend_gate

    module = importlib.import_module(module_path)
    transform = Transform(
        project_id=uuid.uuid4(),
        display_name="Master roster",
        kind=kind,
        source_code="SELECT 1",
        updated_at=utcnow(),
        inputs=[],
    )
    held: list[uuid.UUID] = []

    def hold(_session, transform_id):
        held.append(transform_id)
        raise _Stop

    monkeypatch.setattr(spend_gate, "assert_metered_quota", lambda *_a, **_k: None)
    monkeypatch.setattr(module, "hold_transform_write", hold)
    with pytest.raises(_Stop):
        getattr(module, function_name)(MagicMock(), transform)
    assert held == [transform.id]

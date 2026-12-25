"""Connector progress never waits on a run an advance has locked.

A live source reports progress every window while advances of the same run
lock the run and then write its nodes. The progress mirror used to write the
node and then the run, the opposite order, and the two deadlocked.
"""

from __future__ import annotations

import time
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.pipelines.enums import ManagedPipelineNodeType, ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.tests.integration.tabular.test_materialization_preparation_progress_lock import (
    committed_project,  # noqa: F401 - shared real-connection fixture
)
from backend.workers.connectors.progress import update_pipeline_connector_progress

pytestmark = pytest.mark.integration

NODE_KEY = "read_live_data"


def _running_stream_run(session: Session, project) -> ManagedPipelineRun:
    definition = ManagedPipelineDefinition(project_id=project.id, name="Live pipeline")
    session.add(definition)
    session.flush()
    node = ManagedPipelineNode(
        definition_id=definition.id,
        project_id=project.id,
        node_key=NODE_KEY,
        node_type=ManagedPipelineNodeType.CONNECTOR_SYNC.value,
        display_name="Gateway",
    )
    run = ManagedPipelineRun(
        project_id=project.id,
        definition_id=definition.id,
        definition_version=1,
        run_key=f"stream:{uuid.uuid4()}",
        trigger_reason="stream",
        status=ManagedPipelineRunStatus.RUNNING.value,
    )
    session.add(node)
    session.add(run)
    session.flush()
    session.add(
        ManagedPipelineRunNode(
            run_id=run.id,
            definition_id=definition.id,
            node_id=node.id,
            project_id=project.id,
            node_key=NODE_KEY,
            node_type=node.node_type,
            status=ManagedPipelineRunStatus.RUNNING.value,
            counts={},
        )
    )
    session.commit()
    return run


def _phase(engine, run_id: uuid.UUID) -> object:
    with Session(engine) as session:
        return session.execute(
            text(
                "SELECT counts->>'phase' FROM managed_pipeline_run_nodes "
                "WHERE run_id = :run AND node_key = :key"
            ),
            {"run": run_id, "key": NODE_KEY},
        ).scalar_one()


def test_progress_skips_a_locked_run_and_writes_once_it_is_free(
    engine,
    committed_project,  # noqa: F811
) -> None:
    session, project = committed_project
    run = _running_stream_run(session, project)

    @contextmanager
    def factory():
        with Session(engine) as independent:
            independent.execute(text("SET LOCAL lock_timeout = '2s'"))
            yield independent

    def report(phase: str) -> None:
        update_pipeline_connector_progress(
            job_id=uuid.uuid4(),
            dispatch_context={
                "source": "managed_pipeline",
                "pipeline_run_id": str(run.id),
                "pipeline_node_key": NODE_KEY,
            },
            counts={"rows": 1},
            phase=phase,
            phase_label=phase,
            session_factory=factory,
        )

    with Session(engine) as advance:
        advance.execute(
            text("SELECT id FROM managed_pipeline_runs WHERE id = :id FOR UPDATE"), {"id": run.id}
        )
        started = time.monotonic()
        report("while_locked")
        assert time.monotonic() - started < 1.5
        advance.rollback()

    assert _phase(engine, run.id) is None
    report("after_release")
    assert _phase(engine, run.id) == "after_release"

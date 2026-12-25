"""A durable advance cannot execute after its project branch closes."""

import uuid
from contextlib import nullcontext

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.managed_pipelines.runs import execution
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import managed_pipelines as worker

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("status", "close_after_preflight"),
    [
        ("active", False),
        ("merging", False),
        ("merged", False),
        ("deleted", False),
        ("archived", False),
        pytest.param("deleted", True, id="deleted-after-preflight"),
    ],
)
def test_queued_worker_checks_current_branch_liveness(
    owner_engine, engine, access_fixture, monkeypatch, status, close_after_preflight
):
    project_id, tenant_id = access_fixture.project, access_fixture.tenant
    actor_id = uuid.UUID(access_fixture.principal.principal_id)
    with Session(owner_engine) as session:
        branch = ProjectBranch(
            tenant_id=tenant_id,
            project_id=project_id,
            name="Queued pipeline " + uuid.uuid4().hex,
            created_by=actor_id,
        )
        session.add(branch)
        session.commit()
        branch_id = branch.id
        with selected_branch_scope(branch_id):
            definition = ManagedPipelineDefinition(
                tenant_id=tenant_id,
                project_id=project_id,
                name="Queued pipeline",
                owner_id=actor_id,
            )
            session.add(definition)
            session.flush()
            run = ManagedPipelineRun(
                tenant_id=tenant_id,
                project_id=project_id,
                definition_id=definition.id,
                definition_version=1,
                run_key="queued:" + uuid.uuid4().hex,
                trigger_reason="manual",
                status="pending",
                actor_id=actor_id,
            )
            session.add(run)
            session.flush()
            node = ManagedPipelineRunNode(
                tenant_id=tenant_id,
                project_id=project_id,
                definition_id=definition.id,
                run_id=run.id,
                node_key="outbound",
                node_type="notification",
                status="pending",
            )
            session.add(node)
            session.commit()
            run_id, node_id = run.id, node.id
        branch.status = "active" if close_after_preflight else status
        branch.archived_at = (
            utcnow() if not close_after_preflight and status in {"deleted", "archived"} else None
        )
        session.add(branch)
        session.commit()

    advanced, refreshed = [], []

    def advance(session, *, run_id, **kwargs):
        # The entry check holds the branch until this advance commits, so a
        # concurrent closure cannot pass between admission and dispatch.
        with Session(owner_engine) as writer:
            writer.execute(text("SET LOCAL lock_timeout='50ms'"))
            with pytest.raises(OperationalError) as blocked:
                writer.execute(
                    text("UPDATE project_branches SET status='deleted' WHERE id=:id"),
                    {"id": branch_id},
                )
            assert blocked.value.orig.pgcode == "55P03"
        advanced.append(run_id)
        return session.get(ManagedPipelineRun, run_id)

    def refresh():
        refreshed.append(True)
        if close_after_preflight:
            with owner_engine.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE project_branches SET status='deleted',archived_at=now() "
                        "WHERE id=:id"
                    ),
                    {"id": branch_id},
                )

    monkeypatch.setattr(
        worker._runtime,
        "get_session",
        lambda: Session(engine if get_access_principal() is not None else owner_engine),
    )
    monkeypatch.setattr(worker, "_refresh_settings", refresh)
    monkeypatch.setattr(worker, "hold_drain_lease", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(execution, "advance_pipeline_run", advance)
    with selected_branch_scope(branch_id):
        worker.advance_managed_pipeline_run.fn(str(run_id), str(actor_id), str(branch_id))
        with Session(owner_engine) as session:
            run = session.get(ManagedPipelineRun, run_id)
            node = session.get(ManagedPipelineRunNode, node_id)
            if status == "active":
                assert advanced == [run_id] and refreshed == [True]
                assert run.status == node.status == "pending"
            else:
                assert advanced == []
                assert refreshed == ([True] if close_after_preflight else [])
                assert run.status == node.status == "failed"
                assert run.completed_at and node.completed_at
                assert "project branch is no longer active" in run.terminal_error_summary
        if status != "active":
            # Redelivery keeps the same terminal state and never starts work.
            worker.advance_managed_pipeline_run.fn(str(run_id), str(actor_id), str(branch_id))
            assert advanced == []
            assert refreshed == ([True] if close_after_preflight else [])

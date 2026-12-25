"""Shared benchmark control-plane jobs cannot execute in a checked-out branch."""

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.models.project_branches import ProjectBranch
from backend.modules.permissions.data_access.aggregate_jobs import cancel_job, enqueue_approval
from backend.tests.integration.access.test_access_aggregate_worker import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_access_aggregate_worker import benchmark as benchmark
from backend.tests.integration.access.test_access_aggregate_worker import run_job, system_scope
from backend.workers import access_aggregates as worker

pytestmark = pytest.mark.integration


def test_enqueue_cancel_and_actual_actor_require_main(owner_engine, benchmark):
    f, actor, rule, _ = benchmark
    with Session(owner_engine) as session:
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Review branch")
        session.add(branch)
        session.commit()
        branch_id = branch.id
        with (
            selected_branch_scope(branch_id),
            pytest.raises(BranchScopeViolation, match="benchmark"),
        ):
            enqueue_approval(session, f.project, rule, 1, actor)
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_aggregate_jobs WHERE project_id=:p"),
                {"p": f.project},
            )
            == 0
        )
        job = enqueue_approval(session, f.project, rule, 1, actor)
        identifier = job.id
        session.commit()
        with (
            selected_branch_scope(branch_id),
            pytest.raises(BranchScopeViolation, match="benchmark"),
        ):
            cancel_job(session, f.project, rule, identifier, actor)
    with system_scope(), selected_branch_scope(branch_id):
        with pytest.raises(BranchScopeViolation, match="benchmark"):
            worker.run_access_aggregate.fn(str(identifier))
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT status FROM access_aggregate_jobs WHERE id=:id"), {"id": identifier}
            )
            == "queued"
        )
    assert run_job(owner_engine, benchmark, "approve") == identifier

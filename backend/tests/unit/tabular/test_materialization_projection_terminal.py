"""Terminal materialization transitions close owned projections atomically."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from backend.api.admin_ontology.projection_runs.contracts import ProjectionRunCountsRead
from backend.api.admin_ontology.projection_runs.serializers import to_list_item
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.projection.async_runs import claim_materialization_run, fail_run
from backend.modules.ontology.projection.materialization_projection_terminal import (
    close_terminal_materialization_projection,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    cancel_run,
    request_run_cancellation,
)
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run
from backend.workers.tabular_materialization_retry import preserve_database_retry


def _timeout_error(message: str) -> DBAPIError:
    original = Exception(message)
    original.sqlstate = "57014"
    original.diag = SimpleNamespace(message_primary="canceling statement due to statement timeout")
    return DBAPIError("SQL", {}, original)


def _projection(session, run, **overrides):
    values = dict(
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        project_branch_id=run.project_branch_id,
        source_asset_kind="datatable",
        source_asset_id=run.datatable_id,
        projector_id=f"tabular_entity_projector:{run.mapping_id}",
        write_scope=f"tabular_entity_projector:{run.mapping_id}:entity_type:team",
        metadata_json={
            "tabular_materialization_run_id": str(run.id),
            "mapping_id": str(run.mapping_id),
        },
        stage_statuses={
            "entity_projection": {"status": "completed", "rows": 450000},
            "stale_cleanup": {"status": "running", "phase": "lookup"},
            "profiles": {"status": "pending"},
        },
    )
    row = OntologyProjectionRun(**{**values, **overrides})
    with selected_branch_scope(row.project_branch_id):
        session.add(row)
        session.commit()
    return row


@pytest.mark.parametrize("transition", ["fail", "cancel", "queued_cancel"])
def test_terminal_closes_projection_without_counting_outputs(
    db_session,
    session_factory,
    project,
    transition,
):
    run = _queued_run(db_session, project)
    projection = _projection(db_session, run)
    claim = None
    if transition != "queued_cancel":
        claim = claim_materialization_run(db_session, run_id=run.id)
        db_session.commit()
    statements = []

    def observe(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    event.listen(db_session.get_bind(), "before_cursor_execute", observe)
    try:
        if transition == "fail":
            fail_run(
                session_factory,
                run_id=run.id,
                lease_token=claim.lease_token,
                message="original database timeout\n" + "full evidence " * 1000,
            )
        elif transition == "cancel":
            cancel_run(session_factory, run_id=run.id, lease_token=claim.lease_token)
        else:
            run.error = "statement timed out; retry queued"
            run.failure_kind = "error"
            db_session.commit()
            request_run_cancellation(db_session, run=run)
            db_session.commit()
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", observe)
    db_session.refresh(run)
    db_session.refresh(projection)
    assert projection.status == "failed"
    assert projection.completed_at == run.completed_at
    assert projection.failure_summary == (run.error or f"Materialization {run.status}")
    assert projection.metadata_json["materialization_terminal_status"] == run.status
    if transition != "fail":
        assert projection.failure_summary.startswith("cancelled by operator")
        assert projection.metadata_json["materialization_failure_kind"] is None
    assert projection.stage_statuses["entity_projection"] == {"status": "completed", "rows": 450000}
    assert projection.stage_statuses["stale_cleanup"] == {"status": "failed", "phase": "lookup"}
    assert projection.stage_statuses["profiles"]["status"] == "skipped"
    assert projection.entity_count is None
    assert projection.relationship_count is None
    assert not to_list_item(
        projection, counts=ProjectionRunCountsRead(), source_label="Source"
    ).counts_stamped
    assert not any("count(" in query.lower() for query in statements)


def test_stale_worker_and_queued_timeout_retry_keep_projection_running(
    db_session,
    session_factory,
    project,
):
    run = _queued_run(db_session, project)
    projection = _projection(db_session, run)
    claim = claim_materialization_run(db_session, run_id=run.id)
    db_session.commit()
    fail_run(session_factory, run_id=run.id, lease_token=uuid.uuid4(), message="zombie")
    db_session.refresh(projection)
    assert projection.status == "running"
    assert preserve_database_retry(
        session_factory,
        run_id=run.id,
        lease_token=claim.lease_token,
        error=_timeout_error("timeout"),
    )
    close_terminal_materialization_projection(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(projection)
    assert projection.status == "running"
    assert projection.completed_at is None
    next_claim = claim_materialization_run(db_session, run_id=run.id)
    db_session.commit()
    fail_run(
        session_factory,
        run_id=run.id,
        lease_token=next_claim.lease_token,
        message="second timeout exhausted retry",
    )
    db_session.refresh(projection)
    assert projection.status == "failed"
    assert projection.failure_summary == "second timeout exhausted retry"


@pytest.mark.parametrize(
    "mismatch", ["branch", "tenant", "project", "source", "mapping", "projector", "terminal"]
)
def test_terminal_transition_does_not_close_unowned_or_terminal_projection(
    db_session,
    session_factory,
    project,
    mismatch,
):
    run = _queued_run(db_session, project)
    owned = _projection(db_session, run)
    overrides = {}
    if mismatch == "branch":
        branch = ProjectBranch(
            project_id=project.id, tenant_id=project.tenant_id, name="Other", clock_at=utcnow()
        )
        db_session.add(branch)
        db_session.commit()
        overrides["project_branch_id"] = branch.id
    elif mismatch == "tenant":
        overrides["tenant_id"] = uuid.uuid4()
    elif mismatch == "project":
        from backend.models.projects.projects import Project

        other = Project(name="Other", tenant_id=project.tenant_id, owner_id=project.owner_id)
        db_session.add(other)
        db_session.commit()
        overrides["project_id"] = other.id
    elif mismatch == "source":
        overrides["source_asset_id"] = uuid.uuid4()
    elif mismatch == "mapping":
        overrides["metadata_json"] = {
            "tabular_materialization_run_id": str(run.id),
            "mapping_id": str(uuid.uuid4()),
        }
    elif mismatch == "projector":
        overrides["projector_id"] = "other_projector"
    else:
        overrides.update(status="completed", entity_count=123)
    other = _projection(db_session, run, **overrides)
    claim = claim_materialization_run(db_session, run_id=run.id)
    db_session.commit()
    fail_run(session_factory, run_id=run.id, lease_token=claim.lease_token, message="exact error")
    db_session.refresh(owned)
    with selected_branch_scope(overrides.get("project_branch_id")):
        db_session.refresh(other)
    assert owned.status == "failed"
    assert other.status == ("completed" if mismatch == "terminal" else "running")
    assert other.failure_summary is None


def test_cancel_refreshes_queued_snapshot_after_a_worker_claim(db_session, project):
    run = _queued_run(db_session, project)
    projection = _projection(db_session, run)
    token = uuid.uuid4()
    # Simulate a committed claim unseen by the request's existing ORM snapshot.
    db_session.execute(
        text("""
        UPDATE tabular_ontology_materialization_runs
        SET status='running', lease_token=:token WHERE id=:id
    """),
        {"token": token, "id": run.id},
    )
    assert run.status == "queued"
    request_run_cancellation(db_session, run=run)
    assert run.status == "running"
    assert run.lease_token == token
    assert run.cancel_requested_at is not None
    db_session.refresh(projection)
    assert projection.status == "running"


@pytest.mark.parametrize("legacy_stages", [None, [], "legacy stage"])
def test_legacy_stage_shape_does_not_prevent_failure_recording(
    db_session,
    session_factory,
    project,
    legacy_stages,
):
    run = _queued_run(db_session, project)
    projection = _projection(db_session, run, stage_statuses=legacy_stages)
    claim = claim_materialization_run(db_session, run_id=run.id)
    db_session.commit()
    fail_run(
        session_factory,
        run_id=run.id,
        lease_token=claim.lease_token,
        message="original failure remains visible",
    )
    db_session.refresh(run)
    db_session.refresh(projection)
    assert run.status == projection.status == "failed"
    assert projection.failure_summary == "original failure remains visible"
    assert projection.stage_statuses == legacy_stages

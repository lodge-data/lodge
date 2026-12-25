"""The merge carries a promoted document's extraction run without clobbering Main's queue."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.asset_graph.dispatch.status import upsert_execution_status
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.integration.branches.branch_merge_helpers import commit_everything, merge, new_branch

pytestmark = pytest.mark.integration


def _run(session: Session, project: Project, document_id: uuid.UUID, status: str) -> None:
    upsert_execution_status(
        session,
        asset_key="entities",
        partition_key=str(document_id),
        source="extraction_batch",
        status=status,
        now=datetime.now(timezone.utc),
        tenant_id=project.tenant_id,
    )
    session.commit()


def _runs(session: Session, document_id: uuid.UUID) -> list[tuple[str, uuid.UUID | None]]:
    return sorted(
        (row.status, row.project_branch_id)
        for row in session.exec(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.partition_key) == str(document_id))
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def test_mains_live_extraction_keeps_its_key_and_the_branch_run_stays_behind(
    db_session: Session, project: Project
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Scouting report",
        source_path="scouting.txt",
        processing_status="complete",
        chunk_count=1,
    )
    db_session.add(document)
    db_session.commit()
    _run(db_session, project, document.id, AssetGraphExecutionStatus.QUEUED)
    main_run = db_session.exec(
        select(AssetGraphExecution).where(
            col(AssetGraphExecution.partition_key) == str(document.id)
        )
    ).one()
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, document, resource_kind="document", display_name="Scouting report"
        )
        working.title = "Scouting report, revised"
        db_session.add(working)
        db_session.commit()
        working_id = working.id
        _run(db_session, project, working_id, AssetGraphExecutionStatus.SUCCEEDED)
    commit_everything(db_session, branch)

    report = merge(db_session, branch)

    assert report["entity_facts"]["extraction_runs"] == 0
    assert report["entity_facts"]["extraction_runs.adopted"] == 0
    assert _runs(db_session, document.id) == [(AssetGraphExecutionStatus.QUEUED, None)]
    assert db_session.get(AssetGraphExecution, main_run.id) is not None
    assert _runs(db_session, working_id) == [(AssetGraphExecutionStatus.SUCCEEDED, branch.id)]


@pytest.mark.parametrize("edited_after_run", [False, True])
def test_a_run_is_carried_as_current_only_if_it_was_current_on_the_branch(
    db_session: Session, project: Project, edited_after_run: bool
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Depth chart",
        source_path="depth.txt",
        processing_status="complete",
        chunk_count=1,
    )
    db_session.add(document)
    db_session.commit()
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, document, resource_kind="document", display_name="Depth chart"
        )
        working.title = "Depth chart, week 2"
        db_session.add(working)
        db_session.commit()
        working_id = working.id
        _run(db_session, project, working_id, AssetGraphExecutionStatus.SUCCEEDED)
        if edited_after_run:
            working = db_session.get(Document, working_id)
            working.title = "Depth chart, week 3"
            db_session.add(working)
            db_session.commit()
    branch_finished = db_session.exec(
        select(AssetGraphExecution.last_finished_at)
        .where(col(AssetGraphExecution.partition_key) == str(working_id))
        .execution_options(include_all_project_branches=True)
    ).one()
    commit_everything(db_session, branch)

    merge(db_session, branch)

    db_session.expire_all()
    carried = db_session.exec(
        select(AssetGraphExecution).where(
            col(AssetGraphExecution.partition_key) == str(document.id)
        )
    ).one()
    merged_document = db_session.get(Document, document.id)
    assert merged_document is not None and carried.last_finished_at is not None
    # A run older than the branch's last edit stays stale; a current one is
    # carried as current, with the branch's own finish time kept.
    assert (carried.last_finished_at < merged_document.updated_at) is edited_after_run
    recorded_finish = datetime.fromisoformat(carried.telemetry["branch_finished_at"])
    assert recorded_finish.replace(tzinfo=None) == branch_finished.replace(tzinfo=None)

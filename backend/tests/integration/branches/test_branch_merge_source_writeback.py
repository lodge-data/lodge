"""An edit made on a branch reaches its Google Sheet cell when the branch merges.

The sheet is faked in memory (``sheet_world``); the branch, its commit and
the layered merge run for real, so these tests check what the sheet shows,
what Main shows, and the ledger, before and after the merge.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.tables.source_writebacks import (
    STATUS_NOT_WRITTEN,
    STATUS_QUEUED,
    STATUS_WRITTEN,
    SourceWriteback,
)
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.source_writeback.holds import HOLD_KEY
from backend.modules.ontology.source_writeback.plan import BRANCH_REASON
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    stage_changes,
)
from backend.modules.project_branches.merge import claim_branch_run, execute_branch_run
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]

REFUSE_UNWRITABLE = {"conflict": "refuse", "unwritable": "refuse"}


def _seed(world: World, settings: dict[str, Any] | None = None) -> Any:
    values = ["A1", "Tovin Hall", "Logged", "fast"]
    world.sheet.put(3, values)
    world.rows[world.sheet_table.id] = [world.sheet_row(3, values)]
    mapping = sheet_world.mapping(
        world.session, world.project, world.sheet_table, settings=settings
    )
    sheet_world.materialize(world, mapping)
    return mapping


def _branch(world: World) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=world.project.tenant_id,
        project_id=world.project.id,
        name="Stage edits",
        clock_at=datetime.now(timezone.utc),
    )
    world.session.add(branch)
    world.session.commit()
    return branch


def _edit_on_branch(world: World, branch: ProjectBranch, **properties: Any) -> None:
    main = sheet_world.site(world)
    with selected_branch_scope(branch.id):
        working = ensure_branch_entity(world.session, main)
        apply_action_writeback(
            world.session,
            working,
            properties=properties,
            authority="system",
            actor_id=None,
            operation_run_id=None,
        )
        world.session.commit()


def _merge(world: World, branch: ProjectBranch) -> dict[str, Any]:
    session = world.session
    with selected_branch_scope(branch.id):
        changes = session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .execution_options(include_all_project_branches=True)
        ).all()
        stage_changes(session, branch=branch, changes=changes, staged=True, actor_id=None)
        commit_staged_changes(session, branch=branch, actor_id=None, message="Stage edits")
        session.commit()
        run = enqueue_branch_run(session, branch=branch, action="merge", actor_id=None)
        session.commit()
        claimed = claim_branch_run(session, run_id=run.id)
        assert claimed is not None
        report = execute_branch_run(session, run=claimed)
    session.expire_all()
    return report


def _ledger(world: World) -> list[SourceWriteback]:
    world.session.expire_all()
    return list(
        world.session.exec(
            select(SourceWriteback)
            .where(SourceWriteback.project_id == world.project.id)
            .order_by(col(SourceWriteback.created_at))
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def _main_ledger(world: World) -> list[SourceWriteback]:
    return [row for row in _ledger(world) if row.project_branch_id is None]


def test_a_branch_edit_is_kept_until_the_merge_then_written_to_the_sheet(world: World) -> None:
    _seed(world)
    branch = _branch(world)

    _edit_on_branch(world, branch, stage="Scheduled")

    assert world.sheet.cell(3, "stage") == "Logged"
    waiting = [row for row in _ledger(world) if row.project_branch_id == branch.id]
    assert [(row.status, row.reason) for row in waiting] == [(STATUS_NOT_WRITTEN, BRANCH_REASON)]
    assert waiting[0].location is not None and "C3" in waiting[0].location
    assert waiting[0].read_value == "Logged"
    assert waiting[0].source_value == "Scheduled"
    assert waiting[0].lodge_value == "Scheduled"
    assert waiting[0].connector_type == "google_drive"

    from backend.modules.ontology.source_writeback.ledger import (
        branch_pending_writebacks,
        source_urls_for_writebacks,
    )

    pending = branch_pending_writebacks(
        world.session,
        project_id=world.project.id,
        branch_id=branch.id,
        entity_ids=[waiting[0].entity_id],
    )
    assert len(pending[waiting[0].entity_id]) == 1
    assert pending[waiting[0].entity_id][0].location == waiting[0].location
    urls = source_urls_for_writebacks(world.session, pending[waiting[0].entity_id])
    assert urls[waiting[0].id].startswith("https://docs.google.com/spreadsheets/d/")

    report = _merge(world, branch)

    assert world.sheet.cell(3, "stage") == "Scheduled"
    assert report["source_writeback"] == {"status": "done", "written": 1}
    assert [row.status for row in _main_ledger(world)] == [STATUS_WRITTEN]
    assert all(
        row.resolved_at is not None for row in _ledger(world) if row.project_branch_id == branch.id
    )
    entity = sheet_world.site(world)
    assert entity.properties["stage"] == "Scheduled"


def test_a_sheet_changed_after_the_branch_edit_is_a_conflict_at_merge(world: World) -> None:
    _seed(world)
    branch = _branch(world)
    _edit_on_branch(world, branch, stage="Scheduled")
    world.sheet.put(3, ["A1", "Tovin Hall", "Closed", "fast"])

    report = _merge(world, branch)

    assert world.sheet.cell(3, "stage") == "Closed"
    assert report["source_writeback"] == {"status": "done", "refused": 1}
    # Main keeps the merged value held against the source; the next sync settles it.
    assert HOLD_KEY in sheet_world.site(world).properties
    assert all(
        row.resolved_at is not None for row in _ledger(world) if row.project_branch_id is not None
    )


def test_a_mapping_that_refuses_unwritable_edits_still_accepts_a_writable_branch_edit(
    world: World,
) -> None:
    _seed(world, settings=REFUSE_UNWRITABLE)
    branch = _branch(world)

    _edit_on_branch(world, branch, stage="Scheduled")

    assert world.sheet.cell(3, "stage") == "Logged"
    report = _merge(world, branch)
    assert world.sheet.cell(3, "stage") == "Scheduled"
    assert report["source_writeback"]["written"] == 1


def test_a_retried_merge_finishes_the_write_back_it_did_not_finish(world: World) -> None:
    from backend.models.project_branches import ProjectBranchMergeRun

    _seed(world)
    branch = _branch(world)
    _edit_on_branch(world, branch, stage="Scheduled")
    report = _merge(world, branch)
    assert report["source_writeback"]["written"] == 1
    run = world.session.exec(
        select(ProjectBranchMergeRun)
        .where(ProjectBranchMergeRun.branch_id == branch.id)
        .order_by(col(ProjectBranchMergeRun.created_at).desc())
        .execution_options(include_all_project_branches=True)
    ).first()
    assert run is not None
    # Nothing is left waiting, so a replay of the stage writes nothing again.
    with selected_branch_scope(branch.id):
        from backend.modules.ontology.source_writeback.merge_writeback import (
            write_back_merged_edits,
        )

        again = write_back_merged_edits(
            world.session,
            project_id=world.project.id,
            branch_id=branch.id,
            residual_branch_id=None,
            resolved_by=None,
        )
    assert again == {}
    assert len(world.sheet.batches) == 1


def test_a_branch_merged_before_lodge_may_edit_the_sheet_queues_its_edit_on_main(
    world: World,
) -> None:
    from backend.models.connectors.accounts import ConnectorAccount
    from backend.modules.ontology.source_writeback.merge_writeback import (
        write_back_waiting_edits,
    )

    _seed(world)
    login = ConnectorAccount(
        tenant_id=world.project.tenant_id,
        connector_type="google_drive",
        display_name="Google Drive",
        credentials_encrypted="unread",
        allowed_actions=["read"],
        audience="tenant",
    )
    world.session.add(login)
    world.connector.account_id = login.id
    world.session.add(world.connector)
    world.session.commit()
    branch = _branch(world)
    _edit_on_branch(world, branch, stage="Scheduled")

    report = _merge(world, branch)

    assert report["source_writeback"] == {"status": "done", "queued": 1}
    assert world.sheet.cell(3, "stage") == "Logged"
    queued = [row for row in _main_ledger(world) if row.resolved_at is None]
    assert [row.status for row in queued] == [STATUS_QUEUED]
    assert queued[0].reason == "Lodge can read this sheet but not edit it."

    login.allowed_actions = ["read", "google_drive.Row.update"]
    world.session.add(login)
    world.session.commit()
    assert write_back_waiting_edits(world.session, limit=10) == {"written": 1}
    assert world.sheet.cell(3, "stage") == "Scheduled"
    assert all(
        row.resolved_at is not None
        for row in _ledger(world)
        if row.status in (STATUS_NOT_WRITTEN, STATUS_QUEUED)
    )

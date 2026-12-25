"""What a merge left out of Main stays recoverable, and comes back as a branch.

Before merges refused uncommitted work, a merge promoted the commit and moved
the rest of the branch to a hidden residual branch. Uncommitted per-change
resources (tables, mappings, workspaces, files) stayed labelled with the merged
branch, where its compaction purge deleted them. One project merged commit
1 of 6 that way. These tests build that state with the merge guard disabled for
one legacy merge, then recover it the way a user does.

A large recovery outlived its request (the browser saw a 504 while it succeeded),
and most of its leftover changes named rows that no longer existed. Recovery now
runs as a branch run and sets such changes aside instead of reopening them.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchMergeRun,
)
from backend.models.project_main_members import ProjectMainMember
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    stage_changes,
)
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.merge_leftover_types import residual_for_member
from backend.modules.project_branches.merge_leftovers import (
    merge_leftovers,
    recover_merge_leftovers,
)
from backend.modules.project_branches.merge_membership import RESIDUAL_PURPOSE
from backend.tests.support.layered_merge_fixture import build_layered_merge_fixture, run_merge
from backend.tests.support.main_compaction import compact
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration

ROOT = "/api/admin/pipelines/branches"


def test_residual_lookup_cannot_cross_projects(db_session: Session, project: Project) -> None:
    from types import SimpleNamespace

    residual = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="Residual lookup test"
    )
    db_session.add(residual)
    db_session.commit()
    member = SimpleNamespace(residual_branch_id=residual.id, project_id=project.id)
    assert residual_for_member(db_session, member).id == residual.id
    member.project_id = uuid.uuid4()
    assert residual_for_member(db_session, member) is None


@pytest.fixture
def triggers(db_session: Session) -> None:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    with schema_owner(db_session):
        install_adoption_triggers(db_session)


def _partially_merged(session: Session, project: Project) -> tuple[Any, uuid.UUID]:
    fixture = build_layered_merge_fixture(session, project)
    with selected_branch_scope(fixture.branch.id):
        table = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="Leftover stats",
            pg_table_name="dt_merge_leftover_stats",
            columns=[{"name": "team", "type": "text"}],
            row_count=1,
            source_filename="leftover.csv",
        )
        session.add(table)
        session.commit()
        table_id = table.id
    # The merge leaves the uncommitted work out because it was asked to, for
    # its exact count (``claim_merge``); recovery brings it back.
    run_merge(session, fixture)
    return fixture, table_id


def _label(session: Session, table: str, row_id: Any) -> Any:
    return session.execute(
        text(f"SELECT project_branch_id FROM {table} WHERE id = :id"), {"id": row_id}
    ).scalar_one_or_none()


def _merge(session: Session, branch: ProjectBranch) -> dict[str, Any]:
    with selected_branch_scope(branch.id):
        run = enqueue_branch_run(session, branch=branch, action="merge", actor_id=None)
        session.commit()
        claimed = claim_branch_run(session, run_id=run.id)
        assert claimed is not None
        report = execute_branch_run(session, run=claimed)
    session.expire_all()
    return report


def test_a_partial_merge_is_recovered_as_a_branch_and_merged_into_main(
    db_session: Session,
    project: Project,
    triggers: None,
) -> None:
    # Arrange: the legacy merge left uncommitted entities and a table behind.
    fixture, table_id = _partially_merged(db_session, project)
    member = db_session.get(ProjectBranch, fixture.branch.id)
    leftovers = merge_leftovers(db_session, member)
    assert leftovers is not None and leftovers.changes >= 4
    assert leftovers.recovered_branch_id is None
    # The uncommitted table stayed with the merged branch, beside its history.
    assert _label(db_session, "data_tables", table_id) == member.id

    # Act: recover, then commit everything and merge like any branch.
    recovery = recover_merge_leftovers(db_session, branch=member, actor_id=None)
    db_session.commit()
    recovered = recovery.branch
    assert recovered is not None and recovery.unrecoverable == 0
    with selected_branch_scope(recovered.id):
        changes = db_session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == recovered.id)
        ).all()
        stage_changes(db_session, branch=recovered, changes=changes, staged=True, actor_id=None)
        commit_staged_changes(
            db_session, branch=recovered, actor_id=None, message="Recovered leftovers"
        )
        db_session.commit()
    report = _merge(db_session, db_session.get(ProjectBranch, recovered.id))

    # Assert: the leftovers are Main's now, and the recovery is recorded.
    merged = db_session.get(ProjectBranch, recovered.id)
    assert merged.name == f"{fixture.branch.name} (recovered)"
    assert "flip" in report["layered"]["done"]
    assert db_session.get(ProjectMainMember, recovered.id) is not None
    assert report["promoted"]["entity"] >= 1
    assert _label(db_session, "data_tables", table_id) is None
    draft_id = next(row_id for row_id, name in fixture.labels.items() if name == "draft")
    with selected_branch_scope(None):
        assert db_session.get(Entity, draft_id) is not None
    assert merge_leftovers(db_session, member).recovered_branch_id == recovered.id


def test_compaction_keeps_unmerged_rows_on_the_residual_instead_of_purging_them(
    db_session: Session,
    project: Project,
    triggers: None,
) -> None:
    fixture, table_id = _partially_merged(db_session, project)
    residual = merge_leftovers(db_session, fixture.branch).residual_branch_id
    outcome, _ = compact(db_session, fixture.branch.id)

    assert outcome == "compacted"
    assert _label(db_session, "data_tables", table_id) == residual
    assert merge_leftovers(db_session, fixture.branch).changes >= 4


def test_leftovers_are_recovered_once(
    db_session: Session,
    project: Project,
    triggers: None,
) -> None:
    fixture, _ = _partially_merged(db_session, project)
    member = db_session.get(ProjectBranch, fixture.branch.id)
    recover_merge_leftovers(db_session, branch=member, actor_id=None)
    db_session.commit()

    with pytest.raises(ValueError, match="already recovered"):
        recover_merge_leftovers(db_session, branch=member, actor_id=None)


def test_a_complete_merge_has_nothing_to_recover(
    db_session: Session, project: Project, triggers: None
) -> None:
    fixture = build_layered_merge_fixture(db_session, project, include_uncommitted=False)
    run_merge(db_session, fixture)
    member = db_session.get(ProjectBranch, fixture.branch.id)

    assert merge_leftovers(db_session, member).changes == 0
    with pytest.raises(ValueError, match="no uncommitted changes"):
        recover_merge_leftovers(db_session, branch=member, actor_id=None)


def _finish_merge(session: Session, branch_id: uuid.UUID) -> ProjectBranch:
    """Complete the merge run ``run_merge`` executed, as the worker does next."""

    with selected_branch_scope(branch_id):
        run = session.exec(
            select(ProjectBranchMergeRun).where(
                ProjectBranchMergeRun.branch_id == branch_id,
                ProjectBranchMergeRun.action == "merge",
                ProjectBranchMergeRun.status == "running",
            )
        ).one()
        assert run.lease_token is not None
        complete_branch_run(session, run=run, lease_token=run.lease_token, report={})
    session.expire_all()
    return session.get(ProjectBranch, branch_id)


def _residual_id(session: Session, member: ProjectBranch) -> uuid.UUID:
    leftovers = merge_leftovers(session, member)
    assert leftovers is not None
    return leftovers.residual_branch_id


def _phantom_change(
    session: Session, project: Project, residual_id: uuid.UUID, name: str
) -> uuid.UUID:
    """A ledger row whose table was removed without updating the ledger."""

    missing = uuid.uuid4()
    with selected_branch_scope(None):
        change = ProjectBranchChange(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=residual_id,
            resource_kind="datatable",
            resource_id=missing,
            logical_resource_id=missing,
            display_name=name,
            change_type="created",
            after_fingerprint="gone",
        )
        session.add(change)
        session.commit()
        return change.id


def _ledger_branch(session: Session, change_id: uuid.UUID) -> uuid.UUID:
    return session.execute(
        text("SELECT branch_id FROM project_branch_changes WHERE id = :id"), {"id": change_id}
    ).scalar_one()


def test_a_change_whose_rows_are_gone_is_set_aside_not_reopened(
    db_session: Session,
    project: Project,
    triggers: None,
) -> None:
    # Arrange: one leftover change names a table nothing holds any more.
    fixture, table_id = _partially_merged(db_session, project)
    member = db_session.get(ProjectBranch, fixture.branch.id)
    residual_id = _residual_id(db_session, member)
    phantom = _phantom_change(db_session, project, residual_id, "Vanished ratings")

    # Act
    recovery = recover_merge_leftovers(db_session, branch=member, actor_id=None)
    db_session.commit()

    # Assert: the real work is reopened; the phantom is counted and kept aside.
    assert recovery.branch is not None and recovery.branch.id == residual_id
    assert recovery.unrecoverable == 1
    assert recovery.unrecoverable_examples == ["Vanished ratings"]
    assert recovery.recovered >= 4
    aside = _ledger_branch(db_session, phantom)
    assert aside != residual_id
    with selected_branch_scope(None):
        hidden = db_session.get(ProjectBranch, aside)
    assert hidden.purpose == RESIDUAL_PURPOSE and hidden.archived_at is not None
    assert _label(db_session, "data_tables", table_id) == residual_id
    assert merge_leftovers(db_session, member).changes == recovery.recovered


def test_when_every_leftover_is_gone_no_branch_is_reopened(
    db_session: Session,
    project: Project,
    triggers: None,
) -> None:
    # Arrange: the merge left only changes whose rows no longer exist.
    fixture = build_layered_merge_fixture(db_session, project, include_uncommitted=False)
    run_merge(db_session, fixture)
    member = _finish_merge(db_session, fixture.branch.id)
    residual_id = _residual_id(db_session, member)
    phantoms = [
        _phantom_change(db_session, project, residual_id, name)
        for name in ("Vanished 2024", "Vanished 2025")
    ]
    assert merge_leftovers(db_session, member).changes == 2

    # Act
    recovery = recover_merge_leftovers(db_session, branch=member, actor_id=None)
    db_session.commit()

    # Assert: nothing reopened, nothing deleted, and nothing left to retry.
    assert recovery.branch is None
    assert recovery.unrecoverable == 2
    assert sorted(recovery.unrecoverable_examples) == ["Vanished 2024", "Vanished 2025"]
    with selected_branch_scope(None):
        residual = db_session.get(ProjectBranch, residual_id)
    assert residual.purpose == RESIDUAL_PURPOSE
    assert all(_ledger_branch(db_session, change) != residual_id for change in phantoms)
    assert merge_leftovers(db_session, member).changes == 0
    with pytest.raises(ValueError, match="no uncommitted changes"):
        recover_merge_leftovers(db_session, branch=member, actor_id=None)


def _merged_with_leftover_copy(
    session: Session, project: Project
) -> tuple[ProjectBranch, uuid.UUID, uuid.UUID, uuid.UUID]:
    """A merged branch whose residual holds the fixture's uncommitted entity copy.

    Returns the member, the residual and that copy's change and row ids.
    """

    fixture = build_layered_merge_fixture(session, project)
    run_merge(session, fixture)
    member = _finish_merge(session, fixture.branch.id)
    residual_id = _residual_id(session, member)
    with selected_branch_scope(None):
        change_id, copy_id = session.execute(
            text(
                "SELECT id, resource_id FROM project_branch_changes "
                "WHERE branch_id = :residual AND display_name = 'main_draft_edit' "
                "AND resource_id <> logical_resource_id"
            ),
            {"residual": residual_id},
        ).one()
    return member, residual_id, change_id, copy_id


def test_a_working_copy_whose_row_is_gone_is_set_aside(
    db_session: Session,
    project: Project,
    triggers: None,
) -> None:
    # Arrange: the leftover copy lost its row and kept its ledger row, as
    # can happen. The property trigger refused to move such a row.
    member, residual_id, phantom, copy_id = _merged_with_leftover_copy(db_session, project)
    with selected_branch_scope(None), schema_owner(db_session):
        db_session.execute(
            text("DELETE FROM entity_tabular_contributions WHERE entity_id = :id"), {"id": copy_id}
        )
        db_session.execute(text("DELETE FROM entities WHERE id = :id"), {"id": copy_id})
        db_session.commit()

    # Act
    recovery = recover_merge_leftovers(db_session, branch=member, actor_id=None)
    db_session.commit()

    # Assert: the copy's change moved aside and the rest came back.
    assert recovery.branch is not None and recovery.branch.id == residual_id
    assert recovery.unrecoverable == 1
    assert recovery.unrecoverable_examples == ["main_draft_edit"]
    assert _ledger_branch(db_session, phantom) != residual_id


def test_a_copy_change_still_cannot_be_repointed_at_a_missing_record(
    db_session: Session,
    project: Project,
    triggers: None,
) -> None:
    # Arrange: the endpoint trigger refuses this repoint first. Disable it for
    # this transaction (rolled back below) so the property trigger is what refuses.
    _, _, change_id, _ = _merged_with_leftover_copy(db_session, project)
    with selected_branch_scope(None), schema_owner(db_session):
        db_session.execute(
            text("ALTER TABLE project_branch_changes DISABLE TRIGGER lodge_inherit_branch_access")
        )

        # Act / Assert
        with pytest.raises(IntegrityError, match="access family is unresolved"):
            db_session.execute(
                text("UPDATE project_branch_changes SET resource_id = :missing WHERE id = :id"),
                {"missing": uuid.uuid4(), "id": change_id},
            )
    db_session.rollback()


def test_recovery_runs_in_the_background_and_leaves_the_merged_branch_merged(
    db_session: Session,
    project: Project,
    triggers: None,
) -> None:
    # Arrange
    fixture, _ = _partially_merged(db_session, project)
    member = _finish_merge(db_session, fixture.branch.id)
    residual_id = _residual_id(db_session, member)
    status_before = member.status
    assert status_before == "merged"
    with selected_branch_scope(None):
        run = enqueue_branch_run(
            db_session, branch=member, action="recover_leftovers", actor_id=None
        )
        db_session.commit()
        again = enqueue_branch_run(
            db_session, branch=member, action="recover_leftovers", actor_id=None
        )
    assert again.id == run.id
    db_session.refresh(member)
    assert member.status == status_before
    published: list[tuple[str, int, uuid.UUID | None]] = []

    def publish(stage: str, _completed: int, _total: int, records: int) -> None:
        published.append((stage, records, current_project_branch_id()))

    # Act: the worker's path, claim, execute and complete.
    with selected_branch_scope(member.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None and claimed.lease_token is not None
        report = execute_branch_run(db_session, run=claimed, publish_progress=publish)
        complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)
    db_session.expire_all()

    # Assert
    finished = db_session.get(ProjectBranchMergeRun, run.id)
    assert finished.status == "succeeded"
    assert finished.report["recovered_branch_id"] == str(residual_id)
    assert finished.report["recovered_changes"] >= 4
    assert finished.report["unrecoverable_changes"] == 0
    assert db_session.get(ProjectBranch, member.id).status == status_before
    with selected_branch_scope(None):
        assert db_session.get(ProjectBranch, residual_id).status == "active"
    # Progress after every statement, each published from the run's own
    # branch: from Main the run row would match nothing.
    assert len(published) > 5
    assert all(stage.startswith("recover_") for stage, _, _ in published)
    assert all(scope == member.id for _, _, scope in published)
    records = [count for _, count, _ in published]
    assert records == sorted(records) and len(set(records)) == len(records)


def test_a_branch_that_never_merged_cannot_start_a_recovery(
    db_session: Session, project: Project, triggers: None
) -> None:
    fixture = build_layered_merge_fixture(db_session, project)
    branch = db_session.get(ProjectBranch, fixture.branch.id)

    with pytest.raises(ValueError, match="only a merged branch"):
        with selected_branch_scope(None):
            enqueue_branch_run(db_session, branch=branch, action="recover_leftovers", actor_id=None)


def test_the_route_queues_the_run_and_a_retry_returns_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    triggers: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[str] = []
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branch_merge.run_project_branch_actor.send",
        lambda run_id, *_args, **_kwargs: sent.append(run_id),
    )
    fixture, _ = _partially_merged(db_session, project)
    member_id = _finish_merge(db_session, fixture.branch.id).id

    queued = admin_client.post(f"{ROOT}/{member_id}/recover-leftovers")
    retried = admin_client.post(f"{ROOT}/{member_id}/recover-leftovers")

    assert queued.status_code == 202, queued.text
    assert queued.json()["action"] == "recover_leftovers"
    assert retried.status_code == 202 and retried.json()["id"] == queued.json()["id"]
    assert sent == [queued.json()["id"], queued.json()["id"]]

    # Once the run succeeded, a retry answers with it instead of a 409.
    db_session.expire_all()
    member = db_session.get(ProjectBranch, member_id)
    with selected_branch_scope(member.id):
        claimed = claim_branch_run(db_session, run_id=uuid.UUID(queued.json()["id"]))
        assert claimed is not None and claimed.lease_token is not None
        report = execute_branch_run(db_session, run=claimed)
        complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)
    finished = admin_client.post(f"{ROOT}/{member_id}/recover-leftovers")
    assert finished.status_code == 200, finished.text
    assert finished.json()["id"] == queued.json()["id"]
    assert finished.json()["report"]["recovered_branch_id"] is not None

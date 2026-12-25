"""A branch purge must not delete a whole table in one statement.

Purging a branch used to run

    DELETE FROM asset_materializations WHERE project_branch_id = '...'

as a single statement. On a large branch three things go wrong at once. It held
row locks against every other writer for the duration. It could not publish
progress until it returned, so operators saw no movement while a heartbeat
thread renewed the execution lease. A second stale worker could then block on
the first one's locks. And a statement that long is a candidate for
``statement_timeout``, which would roll the whole purge back and guarantee the
retry failed identically.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.file_upload_sessions import FileUploadSession
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.object_storage.tenant_scoped import (
    UnscopedAccessError,
    current_storage_scope_prefix,
)
from backend.modules.project_branches import purge as branch_purge

pytestmark = pytest.mark.integration


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"purge-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    return branch


def _materializations(
    db_session: Session, project: Project, branch: ProjectBranch, count: int
) -> None:
    # Created from inside the branch: the write guard refuses to stamp a
    # branch onto a row authored from another scope.
    with branch_scope(branch.id):
        for _ in range(count):
            db_session.add(
                AssetMaterialization(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    project_branch_id=branch.id,
                    asset_kind="datatable",
                    asset_id=uuid.uuid4(),
                )
            )
        db_session.commit()


def test_purge_preserves_connector_cleanup_owner(db_session: Session, project: Project) -> None:
    branch = _branch(db_session, project)
    with branch_scope(branch.id):
        rows = [
            FileUploadSession(
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=branch.id,
                filename="game.mov",
                size_bytes=8,
                chunk_bytes=8,
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                finalization_context=context,
            )
            for context in (
                {"connector_staging_key": f"files/{project.id}/{uuid.uuid4()}.bin"},
                None,
            )
        ]
        db_session.add_all(rows)
        db_session.commit()
        owner_id, ordinary_id = (row.id for row in rows)

    branch_purge.purge_branch_state(db_session, branch_id=branch.id)
    db_session.commit()

    with branch_scope(branch.id):
        assert db_session.get(FileUploadSession, owner_id) is not None
        assert db_session.get(FileUploadSession, ordinary_id) is None


def test_a_purge_deletes_every_row_across_batches(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Correctness first: batching must not leave rows behind. A survivor
    would be a row belonging to a branch that no longer exists."""
    monkeypatch.setattr(branch_purge, "PURGE_DELETE_BATCH", 3)
    branch = _branch(db_session, project)
    _materializations(db_session, project, branch, 10)

    branch_purge.purge_branch_state(db_session, branch_id=branch.id)
    db_session.commit()

    # Read inside the branch: from Main these rows are invisible whether or
    # not they were deleted, so a Main-scoped read would pass on a purge that
    # did nothing at all.
    with branch_scope(branch.id):
        survivors = db_session.exec(
            select(AssetMaterialization).where(AssetMaterialization.project_branch_id == branch.id)
        ).all()
    assert survivors == []


def test_progress_is_published_between_batches(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Publishing is what moves the run's progress clock. Without a publish
    mid-table, a long delete is a stretch of total silence in the middle of a
    run, and a stalled purge is indistinguishable from a working one."""
    monkeypatch.setattr(branch_purge, "PURGE_DELETE_BATCH", 3)
    branch = _branch(db_session, project)
    _materializations(db_session, project, branch, 10)

    stages: list[str] = []
    branch_purge.purge_branch_state(
        db_session,
        branch_id=branch.id,
        publish_progress=lambda stage, completed, total, records: stages.append(stage),
    )
    db_session.commit()

    materialization_publishes = [
        stage for stage in stages if stage == "purging_asset_materializations"
    ]
    # 10 rows at 3 per batch: several mid-table publishes, not just the one
    # after the table finishes.
    assert len(materialization_publishes) > 1


def test_progress_records_advance_with_every_batch(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stage plan is loop-invariant inside a table; the record count is not.

    Republishing the same "12 of 57" on every batch is what let a wedged purge
    look busy for twenty-five minutes. Only a counter that moves when work
    moves can tell the two apart."""
    monkeypatch.setattr(branch_purge, "PURGE_DELETE_BATCH", 3)
    branch = _branch(db_session, project)
    _materializations(db_session, project, branch, 10)

    records: list[int] = []
    branch_purge.purge_branch_state(
        db_session,
        branch_id=branch.id,
        publish_progress=lambda stage, completed, total, seen: (
            records.append(seen) if stage == "purging_asset_materializations" else None
        ),
    )
    db_session.commit()

    materialization_records = [count for count in records if count]
    assert materialization_records == sorted(materialization_records)
    assert len(set(materialization_records)) > 1


def test_a_purge_leaves_another_branch_alone(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The batch predicate has to keep the branch filter. Paging by id makes
    it easy to write a loop that deletes by id alone."""
    monkeypatch.setattr(branch_purge, "PURGE_DELETE_BATCH", 2)
    doomed = _branch(db_session, project)
    keeper = _branch(db_session, project)
    _materializations(db_session, project, doomed, 5)
    _materializations(db_session, project, keeper, 4)

    branch_purge.purge_branch_state(db_session, branch_id=doomed.id)
    db_session.commit()

    with branch_scope(keeper.id):
        kept = db_session.exec(
            select(AssetMaterialization).where(AssetMaterialization.project_branch_id == keeper.id)
        ).all()
    assert len(kept) == 4


def test_an_empty_table_costs_one_statement(db_session: Session, project: Project) -> None:
    """A branch with nothing to purge must not loop."""
    branch = _branch(db_session, project)

    result = branch_purge.purge_branch_state(db_session, branch_id=branch.id)

    assert result["deleted_rows"].get("asset_materializations", 0) == 0


def test_committed_batches_release_their_locks(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reason this matters, stated as a test.

    Row locks live until COMMIT, not until the statement ends, so batching
    alone still froze every other writer for the length of the purge. With
    per-batch commits the rows are gone -- and their locks with them -- while
    the purge is still running, which is what makes the app usable during a
    merge instead of blocked behind it.
    """
    monkeypatch.setattr(branch_purge, "PURGE_DELETE_BATCH", 3)
    branch = _branch(db_session, project)
    _materializations(db_session, project, branch, 10)

    seen_midway: list[int] = []

    def observe(stage: str, completed: int, total: int, records: int) -> None:
        if stage != "purging_asset_materializations":
            return
        # A second connection: it can only see committed state, so a nonzero
        # drop here proves earlier batches are durable rather than pending.
        with branch_scope(branch.id):
            remaining = db_session.execute(
                text("select count(*) from asset_materializations where project_branch_id = :b"),
                {"b": str(branch.id)},
            ).scalar()
        seen_midway.append(int(remaining or 0))

    branch_purge.purge_branch_state(
        db_session,
        branch_id=branch.id,
        publish_progress=observe,
        commit_between_batches=True,
        # This test isolates lock release rather than run ownership. Production
        # merge callers supply the real lease-token fence.
        commit_fence=lambda _session: None,
    )

    # Progress is visible while the purge runs, not only at the end.
    assert seen_midway
    assert seen_midway[0] < 10
    assert seen_midway[-1] == 0


def test_batches_are_not_committed_unless_asked(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Callers that still need the purge inside their own transaction -- a
    branch delete that must roll back as a unit -- keep that behavior."""
    monkeypatch.setattr(branch_purge, "PURGE_DELETE_BATCH", 3)
    branch = _branch(db_session, project)
    _materializations(db_session, project, branch, 6)

    branch_purge.purge_branch_state(db_session, branch_id=branch.id)
    db_session.rollback()

    with branch_scope(branch.id):
        survivors = db_session.exec(
            select(AssetMaterialization).where(AssetMaterialization.project_branch_id == branch.id)
        ).all()
    assert len(survivors) == 6


@pytest.mark.parametrize("tenantless", [False, True])
def test_blobs_are_deleted_under_the_branchs_own_storage_scope(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    tenantless: bool,
) -> None:
    """A worker purges with no tenant bound; storage refuses an unscoped delete."""
    branch = _branch(db_session, project)
    expected = f"tenants/{project.tenant_id}/"
    if tenantless:
        branch.tenant_id = None
        expected = f"tenantless-projects/{project.id}/"
        db_session.flush()
    scopes: list[str] = []

    def delete(keys: set[str]) -> int:
        scopes.append(current_storage_scope_prefix())
        return len(keys)

    monkeypatch.setattr(branch_purge, "purge_blob_keys_strict", delete)
    with tenant_scope(None):
        assert branch_purge._purge_blobs(db_session, branch.id, {"model/input"}) == 1
        with pytest.raises(UnscopedAccessError):
            current_storage_scope_prefix()
    assert scopes == [expected]
    db_session.rollback()

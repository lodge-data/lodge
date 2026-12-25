"""Irreversibly remove every resource owned by one project branch."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import delete, exists, func, select, text, update
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.schema import Column, Table
from sqlmodel import Session, SQLModel, col

import backend.models.registry  # noqa: F401 -- load the complete model metadata
from backend.core.db.owner_operations import drop_asset_table
from backend.core.project_branches.contract import (
    CONVERSATION_PLANE_TABLES,
    NOT_BRANCH_OWNED_TABLES,
)
from backend.core.security.sql_safety import is_valid_data_table_name
from backend.models.base import utcnow
from backend.models.project_branch_foreign_targets import ProjectBranchForeignTarget
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.cleanup import purge_blob_keys_strict
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.ontology.entity_tombstones import TombstoneReason, tombstone_entities
from backend.modules.project_branches.branch_runs import CommitFence
from backend.modules.video_storyboards.store import branch_file_storyboard_keys

#: Called at every point the purge can be interrupted. It raises to stop the
#: purge: cancellation, a lost lease, an exceeded deadline. Replacing the old
#: ``cancellation_requested() -> bool`` with a callback that raises is what
#: lets the caller deliver all three through one checkpoint, instead of the
#: purge having to know about any of them.
Checkpoint = Callable[[], None] | None

#: ``(stage, completed, total, records)``. The first three are the coarse
#: stage plan the progress bar draws. ``records`` is the count of rows and
#: resources actually destroyed so far, and it is the one that matters to the
#: lifecycle: the stage plan is loop-invariant inside a table, so a purge
#: wedged on a lock republished "12 of 57" every few seconds and looked
#: healthy for twenty-five minutes. ``records`` only moves when work moves.
ProgressCallback = Callable[[str, int, int, int], None] | None


class _PurgeProgress:
    """The two counters a purge publishes, kept in one place.

    ``completed``/``total`` is the stage plan. ``records`` is real work done
    and is strictly monotonic, which is what makes silence detectable.
    """

    def __init__(self, callback: ProgressCallback, total: int) -> None:
        self._callback = callback
        self.total = total
        self.completed = 0
        self.records = 0

    def publish(self, stage: str) -> None:
        if self._callback is not None:
            self._callback(stage, self.completed, self.total, self.records)

    def step(self, stage: str, *, records: int = 0) -> None:
        """Finish one stage-plan unit."""
        self.completed += 1
        self.records += records
        self.publish(stage)

    def advance(self, stage: str, records: int) -> None:
        """Record work inside a stage, without finishing the stage."""
        self.records += records
        self.publish(stage)


def _refuse_live_deployments(session: Session, branch_id: uuid.UUID) -> None:
    """A live deployment's cloud app keeps serving, and billing, after its row is
    deleted; nothing would track or stop it again."""

    from backend.models.modeling.serving import ModelDeployment
    from backend.modules.modeling.deployments import ACTIVE_DEPLOYMENT_STATUSES

    live = session.scalars(
        select(col(ModelDeployment.id))
        .where(col(ModelDeployment.project_branch_id) == branch_id)
        .where(col(ModelDeployment.status).in_(ACTIVE_DEPLOYMENT_STATUSES))
        .execution_options(include_all_project_branches=True)
    ).all()
    if live:
        raise ValueError(
            f"stop the branch's {len(live)} live model deployment(s) before purging it: "
            + ", ".join(str(row_id) for row_id in live[:5])
        )


def purge_branch_state(
    session: Session,
    *,
    branch_id: uuid.UUID,
    publish_progress: ProgressCallback = None,
    checkpoint: Checkpoint = None,
    commit_between_batches: bool = False,
    commit_fence: CommitFence | None = None,
    preserve_history: bool = False,
    compacted_member: bool = False,
) -> dict[str, Any]:
    """Purge branch DB rows, physical tables, blobs, and Iceberg state.

    ``compacted_member`` purges a Main member whose rows compaction has
    relabelled: it verifies none of its Main tables still holds a row with its
    label and leaves those tables alone, and refuses (``UnpromotedHistory``)
    while the member holds history rows the current merge would promote.
    """
    from backend.core.ontology.branch_visibility import main_member_ids

    main_tables: frozenset[str] = frozenset()
    if branch_id in main_member_ids(session):
        if not compacted_member:
            # Its rows are Main's until compaction relabels them; deleting
            # "the branch's rows" would delete Main data.
            raise ValueError("a branch that joined Main cannot be purged before compaction")
        from backend.modules.project_branches.compaction import compacted_member_tables
        from backend.modules.project_branches.merged_history import require_promoted

        main_tables = compacted_member_tables(session, branch_id)
        # History the current merge carries to Main must reach it before the
        # purge deletes the member's rows (a member merged before it did).
        require_promoted(session, branch_id)
    _refuse_live_deployments(session, branch_id)
    tables = [table for table in _scoped_tables() if table.name not in main_tables]
    datatables = list(
        session.scalars(
            select(DataTable)
            .where(col(DataTable.project_branch_id) == branch_id)
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    progress = _PurgeProgress(
        publish_progress,
        len(datatables)
        + len(tables)
        + len(_branch_history_tables(preserve_history=preserve_history))
        + _FIXED_PURGE_STAGES,
    )

    # Conversations are user-owned, cross-branch state. Rehome them before
    # touching external storage or branch-owned rows so a later cleanup error
    # cannot strand the transcript on a retired branch. Merges persist this
    # transition immediately because their promotion is already durable and
    # the remaining purge is explicitly resumable.
    _checkpoint(checkpoint)
    progress.publish("detaching_conversations")
    detached_conversation_rows = detach_conversation_plane(
        session,
        branch_id,
        checkpoint=checkpoint,
    )
    _checkpoint(checkpoint)
    if commit_between_batches:
        if commit_fence is None:
            raise ValueError("committed branch purge batches require a run lease fence")
        commit_fence(session)
        session.commit()
        _rebind_timeouts(session)
    progress.step("detaching_conversations")

    blob_keys = _unshared_branch_blob_keys(session, branch_id, tables)
    blob_keys |= branch_file_storyboard_keys(session, branch_id)
    _checkpoint(checkpoint)
    progress.publish("purging_external_blobs")
    purged_blobs = _purge_blobs(session, branch_id, blob_keys)
    _checkpoint(checkpoint)
    progress.step("purging_blobs", records=purged_blobs)

    for datatable in datatables:
        _checkpoint(checkpoint)
        progress.publish("purging_table_metadata")
        _drop_datatable_relation(session, datatable)
        _checkpoint(checkpoint)
        progress.step("purging_tables", records=1)

    deleted_rows: dict[str, int] = {}
    for table in reversed(tables):
        deleted_rows[table.name] = _delete_branch_rows(
            session,
            table,
            branch_id,
            checkpoint=checkpoint,
            progress=progress,
            stage=f"purging_{table.name}",
            commit_between_batches=commit_between_batches,
            commit_fence=commit_fence,
        )
        progress.step(f"purging_{table.name}")

    history_tables = _branch_history_tables(preserve_history=preserve_history)
    for history_table in history_tables:
        # Batched like every other table. A branch with a long commit history
        # has one commit-entry row per resource per commit, and this was the
        # last unbounded DELETE left in the purge.
        removed = _delete_branch_rows(
            session,
            history_table,
            branch_id,
            checkpoint=checkpoint,
            progress=progress,
            stage="purging_branch_history",
            commit_between_batches=commit_between_batches,
            commit_fence=commit_fence,
            scope_column="branch_id",
            compacted_member=compacted_member and history_table.name == "project_branch_changes",
        )
        deleted_rows[history_table.name] = removed
        progress.step("purging_branch_history")

    return {
        "purged_blobs": purged_blobs,
        "purged_datatables": len(datatables),
        "deleted_rows": deleted_rows,
        "detached_conversation_rows": detached_conversation_rows,
        "purged_records": progress.records,
    }


def _branch_history_tables(*, preserve_history: bool) -> list[Table]:
    """Tables keyed on ``branch_id``, deepest child first.

    Keyed on ``branch_id`` rather than ``project_branch_id``, so these are not
    in :func:`_scoped_tables` and have to be named. Order is delete order:
    entries hang off commits. ``preserve_history`` keeps the commit ledger;
    the foreign-target registry describes facts already purged, so it always
    goes.
    """

    ledger = (
        (ProjectBranchChange.__tablename__,)
        if preserve_history
        else (
            ProjectBranchCommitEntry.__tablename__,
            ProjectBranchChange.__tablename__,
            ProjectBranchCommit.__tablename__,
        )
    )
    return [
        SQLModel.metadata.tables[name]
        for name in (*ledger, ProjectBranchForeignTarget.__tablename__)
    ]


#: Stage-plan units outside the per-table loops: detaching conversations and
#: purging blobs.
_FIXED_PURGE_STAGES = 2


def _scoped_tables() -> list[Table]:
    return [
        table
        for table in SQLModel.metadata.sorted_tables
        if "project_branch_id" in table.c and table.name not in NOT_BRANCH_OWNED_TABLES
    ]


def detach_conversation_plane(
    session: Session,
    branch_id: uuid.UUID,
    *,
    checkpoint: Checkpoint,
) -> dict[str, int]:
    """Return user-owned conversation state to Main before branch retirement.

    Branches are retired with a status/archival update, not a hard DELETE, so
    the conversation plane's ``ON DELETE SET NULL`` foreign keys never fire.
    Leaving those rows stamped with the retired branch strands the transcript
    behind a branch that can no longer be selected or resumed.

    These tables are explicitly excluded from branch purge because they record
    how a person worked rather than branch-owned project state. Detaching them
    is the soft-delete equivalent of the database's hard-delete behavior. Open
    tabs are closed and the active pointer is cleared because a retired branch
    cannot remain the conversation's active runtime context. Restoration makes
    the preserved workspaces selectable again without silently reopening stale
    tabs in a Main-scoped conversation.
    """

    detached: dict[str, int] = {}
    retired_at = utcnow()
    for table_name in sorted(CONVERSATION_PLANE_TABLES):
        _checkpoint(checkpoint)
        table = SQLModel.metadata.tables[table_name]
        values: dict[str, Any] = {"project_branch_id": None}
        if table_name == "conversation_workspace_tabs":
            values["closed_at"] = func.coalesce(table.c["closed_at"], retired_at)
        elif table_name == "conversations":
            values["active_tab_id"] = None
        result = session.execute(
            update(table).where(table.c["project_branch_id"] == branch_id).values(**values)
        )
        detached[table_name] = int(getattr(result, "rowcount", 0) or 0)
    return detached


def _blob_columns(table: Table) -> list[Column[Any]]:
    return [
        column
        for column in table.c
        if column.name == "blob_key"
        or column.name.endswith("_blob_key")
        or column.name.endswith("_object_key")
        or column.name.endswith("_parquet_key")
    ]


def _unshared_branch_blob_keys(
    session: Session,
    branch_id: uuid.UUID,
    tables: list[Table],
) -> set[str]:
    candidates: set[str] = set()
    for table in tables:
        for column in _blob_columns(table):
            rows = session.scalars(
                select(column).where(
                    table.c["project_branch_id"] == branch_id,
                    column.is_not(None),
                )
            ).all()
            candidates.update(
                value
                for value in rows
                if isinstance(value, str)
                and value
                # Table objects are removed by the committed reference ledger,
                # including history/lineage references absent from these columns.
                and not value.startswith(("iceberg://", "datatables/"))
            )
    if not candidates:
        return set()

    shared: set[str] = set()
    for table in SQLModel.metadata.sorted_tables:
        for column in _blob_columns(table):
            predicate: ColumnElement[bool] = column.in_(candidates)
            if "project_branch_id" in table.c:
                predicate = predicate & (
                    table.c["project_branch_id"].is_(None)
                    | (table.c["project_branch_id"] != branch_id)
                )
            rows = session.scalars(select(column).where(predicate)).all()
            shared.update(value for value in rows if isinstance(value, str))
    return candidates - shared


def _purge_blobs(session: Session, branch_id: uuid.UUID, blob_keys: set[str]) -> int:
    """Delete the branch's blobs under its own project's storage scope.

    A worker that purges a branch (Main compaction) acts for no request, so no
    tenant is bound and storage refuses the keys.
    """

    owner = session.execute(
        select(col(ProjectBranch.tenant_id), col(ProjectBranch.project_id)).where(
            col(ProjectBranch.id) == branch_id
        )
    ).one()
    with project_storage_scope(owner.tenant_id, owner.project_id):
        return purge_blob_keys_strict(blob_keys)


def _drop_datatable_relation(session: Session, datatable: DataTable) -> None:
    if not is_valid_data_table_name(datatable.pg_table_name):
        raise ValueError(f"invalid branch DataTable name {datatable.pg_table_name!r}")
    drop_asset_table(session, datatable.pg_table_name)


def _checkpoint(checkpoint: Checkpoint) -> None:
    if checkpoint is not None:
        checkpoint()


#: Rows per DELETE. One statement for a whole branch is what produced a
#: 45-minute DELETE on ``asset_materializations`` -- long enough to hold row
#: locks against every other writer, and long enough that the run's lease
#: expired mid-statement because nothing publishes progress until the
#: statement returns.
PURGE_DELETE_BATCH = 5_000


def _delete_branch_rows(
    session: Session,
    table: Table,
    branch_id: uuid.UUID,
    *,
    checkpoint: Checkpoint,
    progress: _PurgeProgress,
    stage: str,
    commit_between_batches: bool = False,
    commit_fence: CommitFence | None = None,
    scope_column: str = "project_branch_id",
    compacted_member: bool = False,
) -> int:
    """Delete one table's branch rows in bounded statements.

    Three things ride on the bound, not just speed:

    * **Locks.** A single statement holds its row locks for its whole
      duration, so every other writer touching those rows waits behind it.
    * **Progress.** Nothing can be reported until the statement returns, so
      one enormous DELETE is a stretch of total silence in the middle of a
      run -- indistinguishable, from outside, from a wedged one.
    * **statement_timeout.** Past some size the statement is cancelled
      outright, rolling back everything and guaranteeing the next attempt
      fails the same way.

    Every batch reports the rows it actually removed, so the run's progress
    clock advances while the work is genuinely in flight and stops advancing
    the moment it is not.

    ``commit_between_batches`` additionally releases the row locks each batch
    took. Locks live until COMMIT, not until the statement ends, so bounding
    statement length alone still froze every other writer for the length of
    the purge. Callers that have already committed the work this cleanup
    follows -- a merge, whose promotion is durable before the purge starts --
    set it so the application stays usable while leftovers are removed.
    """

    def delete_rows(statement: Any) -> Any:
        if compacted_member:
            session.execute(text("SELECT set_config('lodge.main_compaction', 'on', true)"))
        result = session.execute(statement)
        if compacted_member:
            session.execute(text("SELECT set_config('lodge.main_compaction', 'off', true)"))
        return result

    if "id" not in table.c:
        # No single-column key to page on (association tables). These are
        # small by construction -- they hang off rows deleted above.
        _checkpoint(checkpoint)
        result = delete_rows(delete(table).where(table.c[scope_column] == branch_id))
        removed = int(getattr(result, "rowcount", 0) or 0)
        progress.advance(stage, removed)
        return removed

    deleted = 0
    while True:
        _checkpoint(checkpoint)
        doomed: Any = (
            select(table.c["id"])
            .where(table.c[scope_column] == branch_id)
            .limit(PURGE_DELETE_BATCH)
        )
        if table.name == "file_upload_sessions":
            # Keep connector owners until their objects are committed or swept.
            doomed = doomed.where(
                table.c.finalization_context["connector_staging_key"].astext.is_(None)
            )
        if table.name == "entities":
            # Every entity row leaves a tombstone, so its id keeps explaining itself.
            # Entities nothing is merged into go first, so a survivor is deleted
            # only after its members and a batch boundary cannot strand it.
            memberships = SQLModel.metadata.tables["entity_graph_revision_memberships"]
            doomed = list(
                session.execute(
                    doomed.order_by(
                        exists()
                        .where(
                            memberships.c.canonical_entity_id == table.c["id"],
                            memberships.c.member_entity_id != table.c["id"],
                            memberships.c.membership_status == "merged",
                        )
                        .correlate(table)
                    )
                ).scalars()
            )
            tombstone_entities(session, doomed, reason=TombstoneReason.BRANCH_PURGED)
        result = delete_rows(delete(table).where(table.c["id"].in_(doomed)))
        removed = int(getattr(result, "rowcount", 0) or 0)
        deleted += removed
        if removed == 0:
            return deleted
        if commit_between_batches:
            # Releases this batch's row locks so other writers proceed instead
            # of queueing behind the whole purge.
            if commit_fence is None:
                raise ValueError("committed branch purge batches require a run lease fence")
            commit_fence(session)
            session.commit()
            _rebind_timeouts(session)
        progress.advance(stage, removed)
        if removed < PURGE_DELETE_BATCH:
            return deleted


def _rebind_timeouts(session: Session) -> None:
    """Reapply the run's statement and lock ceilings after a commit.

    ``SET LOCAL`` is scoped to the transaction, so the commit that releases
    this batch's locks also drops the bounds that keep the next batch from
    waiting forever on one.
    """

    from backend.modules.project_branches.run_kind import apply_branch_run_timeouts

    apply_branch_run_timeouts(session)


__all__ = [
    "PURGE_DELETE_BATCH",
    "Checkpoint",
    "ProgressCallback",
    "detach_conversation_plane",
    "purge_branch_state",
]

"""``commit_snapshot`` advances the active branch's head.

Previously every commit advanced ``DataTable.live_transaction_id``
but left every branch's ``head_transaction_id`` frozen at whatever
the migration backfilled. A user with an explicit checkout to
``main`` therefore read stale data while a synthetic-default
checkout (no row) read live — surfaced by the comprehensive E2E.

These tests pin the corrected semantics:

- New DataTable: ``commit_snapshot`` auto-creates the ``main``
  branch on first commit and points its head at the new transaction.
- Default-branch advance: subsequent commits advance both
  ``main.head_transaction_id`` AND ``live_transaction_id`` in lockstep.
- Non-default branch advance: a commit by a user checked out to a
  non-default branch advances ONLY that branch's head;
  ``live_transaction_id`` stays at the default branch's head, so
  synthetic-default readers don't accidentally see the side-branch
  commit.
- Connector / no-actor commit (``committed_by=None``) falls back
  to the default branch.
- Archived-branch checkout falls back to the default branch.
- Per-branch chain: ``parent_transaction_id`` chains from the
  branch's prior head, not from ``live_transaction_id``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.transactions import commit_snapshot
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.checkouts import DataTableCheckout
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE, DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.object_storage.local import LocalFilesystemBackend

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _native_branch_tables(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    storage = LocalFilesystemBackend(tmp_path / "table-storage")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: storage)
    monkeypatch.setattr(
        "backend.core.tables.ingestion.core.resolve_new_table_storage_format",
        lambda: STORAGE_FORMAT_NATIVE,
    )


def _seed(
    db_session: Session,
    project: Project,
    *,
    name: str,
    df: pd.DataFrame | None = None,
) -> DataTable:
    return create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name=name,
        df=df if df is not None else pd.DataFrame({"x": [1]}),
        source_filename=f"{name}.csv",
    )


def _branches(db_session: Session, table_id: uuid.UUID) -> list[DataTableBranch]:
    return list(
        db_session.scalars(
            select(DataTableBranch).where(DataTableBranch.datatable_id == table_id)
        ).all()
    )


def _commit(
    db_session: Session,
    table: DataTable,
    *,
    df: pd.DataFrame,
    committed_by: uuid.UUID | None = None,
    key: str | None = None,
):
    schema = [{"name": str(c), "type": "BIGINT"} for c in df.columns]
    result = commit_snapshot(
        db_session,
        datatable_id=table.id,
        df=df,
        schema_snapshot=schema,
        idempotency_key=key or f"test-{uuid.uuid4()}",
        committed_by=committed_by,
    )
    db_session.commit()
    db_session.refresh(table)
    return result


class TestBranchHeadAdvance:
    def test_first_commit_auto_creates_main_branch(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # ``create_table_from_dataframe`` calls ``commit_snapshot``
        # internally — so a freshly-minted table should already have
        # a default branch whose head is the just-committed txn.
        table = _seed(db_session, project, name="auto-main")

        branches = _branches(db_session, table.id)
        defaults = [b for b in branches if b.is_default]
        assert len(defaults) == 1
        assert defaults[0].name == "main"
        assert defaults[0].head_transaction_id == table.live_transaction_id

    def test_default_branch_advances_in_lockstep_with_live(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed(db_session, project, name="lockstep")
        first_txn = table.live_transaction_id
        _commit(db_session, table, df=pd.DataFrame({"x": [99]}))
        second_txn = table.live_transaction_id
        assert first_txn != second_txn

        main = next(b for b in _branches(db_session, table.id) if b.is_default)
        assert main.head_transaction_id == second_txn

    def test_non_default_commit_does_not_advance_live(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # User checked out to a non-default branch. Their commit
        # advances THAT branch's head; live and main stay where
        # they were.
        table = _seed(db_session, project, name="sidebranch")
        main_head_before = table.live_transaction_id
        side_branch = DataTableBranch(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            name="experiment",
            head_transaction_id=main_head_before,
            is_default=False,
        )
        db_session.add(side_branch)
        db_session.commit()
        db_session.refresh(side_branch)
        db_session.add(
            DataTableCheckout(
                datatable_id=table.id,
                tenant_id=table.tenant_id,
                user_id=admin_user.id,
                branch_id=side_branch.id,
                status="clean",
            )
        )
        db_session.commit()

        _commit(
            db_session,
            table,
            df=pd.DataFrame({"x": [42]}),
            committed_by=admin_user.id,
        )
        db_session.refresh(side_branch)
        main = next(b for b in _branches(db_session, table.id) if b.is_default)

        # live + main stay frozen at the original commit.
        assert table.live_transaction_id == main_head_before
        assert main.head_transaction_id == main_head_before
        # The side branch advanced.
        assert side_branch.head_transaction_id != main_head_before

    def test_connector_commit_no_actor_advances_default(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # Connectors / system jobs commit with ``committed_by=None``.
        # Default branch advances, no side-effects on user
        # checkouts.
        table = _seed(db_session, project, name="connector")
        first_live = table.live_transaction_id
        _commit(db_session, table, df=pd.DataFrame({"x": [7]}))
        assert table.live_transaction_id != first_live

        main = next(b for b in _branches(db_session, table.id) if b.is_default)
        assert main.head_transaction_id == table.live_transaction_id

    def test_archived_branch_checkout_falls_back_to_default(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # User has a checkout to a branch that got archived. The
        # commit should advance the DEFAULT branch, not the
        # archived one.
        table = _seed(db_session, project, name="archived-checkout")
        side = DataTableBranch(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            name="dropped",
            head_transaction_id=table.live_transaction_id,
            is_default=False,
            archived_at=datetime.now(timezone.utc),
        )
        db_session.add(side)
        db_session.commit()
        db_session.refresh(side)
        db_session.add(
            DataTableCheckout(
                datatable_id=table.id,
                tenant_id=table.tenant_id,
                user_id=admin_user.id,
                branch_id=side.id,
                status="clean",
            )
        )
        db_session.commit()

        old_side_head = side.head_transaction_id
        _commit(
            db_session,
            table,
            df=pd.DataFrame({"x": [100]}),
            committed_by=admin_user.id,
        )
        db_session.refresh(side)
        main = next(b for b in _branches(db_session, table.id) if b.is_default)

        # Default advanced, archived side branch did NOT.
        assert main.head_transaction_id == table.live_transaction_id
        assert side.head_transaction_id == old_side_head

    def test_parent_chain_follows_branch_not_live(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # Two branches, two commits each, all on the same table.
        # main: T0 → T1.  side: T0 → T2.  T2's parent should be
        # T0, NOT T1 — previously it would have been T1 because
        # parent was taken from live_transaction_id.
        table = _seed(db_session, project, name="chain")
        t0 = table.live_transaction_id
        side = DataTableBranch(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            name="side",
            head_transaction_id=t0,
            is_default=False,
        )
        db_session.add(side)
        db_session.commit()
        db_session.refresh(side)

        # Advance main (no checkout → default branch).
        _commit(db_session, table, df=pd.DataFrame({"x": [1]}))
        t1 = table.live_transaction_id

        # Now commit on side — user checks out side first.
        db_session.add(
            DataTableCheckout(
                datatable_id=table.id,
                tenant_id=table.tenant_id,
                user_id=admin_user.id,
                branch_id=side.id,
                status="clean",
            )
        )
        db_session.commit()
        _commit(
            db_session,
            table,
            df=pd.DataFrame({"x": [2]}),
            committed_by=admin_user.id,
        )
        db_session.refresh(side)
        t2 = side.head_transaction_id
        assert t2 != t0 and t2 != t1

        t2_row = db_session.scalars(
            select(DataTableTransaction).where(DataTableTransaction.id == t2)
        ).first()
        assert t2_row is not None
        # Per-branch chain: t2's parent is t0 (the side branch's
        # prior head), not t1 (main's head).
        assert t2_row.parent_transaction_id == t0

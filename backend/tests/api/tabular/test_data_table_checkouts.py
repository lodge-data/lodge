"""Integration tests for the per-user DataTable checkout endpoints.

Covers the GET / PUT / DELETE shape under
``/tables/{id}/checkout`` plus the synthetic-default-record fallback
when no row exists.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.checkouts import DataTableCheckout
from backend.models.tables.data_tables import DataTable

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_table(
    db_session: Session,
    project: Project,
    *,
    name: str = "checkout-test",
) -> DataTable:
    return create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name=name,
        df=pd.DataFrame({"x": [1, 2, 3]}),
        source_filename=f"{name}.csv",
    )


def _add_main_branch(db_session: Session, table: DataTable) -> DataTableBranch:
    """Return the auto-created main branch for a freshly seeded table.

    ``commit_snapshot`` (called by ``create_table_from_dataframe``)
    auto-creates the default branch, so calling this on a
    just-seeded table now just fetches the row that already exists.
    """
    branch = db_session.scalars(
        select(DataTableBranch)
        .where(DataTableBranch.datatable_id == table.id)
        .where(DataTableBranch.is_default.is_(True))  # type: ignore[attr-defined]
        .limit(1)
    ).first()
    assert branch is not None, "commit_snapshot should auto-create main"
    return branch


class TestDataTableCheckout:
    def test_get_returns_synthetic_default_when_no_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        table = _seed_table(db_session, project)
        main = _add_main_branch(db_session, table)

        res = admin_client.get(f"/api/tables/{table.id}/checkout")
        assert res.status_code == 200
        body = res.json()
        assert body["synthetic"] is True
        assert body["branch_id"] == str(main.id)
        assert body["branch_name"] == "main"
        assert body["status"] == "clean"
        assert body["id"] is None  # no persisted row yet
        assert body["user_id"] == str(admin_user.id)

    def test_put_creates_checkout_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        _add_main_branch(db_session, table)
        # Create an extra branch the user can pin.
        branch = DataTableBranch(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            name="experiment",
            head_transaction_id=table.live_transaction_id,
            is_default=False,
        )
        db_session.add(branch)
        db_session.commit()
        db_session.refresh(branch)

        res = admin_client.put(
            f"/api/tables/{table.id}/checkout",
            json={"branch_id": str(branch.id)},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["synthetic"] is False
        assert body["branch_id"] == str(branch.id)
        assert body["branch_name"] == "experiment"
        assert body["transaction_id"] is None
        assert body["status"] == "clean"
        assert body["id"] is not None

    def test_put_pinning_exact_head_stays_clean(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Pinning ``transaction_id`` to the branch's CURRENT head
        # is the no-op case — status must remain "clean", not flip
        # to "detached". Pins this invariant against a future
        # refactor that treats "any explicit transaction_id" as
        # detached.
        table = _seed_table(db_session, project)
        main = _add_main_branch(db_session, table)

        res = admin_client.put(
            f"/api/tables/{table.id}/checkout",
            json={
                "branch_id": str(main.id),
                "transaction_id": str(table.live_transaction_id),
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "clean"
        assert body["transaction_id"] == str(table.live_transaction_id)

    def test_put_pinning_non_head_marks_detached(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Two transactions, branch points at the newer head; the user
        # pins the older one. The status should flip to "detached".
        table = _seed_table(db_session, project)
        old_txn = table.live_transaction_id
        table = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="checkout-test",
            df=pd.DataFrame({"x": [99]}),
            source_filename="checkout-test.csv",
            target_datatable_id=table.id,
        )
        main = _add_main_branch(db_session, table)

        res = admin_client.put(
            f"/api/tables/{table.id}/checkout",
            json={
                "branch_id": str(main.id),
                "transaction_id": str(old_txn),
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "detached"
        assert body["transaction_id"] == str(old_txn)

    def test_put_unknown_branch_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        _add_main_branch(db_session, table)
        res = admin_client.put(
            f"/api/tables/{table.id}/checkout",
            json={"branch_id": str(uuid.uuid4())},
        )
        assert res.status_code == 404

    def test_put_cross_table_transaction_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table_a = _seed_table(db_session, project, name="cross-a")
        table_b = _seed_table(db_session, project, name="cross-b")
        main = _add_main_branch(db_session, table_a)
        # Transaction id from a different table — must 404.
        res = admin_client.put(
            f"/api/tables/{table_a.id}/checkout",
            json={
                "branch_id": str(main.id),
                "transaction_id": str(table_b.live_transaction_id),
            },
        )
        assert res.status_code == 404

    def test_put_then_get_round_trip(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        _add_main_branch(db_session, table)
        branch = DataTableBranch(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            name="working",
            head_transaction_id=table.live_transaction_id,
            is_default=False,
        )
        db_session.add(branch)
        db_session.commit()
        db_session.refresh(branch)

        admin_client.put(
            f"/api/tables/{table.id}/checkout",
            json={"branch_id": str(branch.id)},
        )
        res = admin_client.get(f"/api/tables/{table.id}/checkout")
        assert res.status_code == 200
        body = res.json()
        assert body["synthetic"] is False
        assert body["branch_id"] == str(branch.id)

    def test_put_upserts_idempotently(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        main = _add_main_branch(db_session, table)
        # First PUT.
        first = admin_client.put(
            f"/api/tables/{table.id}/checkout",
            json={"branch_id": str(main.id)},
        ).json()
        # Second PUT same branch — same row id, no 409.
        second = admin_client.put(
            f"/api/tables/{table.id}/checkout",
            json={"branch_id": str(main.id)},
        ).json()
        assert first["id"] == second["id"]

    def test_delete_clears_checkout(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        main = _add_main_branch(db_session, table)
        admin_client.put(
            f"/api/tables/{table.id}/checkout",
            json={"branch_id": str(main.id)},
        )
        res = admin_client.delete(f"/api/tables/{table.id}/checkout")
        assert res.status_code == 204
        # GET falls back to the synthetic default.
        after = admin_client.get(f"/api/tables/{table.id}/checkout").json()
        assert after["synthetic"] is True

    def test_get_falls_back_when_pinned_branch_archived(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # User is pinned to branch X; an operator archives X out
        # from under them. GET should clean up the stale row and
        # return the synthetic default rather than a stuck 404.
        table = _seed_table(db_session, project)
        main = _add_main_branch(db_session, table)
        branch = DataTableBranch(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            name="doomed",
            head_transaction_id=table.live_transaction_id,
            is_default=False,
        )
        db_session.add(branch)
        db_session.commit()
        db_session.refresh(branch)

        admin_client.put(
            f"/api/tables/{table.id}/checkout",
            json={"branch_id": str(branch.id)},
        )
        # Archive the branch directly in the DB (the API blocks
        # archiving the default but allows non-default).
        branch.archived_at = datetime.now(timezone.utc)
        db_session.add(branch)
        db_session.commit()

        res = admin_client.get(f"/api/tables/{table.id}/checkout")
        assert res.status_code == 200
        body = res.json()
        assert body["synthetic"] is True
        assert body["branch_id"] == str(main.id)

        # And the stale row is gone — re-issuing the PUT must be a
        # fresh insert, not a "row already exists" failure.
        rows = db_session.scalars(
            select(DataTableCheckout).where(
                DataTableCheckout.datatable_id == table.id,
                DataTableCheckout.user_id == admin_user.id,
            )
        ).all()
        assert len(rows) == 0

    def test_get_archived_table_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        _add_main_branch(db_session, table)
        table.archived_at = datetime.now(timezone.utc)
        db_session.add(table)
        db_session.commit()

        res = admin_client.get(f"/api/tables/{table.id}/checkout")
        assert res.status_code == 404

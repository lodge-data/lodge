"""Integration tests for the DataTable branches endpoints.

Covers the five-endpoint shape (list / create / patch / archive
/ unarchive) plus the migration's main-branch auto-creation contract.
Mirrors the retained table versioning behavior so a future shared sidebar UI
can rely on identical response shapes across kinds.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.projects.projects import Project
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.data_tables import DataTable

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_table(
    db_session: Session,
    project: Project,
    *,
    name: str = "branch-test",
) -> DataTable:
    df = pd.DataFrame({"x": [1, 2, 3]})
    return create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name=name,
        df=df,
        source_filename=f"{name}.csv",
    )


def _add_main_branch(db_session: Session, table: DataTable) -> DataTableBranch:
    """Return the auto-created main branch for a freshly seeded table.

    Earlier this helper INSERTED a main branch row because
    ``commit_snapshot`` didn't auto-create one. A later change made the
    auto-creation part of the commit path, so calling this on a
    just-seeded table now just fetches the row that already exists.
    Kept around so the existing test bodies don't have to change.
    """
    from sqlmodel import select

    branch = db_session.scalars(
        select(DataTableBranch)
        .where(DataTableBranch.datatable_id == table.id)
        .where(DataTableBranch.is_default.is_(True))  # type: ignore[attr-defined]
        .limit(1)
    ).first()
    assert branch is not None, "commit_snapshot should auto-create main"
    return branch


class TestDataTableBranchEndpoints:
    def test_list_returns_default_branch_after_seed(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        _add_main_branch(db_session, table)

        res = admin_client.get(f"/api/tables/{table.id}/branches")

        assert res.status_code == 200, res.text
        branches = res.json()
        assert len(branches) == 1
        assert branches[0]["name"] == "main"
        assert branches[0]["is_default"] is True
        assert branches[0]["head_transaction_id"] == str(table.live_transaction_id)

    def test_create_branch_from_default_head(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        _add_main_branch(db_session, table)

        res = admin_client.post(
            f"/api/tables/{table.id}/branches",
            json={"name": " review ", "description": "  Review branch  "},
        )

        assert res.status_code == 201, res.text
        branch = res.json()
        assert branch["name"] == "review"
        assert branch["description"] == "Review branch"
        assert branch["is_default"] is False
        # Branched off main → same head pointer.
        assert branch["head_transaction_id"] == str(table.live_transaction_id)

    def test_create_branch_from_unknown_transaction_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Cross-table or fabricated transaction ids are rejected so a
        # branch can't be set up pointing at someone else's commit.
        table = _seed_table(db_session, project)

        res = admin_client.post(
            f"/api/tables/{table.id}/branches",
            json={
                "name": "stale",
                "from_transaction_id": str(uuid.uuid4()),
            },
        )

        assert res.status_code == 404
        assert "transaction" in res.json()["detail"].lower()

    def test_duplicate_branch_name_returns_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        _add_main_branch(db_session, table)

        admin_client.post(
            f"/api/tables/{table.id}/branches",
            json={"name": "review"},
        )
        dup = admin_client.post(
            f"/api/tables/{table.id}/branches",
            json={"name": "review"},
        )

        assert dup.status_code == 409
        assert "already uses" in dup.json()["detail"]

    def test_patch_renames_branch(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        branch = DataTableBranch(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            name="exploration",
            head_transaction_id=table.live_transaction_id,
            is_default=False,
        )
        db_session.add(branch)
        db_session.commit()
        db_session.refresh(branch)

        res = admin_client.patch(
            f"/api/tables/{table.id}/branches/{branch.id}",
            json={"name": " staging ", "description": "frozen for q1"},
        )

        assert res.status_code == 200, res.text
        assert res.json()["name"] == "staging"
        assert res.json()["description"] == "frozen for q1"

    def test_archive_default_branch_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        main = _add_main_branch(db_session, table)

        res = admin_client.delete(f"/api/tables/{table.id}/branches/{main.id}")

        assert res.status_code == 409
        assert "default" in res.json()["detail"].lower()

    def test_archive_then_unarchive_round_trip(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project)
        branch = DataTableBranch(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            name="experimental",
            head_transaction_id=table.live_transaction_id,
            is_default=False,
        )
        db_session.add(branch)
        db_session.commit()
        db_session.refresh(branch)

        archive_res = admin_client.delete(f"/api/tables/{table.id}/branches/{branch.id}")
        assert archive_res.status_code == 204

        # Default list excludes archived.
        listed = admin_client.get(f"/api/tables/{table.id}/branches").json()
        assert all(b["id"] != str(branch.id) for b in listed)

        # include_archived=true surfaces it again.
        with_archived = admin_client.get(
            f"/api/tables/{table.id}/branches?include_archived=true"
        ).json()
        assert any(b["id"] == str(branch.id) for b in with_archived)

        # Unarchive flips it back.
        un = admin_client.post(f"/api/tables/{table.id}/branches/{branch.id}/unarchive")
        assert un.status_code == 200
        assert un.json()["archived_at"] is None

    def test_cross_table_branch_lookup_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # A branch belongs to its DataTable; querying via a different
        # table's id must 404 rather than leak the row.
        table_a = _seed_table(db_session, project, name="table-a")
        table_b = _seed_table(db_session, project, name="table-b")
        branch = DataTableBranch(
            datatable_id=table_a.id,
            tenant_id=table_a.tenant_id,
            name="exp",
            head_transaction_id=table_a.live_transaction_id,
            is_default=False,
        )
        db_session.add(branch)
        db_session.commit()
        db_session.refresh(branch)

        res = admin_client.patch(
            f"/api/tables/{table_b.id}/branches/{branch.id}",
            json={"name": "renamed"},
        )

        assert res.status_code == 404


class TestMainBranchInvariant:
    """The 0164 migration backfills one main branch per existing
    DataTable, and the partial unique index enforces "exactly one
    default branch per table." This pins the steady-state contract;
    the migration upgrade itself is asserted separately via the
    alembic-head smoke run in CI."""

    def test_default_branch_invariant_one_per_datatable(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # ``commit_snapshot`` (called by
        # ``create_table_from_dataframe``) auto-creates the default
        # branch on first commit, so each seed already comes with
        # exactly one default row.
        a = _seed_table(db_session, project, name="alpha")
        b = _seed_table(db_session, project, name="beta")

        rows = db_session.exec(
            select(DataTableBranch).where(
                DataTableBranch.datatable_id.in_([a.id, b.id]),  # type: ignore[attr-defined]
                DataTableBranch.is_default.is_(True),  # type: ignore[attr-defined]
            )
        ).all()
        per_table = {r.datatable_id for r in rows}
        assert len(per_table) == len(rows) == 2

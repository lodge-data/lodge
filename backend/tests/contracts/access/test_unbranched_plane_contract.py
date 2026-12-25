"""Tenant usage is never a branch's.

Work done on a branch wrote ``usage_events`` with the branch label: billing and
allowances, which read Main, never counted it, and the branch purge deleted it.
``UNBRANCHED_PLANE_TABLES`` names the tables no checkout owns. For each one a
branch write lands on Main, the database refuses a label, every scope reads
every row, and a purge leaves the rows alone. Rows labelled before the table
joined the plane are returned to Main by ``relabel_unbranched_rows_to_main``.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import insert, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.project_branches.contract import UNBRANCHED_PLANE_TABLES
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.models.usage.events import UsageEvent
from backend.modules.metering.service import aggregate_usage, record_usage
from backend.modules.project_branches.purge import purge_branch_state
from backend.scripts.repairs import relabel_unbranched_rows_to_main as relabel_script
from backend.tests.integration.branches.branch_merge_helpers import new_branch
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.contract

#: Usage-named tables that keep a branch label, and why that is not metering.
_BRANCH_LABELLED_USAGE_HISTORY = {
    "transform_usage_events": (
        "per-transform run history carried with a promoted transform (merge_annotations); "
        "billing reads the compute_ms each run also writes to usage_events"
    ),
}
_METERING_WORDS = ("usage", "meter", "billing", "invoice", "quota", "allowance", "admission")


def _record(db_session: Session, project: Project, quantity: int) -> UsageEvent:
    return record_usage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        metric="compute_ms",
        quantity=quantity,
    )


def _legacy_rows(db_session: Session, project: Project, branch_id: uuid.UUID) -> list[uuid.UUID]:
    """Rows labelled the way writers did before the plane, under a NOT VALID check."""

    ids = [uuid.uuid4(), uuid.uuid4()]
    with schema_owner(db_session):
        db_session.execute(
            text("ALTER TABLE usage_events DROP CONSTRAINT ck_usage_events_unbranched")
        )
        for row_id, quantity in zip(ids, (5, 7), strict=True):
            db_session.execute(
                text(
                    "INSERT INTO usage_events (id, tenant_id, project_id, project_branch_id, "
                    "metric, quantity, emitted_at) VALUES (:id, :tenant, :project, :branch, "
                    "'compute_ms', :quantity, now())"
                ),
                {
                    "id": row_id,
                    "tenant": project.tenant_id,
                    "project": project.id,
                    "branch": branch_id,
                    "quantity": quantity,
                },
            )
        db_session.execute(
            text(
                "ALTER TABLE usage_events ADD CONSTRAINT ck_usage_events_unbranched "
                "CHECK (project_branch_id IS NULL) NOT VALID"
            )
        )
    db_session.commit()
    return ids


def test_metering_tables_are_unbranched() -> None:
    register_models()
    labelled = {
        name
        for name, table in SQLModel.metadata.tables.items()
        if "project_branch_id" in table.c and any(word in name for word in _METERING_WORDS)
    }
    stray = sorted(labelled - set(UNBRANCHED_PLANE_TABLES) - set(_BRANCH_LABELLED_USAGE_HISTORY))
    assert not stray, f"usage/metering tables carry a branch label: {stray}"
    assert "usage_events" in UNBRANCHED_PLANE_TABLES


@pytest.mark.parametrize("table_name", sorted(UNBRANCHED_PLANE_TABLES))
def test_the_database_refuses_a_label_and_a_branch_delete_keeps_rows(table_name: str) -> None:
    register_models()
    table = SQLModel.metadata.tables[table_name]
    checks = {
        constraint.name: str(getattr(constraint, "sqltext", "")) for constraint in table.constraints
    }
    assert checks.get(f"ck_{table_name}_unbranched") == "project_branch_id IS NULL"
    rules = {fk.ondelete for fk in table.foreign_keys if fk.column.table.name == "project_branches"}
    assert rules == {"SET NULL"}


def test_usage_written_on_a_branch_lands_on_main(db_session: Session, project: Project) -> None:
    branch = new_branch(db_session, project)
    since = utcnow() - timedelta(minutes=1)
    with project_branch_scope(branch.id):
        orm_row = _record(db_session, project, 11)
        db_session.execute(
            insert(UsageEvent),
            [
                {
                    "tenant_id": project.tenant_id,
                    "project_id": project.id,
                    "metric": "compute_ms",
                    "quantity": 13,
                    "emitted_at": utcnow(),
                }
            ],
        )
        db_session.commit()
        # Reads inside the branch are tenant-wide too.
        assert (
            aggregate_usage(
                db_session, tenant_id=project.tenant_id, metric="compute_ms", since=since
            )
            == 24
        )

    stored = db_session.exec(
        select(UsageEvent.project_branch_id).where(col(UsageEvent.project_id) == project.id)
    ).all()
    assert stored == [None, None]
    assert orm_row.project_branch_id is None
    assert (
        aggregate_usage(db_session, tenant_id=project.tenant_id, metric="compute_ms", since=since)
        == 24
    )


def test_an_explicit_label_is_refused(db_session: Session, project: Project) -> None:
    branch = new_branch(db_session, project)
    with pytest.raises(IntegrityError, match="ck_usage_events_unbranched"):
        with db_session.begin_nested():
            db_session.add(
                UsageEvent(
                    tenant_id=project.tenant_id,
                    project_branch_id=branch.id,
                    metric="api_calls",
                    quantity=1,
                    emitted_at=utcnow(),
                )
            )
            db_session.flush()


def test_legacy_rows_survive_purge_and_relabel_to_main(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    legacy = _legacy_rows(db_session, project, branch.id)
    since = utcnow() - timedelta(minutes=1)

    # Every scope already reads them; the purge no longer deletes them.
    assert (
        aggregate_usage(db_session, tenant_id=project.tenant_id, metric="compute_ms", since=since)
        == 12
    )
    purge_branch_state(db_session, branch_id=branch.id)
    db_session.commit()
    assert len(db_session.exec(select(UsageEvent).where(col(UsageEvent.id).in_(legacy))).all()) == 2

    summary = relabel_script.summarize(db_session, "usage_events")
    mine = [row for row in summary if row["tenant_id"] == project.tenant_id]
    assert [(row["rows"], row["quantity"], row["detail"]) for row in mine] == [
        (2, 12, "compute_ms")
    ]

    assert relabel_script.relabel(db_session, "usage_events", batch_size=1) >= 2
    # Validating constraints is DDL; the script runs it as the owner.
    with schema_owner(db_session):
        assert relabel_script.validate(db_session, "usage_events") == [
            "ck_usage_events_unbranched",
            "usage_events_project_branch_id_fkey",
        ]
    assert relabel_script.summarize(db_session, "usage_events") == []
    labels = db_session.exec(
        select(UsageEvent.project_branch_id).where(col(UsageEvent.id).in_(legacy))
    ).all()
    assert labels == [None, None]


def test_the_relabel_script_names_only_plane_tables(db_session: Session) -> None:
    with pytest.raises(ValueError, match="not in UNBRANCHED_PLANE_TABLES"):
        relabel_script.summarize(db_session, "entities")

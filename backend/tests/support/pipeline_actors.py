"""Run pipeline test work with the authority it has in production.

Fixture construction in ``db_session`` is an uncleared guest reader. Pipeline
writes and advances come from an accountable person through governed connections;
scheduler dispatch uses the reviewed system scope. These helpers reproduce both
on the fixture's shared savepoint.
"""

from __future__ import annotations

import functools
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from pandas import DataFrame
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.security.sql_safety import quote_ident
from backend.core.tables.transactions import commit_snapshot
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.test_database import RUNTIME_ROLE


@pytest.fixture
def pipeline_actor_scope(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    """Direct pipeline service calls act as the admin who made them, as the API does.

    ``db_session`` enters the uncleared guest fixture reader first; this scope
    nests inside it so setup writes carry an accountable actor. A system worker
    step reads as the run's person through a separate runtime connection; here
    that reader shares the fixture's savepoint and assumes the runtime role only
    while it is open, so it sees the step's uncommitted outputs.
    """

    @contextmanager
    def runtime_reader() -> Iterator[Session]:
        previous = db_session.scalar(text("SELECT current_setting('role')"))
        db_session.execute(text(f"SET LOCAL ROLE {quote_ident(RUNTIME_ROLE)}"))
        try:
            yield db_session
        finally:
            restore = "NONE" if previous == "none" else quote_ident(previous)
            db_session.execute(text(f"SET LOCAL ROLE {restore}"))

    monkeypatch.setattr("backend.workers.runtime.get_session", runtime_reader)
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path / "objects"))
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        yield


def as_pipeline_worker(work):
    """Run ``work(session, ...)`` with the system worker authority it has in production.

    Scheduler and connector-completion control work uses the reviewed system
    scope. Actual run advances use the governed actor session instead.
    """

    @functools.wraps(work)
    def run(session: Session, *args: Any, **kwargs: Any) -> Any:
        with branch_worker_scope(session):
            return work(session, *args, **kwargs)

    return run


def persist_stored_table(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    table_id: uuid.UUID,
    display_name: str,
    pg_table_name: str,
    row_count: int,
) -> None:
    """Leave behind the stored table an actual producing step creates.

    Pipeline steps seal access evidence over the real rows of their outputs, so a
    stand-in transform or connector sync must commit a readable table rather than
    report a bare id.
    """
    if session.get(DataTable, table_id) is not None:
        return
    columns = [{"name": "id", "type": "INTEGER"}]
    session.add(
        DataTable(
            id=table_id,
            tenant_id=tenant_id,
            project_id=project_id,
            display_name=display_name,
            pg_table_name=pg_table_name,
            columns=columns,
            row_count=row_count,
        )
    )
    session.flush()
    commit_snapshot(
        session,
        datatable_id=table_id,
        df=DataFrame({"id": list(range(row_count))}),
        schema_snapshot=columns,
        idempotency_key=f"stand-in-output-{table_id}",
    )
    session.flush()


def persist_transform_output(
    session: Session,
    transform: Transform,
    *,
    output_id: uuid.UUID,
    pg_table_name: str,
    row_count: int,
) -> None:
    persist_stored_table(
        session,
        tenant_id=transform.tenant_id,
        project_id=transform.project_id,
        table_id=output_id,
        display_name=f"{transform.display_name} output",
        pg_table_name=pg_table_name,
        row_count=row_count,
    )

"""Source preparation must not retain its own lifecycle-row lock."""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.core.runtime.sessions as runtime_sessions
import backend.workers.runtime as worker_runtime
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.runtime import Claimed
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import (
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.projection.materialization_progress import MaterializationProgress
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _seed_ontology,
)
from backend.tests.integration.network.test_stage27_tabular_graph_chain import _Lease
from backend.workers.tabular_materialization import execute_materialization_run

pytestmark = pytest.mark.integration


class PreparationObserved(Exception):
    """Stop this focused probe before unrelated output persistence."""


@pytest.fixture
def committed_project(engine):
    # The shared db_session/session_factory use one outer transaction, which
    # cannot reproduce locks between independent production connections.
    with Session(engine) as session:
        user = User(email=f"progress-{uuid.uuid4()}@test.local", display_name="Progress test")
        session.add(user)
        session.flush()
        project = Project(name="Progress transaction test", owner_id=user.id)
        session.add(project)
        session.commit()
        session.refresh(project)
        user_id, project_id = user.id, project.id
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(user_id))),
        ):
            try:
                yield session, project
            finally:
                session.rollback()
                session.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})
                session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
                session.commit()


def test_preparation_progress_can_lock_run_independently(
    engine, committed_project, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session, project = committed_project

    @contextmanager
    def session_factory():
        with Session(engine) as session:
            session.execute(text("SET LOCAL statement_timeout = '250ms'"))
            yield session

    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account"],
    )
    table = _datatable(
        db_session,
        project,
        name="Progress lock accounts",
        columns=_columns("account_id", "name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="name",
    )
    _patch_rows(monkeypatch, {table.id: [{"account_id": "a-1", "name": "Acme"}]})
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    run_id = run.id
    db_session.commit()
    claim = claim_materialization_run(db_session, run_id=run_id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(runtime_sessions, "progress_session", session_factory)
    original = MaterializationProgress.report
    observed: set[str] = set()

    def report(self, stage, *args, **kwargs):
        if stage in {"reading_rows", "preparing_rows"}:
            with session_factory() as independent:
                # A real second PostgreSQL transaction must acquire this lock
                # immediately; otherwise progress/heartbeat will self-block.
                independent.execute(
                    text(
                        "SELECT id FROM tabular_ontology_materialization_runs "
                        "WHERE id = :run_id FOR UPDATE NOWAIT"
                    ),
                    {"run_id": run_id},
                ).one()
            observed.add(stage)
        result = original(self, stage, *args, **kwargs)
        if stage == "preparing_rows":
            raise PreparationObserved()
        return result

    monkeypatch.setattr(MaterializationProgress, "report", report)
    with pytest.raises(PreparationObserved):
        execute_materialization_run(
            run_id=run_id,
            lease=_Lease(),
            lease_token=claim.lease_token,
            include_inferred_relationships=False,
        )
    assert observed == {"reading_rows", "preparing_rows"}
    db_session.expire_all()
    completed = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert completed is not None and completed.status == "running"
    assert "runtime_plan" in completed.execution_options
    assert "large_run_policy" in completed.execution_options

"""Every progress checkpoint must find the lifecycle row unlocked by the run."""

from __future__ import annotations

import importlib
import uuid
from contextlib import contextmanager

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlmodel import Session

import backend.core.runtime.sessions as runtime_sessions
import backend.workers.runtime as worker_runtime
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.runtime import Claimed
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import (
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.projection.materialization_progress import MaterializationProgress
from backend.modules.ontology.tabular_mapping.materialization import batching_finalization
from backend.modules.ontology.timeseries.cache_completion import CACHE_COMPLETION
from backend.modules.ontology.timeseries.cache_write import CacheBuildResult
from backend.tests.integration.network.test_stage27_tabular_graph_chain import _Lease
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _seed_ontology,
)
from backend.tests.support.database_roles import owner_role
from backend.workers.tabular_materialization import execute_materialization_run

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module", autouse=True)
def _install_native_sql_helpers(owner_engine: Engine) -> None:
    """Install production SQL functions absent from metadata-created test databases."""
    with owner_engine.connect() as connection:
        operations = Operations(MigrationContext.configure(connection))
        for name in (
            "0529_canonical_jsonb_fingerprint",
            "0530_profile_source_digest",
            "0533_profile_timestamp_precision",
        ):
            migration = importlib.import_module(f"backend.migrations.versions.{name}")
            original_operations = migration.op
            try:
                migration.op = operations
                migration.upgrade()
            finally:
                migration.op = original_operations
        connection.commit()


@pytest.fixture
def committed_project(engine):
    # Independent production connections need committed rows; the shared
    # db_session wraps everything in one outer transaction.
    with Session(engine) as session:
        user = User(email=f"completion-lock-{uuid.uuid4()}@test.local", display_name="Lock test")
        session.add(user)
        session.flush()
        project = Project(name="Completion lock test", owner_id=user.id)
        session.add(project)
        session.commit()
        session.refresh(project)
        user_id, project_id = user.id, project.id
        with principal_scope(AccessPrincipal("user", str(user_id))):
            try:
                yield session, project
            finally:
                session.rollback()
                with owner_role(session):
                    session.execute(
                        text("DELETE FROM asset_edges WHERE created_by=:id"), {"id": user_id}
                    )
                    _delete_project(session, project_id)
                    session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
                session.commit()


def _delete_project(session: Session, project_id: uuid.UUID) -> None:
    """Remove everything a completed run wrote under the project, in FK order."""

    tables = session.execute(
        text(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'project_id' "
            "AND table_name <> 'projects' AND table_name IN ("
            "  SELECT table_name FROM information_schema.tables "
            "  WHERE table_schema = 'public' AND table_type = 'BASE TABLE')"
        )
    ).scalars()
    remaining = list(tables)
    for _ in range(len(remaining) + 1):
        failed = []
        for table in remaining:
            try:
                with session.begin_nested():
                    session.execute(
                        text(f'DELETE FROM "{table}" WHERE project_id = :id'), {"id": project_id}
                    )
            except DBAPIError:
                failed.append(table)
        if not failed:
            break
        remaining = failed
    session.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})


@pytest.mark.parametrize("history", [False, True], ids=["latest_row", "time_series"])
def test_progress_never_waits_on_the_runs_own_row_lock(
    engine,
    committed_project,
    monkeypatch: pytest.MonkeyPatch,
    history: bool,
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
        name="Completion lock accounts",
        columns=_columns("account_id", "name", *(["seen_at"] if history else [])),
        pk_columns=["account_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column=None if history else "name",
    )
    if history:
        mapping.mapping_config = {
            **mapping.mapping_config,
            "aggregation": "time_series",
            "time_series_properties": [
                {
                    "property": "name",
                    "timestamp_column": "seen_at",
                    "value_column": "name",
                    "value_type": "string",
                }
            ],
        }
        db_session.add(mapping)
        db_session.commit()
        # The patched rows have no stored table to read back, so the build is
        # empty. Recording its proof on the run row is what this test is about.
        monkeypatch.setattr(
            batching_finalization,
            "rebuild_cache_for_mapping",
            lambda *_args, **_kwargs: CacheBuildResult(0, 0, 0),
        )
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {"account_id": "a-1", "name": "Acme", "seen_at": "2026-01-05"},
                {"account_id": "a-2", "name": "Globex", "seen_at": "2026-01-05"},
            ]
        },
    )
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
    observed: list[str] = []
    blocked: list[str] = []

    def report(self, stage, *args, **kwargs):
        # A real second PostgreSQL transaction, as the progress and heartbeat
        # pools use: it must take the row immediately at every checkpoint, or
        # each progress write waits out its statement timeout and is lost.
        try:
            with session_factory() as independent:
                independent.execute(
                    text(
                        "SELECT id FROM tabular_ontology_materialization_runs "
                        "WHERE id = :run_id FOR NO KEY UPDATE NOWAIT"
                    ),
                    {"run_id": run_id},
                ).one()
        except OperationalError:
            blocked.append(stage)
        observed.append(stage)
        return original(self, stage, *args, **kwargs)

    monkeypatch.setattr(MaterializationProgress, "report", report)
    execute_materialization_run(
        run_id=run_id,
        lease=_Lease(),
        lease_token=claim.lease_token,
        include_inferred_relationships=False,
    )
    assert "completion.source_resolution_contract" in observed
    assert "completion.flush_output_link" in observed
    assert blocked == [], blocked
    db_session.expire_all()
    completed = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert completed is not None and completed.status == "completed"
    assert completed.entity_count == 2
    if history:
        assert completed.execution_options[CACHE_COMPLETION]

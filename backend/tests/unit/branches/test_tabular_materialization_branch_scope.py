from __future__ import annotations

import uuid
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlmodel import Session

import backend.modules.ontology.projection.async_runs as async_runs
import backend.modules.ontology.projection.runner as projection_runner
import backend.workers.runtime as worker_runtime
import backend.workers.tabular_materialization as materialization_worker
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
)
from backend.core.ontology.branch_scope import (
    project_branch_scope as branch_scope,
)
from backend.core.ops import drain_lease
from backend.core.ops.tasks.system.run_recovery import (
    run_scheduled_run_recovery,
)
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection import materialization_run_kind
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.projection.materialization_run_kind import (
    dispatch_materialization_run,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import (
    _table_and_mapping,
)
from backend.workers.tabular_materialization import (
    run_tabular_materialization_actor,
)


def test_dispatch_stamps_branch_scope_into_broker_envelope(monkeypatch) -> None:
    run_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    observed: list[tuple[tuple[object, ...], dict[str, object], uuid.UUID | None]] = []

    def capture_send(**options) -> None:
        assert options["tenant_id"] == str(tenant_id)
        observed.append((options["args"], options["kwargs"], current_project_branch_id()))

    row = SimpleNamespace(
        tenant_id=tenant_id, project_branch_id=branch_id, status="queued", rows_total=0
    )
    monkeypatch.setattr(
        materialization_run_kind, "materialization_dispatch_blocker", lambda *_args: None
    )
    session = SimpleNamespace(exec=lambda _: SimpleNamespace(one_or_none=lambda: row))
    monkeypatch.setattr(worker_runtime, "get_session", lambda: nullcontext(session))

    monkeypatch.setattr(
        materialization_worker.run_tabular_materialization_actor,
        "send_with_options",
        capture_send,
    )

    dispatch_materialization_run(run_id=run_id, project_branch_id=branch_id)

    assert observed == [
        (
            (str(run_id),),
            {"project_branch_id": str(branch_id)},
            branch_id,
        )
    ]
    assert current_project_branch_id() is None


def test_worker_reenters_branch_owned_mapping_scope(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, _main_mapping = _table_and_mapping(db_session, project)
    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Materialization branch",
        clock_at=utcnow(),
    )
    db_session.add(environment)
    db_session.flush()
    project_branch_id = environment.id
    with branch_scope(project_branch_id):
        mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=project_branch_id,
            datatable_id=table.id,
            version=2,
            status="active",
            name="Branch-owned team mapping",
            schema_fingerprint="branch-fixture",
            mapping_config={
                "entity_type": "basketball_team",
                "identity_columns": ["team_identity_key"],
                "aggregation": "row_per_entity",
                "name_column": "team_name",
            },
        )
        db_session.add(mapping)
        db_session.flush()
        run = enqueue_materialization_run(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
        )
        run_id = run.id
        db_session.commit()

    observed_scopes: list[tuple[uuid.UUID | None, uuid.UUID | None]] = []

    def fake_projection(
        session: Session,
        *,
        existing_run: TabularOntologyMaterializationRun,
        deferred_terminal_state: MaterializationTerminalState,
        **_kwargs,
    ) -> TabularOntologyMaterializationRun:
        observed_scopes.append((current_project_branch_id(), get_tenant_id()))
        deferred_terminal_state.record("completed")
        session.add(existing_run)
        return existing_run

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        projection_runner,
        "run_tabular_mapping_projection",
        fake_projection,
    )
    monkeypatch.setattr(
        drain_lease,
        "hold_drain_lease",
        lambda *_args, **_kwargs: nullcontext(),
    )

    with branch_scope(project_branch_id):
        run_tabular_materialization_actor.fn(
            str(run_id),
            project_branch_id=str(project_branch_id),
        )

    assert observed_scopes == [(project_branch_id, project.tenant_id)]
    db_session.expire_all()
    with branch_scope(project_branch_id):
        finished = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert finished is not None
    assert finished.status == "completed"


def test_worker_rejects_forged_or_stale_branch_message(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, _main_mapping = _table_and_mapping(db_session, project)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Persisted materialization branch",
        clock_at=utcnow(),
    )
    stale_branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Stale materialization branch",
        clock_at=utcnow(),
    )
    db_session.add_all([branch, stale_branch])
    db_session.flush()

    with branch_scope(branch.id):
        mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            datatable_id=table.id,
            version=2,
            status="active",
            name="Persisted branch mapping",
            schema_fingerprint="persisted-branch-fixture",
            mapping_config={
                "entity_type": "basketball_team",
                "identity_columns": ["team_identity_key"],
                "aggregation": "row_per_entity",
                "name_column": "team_name",
            },
        )
        db_session.add(mapping)
        db_session.flush()
        run = enqueue_materialization_run(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
        )
        run_id = run.id
        db_session.commit()

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)

    def must_not_claim(*_args, **_kwargs):
        raise AssertionError("a forged or stale branch message must not claim the run")

    monkeypatch.setattr(async_runs, "claim_materialization_run", must_not_claim)

    # The first message has stale broker context and omits the optional route;
    # the second also forges the route argument. Both must fail before claim.
    for message_branch_id in (None, str(stale_branch.id)):
        with branch_scope(stale_branch.id):
            run_tabular_materialization_actor.fn(
                str(run_id),
                project_branch_id=message_branch_id,
            )

    db_session.expire_all()
    with branch_scope(branch.id):
        persisted = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert persisted is not None
    assert persisted.status == "queued"


def test_recovery_visits_branch_scope_for_dead_runs(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sweep has to enter the branch, or a branch run is never recovered.

    Branch-scoped rows are invisible from Main, so a sweep that only looks at
    Main reports "nothing to do" for a branch full of wedged runs.
    """

    table, _main_mapping = _table_and_mapping(db_session, project)
    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Recovery branch",
        clock_at=utcnow(),
    )
    db_session.add(environment)
    db_session.flush()

    with branch_scope(environment.id):
        runs: list[TabularOntologyMaterializationRun] = []
        for index in range(2):
            mapping = TabularOntologyMapping(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=environment.id,
                datatable_id=table.id,
                version=index + 2,
                status="active",
                name=f"Branch recovery mapping {index}",
                schema_fingerprint=f"branch-recovery-{index}",
                mapping_config={
                    "entity_type": "basketball_team",
                    "identity_columns": ["team_identity_key"],
                    "aggregation": "row_per_entity",
                    "name_column": "team_name",
                },
            )
            db_session.add(mapping)
            db_session.flush()
            run = enqueue_materialization_run(
                db_session,
                mapping=mapping,
                datatable=table,
                tenant_id=project.tenant_id,
                actor_id=None,
            )
            run.status = "running"
            run.lease_token = uuid.uuid4()
            # Dead, not merely expired: past the lease TTL and then past a
            # full reclaim grace on top of it.
            run.lease_expires_at = utcnow() - timedelta(minutes=6)
            run.first_claimed_at = utcnow() - timedelta(minutes=20)
            run.attempt_count = 1
            runs.append(run)
        db_session.add_all(runs)
        db_session.commit()
        recoverable_ids = [str(run.id) for run in runs]

    dispatched: list[dict[str, object]] = []
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)

    def capture_offer(**options):
        assert options["tenant_id"] == str(project.tenant_id)
        dispatched.append({"run_id": options["args"][0], **options["kwargs"]})

    monkeypatch.setattr(
        materialization_worker.run_tabular_materialization_actor,
        "send_with_options",
        capture_offer,
    )

    assert run_scheduled_run_recovery(db_session) == 2
    # Both runs are recovered; the project takes one delivery at a time, so the
    # younger one stays queued with the reason it waits.
    assert [message["run_id"] for message in dispatched] == recoverable_ids[:1]
    with branch_scope(environment.id):
        for run in runs:
            db_session.refresh(run)
        assert [run.status for run in runs] == ["queued", "queued"]
        assert runs[0].blocked_reason is None
        assert runs[1].blocked_reason
    # Recovery reserves broker delivery but does not claim execution. The
    # actor in this branch creates the lease when it actually starts.
    assert all("lease_token" not in message for message in dispatched)
    assert all(message["project_branch_id"] == str(environment.id) for message in dispatched)

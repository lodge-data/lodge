"""A finished materialization hands its project slot to the run refused for it."""

from __future__ import annotations

import uuid
from contextlib import nullcontext

import pytest
from sqlmodel import Session

import backend.modules.ontology.projection.materialization_admission_handoff as handoff
import backend.modules.ontology.projection.materialization_run_kind as run_kind_module
import backend.modules.ontology.projection.runner as projection_runner
import backend.workers.runtime as worker_runtime
from backend.core.ops import drain_lease
from backend.core.runtime import Claimed, Refused
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import (
    BLOCKED_PROJECT_ADMISSION,
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.projection.materialization_admission_handoff import (
    offer_after_purge,
    offer_next_admission_waiter,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.modules.ontology.tabular_mapping.purge_admission import (
    BLOCKED_BEHIND_MATERIALIZATION,
    BLOCKED_YIELDING_TO_PURGE,
)
from backend.modules.ontology.tabular_mapping.purge_runs import claim_mapping_purge_run
from backend.modules.ontology.tabular_mapping.writer_admission import BLOCKED_TENANT_ADMISSION
from backend.tests.unit.network.test_tabular_mapping_purge_lifecycle import _purge_run
from backend.tests.unit.tabular.test_inferred_materialization_dependencies import _link
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping
from backend.workers.tabular_materialization import run_tabular_materialization_actor

pytestmark = pytest.mark.unit


@pytest.fixture
def strict_admission(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "materialization_project_admission_concurrency", 1)


@pytest.fixture
def tenant_share_of_one(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "materialization_tenant_admission_concurrency", 1)


def _sibling_project(session: Session, project: Project) -> Project:
    sibling = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name=f"Sibling {uuid.uuid4().hex[:6]}",
        description="same tenant, another project",
        owner_id=project.owner_id,
    )
    session.add(sibling)
    session.commit()
    return sibling


@pytest.fixture
def offers(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    sent: list[uuid.UUID] = []

    def record(*, run_id: uuid.UUID, project_branch_id: uuid.UUID | None = None) -> None:
        sent.append(run_id)

    monkeypatch.setattr(run_kind_module, "dispatch_materialization_run", record)
    return sent


def _enqueue(session: Session, project: Project) -> TabularOntologyMaterializationRun:
    table, mapping = _table_and_mapping(session, project)
    run = enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    session.commit()
    return run


def _finish(session: Session, run_id: uuid.UUID) -> None:
    run = session.get(TabularOntologyMaterializationRun, run_id)
    assert run is not None
    run.status = "completed"
    run.lease_token = None
    run.lease_expires_at = None
    session.add(run)
    session.commit()


def test_finished_run_offers_the_oldest_refused_waiter(
    db_session: Session,
    session_factory,
    project: Project,
    strict_admission: None,
    offers: list[uuid.UUID],
) -> None:
    holder = _enqueue(db_session, project)
    older = _enqueue(db_session, project)
    newer = _enqueue(db_session, project)
    assert isinstance(claim_materialization_run(db_session, run_id=holder.id), Claimed)
    db_session.commit()
    for waiter in (older, newer):
        assert not isinstance(claim_materialization_run(db_session, run_id=waiter.id), Claimed)
        db_session.commit()
    db_session.expire_all()
    before = db_session.get(TabularOntologyMaterializationRun, older.id)
    assert before is not None and before.blocked_reason == BLOCKED_PROJECT_ADMISSION
    dispatch_count = before.dispatch_count

    _finish(db_session, holder.id)
    offered = offer_next_admission_waiter(
        session_factory, project_id=project.id, tenant_id=project.tenant_id
    )

    assert offered == [older.id]
    assert offers == [older.id]
    db_session.expire_all()
    renewed = db_session.get(TabularOntologyMaterializationRun, older.id)
    assert renewed is not None
    assert renewed.blocked_reason is None
    assert renewed.dispatch_count == dispatch_count + 1
    assert renewed.dispatch_expires_at is not None
    # The offered run is admitted now that the slot is free.
    assert isinstance(claim_materialization_run(db_session, run_id=older.id), Claimed)


def test_finished_run_passes_over_a_waiter_that_could_not_start(
    db_session: Session,
    session_factory,
    project: Project,
    strict_admission: None,
    offers: list[uuid.UUID],
) -> None:
    """The older waiter links to the newer one's records, so the newer runs first.

    Offering the older one spent the handoff on a refusal, and the project sat
    idle until a two-minute reservation expired.
    """

    holder = _enqueue(db_session, project)
    source_table, source = _table_and_mapping(db_session, project)
    target_table, target = _table_and_mapping(db_session, project)
    _link(db_session, source, target)
    linked, upstream = (
        enqueue_materialization_run(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
        )
        for table, mapping in ((source_table, source), (target_table, target))
    )
    db_session.commit()
    assert isinstance(claim_materialization_run(db_session, run_id=holder.id), Claimed)
    db_session.commit()
    for waiter in (linked, upstream):
        assert isinstance(claim_materialization_run(db_session, run_id=waiter.id), Refused)
        db_session.commit()

    _finish(db_session, holder.id)
    offer_next_admission_waiter(session_factory, project_id=project.id, tenant_id=project.tenant_id)
    assert offers == [upstream.id]

    db_session.expire_all()
    assert isinstance(claim_materialization_run(db_session, run_id=upstream.id), Claimed)
    db_session.commit()
    _finish(db_session, upstream.id)
    offer_next_admission_waiter(session_factory, project_id=project.id, tenant_id=project.tenant_id)
    assert offers == [upstream.id, linked.id]


def test_run_with_an_offer_in_flight_is_not_offered_twice(
    db_session: Session,
    session_factory,
    project: Project,
    strict_admission: None,
    offers: list[uuid.UUID],
) -> None:
    # Never delivered, so never refused: its first offer is still on the queue.
    _enqueue(db_session, project)

    assert (
        offer_next_admission_waiter(
            session_factory, project_id=project.id, tenant_id=project.tenant_id
        )
        == []
    )
    assert offers == []


def test_actor_hands_off_after_its_run_completes(
    db_session: Session,
    session_factory,
    project: Project,
    strict_admission: None,
    offers: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    holder = _enqueue(db_session, project)
    waiter = _enqueue(db_session, project)
    holder_id, waiter_id = holder.id, waiter.id

    def fake_projection(
        session: Session,
        *,
        existing_run: TabularOntologyMaterializationRun,
        deferred_terminal_state: MaterializationTerminalState,
        **_kwargs,
    ) -> TabularOntologyMaterializationRun:
        # The waiter is delivered while the holder runs and is refused.
        with session_factory() as other:
            refused = claim_materialization_run(other, run_id=waiter_id)
            other.commit()
        assert not isinstance(refused, Claimed)
        existing_run.row_count = 20
        existing_run.entity_count = 20
        existing_run.failed_row_count = 0
        deferred_terminal_state.record("completed")
        session.add(existing_run)
        return existing_run

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(projection_runner, "run_tabular_mapping_projection", fake_projection)
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_args, **_kwargs: nullcontext())

    run_tabular_materialization_actor.fn(str(holder_id))

    db_session.expire_all()
    finished = db_session.get(TabularOntologyMaterializationRun, holder_id)
    assert finished is not None and finished.status == "completed"
    assert offers == [waiter_id]


def test_actor_hands_off_after_its_run_raises(
    db_session: Session,
    session_factory,
    project: Project,
    strict_admission: None,
    offers: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    holder = _enqueue(db_session, project)
    waiter = _enqueue(db_session, project)
    holder_id, waiter_id = holder.id, waiter.id

    def failing_projection(_session: Session, **_kwargs) -> TabularOntologyMaterializationRun:
        with session_factory() as other:
            refused = claim_materialization_run(other, run_id=waiter_id)
            other.commit()
        assert not isinstance(refused, Claimed)
        raise RuntimeError("the load broke")

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(projection_runner, "run_tabular_mapping_projection", failing_projection)
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_args, **_kwargs: nullcontext())

    with pytest.raises(RuntimeError, match="the load broke"):
        run_tabular_materialization_actor.fn(str(holder_id))

    db_session.expire_all()
    finished = db_session.get(TabularOntologyMaterializationRun, holder_id)
    assert finished is not None and finished.status == "failed"
    assert offers == [waiter_id]


def test_tenant_share_refuses_another_project_of_the_same_tenant(
    db_session: Session,
    project: Project,
    strict_admission: None,
    tenant_share_of_one: None,
    offers: list[uuid.UUID],
) -> None:
    holder = _enqueue(db_session, project)
    waiter = _enqueue(db_session, _sibling_project(db_session, project))
    assert isinstance(claim_materialization_run(db_session, run_id=holder.id), Claimed)
    db_session.commit()

    assert not isinstance(claim_materialization_run(db_session, run_id=waiter.id), Claimed)
    db_session.commit()

    db_session.expire_all()
    refused = db_session.get(TabularOntologyMaterializationRun, waiter.id)
    assert refused is not None
    assert refused.status == "queued"
    assert refused.blocked_reason == BLOCKED_TENANT_ADMISSION
    assert refused.attempt_count == 0


def test_tenant_share_ignores_other_tenants(
    db_session: Session,
    project: Project,
    strict_admission: None,
    tenant_share_of_one: None,
    offers: list[uuid.UUID],
) -> None:
    from backend.tests.unit.tabular.materialization_fair_queue_fixtures import fair_project

    holder = _enqueue(db_session, project)
    other_tenant = fair_project(db_session, uuid.uuid4(), project.owner_id)
    outsider = _enqueue(db_session, other_tenant)
    assert isinstance(claim_materialization_run(db_session, run_id=holder.id), Claimed)
    db_session.commit()

    assert isinstance(claim_materialization_run(db_session, run_id=outsider.id), Claimed)


def test_finished_run_hands_its_tenant_share_to_the_waiting_project(
    db_session: Session,
    session_factory,
    project: Project,
    strict_admission: None,
    tenant_share_of_one: None,
    offers: list[uuid.UUID],
) -> None:
    holder = _enqueue(db_session, project)
    waiter = _enqueue(db_session, _sibling_project(db_session, project))
    assert isinstance(claim_materialization_run(db_session, run_id=holder.id), Claimed)
    db_session.commit()
    assert not isinstance(claim_materialization_run(db_session, run_id=waiter.id), Claimed)
    db_session.commit()

    _finish(db_session, holder.id)
    offered = offer_next_admission_waiter(
        session_factory, project_id=project.id, tenant_id=project.tenant_id
    )

    # The holder's own project has no waiter; the tenant's other project does.
    assert offered == [waiter.id]
    assert offers == [waiter.id]
    assert isinstance(claim_materialization_run(db_session, run_id=waiter.id), Claimed)


def test_without_a_tenant_cap_only_the_project_waiter_is_offered(
    db_session: Session,
    session_factory,
    project: Project,
    strict_admission: None,
    offers: list[uuid.UUID],
) -> None:
    holder = _enqueue(db_session, project)
    sibling_run = _enqueue(db_session, _sibling_project(db_session, project))
    assert isinstance(claim_materialization_run(db_session, run_id=holder.id), Claimed)
    db_session.commit()
    # Uncapped, the sibling project's run is admitted beside the holder.
    assert isinstance(claim_materialization_run(db_session, run_id=sibling_run.id), Claimed)
    db_session.commit()

    _finish(db_session, holder.id)
    assert (
        offer_next_admission_waiter(
            session_factory, project_id=project.id, tenant_id=project.tenant_id
        )
        == []
    )


@pytest.fixture
def purge_offers(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    sent: list[uuid.UUID] = []

    def record(*, run_id: uuid.UUID, project_branch_id: uuid.UUID | None = None) -> None:
        sent.append(run_id)

    monkeypatch.setattr(handoff, "dispatch_mapping_purge_run", record)
    return sent


def _purge_refused_behind(db_session: Session, project: Project) -> uuid.UUID:
    purge = _purge_run(db_session, project)
    assert isinstance(claim_mapping_purge_run(db_session, run_id=purge.id), Refused)
    db_session.commit()
    db_session.refresh(purge)
    assert purge.blocked_reason == BLOCKED_BEHIND_MATERIALIZATION
    return purge.id


def test_finished_run_hands_its_tenant_to_the_waiting_purge_first(
    db_session: Session,
    session_factory,
    project: Project,
    strict_admission: None,
    offers: list[uuid.UUID],
    purge_offers: list[uuid.UUID],
) -> None:
    holder = _enqueue(db_session, project)
    assert isinstance(claim_materialization_run(db_session, run_id=holder.id), Claimed)
    db_session.commit()
    purge_id = _purge_refused_behind(db_session, project)
    # Queued behind the purge: offering it now would only be refused.
    sibling_run = _enqueue(db_session, _sibling_project(db_session, project))
    assert isinstance(claim_materialization_run(db_session, run_id=sibling_run.id), Refused)
    db_session.commit()

    _finish(db_session, holder.id)
    offered = offer_next_admission_waiter(
        session_factory, project_id=project.id, tenant_id=project.tenant_id
    )

    assert offered == [purge_id]
    assert purge_offers == [purge_id]
    assert offers == []
    assert isinstance(claim_mapping_purge_run(db_session, run_id=purge_id), Claimed)


def test_finished_purge_hands_back_to_one_yielding_run_per_project(
    db_session: Session,
    session_factory,
    project: Project,
    strict_admission: None,
    offers: list[uuid.UUID],
    purge_offers: list[uuid.UUID],
) -> None:
    holder = _enqueue(db_session, project)
    assert isinstance(claim_materialization_run(db_session, run_id=holder.id), Claimed)
    db_session.commit()
    purge_id = _purge_refused_behind(db_session, project)
    sibling = _sibling_project(db_session, project)
    older, newer = _enqueue(db_session, sibling), _enqueue(db_session, sibling)
    for waiter in (older, newer):
        assert isinstance(claim_materialization_run(db_session, run_id=waiter.id), Refused)
        db_session.commit()
    db_session.expire_all()
    refused = db_session.get(TabularOntologyMaterializationRun, older.id)
    assert refused is not None and refused.blocked_reason == BLOCKED_YIELDING_TO_PURGE

    _finish(db_session, holder.id)
    assert isinstance(claim_mapping_purge_run(db_session, run_id=purge_id), Claimed)
    db_session.commit()
    _finish_purge(db_session, purge_id)
    offered = offer_after_purge(session_factory, purge_run_id=purge_id)

    assert offered == [older.id]
    assert offers == [older.id]
    assert purge_offers == []
    assert isinstance(claim_materialization_run(db_session, run_id=older.id), Claimed)


def _finish_purge(session: Session, run_id: uuid.UUID) -> None:
    from backend.models.tables.tabular_ontology_purge import TabularOntologyMappingPurgeRun

    run = session.get(TabularOntologyMappingPurgeRun, run_id)
    assert run is not None
    run.status = "completed"
    run.lease_token = None
    run.lease_expires_at = None
    session.add(run)
    session.commit()

"""Branch-aware, duplicate-safe recovery for ontology extraction batches."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from threading import Barrier
from typing import Iterator

import pytest
from dramatiq.middleware import Shutdown
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ops.tasks.system import ontology_extraction_recovery
from backend.models.base import utcnow
from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_STATUS_COMPLETED,
    BATCH_STATUS_RUNNING,
    SCOPE_KIND_ALL,
    OntologyExtractionBatch,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.extraction_batch.runner_config import STALE_HEARTBEAT_SECONDS
from backend.modules.ontology.extraction_batch.runner_db import (
    DISPATCH_RESERVATION_SECONDS,
    _claim_batch,
    _flush_progress,
    reserve_extraction_batch_recovery,
)
from backend.tests.unit.extraction_batch.conftest import CommittedWorld


@contextmanager
def _same_session(session: Session) -> Iterator[Session]:
    yield session


def _queued_batch(session: Session, project: Project) -> OntologyExtractionBatch:
    batch = OntologyExtractionBatch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope_kind=SCOPE_KIND_ALL,
        status="queued",
    )
    session.add(batch)
    session.commit()
    return batch


def test_recovery_redrives_abandoned_batch_in_its_exact_branch(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Extraction recovery branch",
        clock_at=utcnow(),
    )
    db_session.add(environment)
    db_session.flush()

    with selected_branch_scope(environment.id):
        batch = OntologyExtractionBatch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            scope_kind=SCOPE_KIND_ALL,
            status=BATCH_STATUS_RUNNING,
            heartbeat_at=utcnow() - timedelta(minutes=5),
        )
        db_session.add(batch)
        db_session.commit()
        batch_id = batch.id

    dispatched: list[tuple[object, object, object]] = []
    monkeypatch.setattr(
        ontology_extraction_recovery,
        "enqueue_extraction_batch",
        lambda *, batch_id, project_branch_id, recovery_dispatch_token: dispatched.append(
            (batch_id, project_branch_id, recovery_dispatch_token)
        ),
    )

    assert ontology_extraction_recovery.run_scheduled_ontology_extraction_recovery(db_session) == 1
    assert len(dispatched) == 1
    assert dispatched[0][:2] == (batch_id, environment.id)
    assert isinstance(dispatched[0][2], uuid.UUID)


def test_recovery_reservation_suppresses_ticks_and_only_matching_delivery_claims(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batch = _queued_batch(db_session, project)
    batch.created_at = utcnow() - timedelta(minutes=2)
    db_session.add(batch)
    db_session.commit()
    deliveries: list[dict[str, object]] = []
    monkeypatch.setattr(
        ontology_extraction_recovery,
        "active_project_branch_scopes",
        lambda _session: [None],
    )
    monkeypatch.setattr(
        ontology_extraction_recovery,
        "enqueue_extraction_batch",
        lambda **kwargs: deliveries.append(kwargs),
    )

    assert ontology_extraction_recovery.run_scheduled_ontology_extraction_recovery(db_session) == 1
    for _ in range(5):
        assert (
            ontology_extraction_recovery.run_scheduled_ontology_extraction_recovery(db_session)
            == 0
        )
    assert len(deliveries) == 1
    reservation = deliveries[0]["recovery_dispatch_token"]
    assert isinstance(reservation, uuid.UUID)

    def factory():
        return _same_session(db_session)
    for _ in range(5):
        assert _claim_batch(factory, batch.id, uuid.uuid4(), utcnow()) is None
    assert (
        _claim_batch(
            factory,
            batch.id,
            uuid.uuid4(),
            utcnow(),
            recovery_dispatch_token=reservation,
        )
        is not None
    )
    assert (
        _claim_batch(
            factory,
            batch.id,
            uuid.uuid4(),
            utcnow(),
            recovery_dispatch_token=reservation,
        )
        is None
    )


def test_expired_reservation_rotates_and_old_delivery_cannot_claim(
    db_session: Session,
    project: Project,
) -> None:
    batch = _queued_batch(db_session, project)
    old_token = uuid.uuid4()
    assert reserve_extraction_batch_recovery(
        db_session,
        batch_id=batch.id,
        reservation_token=old_token,
    )
    db_session.refresh(batch)
    assert batch.dispatch_reserved_until is not None
    assert batch.dispatch_reserved_until > utcnow() + timedelta(
        seconds=DISPATCH_RESERVATION_SECONDS - 5
    )
    batch.dispatch_reserved_until = utcnow() - timedelta(seconds=1)
    db_session.add(batch)
    db_session.commit()
    new_token = uuid.uuid4()
    assert reserve_extraction_batch_recovery(
        db_session,
        batch_id=batch.id,
        reservation_token=new_token,
    )

    def factory():
        return _same_session(db_session)
    assert (
        _claim_batch(
            factory,
            batch.id,
            uuid.uuid4(),
            utcnow(),
            recovery_dispatch_token=old_token,
        )
        is None
    )
    assert (
        _claim_batch(
            factory,
            batch.id,
            uuid.uuid4(),
            utcnow(),
            recovery_dispatch_token=new_token,
        )
        is not None
    )
    db_session.refresh(batch)
    assert batch.recovery_dispatch_count == 2


def test_two_concurrent_recovery_reservations_commit_exactly_one(
    engine: Engine,
) -> None:
    world = CommittedWorld(engine)
    try:
        batch_id = world.create_batch(scope_kind=SCOPE_KIND_ALL)
        tokens = (uuid.uuid4(), uuid.uuid4())
        barrier = Barrier(2)

        def reserve(token: uuid.UUID) -> tuple[uuid.UUID, bool]:
            barrier.wait()
            with world.session() as session:
                return token, reserve_extraction_batch_recovery(
                    session,
                    batch_id=batch_id,
                    reservation_token=token,
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(reserve, tokens))

        winners = [token for token, reserved in results if reserved]
        assert len(winners) == 1
        with world.session() as session:
            batch = session.get(OntologyExtractionBatch, batch_id)
            assert batch is not None
            assert batch.dispatch_reservation_token == winners[0]
            assert batch.recovery_dispatch_count == 1
    finally:
        world.cleanup()


def test_actor_shutdown_leaves_stale_batch_for_one_reserved_recovery(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.ontology.extraction_batch import runner
    from backend.workers import ontology_extraction as worker

    batch = _queued_batch(db_session, project)
    def factory():
        return _same_session(db_session)

    owner_token = uuid.uuid4()

    def interrupted(batch_id: uuid.UUID, **_kwargs: object) -> None:
        assert _claim_batch(factory, batch_id, owner_token, utcnow()) is not None
        raise Shutdown()

    monkeypatch.setattr(runner, "run_extraction_batch", interrupted)
    with pytest.raises(Shutdown):
        worker.run_extraction_batch_actor.fn(str(batch.id), None, None)
    assert worker.run_extraction_batch_actor.options.get("notify_shutdown") is True

    db_session.refresh(batch)
    assert batch.status == BATCH_STATUS_RUNNING
    batch.heartbeat_at = utcnow() - timedelta(seconds=STALE_HEARTBEAT_SECONDS + 1)
    db_session.add(batch)
    db_session.commit()
    deliveries: list[dict[str, object]] = []
    monkeypatch.setattr(
        ontology_extraction_recovery,
        "active_project_branch_scopes",
        lambda _session: [None],
    )
    monkeypatch.setattr(
        ontology_extraction_recovery,
        "enqueue_extraction_batch",
        lambda **kwargs: deliveries.append(kwargs),
    )

    assert ontology_extraction_recovery.run_scheduled_ontology_extraction_recovery(db_session) == 1
    assert ontology_extraction_recovery.run_scheduled_ontology_extraction_recovery(db_session) == 0
    assert len(deliveries) == 1
    assert not _flush_progress(
        factory,
        batch.id,
        owner_token,
        now=utcnow(),
        rate_limit_hits=0,
        status=BATCH_STATUS_COMPLETED,
        mark_completed=True,
    )
    db_session.refresh(batch)
    assert batch.status == "queued"

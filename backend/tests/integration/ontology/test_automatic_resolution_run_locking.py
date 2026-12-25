"""Row locks that keep a coalesced resolution request from being missed.

A materialization that coalesces into an existing run holds that run's row
until it commits, so the run cannot start reading candidates before the new
entities are visible. These tests use two real connections, because the
savepoint-isolated ``db_session`` shares one connection and cannot observe a
lock.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_PENDING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
    promote_pending_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.automatic_runs import (
    ResolutionRequestOutcome,
    request_resolution_after_materialization,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)

pytestmark = pytest.mark.integration

ENTITY_TYPE = "publication"


@pytest.fixture
def committed_contract(engine: Engine) -> Iterator[EntityResolutionContract]:
    owner_id, project_id = uuid.uuid4(), uuid.uuid4()
    with Session(engine) as setup:
        setup.add(
            User(
                id=owner_id,
                email=f"auto-resolution-{owner_id}@test.local",
                display_name="Automatic resolution lock test",
            )
        )
        setup.flush()
        setup.add(Project(id=project_id, tenant_id=None, name="Auto resolution", owner_id=owner_id))
        setup.flush()
        contract = EntityResolutionContract(
            tenant_id=None,
            project_id=project_id,
            entity_type_name=ENTITY_TYPE,
            strategy="deterministic_only",
            hard_identifier_namespaces=["doi"],
            activation_gate_config={"enabled": True, "fail_on_candidate_truncation": True},
        )
        setup.add(contract)
        setup.commit()
        setup.refresh(contract)
        setup.expunge(contract)
    try:
        yield contract
    finally:
        with Session(engine) as cleanup:
            for run in cleanup.exec(
                select(EntityResolutionRun).where(col(EntityResolutionRun.project_id) == project_id)
            ):
                cleanup.delete(run)
            cleanup.flush()
            cleanup.delete(cleanup.get(Project, project_id))
            cleanup.flush()
            cleanup.delete(cleanup.get(User, owner_id))
            cleanup.commit()


def _run(engine: Engine, contract: EntityResolutionContract, status: str) -> uuid.UUID:
    with Session(engine) as session:
        run = create_queued_resolution_run(
            session,
            tenant_id=None,
            project_id=contract.project_id,
            contract_id=contract.id,
            status=status,
        )
        session.commit()
        return run.id


def _request(session: Session, contract: EntityResolutionContract) -> ResolutionRequestOutcome:
    return request_resolution_after_materialization(
        session,
        tenant_id=None,
        project_id=contract.project_id,
        entity_type_name=ENTITY_TYPE,
        changed_entity_count=1,
        actor_id=None,
        materialization_run_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
    )


def test_an_unstarted_run_cannot_start_until_the_coalescing_refresh_commits(
    engine: Engine, committed_contract: EntityResolutionContract
) -> None:
    queued_id = _run(engine, committed_contract, "queued")
    # The worker's queued->running flip locks the row FOR UPDATE.
    worker_flip = (
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.id) == queued_id)
        .with_for_update(nowait=True)
    )

    with Session(engine) as materialization, Session(engine) as worker:
        outcome = _request(materialization, committed_contract)
        assert outcome.details["outcome"] == "coalesced"
        assert outcome.details["resolution_run_id"] == str(queued_id)
        with pytest.raises(OperationalError):
            worker.exec(worker_flip).one()
        worker.rollback()
        materialization.commit()

        assert worker.exec(worker_flip).one().id == queued_id


def test_a_follow_up_joined_by_an_uncommitted_refresh_is_not_promoted_yet(
    engine: Engine, committed_contract: EntityResolutionContract
) -> None:
    pending_id = _run(engine, committed_contract, RESOLUTION_RUN_PENDING)

    with Session(engine) as materialization, Session(engine) as promoter:
        outcome = _request(materialization, committed_contract)
        assert outcome.details["resolution_run_id"] == str(pending_id)
        skipped = promote_pending_resolution_run(
            promoter, project_id=committed_contract.project_id, entity_type_name=ENTITY_TYPE
        )
        materialization.commit()
        promoted = promote_pending_resolution_run(
            promoter, project_id=committed_contract.project_id, entity_type_name=ENTITY_TYPE
        )

    assert skipped is None
    assert promoted == pending_id

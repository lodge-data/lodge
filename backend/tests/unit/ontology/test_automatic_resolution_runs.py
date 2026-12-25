"""Source refreshes request resolution runs, coalesced per type and branch.

A tabular materialization asks for one resolution run of the type it wrote.
These tests pin the request (pending row, or coalescing into an unstarted or a
pending run), the skips (operational type, no runnable contract, nothing
changed), promotion (one run at a time per type, duplicates collapsed, the
contract re-read), branch scoping, and that an automatic run applies the
contract's auto-merge band.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_PENDING,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs import (
    automatic_run_promotion,
    automatic_runs,
)
from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
    promote_after_materialization,
    promote_after_resolution_run,
    promote_pending_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.automatic_runs import (
    SKIP_NO_ACTIVE_CONTRACT,
    SKIP_NO_CHANGED_ENTITIES,
    SKIP_OPERATIONAL_TYPE,
    automatic_run_applies_auto_merge,
    request_resolution_after_materialization,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    RESOLUTION_RUN_CANCELLED_EVENT,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    REQUESTED_METADATA_KEY,
    create_queued_resolution_run,
)

pytestmark = pytest.mark.unit

ENTITY_TYPE = "publication"


def _contract(
    session: Session,
    project: Project,
    *,
    strategy: str = "deterministic_only",
    entity_type: str = ENTITY_TYPE,
    version: int = 1,
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=version,
        enabled=True,
        strategy=strategy,
        hard_identifier_namespaces=["doi"] if strategy != "disabled" else [],
        weak_identifier_namespaces=[],
        activation_gate_config=(
            {
                "enabled": True,
                "source_definition_required": False,
                "fail_on_candidate_truncation": True,
            }
            if strategy != "disabled"
            else {}
        ),
    )
    session.add(contract)
    session.commit()
    return contract


def _request(
    session: Session,
    project: Project,
    *,
    changed: int = 2,
    entity_type: str = ENTITY_TYPE,
) -> automatic_runs.ResolutionRequestOutcome:
    # The materialization worker requests under the run's tenant scope.
    with tenant_scope(project.tenant_id):
        outcome = request_resolution_after_materialization(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=entity_type,
            changed_entity_count=changed,
            actor_id=None,
            materialization_run_id=uuid.uuid4(),
            mapping_id=uuid.uuid4(),
        )
        session.commit()
    return outcome


def _runs(
    session: Session, project: Project, status: str | None = None
) -> list[EntityResolutionRun]:
    stmt = select(EntityResolutionRun).where(col(EntityResolutionRun.project_id) == project.id)
    if status is not None:
        stmt = stmt.where(col(EntityResolutionRun.status) == status)
    return list(session.exec(stmt.order_by(col(EntityResolutionRun.created_at))).all())


def _started_run(session: Session, contract: EntityResolutionContract) -> EntityResolutionRun:
    run = create_queued_resolution_run(
        session,
        tenant_id=contract.tenant_id,
        project_id=contract.project_id,
        contract_id=contract.id,
    )
    run.status = RESOLUTION_RUN_RUNNING
    run.started_at = run.created_at
    session.add(run)
    session.commit()
    return run


def _session_factory(session: Session) -> Any:
    @contextmanager
    def factory() -> Iterator[Session]:
        with Session(session.get_bind()) as fresh:
            yield fresh

    return factory


def test_request_with_no_active_run_writes_a_pending_run_that_promotion_queues(
    db_session: Session, project: Project
) -> None:
    contract = _contract(db_session, project)

    outcome = _request(db_session, project)

    assert outcome.stage_status == "completed"
    assert outcome.details["outcome"] == "enqueued"
    assert "starts_after_run_id" not in outcome.details
    (pending,) = _runs(db_session, project)
    assert str(pending.id) == outcome.details["resolution_run_id"]
    assert pending.status == RESOLUTION_RUN_PENDING
    requested = pending.metadata_json[REQUESTED_METADATA_KEY]
    assert requested["apply_auto_merge"] is True
    assert requested["trigger"]["kind"] == "tabular_materialization"

    promoted = promote_pending_resolution_run(
        db_session, project_id=project.id, entity_type_name=ENTITY_TYPE
    )

    assert promoted == pending.id
    db_session.refresh(pending)
    assert pending.status == RESOLUTION_RUN_QUEUED
    assert pending.contract_id == contract.id


def test_request_coalesces_into_a_queued_run_that_has_not_started(
    db_session: Session, project: Project
) -> None:
    contract = _contract(db_session, project)
    queued = create_queued_resolution_run(
        db_session, tenant_id=project.tenant_id, project_id=project.id, contract_id=contract.id
    )
    db_session.commit()

    outcome = _request(db_session, project)

    assert outcome.details["outcome"] == "coalesced"
    assert outcome.details["resolution_run_id"] == str(queued.id)
    assert [run.id for run in _runs(db_session, project)] == [queued.id]


def test_requests_behind_a_running_run_share_one_pending_follow_up(
    db_session: Session, project: Project
) -> None:
    contract = _contract(db_session, project)
    running = _started_run(db_session, contract)

    first = _request(db_session, project)
    second = _request(db_session, project)
    third = _request(db_session, project)

    assert first.details["outcome"] == "enqueued"
    assert first.details["starts_after_run_id"] == str(running.id)
    for later in (second, third):
        assert later.details["outcome"] == "coalesced"
        assert later.details["resolution_run_id"] == first.details["resolution_run_id"]
    assert len(_runs(db_session, project, RESOLUTION_RUN_PENDING)) == 1
    assert (
        promote_pending_resolution_run(
            db_session, project_id=project.id, entity_type_name=ENTITY_TYPE
        )
        is None
    )

    running.status = RESOLUTION_RUN_COMPLETED
    db_session.add(running)
    db_session.commit()
    promoted = promote_pending_resolution_run(
        db_session, project_id=project.id, entity_type_name=ENTITY_TYPE
    )

    assert str(promoted) == first.details["resolution_run_id"]


def test_a_queued_run_that_already_started_gets_a_follow_up(
    db_session: Session, project: Project
) -> None:
    # A worker handoff returns a started run to queued; it may have read its
    # candidates already, so it cannot absorb newer entities.
    contract = _contract(db_session, project)
    handed_off = _started_run(db_session, contract)
    handed_off.status = RESOLUTION_RUN_QUEUED
    db_session.add(handed_off)
    db_session.commit()

    outcome = _request(db_session, project)

    assert outcome.details["outcome"] == "enqueued"
    assert outcome.details["starts_after_run_id"] == str(handed_off.id)


def test_promotion_collapses_racing_pending_requests_into_the_oldest(
    db_session: Session, project: Project
) -> None:
    contract = _contract(db_session, project)
    oldest, newer = (
        create_queued_resolution_run(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            status=RESOLUTION_RUN_PENDING,
        )
        for _ in range(2)
    )
    db_session.commit()

    promoted = promote_pending_resolution_run(
        db_session, project_id=project.id, entity_type_name=ENTITY_TYPE
    )

    assert promoted == oldest.id
    db_session.refresh(newer)
    assert newer.status == RESOLUTION_RUN_CANCELLED
    assert newer.progress["detail"] == {
        "reason": "coalesced",
        "coalesced_into_run_id": str(oldest.id),
    }
    cancelled = db_session.exec(
        select(DomainEvent).where(col(DomainEvent.verb) == RESOLUTION_RUN_CANCELLED_EVENT)
    ).all()
    assert [event.asset_id for event in cancelled] == [newer.id]


def test_operational_types_are_never_resolved(db_session: Session, project: Project) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="shipment",
            display_name="Shipment",
            stratum="operational",
            properties=[],
        )
    )
    _contract(db_session, project, entity_type="shipment")

    outcome = _request(db_session, project, entity_type="shipment")

    assert outcome.stage_status == "skipped"
    assert outcome.details["reason"] == SKIP_OPERATIONAL_TYPE
    assert _runs(db_session, project) == []


@pytest.mark.parametrize("strategy", ["disabled", "qa_sample", None])
def test_types_without_a_runnable_contract_are_skipped(
    db_session: Session, project: Project, strategy: str | None
) -> None:
    if strategy is not None:
        _contract(db_session, project, strategy=strategy)

    outcome = _request(db_session, project)

    assert outcome.stage_status == "skipped"
    assert outcome.details["reason"] == SKIP_NO_ACTIVE_CONTRACT
    assert outcome.details["contract_strategy"] == strategy
    assert _runs(db_session, project) == []


def test_a_wildcard_contract_governs_types_without_their_own(
    db_session: Session, project: Project
) -> None:
    _contract(db_session, project, entity_type="*")

    outcome = _request(db_session, project)

    assert outcome.details["outcome"] == "enqueued"
    assert outcome.details["contract_entity_type"] == "*"
    (pending,) = _runs(db_session, project)
    assert pending.entity_type_name == "*"
    assert (
        promote_pending_resolution_run(db_session, project_id=project.id, entity_type_name="*")
        == pending.id
    )


def test_a_type_that_disables_resolution_is_not_swept_in_by_the_wildcard(
    db_session: Session, project: Project
) -> None:
    _contract(db_session, project, entity_type="*")
    _contract(db_session, project, strategy="disabled")

    outcome = _request(db_session, project)

    assert outcome.details["reason"] == SKIP_NO_ACTIVE_CONTRACT
    assert outcome.details["contract_strategy"] == "disabled"
    assert _runs(db_session, project) == []


def test_a_refresh_that_changed_no_entities_requests_nothing(
    db_session: Session, project: Project
) -> None:
    _contract(db_session, project)

    outcome = _request(db_session, project, changed=0)

    assert outcome.details["reason"] == SKIP_NO_CHANGED_ENTITIES
    assert _runs(db_session, project) == []


def test_promotion_closes_a_request_whose_contract_was_disabled_meanwhile(
    db_session: Session, project: Project
) -> None:
    contract = _contract(db_session, project)
    outcome = _request(db_session, project)
    contract.strategy = "disabled"
    db_session.add(contract)
    db_session.commit()

    promoted = promote_pending_resolution_run(
        db_session, project_id=project.id, entity_type_name=ENTITY_TYPE
    )

    assert promoted is None
    run = db_session.get(EntityResolutionRun, uuid.UUID(outcome.details["resolution_run_id"]))
    assert run is not None
    assert run.status == RESOLUTION_RUN_CANCELLED
    assert run.progress["detail"]["reason"] == SKIP_NO_ACTIVE_CONTRACT


def test_requests_stay_on_the_branch_the_materialization_wrote_to(
    db_session: Session, project: Project
) -> None:
    contract = _contract(db_session, project)
    main_running = _started_run(db_session, contract)
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="refresh")
    db_session.add(branch)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcome = _request(db_session, project)
        promoted = promote_pending_resolution_run(
            db_session, project_id=project.id, entity_type_name=ENTITY_TYPE
        )

    # Main's running run is invisible to the branch, so the branch's run
    # starts at once instead of waiting behind it.
    assert "starts_after_run_id" not in outcome.details
    assert promoted is not None
    branch_run = db_session.exec(
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.id) == promoted)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert branch_run.project_branch_id == branch.id
    assert branch_run.status == RESOLUTION_RUN_QUEUED
    assert [run.id for run in _runs(db_session, project)] == [main_running.id]


def test_materialization_worker_promotes_and_dispatches_its_request(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _contract(db_session, project)
    outcome = _request(db_session, project)
    sent: list[tuple[uuid.UUID, uuid.UUID | None]] = []
    monkeypatch.setattr(
        automatic_run_promotion,
        "dispatch_resolution_run",
        lambda run_id, *, project_branch_id: sent.append((run_id, project_branch_id)),
    )

    promote_after_materialization(
        _session_factory(db_session),
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        entity_type_name=ENTITY_TYPE,
    )

    assert sent == [(uuid.UUID(outcome.details["resolution_run_id"]), None)]


def test_a_finished_run_starts_its_follow_up(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    contract = _contract(db_session, project)
    running = _started_run(db_session, contract)
    outcome = _request(db_session, project)
    sent: list[uuid.UUID] = []
    monkeypatch.setattr(
        automatic_run_promotion,
        "dispatch_resolution_run",
        lambda run_id, *, project_branch_id: sent.append(run_id),
    )
    promote_after_resolution_run(
        _session_factory(db_session), run_id=running.id, project_branch_id=None
    )
    assert sent == []

    running.status = RESOLUTION_RUN_COMPLETED
    db_session.add(running)
    db_session.commit()
    promote_after_resolution_run(
        _session_factory(db_session), run_id=running.id, project_branch_id=None
    )

    assert sent == [uuid.UUID(outcome.details["resolution_run_id"])]


def test_recovery_sweep_promotes_a_stranded_request(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.ops.tasks.system.entity_resolution_recovery import (
        run_scheduled_entity_resolution_recovery,
    )

    _contract(db_session, project)
    outcome = _request(db_session, project)
    sent: list[uuid.UUID] = []
    monkeypatch.setattr(
        automatic_run_promotion,
        "dispatch_resolution_run",
        lambda run_id, *, project_branch_id: sent.append(run_id),
    )
    # The stale-run redispatch would re-send the queued run on the same tick.
    monkeypatch.setattr(
        "backend.workers.entity_resolution.enqueue_entity_resolution_run",
        lambda **kwargs: None,
    )

    run_scheduled_entity_resolution_recovery(db_session)

    assert sent == [uuid.UUID(outcome.details["resolution_run_id"])]
    run = db_session.get(EntityResolutionRun, sent[0])
    assert run is not None
    assert run.status == RESOLUTION_RUN_QUEUED


@pytest.mark.parametrize("strategy", ["deterministic_only", "probabilistic_auto"])
def test_automatic_runs_apply_the_contracts_auto_merge_band(strategy: str) -> None:
    assert automatic_run_applies_auto_merge(EntityResolutionContract(strategy=strategy)) is True


@pytest.mark.parametrize("strategy", ["disabled", "qa_sample"])
def test_strategies_that_never_run_automatically_have_no_merge_rule(strategy: str) -> None:
    with pytest.raises(ValueError):
        automatic_run_applies_auto_merge(EntityResolutionContract(strategy=strategy))


def test_an_automatic_run_merges_what_the_contract_auto_merges(
    db_session: Session, project: Project
) -> None:
    _contract(db_session, project)
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type=ENTITY_TYPE,
                canonical_name=f"Publication {index}",
                aliases=[],
                properties={"doi": "10.1000/automatic"},
                mention_count=1,
            )
            for index in range(2)
        ]
    )
    db_session.commit()
    _request(db_session, project)
    run_id = promote_pending_resolution_run(
        db_session, project_id=project.id, entity_type_name=ENTITY_TYPE
    )
    assert run_id is not None

    execute_queued_resolution_run(db_session, run_id=run_id)

    statuses = {
        decision.status
        for decision in db_session.exec(
            select(EntityResolutionDecision).where(
                col(EntityResolutionDecision.project_id) == project.id
            )
        ).all()
    }
    assert RESOLUTION_DECISION_ACCEPTED in statuses
    assert RESOLUTION_DECISION_PROPOSED not in statuses

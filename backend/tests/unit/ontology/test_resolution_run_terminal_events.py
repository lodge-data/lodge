"""Terminal identity-resolution runs must publish a durable domain event.

Runs used to reach a terminal state silently, which left every consumer polling
``entity_resolution_runs``. These tests pin the durable contract: the
``domain_events`` row, its verb, and the payload fields a consumer needs to
decide what happened without re-querying the run.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.core.public_errors import INTERNAL
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs import run_events
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    RESOLUTION_RUN_CANCELLED_EVENT,
    RESOLUTION_RUN_COMPLETED_EVENT,
    RESOLUTION_RUN_FAILED_EVENT,
)
from backend.modules.ontology.identity_resolution.runs.run_failures import (
    persist_cancelled_resolution_run,
    persist_failed_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)

pytestmark = pytest.mark.unit


def _contract(session: Session, project: Project) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
    )
    session.add(contract)
    session.flush()
    return contract


def _duplicate_publications(session: Session, project: Project) -> None:
    session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="publication",
                canonical_name=f"Publication {index}",
                aliases=[],
                properties={"doi": "10.1000/run-events"},
                mention_count=1,
            )
            for index in range(2)
        ]
    )
    session.flush()


def _run_row(session: Session, project: Project) -> EntityResolutionRun:
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=_contract(session, project).id,
        contract_version=1,
        entity_type_name="publication",
        status="running",
        engine="sql_deterministic",
        counts={
            "entities_scanned": 12,
            "decisions_written": 3,
            "auto_merge": 2,
            "review": 1,
            "activation_gate_blocked": True,
            "embedding_ann_blind_entities": 4,
        },
    )
    session.add(run)
    session.commit()
    return run


def _events(session: Session, verb: str) -> list[DomainEvent]:
    return list(session.exec(select(DomainEvent).where(col(DomainEvent.verb) == verb)).all())


def _payload(event: DomainEvent) -> dict[str, Any]:
    assert isinstance(event.payload, dict)
    return event.payload


def test_completed_run_publishes_a_durable_completion_event(
    db_session: Session,
    project: Project,
) -> None:
    contract = _contract(db_session, project)
    _duplicate_publications(db_session, project)
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.status == RESOLUTION_RUN_COMPLETED
    events = _events(db_session, RESOLUTION_RUN_COMPLETED_EVENT)
    assert len(events) == 1
    event = events[0]
    assert event.asset_kind == "entity_resolution_run"
    assert event.asset_id == result.run.id
    assert event.project_id == project.id
    assert event.tenant_id == project.tenant_id
    payload = _payload(event)
    assert payload["run_id"] == str(result.run.id)
    assert payload["project_id"] == str(project.id)
    assert payload["contract_id"] == str(contract.id)
    assert payload["contract_version"] == contract.version
    assert payload["entity_type_name"] == "publication"
    assert payload["status"] == RESOLUTION_RUN_COMPLETED
    assert payload["error_text"] is None
    assert payload["cycle_run_id"] is None
    assert payload["completed_at"] is not None
    counts = payload["counts"]
    assert counts["entities_scanned"] == result.run.counts["entities_scanned"]
    assert counts["decisions_written"] == result.run.counts["decisions_written"]
    assert counts["auto_merge"] == result.run.counts["auto_merge"]
    assert counts["review"] == result.run.counts["review"]
    assert counts["activation_gate_blocked"] == result.run.counts["activation_gate_blocked"]
    assert (
        counts["embedding_ann_blind_entities"] == result.run.counts["embedding_ann_blind_entities"]
    )
    # The event stays bounded: no metadata_json dump rides along.
    assert set(payload) == {
        "run_id",
        "project_id",
        "tenant_id",
        "contract_id",
        "contract_version",
        "entity_type_name",
        "status",
        "engine",
        "cycle_run_id",
        "started_at",
        "completed_at",
        "error_text",
        "counts",
    }


def test_convergence_cycle_root_publishes_its_own_completion_event(
    db_session: Session,
    project: Project,
) -> None:
    # The default enqueue path runs to convergence, and the run an operator or
    # agent holds the id of is the cycle root -- which completes in
    # ``run_dispatch``, not in ``complete_resolution_run``.
    contract = _contract(db_session, project)
    _duplicate_publications(db_session, project)
    db_session.commit()
    root = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        run_to_convergence=True,
    )
    abandoned_child = EntityResolutionRun(
        tenant_id=root.tenant_id,
        project_id=root.project_id,
        project_branch_id=root.project_branch_id,
        contract_id=root.contract_id,
        contract_version=root.contract_version,
        entity_type_name=root.entity_type_name,
        status=RESOLUTION_RUN_RUNNING,
        metadata_json={"resolution_cycle": {"cycle_run_id": str(root.id)}},
    )
    db_session.add(abandoned_child)
    db_session.commit()

    execute_queued_resolution_run(db_session, run_id=root.id)

    db_session.refresh(root)
    db_session.refresh(abandoned_child)
    assert root.status == RESOLUTION_RUN_COMPLETED
    assert abandoned_child.status == RESOLUTION_RUN_FAILED
    assert abandoned_child.progress["detail"]["execution_state"] == "interrupted"
    payloads = {
        _payload(event)["run_id"]: _payload(event)
        for event in _events(db_session, RESOLUTION_RUN_COMPLETED_EVENT)
    }
    root_payload = payloads[str(root.id)]
    assert root_payload["cycle_run_id"] is None
    assert root_payload["status"] == RESOLUTION_RUN_COMPLETED
    assert root_payload["counts"]["activation_gate_blocked"] is False
    assert root_payload["counts"]["resolution_complete"] is not None
    # Every pass run inside the cycle names the root it belongs to, so a
    # consumer can tell the run it is waiting on from the cycle's internals.
    pass_payloads = [payload for run_id, payload in payloads.items() if run_id != str(root.id)]
    assert pass_payloads
    assert all(payload["cycle_run_id"] == str(root.id) for payload in pass_payloads)
    for payload in pass_payloads:
        persisted_pass = db_session.get(EntityResolutionRun, payload["run_id"])
        assert persisted_pass is not None
        assert persisted_pass.status == RESOLUTION_RUN_COMPLETED


def test_failed_run_publishes_a_durable_failure_event(
    db_session: Session,
    project: Project,
) -> None:
    run = _run_row(db_session, project)

    persist_failed_resolution_run(db_session, run=run, error=RuntimeError("boom"))

    persisted = db_session.get(EntityResolutionRun, run.id)
    assert persisted is not None
    assert persisted.status == RESOLUTION_RUN_FAILED
    events = _events(db_session, RESOLUTION_RUN_FAILED_EVENT)
    assert len(events) == 1
    payload = _payload(events[0])
    assert payload["run_id"] == str(run.id)
    assert payload["status"] == RESOLUTION_RUN_FAILED
    assert payload["error_text"] == INTERNAL
    assert payload["counts"] == {
        "entities_scanned": 12,
        "decisions_written": 3,
        "auto_merge": 2,
        "review": 1,
        "activation_gate_blocked": True,
        "embedding_ann_blind_entities": 4,
        "resolution_complete": None,
    }


def test_cancelled_run_publishes_a_durable_cancellation_event(
    db_session: Session,
    project: Project,
) -> None:
    run = _run_row(db_session, project)

    persist_cancelled_resolution_run(db_session, run=run)

    persisted = db_session.get(EntityResolutionRun, run.id)
    assert persisted is not None
    assert persisted.status == RESOLUTION_RUN_CANCELLED
    events = _events(db_session, RESOLUTION_RUN_CANCELLED_EVENT)
    assert len(events) == 1
    payload = _payload(events[0])
    assert payload["run_id"] == str(run.id)
    assert payload["status"] == RESOLUTION_RUN_CANCELLED
    assert payload["error_text"] is None


def test_publication_failure_does_not_prevent_the_run_completing(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = _contract(db_session, project)
    _duplicate_publications(db_session, project)
    db_session.commit()

    def _explode(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("event bus unavailable")

    monkeypatch.setattr(run_events, "publish_and_persist", _explode)

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )
    db_session.commit()

    persisted = db_session.get(EntityResolutionRun, result.run.id)
    assert persisted is not None
    assert persisted.status == RESOLUTION_RUN_COMPLETED
    assert persisted.completed_at is not None
    assert persisted.counts["decisions_written"] >= 1
    assert _events(db_session, RESOLUTION_RUN_COMPLETED_EVENT) == []


def test_publication_failure_does_not_prevent_the_run_failing(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The failure path sets the terminal status on an unflushed row, so the
    # guarded publish must not be able to roll the status back with itself.
    run = _run_row(db_session, project)

    def _explode_in_the_database(session: Session, *args: Any, **kwargs: Any) -> None:
        # The expensive failure shape: the event write reaches the database and
        # aborts there, after the caller's own pending rows have been flushed
        # alongside it.
        session.execute(text("select * from missing_domain_events_table"))

    monkeypatch.setattr(run_events, "publish_and_persist", _explode_in_the_database)

    persist_failed_resolution_run(db_session, run=run, error=RuntimeError("boom"))

    persisted = db_session.get(EntityResolutionRun, run.id)
    assert persisted is not None
    assert persisted.status == RESOLUTION_RUN_FAILED
    assert persisted.error_text == INTERNAL
    assert _events(db_session, RESOLUTION_RUN_FAILED_EVENT) == []


def test_non_terminal_status_publishes_nothing(
    db_session: Session,
    project: Project,
) -> None:
    run = _run_row(db_session, project)
    run.status = "running"

    run_events.publish_resolution_run_terminal_event(db_session, run=run)

    assert (
        _events(db_session, RESOLUTION_RUN_COMPLETED_EVENT)
        + _events(db_session, RESOLUTION_RUN_FAILED_EVENT)
        + _events(db_session, RESOLUTION_RUN_CANCELLED_EVENT)
        == []
    )

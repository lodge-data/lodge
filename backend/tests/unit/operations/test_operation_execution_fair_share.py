"""One project's batch cannot hold every operation worker slot.

A lead-triage batch queued 436 agent runs; with one FIFO queue, a receipt
another project uploaded waited behind all of them. A project past its share
of slots is refused at claim time and stays queued with the reason, while
another project's execution is claimed.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.runtime import Claimed, Refused
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.ontology.operations.execution_worker import (
    BLOCKED_PROJECT_SLOTS,
    claim_operation_execution,
    offer_next_waiting_execution,
)
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.workers.ontology_operations import run_ontology_operation_execution

pytestmark = pytest.mark.unit


def _queued(session: Session, project: Project, actor_id, count: int) -> list[uuid.UUID]:
    """``count`` queued agent-task executions in ``project``, one per object."""
    operational_facility_type(session, project, name="lead")
    operation = create_operation_type(
        session,
        project=project,
        name="triage",
        display_name="Triage",
        target_entity_type="lead",
        parameter_schema={"type": "object", "properties": {}},
        allowed_source_states=["running"],
        resulting_state="stuck",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="agent_task",
        adapter_config={"agent_task_id": str(uuid.uuid4())},
        actor_id=actor_id,
    )
    ids = []
    for i in range(count):
        target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="lead",
            canonical_name=f"Lead {i}",
            properties={},
        )
        session.add(target)
        session.flush()
        run = create_operation_run(
            session,
            operation_type=operation,
            target_entity=target,
            actor_id=actor_id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        execution = OntologyOperationExecution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            operation_run_id=run.id,
            adapter="agent_task",
        )
        session.add(execution)
        session.flush()
        ids.append(execution.id)
    session.commit()
    return ids


def test_a_project_past_its_share_waits_and_another_project_runs(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "operation_project_worker_slots", 2)
    batch = _queued(db_session, project, admin_user.id, 3)
    other = Project(name="Receipts", owner_id=project.owner_id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.commit()
    receipt = _queued(db_session, other, admin_user.id, 1)[0]

    claims = []
    for execution_id in batch:
        claims.append(claim_operation_execution(db_session, execution_id=execution_id))
        db_session.commit()
    waiting = db_session.get(OntologyOperationExecution, batch[2])

    assert [type(c) for c in claims] == [Claimed, Claimed, Refused]
    assert claims[2].reason == BLOCKED_PROJECT_SLOTS
    db_session.refresh(waiting)
    assert (waiting.status, waiting.lease_token) == ("queued", None)
    assert waiting.blocked_reason == BLOCKED_PROJECT_SLOTS

    other_claim = claim_operation_execution(db_session, execution_id=receipt)
    db_session.commit()
    assert isinstance(other_claim, Claimed)


def test_a_freed_slot_goes_to_the_projects_next_waiting_execution(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """Recovery re-offers the oldest queued rows first, across every project;
    behind another project's backlog a refused execution was never reached."""
    monkeypatch.setattr(settings, "operation_project_worker_slots", 1)
    first, waiting = _queued(db_session, project, admin_user.id, 2)
    assert isinstance(claim_operation_execution(db_session, execution_id=first), Claimed)
    db_session.commit()
    assert isinstance(claim_operation_execution(db_session, execution_id=waiting), Refused)
    db_session.commit()
    offered: list[str] = []
    monkeypatch.setattr(
        run_ontology_operation_execution,
        "send_with_options",
        lambda *, args, **_kwargs: offered.append(args[0]),
    )

    assert offer_next_waiting_execution(db_session, execution_id=first) == waiting
    assert offered == [str(waiting)]

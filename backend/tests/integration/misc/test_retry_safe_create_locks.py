"""Concurrent retries of one create yield one record.

A client that times out and retries can land its retry while the first attempt
is still in its transaction. Each create path below reads for an existing
record and then inserts, with no unique index behind the read, so it holds a
transaction-scoped advisory lock across the read and the insert: the retry
waits for the first attempt to commit and then finds its record.

Each test holds the first attempt's transaction open, starts the retry in an
independent connection, checks that the retry waits, then commits the first
attempt and checks that the retry found the same record.
"""

from __future__ import annotations

import contextvars
import threading
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, col, func, select

from backend.api.ontology.manual_writes import _refuse_same_name_duplicate
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.ontology.operations.run_request_keys import keyed_run, request_digest

pytestmark = pytest.mark.integration

#: How long the retry is given to show it is waiting rather than racing ahead.
_WAIT_PROBE_SECONDS = 0.5


@pytest.fixture
def world(engine) -> Iterator[dict[str, Any]]:
    """A committed owner, project, and two stations, visible to every connection."""

    with Session(engine) as session:
        owner = User(email=f"retry-safe-{uuid.uuid4()}@test.local", display_name="Retry")
        session.add(owner)
        session.flush()
        project = Project(name="Retry-safe creates", owner_id=owner.id)
        session.add(project)
        session.commit()
        ids: dict[str, Any] = {
            "owner_id": owner.id,
            "project_id": project.id,
            "tenant_id": project.tenant_id,
        }
    with (
        tenant_scope(ids["tenant_id"]),
        principal_scope(AccessPrincipal("user", str(ids["owner_id"]))),
    ):
        try:
            with Session(engine) as session:
                session.add(
                    EntityTypeDefinition(
                        project_id=ids["project_id"],
                        name="station",
                        display_name="Station",
                        stratum=STRATUM_OPERATIONAL,
                        operational_config={
                            "enabled": True,
                            "initial_state": "open",
                            "states": [{"name": "open", "display_name": "Open"}],
                        },
                    )
                )
                north = Entity(
                    project_id=ids["project_id"], entity_type="station", canonical_name="North"
                )
                south = Entity(
                    project_id=ids["project_id"], entity_type="station", canonical_name="South"
                )
                session.add_all([north, south])
                session.flush()
                ids["north_id"], ids["south_id"] = north.id, south.id
                session.commit()
            yield ids
        finally:
            with Session(engine) as session:
                # The owner stays: the append-only domain events of the
                # operation run name it as their actor.
                session.execute(
                    text("DELETE FROM projects WHERE id = :id"), {"id": ids["project_id"]}
                )
                session.commit()


def _retry_while_first_is_open(
    engine,
    *,
    first_attempt: Callable[[Session], Any],
    retry: Callable[[Session], Any],
) -> tuple[Any, Any]:
    """Run ``first_attempt`` uncommitted, start ``retry`` beside it, then commit the first.

    Returns (first attempt's result, retry's result or the exception it raised).
    """

    outcome: dict[str, Any] = {}
    # A thread starts with an empty context; carry the tenant and principal over.
    context = contextvars.copy_context()

    def run_retry() -> None:
        with Session(engine) as session:
            try:
                outcome["retry"] = retry(session)
                session.commit()
            except Exception as exc:  # the assertion below reports what was raised
                session.rollback()
                outcome["retry"] = exc

    with Session(engine) as first:
        first_result = first_attempt(first)
        waiter = threading.Thread(target=context.run, args=(run_retry,))
        waiter.start()
        waiter.join(timeout=_WAIT_PROBE_SECONDS)
        assert waiter.is_alive(), "the retry must wait for the first attempt to commit"
        first.commit()
    waiter.join(timeout=30)
    assert not waiter.is_alive()
    return first_result, outcome["retry"]


def test_concurrent_creates_of_one_name_without_identifiers_yield_one_entity(engine, world):
    project_id = world["project_id"]

    def create(session: Session) -> uuid.UUID:
        # The route's same-name guard, then its insert, in one transaction.
        _refuse_same_name_duplicate(
            session,
            project_id=project_id,
            tenant_id=world["tenant_id"],
            entity_type="station",
            name="East  Depot",
            user=None,
            authz=None,
        )
        entity = Entity(project_id=project_id, entity_type="station", canonical_name="East Depot")
        session.add(entity)
        session.flush()
        return entity.id

    first_id, retry = _retry_while_first_is_open(engine, first_attempt=create, retry=create)

    assert isinstance(retry, HTTPException), retry
    assert retry.status_code == 409
    assert retry.detail["entity_ids"] == [str(first_id)]
    with Session(engine) as session:
        named = session.scalar(
            select(func.count())
            .select_from(Entity)
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.canonical_name) == "East Depot")
        )
    assert named == 1


def test_concurrent_keyed_operation_run_creates_yield_one_run(engine, world):
    project_id = world["project_id"]
    owner_id = world["owner_id"]
    with Session(engine) as session:
        project = session.get(Project, project_id)
        operation_type = create_operation_type(
            session,
            project=project,
            name="inspect_station",
            display_name="Inspect station",
            target_entity_type="station",
            # Parallel runs allowed: only the key keeps a retry from being a second run.
            approval_policy={
                "requires_approval": False,
                "allow_auto_execute": True,
                "allow_parallel_runs": True,
            },
            execution_adapter="noop",
            actor_id=owner_id,
        )
        operation_type_id = operation_type.id
        session.commit()
    digest = request_digest({"operation": "inspect"}, None)

    def propose(session: Session) -> uuid.UUID:
        existing = keyed_run(
            session,
            project_id=project_id,
            actor_id=owner_id,
            idempotency_key="inspect-north-1",
            digest=digest,
        )
        if existing is not None:
            return existing.id
        return create_operation_run(
            session,
            operation_type=session.get(OntologyOperationTypeDefinition, operation_type_id),
            target_entity=session.get(Entity, world["north_id"]),
            actor_id=owner_id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
            idempotency_key="inspect-north-1",
            request_digest=digest,
        ).id

    first_id, retry_id = _retry_while_first_is_open(engine, first_attempt=propose, retry=propose)

    assert retry_id == first_id
    with Session(engine) as session:
        runs = session.scalar(
            select(func.count())
            .select_from(OntologyOperationRun)
            .where(col(OntologyOperationRun.operation_type_id) == operation_type_id)
        )
    assert runs == 1


def test_a_keyed_retry_during_execution_waits_for_and_returns_the_outcome(engine, world):
    """Execution holds the run's row lock until its outcome commits."""

    project_id = world["project_id"]
    owner_id = world["owner_id"]
    digest = request_digest({"operation": "inspect"}, None)
    with Session(engine) as session:
        operation_type = create_operation_type(
            session,
            project=session.get(Project, project_id),
            name="inspect_south",
            display_name="Inspect south",
            target_entity_type="station",
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="noop",
            actor_id=owner_id,
        )
        run_id = create_operation_run(
            session,
            operation_type=operation_type,
            target_entity=session.get(Entity, world["south_id"]),
            actor_id=owner_id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
            idempotency_key="inspect-south-1",
            request_digest=digest,
        ).id
        session.commit()

    def execute(session: Session) -> str:
        run = session.get(OntologyOperationRun, run_id, with_for_update=True)
        run.status = "succeeded"
        session.add(run)
        session.flush()
        return run.status

    def retry(session: Session) -> str:
        existing = keyed_run(
            session,
            project_id=project_id,
            actor_id=owner_id,
            idempotency_key="inspect-south-1",
            digest=digest,
        )
        return existing.status

    executed, replayed = _retry_while_first_is_open(engine, first_attempt=execute, retry=retry)

    assert executed == replayed == "succeeded"

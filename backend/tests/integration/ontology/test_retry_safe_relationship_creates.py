"""Concurrent requests that create one relationship yield one edge.

``create_relationship`` reads for an existing edge and inserts when it finds
none, with no unique index behind the read. The create route therefore takes a
transaction-scoped advisory lock on the edge identity before the create, so a
retry that lands while the first request is uncommitted waits and then finds
the first request's edge. Bulk writers call ``create_relationship`` directly
and take no such lock.

The routes that create an edge through a graph fact proposal need no such
lock: the retry waits on the proposal's unique ``proposal_key`` insert, or on
the relationship contribution's unique key, and a second edge never commits.
Their tests below keep that true.

Each route test runs the real route function twice in independent connections.
The first call is held open after its write and before COMMIT; the test checks
that the second call waits, releases the first, and counts the edges.
"""

from __future__ import annotations

import contextvars
import threading
import uuid
from collections.abc import Callable
from types import ModuleType
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.api.admin_entity import resolution_specialization
from backend.api.admin_entity.resolution_serialization import DecisionSpecializationBody
from backend.api.admin_ontology import fact_proposals
from backend.api.admin_ontology.fact_proposals import GraphFactDecision
from backend.api.ontology import proposals, relationship_writes
from backend.api.ontology.proposals import RelationshipProposalCreate
from backend.api.ontology.relationship_writes import RelationshipCreateRequest
from backend.core.auth.base import AuthUser
from backend.core.db import session as db_session_module
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.ontology_graph_fact_proposals import GRAPH_FACT_KIND_RELATIONSHIP
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.assets import AssetKind
from backend.modules.ontology.graph_facts.service import upsert_graph_fact_proposal
from backend.modules.ontology.identity_resolution.claims.write_locks import (
    acquire_relationship_create_lock,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope, start_projection_run
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE
from backend.tests.integration.misc import test_retry_safe_create_locks as create_locks
from backend.tests.support.database_fixtures import _route_control_sessions_to_test_factory

pytestmark = pytest.mark.integration

world = create_locks.world

#: How long the retry is given to show it is waiting rather than racing ahead.
_WAIT_PROBE_SECONDS = 0.5


@pytest.fixture
def caller(engine, world, monkeypatch) -> AuthUser:
    """The project owner, with route sessions opened on independent connections."""

    monkeypatch.setattr(db_session_module, "_session_factory", lambda: Session(engine))
    _route_control_sessions_to_test_factory(monkeypatch)
    with Session(engine) as session:
        session.add(
            RelationshipTypeDefinition(
                project_id=world["project_id"],
                name="feeds",
                display_name="Feeds",
                from_entity_type="station",
                to_entity_type="station",
                cardinality="many_to_many",
            )
        )
        session.commit()
        owner = session.get(User, world["owner_id"])
        return AuthUser(
            user_id=str(owner.id),
            email=owner.email,
            display_name=owner.display_name,
            is_admin=True,
            tenant_id=world["tenant_id"],
        )


def _second_request_while_first_is_open(
    monkeypatch,
    module: ModuleType,
    hold_after: str,
    request: Callable[[], Any],
) -> tuple[Any, Any]:
    """Call ``request`` twice; the first is held open after ``module.hold_after`` returns.

    Returns (first result, second result), each the route's return value or the
    exception it raised.
    """

    first_wrote = threading.Event()
    release_first = threading.Event()
    step = getattr(module, hold_after)

    def hold_the_first_open(*args: Any, **kwargs: Any) -> Any:
        result = step(*args, **kwargs)
        if not first_wrote.is_set():
            first_wrote.set()
            assert release_first.wait(30)
        return result

    monkeypatch.setattr(module, hold_after, hold_the_first_open)
    results: dict[str, Any] = {}

    def call(name: str) -> None:
        try:
            results[name] = request()
        except Exception as exc:  # the assertions report what was raised
            results[name] = exc

    # A thread starts with an empty context; carry the tenant and principal over.
    first = threading.Thread(target=contextvars.copy_context().run, args=(call, "first"))
    first.start()
    assert first_wrote.wait(30)
    second = threading.Thread(target=contextvars.copy_context().run, args=(call, "second"))
    second.start()
    second.join(timeout=_WAIT_PROBE_SECONDS)
    second_waited = second.is_alive()
    release_first.set()
    first.join(timeout=30)
    second.join(timeout=30)
    assert not first.is_alive() and not second.is_alive()
    assert second_waited, "the second request must wait for the first to commit"
    return results["first"], results["second"]


def _edges(engine, project_id: uuid.UUID, relationship_type: str) -> list[uuid.UUID]:
    with Session(engine) as session:
        return list(
            session.scalars(
                select(EntityRelationship.id)
                .where(col(EntityRelationship.project_id) == project_id)
                .where(col(EntityRelationship.relationship_type) == relationship_type)
            ).all()
        )


def test_concurrent_creates_through_the_route_yield_one_relationship(
    engine, world, caller, monkeypatch
):
    body = RelationshipCreateRequest(
        project_id=world["project_id"],
        from_entity_id=world["north_id"],
        to_entity_id=world["south_id"],
        relationship_type="feeds",
    )

    first, second = _second_request_while_first_is_open(
        monkeypatch,
        relationship_writes,
        "refresh_network_projection_after_write",
        lambda: relationship_writes.create_relationship_manual(body, caller),
    )

    assert isinstance(first, dict), first
    assert isinstance(second, dict), second
    assert second["id"] == first["id"]
    assert _edges(engine, world["project_id"], "feeds") == [uuid.UUID(first["id"])]


def test_concurrent_asserted_proposals_yield_one_relationship(engine, world, caller, monkeypatch):
    body = RelationshipProposalCreate(
        from_entity_id=world["north_id"],
        to_entity_id=world["south_id"],
        relationship_type="feeds",
        assert_now=True,
    )

    first, second = _second_request_while_first_is_open(
        monkeypatch,
        proposals,
        "accept_graph_fact_proposal",
        lambda: proposals.propose_relationship_fact(body, caller),
    )

    assert isinstance(first, dict), first
    edges = _edges(engine, world["project_id"], "feeds")
    assert len(edges) == 1, (first, second)


def test_concurrent_accepts_of_one_proposal_yield_one_relationship(
    engine, world, caller, monkeypatch
):
    with Session(engine) as session:
        proposal_id = upsert_graph_fact_proposal(
            session,
            tenant_id=world["tenant_id"],
            project_id=world["project_id"],
            fact_kind=GRAPH_FACT_KIND_RELATIONSHIP,
            title="North feeds South",
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=world["north_id"],
            from_entity_id=world["north_id"],
            to_entity_id=world["south_id"],
            relationship_type="feeds",
            proposed_by=world["owner_id"],
        ).proposal.id
        session.commit()

    first, second = _second_request_while_first_is_open(
        monkeypatch,
        fact_proposals,
        "accept_graph_fact_proposal",
        lambda: fact_proposals.accept_fact_proposal(proposal_id, GraphFactDecision(), caller),
    )

    assert isinstance(first, dict), first
    assert _edges(engine, world["project_id"], "feeds") == [uuid.UUID(first["relationship_id"])], (
        second
    )


def test_concurrent_specializations_of_one_decision_yield_one_relationship(
    engine, world, caller, monkeypatch
):
    with Session(engine) as session:
        decision = EntityResolutionDecision(
            tenant_id=world["tenant_id"],
            project_id=world["project_id"],
            entity_type_name="station",
            pair_key=":".join(sorted([str(world["north_id"]), str(world["south_id"])])),
            source_entity_id=world["north_id"],
            candidate_entity_id=world["south_id"],
            source_entity_snapshot={"canonical_name": "North"},
            candidate_entity_snapshot={"canonical_name": "South"},
            source_kind="manual_review_test",
            evidence_label="name_context",
            evidence_value="one site is a facet of the other",
            status=RESOLUTION_DECISION_PROPOSED,
        )
        session.add(decision)
        session.commit()
        decision_id = decision.id
    body = DecisionSpecializationBody(
        from_entity_id=world["north_id"], to_entity_id=world["south_id"]
    )

    first, second = _second_request_while_first_is_open(
        monkeypatch,
        resolution_specialization,
        "accept_graph_fact_proposal",
        lambda: resolution_specialization.specialize_resolution_decision(decision_id, body, caller),
    )

    assert not isinstance(first, Exception), first
    # The retry finds the decision already specialized and is refused.
    assert isinstance(second, HTTPException), second
    assert len(_edges(engine, world["project_id"], SPECIALIZATION_RELATIONSHIP_TYPE)) == 1


def _envelope(session: Session, project_id: uuid.UUID) -> ProjectionEnvelope:
    _run, envelope = start_projection_run(
        session,
        tenant_id=None,
        project_id=project_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_projector",
        write_scope="test",
    )
    return envelope


def _advisory_locks_held(session: Session) -> int:
    return session.scalar(
        text(
            "SELECT count(DISTINCT (classid, objid)) FROM pg_locks "
            "WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
        )
    )


def test_a_bulk_writer_takes_no_relationship_create_locks(engine, world):
    """Only request routes lock an edge; the shared registry writer adds none."""

    project_id = world["project_id"]
    with Session(engine) as session:
        spurs = [
            Entity(project_id=project_id, entity_type="station", canonical_name=f"Spur {index}")
            for index in range(12)
        ]
        session.add_all(spurs)
        session.flush()
        envelope = _envelope(session, project_id)
        before = _advisory_locks_held(session)
        for spur in spurs:
            create_relationship(
                session,
                project_id,
                world["north_id"],
                spur.id,
                "feeds",
                projection_envelope=envelope,
            )
        held = _advisory_locks_held(session) - before
        session.rollback()

    assert held == 0


def test_the_request_lock_is_the_qualified_identity_lock(engine, world):
    """A qualified create inside a request re-enters the lock the route took."""

    project_id = world["project_id"]
    with Session(engine) as session:
        envelope = _envelope(session, project_id)
        acquire_relationship_create_lock(
            session,
            tenant_id=world["tenant_id"],
            project_id=project_id,
            project_branch_id=None,
            from_entity_id=world["north_id"],
            to_entity_id=world["south_id"],
            relationship_type="feeds",
        )
        after_route_lock = _advisory_locks_held(session)
        create_relationship(
            session,
            project_id,
            world["north_id"],
            world["south_id"],
            "feeds",
            properties={"track": 1},
            projection_envelope=envelope,
            qualifier_discriminators=["track"],
        )
        after_create = _advisory_locks_held(session)
        session.rollback()

    assert after_create == after_route_lock

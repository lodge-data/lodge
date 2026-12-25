"""Cross-project resolution: one project's people matched to another project's people.

``project`` (the private operations project) resolves its ``person`` records
against ``hub`` (the large public roster) through the normal resolution worker.
A match becomes a link of the declared type from this project's record to the
roster's record, an uncertain pair waits in this project's review queue, and
nothing is ever merged across the two. The worker reads only what the person who
started the run may read now.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution.runs.run_maintenance as run_maintenance
from backend.api.admin_entity.resolution_cross_project_review import (
    accept_cross_project_decision,
)
from backend.api.admin_entity.resolution_run_cross_project import (
    cross_project_request,
    readable_decisions,
)
from backend.api.admin_entity.resolution_run_requests import EntityResolutionRunCreate
from backend.api.admin_entity.resolution_serialization import DecisionAcceptBody
from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_FAILED,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_graph import EntityGraphRevisionMembership
from backend.models.projects.projects import Project
from backend.modules.ontology.cross_project_resolution import blocking, execution
from backend.modules.ontology.cross_project_resolution.access import CrossProjectRunRefused
from backend.modules.ontology.cross_project_resolution.blocking import (
    BlockingScope,
    block_cross_project_pairs,
)
from backend.modules.ontology.identity_resolution.candidates.name_trigram_blocking import (
    DEFAULT_NAME_TRIGRAM_TOP_K,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError
from backend.modules.ontology.resolution import accept_decision
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.tests.support.cross_project_world import add_entity, add_project, add_type
from backend.tests.support.project_read_world import add_member, add_role, add_user

pytestmark = pytest.mark.integration

LINK = "same_person_as"


@dataclass
class Pair:
    project: Project
    hub: Project
    contract: EntityResolutionContract
    io: dict[str, Entity]
    roster: dict[str, Entity]


@pytest.fixture(autouse=True)
def _skip_post_commit_vacuum(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        run_maintenance, "maintain_committed_identity_resolution_run_tables", lambda _s: None
    )


def _decide(left: Entity, right: Entity) -> PairResolution:
    """Same name: the same person. ``Ben Cole`` / ``Ben Coles``: not sure. Else distinct."""

    names = {left.canonical_name, right.canonical_name}
    if len(names) == 1:
        return PairResolution(SAME_ENTITY, 0.97)
    if names == {"Ben Cole", "Ben Coles"}:
        return PairResolution(INSUFFICIENT_CONTEXT, 0.4)
    return PairResolution(DISTINCT, 0.9)


@pytest.fixture
def pair(db_session: Session, project: Project, install_fake_adjudicator) -> Pair:
    install_fake_adjudicator(_decide)
    hub = add_project(db_session, project.owner_id, "AcmeStats")
    add_type(db_session, project, name=LINK, to_project=hub, to_type="person")
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={"blocking_rules": ["canonical_name_normalized", "name_trigram"]},
        candidate_storage_policy={"retain_decision_candidates": True},
        qa_sample_size=5,
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
    )
    db_session.add(contract)
    io = {name: add_entity(db_session, project, name, "person") for name in _IO}
    roster = {name: add_entity(db_session, hub, name, "person") for name in _ROSTER}
    add_entity(db_session, hub, "Ana Ruiz", "team")  # another type is never matched
    db_session.commit()
    return Pair(project, hub, contract, io, roster)


_IO = ("Ana Ruiz", "Ben Cole", "Cara Diaz", "Quinn Xu")
_ROSTER = ("Ana Ruiz", "Ben Coles", "Cara Diaz", "Zed Moss")


def _member(session: Session, *grants: tuple[Project, list[str]]) -> uuid.UUID:
    person = uuid.uuid4()
    tenant = grants[0][0].tenant_id
    add_user(session.connection(), person, tenant)
    for project, capabilities in grants:
        role = uuid.uuid4()
        add_role(
            session.connection(),
            role,
            tenant,
            scope="project",
            capabilities=["project.read", *capabilities],
            reads=True,
        )
        add_member(session.connection(), project.id, person, role, tenant)
    session.commit()
    return person


_SOURCE_CAPS = [
    "ontology.data.read",
    "ontology.data.write",
    "ontology.identity_resolution.configure",
]


def _auth(person: uuid.UUID, *, admin: bool = False) -> AuthUser:
    return AuthUser(
        user_id=str(person), email=f"{person}@test.local", display_name="Reader", is_admin=admin
    )


def _run(
    session: Session, w: Pair, *, actor: uuid.UUID | None = None, apply: bool = True
) -> EntityResolutionRun:
    run = create_queued_resolution_run(
        session,
        tenant_id=w.project.tenant_id,
        project_id=w.project.id,
        contract_id=w.contract.id,
        actor_id=actor or w.project.owner_id,
        apply_auto_merge=apply,
        cross_project={
            "target_project_id": str(w.hub.id),
            "link_relationship_type": LINK,
            "source_entity_type": "person",
        },
    )
    session.commit()
    return run


def _execute(session: Session, run: EntityResolutionRun, session_factory) -> EntityResolutionRun:
    execute_queued_resolution_run(session, run_id=run.id, progress_session_factory=session_factory)
    session.expire_all()
    return session.get(EntityResolutionRun, run.id)


def _links(session: Session) -> set[tuple[uuid.UUID, uuid.UUID]]:
    rows = session.exec(
        select(EntityRelationship).where(col(EntityRelationship.relationship_type) == LINK)
    ).all()
    return {(row.from_entity_id, row.to_entity_id) for row in rows}


def _decisions(session: Session, w: Pair) -> dict[str, EntityResolutionDecision]:
    rows = session.exec(
        select(EntityResolutionDecision).where(
            col(EntityResolutionDecision.project_id) == w.project.id
        )
    ).all()
    return {w_name(w, row.source_entity_id): row for row in rows}


def w_name(w: Pair, entity_id: uuid.UUID | None) -> str:
    return next(name for name, entity in w.io.items() if entity.id == entity_id)


def test_a_run_links_matches_and_queues_the_unsure_without_merging(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair

    run = _execute(db_session, _run(db_session, w), session_factory)

    assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
    matched = {(w.io[name].id, w.roster[name].id) for name in ("Ana Ruiz", "Cara Diaz")}
    assert _links(db_session) == matched
    links = db_session.exec(
        select(EntityRelationship).where(col(EntityRelationship.relationship_type) == LINK)
    ).all()
    assert {link.project_id for link in links} == {w.project.id}
    decisions = _decisions(db_session, w)
    assert set(decisions) == {"Ana Ruiz", "Ben Cole", "Cara Diaz"}
    linked, unsure = decisions["Ana Ruiz"], decisions["Ben Cole"]
    assert (linked.status, linked.protected, linked.resolved_outcome) == (
        RESOLUTION_DECISION_REJECTED,
        True,
        SAME_ENTITY,
    )
    assert unsure.status == RESOLUTION_DECISION_PROPOSED
    assert unsure.candidate_entity_id == w.roster["Ben Coles"].id
    assert unsure.prediction_metadata["target_project_id"] == str(w.hub.id)
    candidates = db_session.exec(
        select(EntityResolutionCandidate).where(col(EntityResolutionCandidate.run_id) == run.id)
    ).all()
    assert all(row.action != "auto_merge" for row in candidates)
    assert run.counts["links_created"] == 2
    assert run.counts["review_pairs"] == 1
    assert run.counts["source_records"] == 4
    # Nothing merged: no record archived, no merge revision written.
    entities = db_session.exec(
        select(Entity).where(col(Entity.project_id).in_([w.project.id, w.hub.id]))
    ).all()
    assert all(entity.archived_at is None for entity in entities)
    assert (
        db_session.exec(
            select(EntityGraphRevisionMembership).where(
                col(EntityGraphRevisionMembership.project_id) == w.project.id
            )
        ).all()
        == []
    )

    rerun = _execute(db_session, _run(db_session, w), session_factory)
    assert rerun.status == RESOLUTION_RUN_COMPLETED, rerun.error_text
    assert rerun.counts["skipped_decided_or_in_review_pairs"] == 3
    assert rerun.counts["links_created"] == 0
    assert _links(db_session) == matched


def test_scoring_holds_the_pass_open_past_the_idle_timeout(
    db_session: Session, pair: Pair, session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remote scoring runs for hours; the pass's transaction must outlive it.

    PostgreSQL's idle-in-transaction timeout (10 minutes in production) would
    otherwise end the run's connection right after scoring.
    """
    seen: list[str] = []
    adjudicate = execution.adjudicate_pairs

    def recording_adjudicate(session: Session, **kwargs):
        seen.append(session.execute(text("SHOW idle_in_transaction_session_timeout")).scalar_one())
        return adjudicate(session, **kwargs)

    monkeypatch.setattr(execution, "adjudicate_pairs", recording_adjudicate)
    queued = _run(db_session, pair)
    # Production's setting; the test database defaults to no timeout at all.
    db_session.execute(text("SET idle_in_transaction_session_timeout = '10min'"))
    try:
        run = _execute(db_session, queued, session_factory)
    finally:
        db_session.rollback()
        db_session.execute(text("RESET idle_in_transaction_session_timeout"))

    assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
    assert seen == ["0"]
    assert db_session.execute(text("SHOW idle_in_transaction_session_timeout")).scalar_one() == "0"


def test_a_run_held_for_review_queues_matches_instead_of_linking(
    db_session: Session, pair: Pair, session_factory
) -> None:
    run = _execute(db_session, _run(db_session, pair, apply=False), session_factory)

    assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
    assert _links(db_session) == set()
    decisions = _decisions(db_session, pair)
    assert {name: row.status for name, row in decisions.items()} == {
        "Ana Ruiz": RESOLUTION_DECISION_PROPOSED,
        "Ben Cole": RESOLUTION_DECISION_PROPOSED,
        "Cara Diaz": RESOLUTION_DECISION_PROPOSED,
    }


def test_accepting_a_reviewed_match_links_and_never_merges(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    _execute(db_session, _run(db_session, w), session_factory)
    unsure = _decisions(db_session, w)["Ben Cole"]

    with pytest.raises(InvalidResolutionDecisionError, match="linked, never merged"):
        accept_decision(
            db_session,
            decision_id=unsure.id,
            tenant_id=w.project.tenant_id,
            keeper_entity_id=unsure.source_entity_id,
            actor_id=w.project.owner_id,
        )
    db_session.rollback()
    admin = _auth(w.project.owner_id, admin=True)
    with pytest.raises(HTTPException) as wrong_keeper:
        accept_cross_project_decision(
            db_session,
            decision=unsure,
            body=DecisionAcceptBody(keeper_entity_id=unsure.candidate_entity_id),
            user=admin,
            actor_id=w.project.owner_id,
            decided_via=None,
        )
    assert wrong_keeper.value.status_code == 409

    # As in a request: the record operation gates read the acting person.
    acting = principal_scope(AccessPrincipal("user", str(w.project.owner_id)))
    with tenant_scope(w.project.tenant_id), acting:
        result = accept_cross_project_decision(
            db_session,
            decision=unsure,
            body=DecisionAcceptBody(keeper_entity_id=unsure.source_entity_id, note="same athlete"),
            user=admin,
            actor_id=w.project.owner_id,
            decided_via="api",
        )

    assert result.type == "link_result"
    assert (result.from_entity_id, result.to_entity_id) == (
        w.io["Ben Cole"].id,
        w.roster["Ben Coles"].id,
    )
    assert (w.io["Ben Cole"].id, w.roster["Ben Coles"].id) in _links(db_session)
    closed = db_session.get(EntityResolutionDecision, unsure.id)
    assert (closed.status, closed.protected, closed.resolved_outcome) == (
        RESOLUTION_DECISION_REJECTED,
        True,
        SAME_ENTITY,
    )
    assert closed.winner_entity_id is None and closed.retired_entity_id is None
    assert db_session.get(Entity, w.roster["Ben Coles"].id).archived_at is None


def test_an_initiator_who_cannot_read_the_target_is_refused_at_create_and_in_the_worker(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    person = _member(db_session, (w.project, _SOURCE_CAPS))
    body = EntityResolutionRunCreate(
        project_id=w.project.id,
        contract_id=w.contract.id,
        target_project_id=w.hub.id,
        link_relationship_type=LINK,
    )

    with pytest.raises(HTTPException) as refused:
        cross_project_request(db_session, body=body, user=_auth(person))
    assert refused.value.status_code in (403, 404)

    # A run queued while the person could read both, executed after they lost the target.
    run = _run(db_session, w, actor=person)
    with pytest.raises(CrossProjectRunRefused):
        execute_queued_resolution_run(
            db_session, run_id=run.id, progress_session_factory=session_factory
        )
    db_session.expire_all()
    failed = db_session.get(EntityResolutionRun, run.id)
    assert failed.status == RESOLUTION_RUN_FAILED
    assert _links(db_session) == set()
    assert _decisions(db_session, w) == {}


def test_an_initiator_who_reads_both_projects_passes_the_create_check(
    db_session: Session, pair: Pair
) -> None:
    w = pair
    person = _member(db_session, (w.project, _SOURCE_CAPS), (w.hub, ["ontology.data.read"]))
    body = EntityResolutionRunCreate(
        project_id=w.project.id,
        contract_id=w.contract.id,
        target_project_id=w.hub.id,
        link_relationship_type=LINK,
    )

    assert cross_project_request(db_session, body=body, user=_auth(person)) == {
        "target_project_id": str(w.hub.id),
        "link_relationship_type": LINK,
        "source_entity_type": "person",
    }
    wrong_type = body.model_copy(update={"link_relationship_type": "plays_for"})
    with pytest.raises(HTTPException) as unknown:
        cross_project_request(db_session, body=wrong_type, user=_auth(person))
    assert unknown.value.status_code == 422


def test_a_reviewer_who_cannot_read_the_target_sees_no_cross_project_decision(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    _execute(db_session, _run(db_session, w, apply=False), session_factory)
    decisions = list(_decisions(db_session, w).values())
    source_only = _member(db_session, (w.project, _SOURCE_CAPS))
    both = _member(db_session, (w.project, _SOURCE_CAPS), (w.hub, ["ontology.data.read"]))

    assert readable_decisions(db_session, decisions, user=_auth(source_only)) == []
    assert len(readable_decisions(db_session, decisions, user=_auth(both))) == 3

    with pytest.raises(HTTPException) as hidden:
        accept_cross_project_decision(
            db_session,
            decision=decisions[0],
            body=DecisionAcceptBody(keeper_entity_id=decisions[0].source_entity_id),
            user=_auth(source_only),
            actor_id=source_only,
            decided_via=None,
        )
    assert hidden.value.status_code == 404


def _scope(w: Pair, *, entity_type: str = "person") -> BlockingScope:
    return BlockingScope(
        tenant_id=w.project.tenant_id,
        source_project_id=w.project.id,
        target_project_id=w.hub.id,
        source_entity_type=entity_type,
        target_entity_type=entity_type,
        source_tuple_ids=frozenset(),
        target_tuple_ids=frozenset(),
    )


def blocked_for(
    session: Session, w: Pair, scope: BlockingScope | None = None, **settings: object
) -> blocking.BlockedPairs:
    """Block with the pair's contract, its blocking config updated by ``settings``."""

    w.contract.splink_blocking_config = {**w.contract.splink_blocking_config, **settings}
    run = EntityResolutionRun(
        tenant_id=w.project.tenant_id,
        project_id=w.project.id,
        contract_id=w.contract.id,
        contract_version=w.contract.version,
        entity_type_name=w.contract.entity_type_name,
        created_by=w.project.owner_id,
    )
    return block_cross_project_pairs(
        session, run=run, contract=w.contract, scope=scope or _scope(w)
    )


def test_blocking_runs_the_contracts_lanes_bounded_per_source_record(
    db_session: Session, pair: Pair
) -> None:
    w = pair
    for index in range(30):
        add_entity(db_session, w.hub, f"Ana Ruiz {index:02d}", "person")
    db_session.commit()

    blocked = blocked_for(db_session, w)

    ana = {
        target: lanes
        for (source, target), lanes in blocked.pairs.items()
        if source == w.io["Ana Ruiz"].id
    }
    # The identical name is a SQL block; the fuzzy lane keeps at most its top_k.
    assert blocking.SQL_BLOCKS_LANE in ana[w.roster["Ana Ruiz"].id]
    assert len(ana) <= DEFAULT_NAME_TRIGRAM_TOP_K + 1
    assert blocked.pairs[(w.io["Ben Cole"].id, w.roster["Ben Coles"].id)] == {"name_trigram"}
    assert (w.io["Quinn Xu"].id, w.roster["Zed Moss"].id) not in blocked.pairs
    assert blocked.source_count == 4
    assert blocked.truncated is False


def test_blocking_pairs_only_across_the_two_projects(db_session: Session, pair: Pair) -> None:
    w = pair
    # A same-named record on each side must never pair with its own project's twin.
    add_entity(db_session, w.project, "Ana Ruiz", "person")
    add_entity(db_session, w.hub, "Ana Ruiz", "person")
    db_session.commit()

    blocked = blocked_for(db_session, w)

    io_ids = {
        entity.id
        for entity in db_session.exec(select(Entity).where(col(Entity.project_id) == w.project.id))
    }
    assert all(source in io_ids and target not in io_ids for source, target in blocked.pairs)


def test_a_key_shared_by_too_many_target_records_reports_its_sources(
    db_session: Session, pair: Pair
) -> None:
    w = pair
    add_entity(db_session, w.hub, "ana ruiz.", "person")
    db_session.commit()

    # Three records share Ana's normalized name, more than a block of two expands.
    blocked = blocked_for(db_session, w, max_block_size=2)

    assert blocked.oversized_sources == {w.io["Ana Ruiz"].id}
    ana = {target for source, target in blocked.pairs if source == w.io["Ana Ruiz"].id}
    # The fuzzy lane still proposes Ana's targets; the run holds them for review.
    assert w.roster["Ana Ruiz"].id in ana
    assert all(
        blocking.SQL_BLOCKS_LANE not in lanes
        for (source, _target), lanes in blocked.pairs.items()
        if source == w.io["Ana Ruiz"].id
    )


def test_a_sql_only_contract_is_refused_across_projects() -> None:
    with pytest.raises(InvalidResolutionContractError):
        blocking.require_cross_project_blocking(
            {"blocking_rules": [], "allow_sql_only_blocking": False}
        )


def test_a_roster_reader_cannot_see_the_private_projects_links_or_review_queue(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    _execute(db_session, _run(db_session, w), session_factory)
    roster_only = _member(db_session, (w.hub, ["ontology.data.read"]))
    both = _member(db_session, (w.project, ["ontology.data.read"]), (w.hub, ["ontology.data.read"]))

    def links_seen(person: uuid.UUID) -> int:
        principal = AccessPrincipal("user", str(person))
        with tenant_scope(w.project.tenant_id), principal_scope(principal):
            return db_session.execute(_LINKS_SQL, {"type": LINK}).scalar_one()

    # Row-level security hides the private project's links from a roster reader.
    assert links_seen(roster_only) == 0
    assert links_seen(both) == 2
    # The review queue is the private project's: its read gate refuses them too.
    with pytest.raises(HTTPException):
        verify_project_capability(
            db_session, w.project.id, _auth(roster_only), "ontology.data.read"
        )


_LINKS_SQL = text("SELECT count(*) FROM entity_relationships WHERE relationship_type = :type")

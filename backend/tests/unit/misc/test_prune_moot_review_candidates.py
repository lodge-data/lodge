from __future__ import annotations

import uuid

from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityResolutionCandidate,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.candidate_compaction import (
    prune_moot_review_candidates,
)
from backend.tests.unit.ontology.resolution_terminal_decision_helpers import make_contract, make_run


def test_prune_drops_answered_review_rows_and_keeps_open_ones(
    db_session: Session,
    project: Project,
) -> None:
    """Only rows whose answer already exists elsewhere are removed."""

    contract = make_contract(db_session, project, entity_type_name="organization")
    run = make_run(db_session, project, contract)
    run.entity_type_name = "organization"
    db_session.add(run)

    decided_a, decided_b = _pair(db_session, project)
    archived_a, archived_b = _pair(db_session, project)
    open_a, open_b = _pair(db_session, project)

    # A later pass settled this exact pair.
    _candidate(db_session, project, run, decided_a, decided_b, RESOLUTION_CANDIDATE_REVIEW)
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="organization",
            pair_key=_pair_key(decided_a, decided_b),
            source_entity_id=decided_a.id,
            candidate_entity_id=decided_b.id,
            source_kind="test",
            evidence_label="test",
            evidence_value="test",
            status=RESOLUTION_DECISION_REJECTED,
        )
    )
    # A merge archived an endpoint, so the question is meaningless.
    archived_b.archived_at = _now(db_session)
    db_session.add(archived_b)
    _candidate(db_session, project, run, archived_a, archived_b, RESOLUTION_CANDIDATE_REVIEW)
    # Still genuinely open.
    _candidate(db_session, project, run, open_a, open_b, RESOLUTION_CANDIDATE_REVIEW)
    db_session.commit()

    result = prune_moot_review_candidates(db_session, run=run)
    db_session.commit()

    assert result["pruned_count"] == 2
    assert result["pruned_by_reason"] == {"already_decided": 1, "endpoint_archived": 1}
    survivors = db_session.exec(
        select(EntityResolutionCandidate).where(EntityResolutionCandidate.project_id == project.id)
    ).all()
    assert [c.pair_key for c in survivors] == [_pair_key(open_a, open_b)]


def test_prune_drops_a_pair_a_decision_already_implies(
    db_session: Session,
    project: Project,
) -> None:
    """One decision answers every pair it implies, not just its own.

    x merged into a, y merged into b, and a was decided against b -- so x
    against y carries no new question and should not sit in the queue waiting
    for someone to re-answer it per member.
    """

    contract = make_contract(db_session, project, entity_type_name="organization")
    run = make_run(db_session, project, contract)
    run.entity_type_name = "organization"
    db_session.add(run)

    a, b = _pair(db_session, project)
    x, y = _pair(db_session, project)
    revision = _active_revision(db_session, project)
    _member(db_session, project, revision, canonical=a, member=x)
    _member(db_session, project, revision, canonical=b, member=y)

    # Decided at the component level...
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="organization",
            pair_key=_pair_key(a, b),
            source_entity_id=a.id,
            candidate_entity_id=b.id,
            source_kind="test",
            evidence_label="test",
            evidence_value="test",
            status=RESOLUTION_DECISION_REJECTED,
        )
    )
    # ...so this member-level pair is already answered.
    _candidate(db_session, project, run, x, y, RESOLUTION_CANDIDATE_REVIEW)
    # An unrelated pair must survive.
    open_a, open_b = _pair(db_session, project)
    _candidate(db_session, project, run, open_a, open_b, RESOLUTION_CANDIDATE_REVIEW)
    db_session.commit()

    result = prune_moot_review_candidates(db_session, run=run)
    db_session.commit()

    assert result["pruned_by_reason"] == {"settled_between_components": 1}
    survivors = db_session.exec(
        select(EntityResolutionCandidate).where(EntityResolutionCandidate.project_id == project.id)
    ).all()
    assert [c.pair_key for c in survivors] == [_pair_key(open_a, open_b)]


def test_prune_leaves_non_review_actions_alone(
    db_session: Session,
    project: Project,
) -> None:
    """An auto-merge candidate is not queue backlog; compaction owns those."""

    contract = make_contract(db_session, project, entity_type_name="organization")
    run = make_run(db_session, project, contract)
    run.entity_type_name = "organization"
    db_session.add(run)
    a, b = _pair(db_session, project)
    b.archived_at = _now(db_session)
    db_session.add(b)
    _candidate(db_session, project, run, a, b, RESOLUTION_CANDIDATE_AUTO_MERGE)
    db_session.commit()

    result = prune_moot_review_candidates(db_session, run=run)
    db_session.commit()
    assert result["pruned_count"] == 0
    assert db_session.exec(select(EntityResolutionCandidate)).all() != []


def test_prune_ignores_an_unsettled_decision(
    db_session: Session,
    project: Project,
) -> None:
    """A proposed decision has not answered anything yet."""

    contract = make_contract(db_session, project, entity_type_name="organization")
    run = make_run(db_session, project, contract)
    run.entity_type_name = "organization"
    db_session.add(run)
    a, b = _pair(db_session, project)
    _candidate(db_session, project, run, a, b, RESOLUTION_CANDIDATE_REVIEW)
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="organization",
            pair_key=_pair_key(a, b),
            source_entity_id=a.id,
            candidate_entity_id=b.id,
            source_kind="test",
            evidence_label="test",
            evidence_value="test",
            status=RESOLUTION_DECISION_PROPOSED,
        )
    )
    db_session.commit()

    result = prune_moot_review_candidates(db_session, run=run)
    db_session.commit()
    assert result["pruned_count"] == 0


def _active_revision(db_session: Session, project: Project) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={},
    )
    db_session.add(revision)
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.flush()
    return revision


def _member(
    db_session: Session,
    project: Project,
    revision: EntityGraphRevision,
    *,
    canonical,
    member,
) -> None:
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=member.id,
            membership_status="merged",
        )
    )
    db_session.flush()


def _now(db_session: Session):
    from backend.models.base import utcnow

    return utcnow()


def _pair(db_session: Session, project: Project) -> tuple[Entity, Entity]:
    made = []
    for _ in range(2):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=f"Org {uuid.uuid4()}",
        )
        db_session.add(entity)
        made.append(entity)
    db_session.flush()
    return made[0], made[1]


def _pair_key(a: Entity, b: Entity) -> str:
    return ":".join(sorted([str(a.id), str(b.id)]))


def _candidate(
    db_session: Session,
    project: Project,
    run,
    a: Entity,
    b: Entity,
    action: str,
) -> None:
    db_session.add(
        EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=run.id,
            contract_id=run.contract_id,
            contract_version=run.contract_version,
            entity_type_name="organization",
            pair_key=_pair_key(a, b),
            source_entity_id=a.id,
            candidate_entity_id=b.id,
            source_kind="test",
            score=0.5,
            action=action,
        )
    )
    db_session.flush()

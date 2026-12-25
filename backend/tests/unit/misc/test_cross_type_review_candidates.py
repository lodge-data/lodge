"""Cross-type same-name duplicates flow into the review lane."""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionCandidate
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contracts import (
    ensure_resolution_contract,
    seed_identity_namespaces,
)
from backend.modules.ontology.resolution.decisions import (
    InvalidResolutionDecisionError,
    record_resolution_decision_pair,
)
from backend.scripts.ontology.ontology_cross_type_review_candidates import (
    propose_cross_type_pairs,
)


def _entity(
    db_session: Session,
    project: Project,
    name: str,
    entity_type: str,
    mentions: int,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=mentions,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def test_cross_type_guard_requires_opt_in(db_session: Session, project: Project) -> None:
    team = _entity(db_session, project, "Florida State", "sports_team", 20)
    org = _entity(db_session, project, "Florida State", "organization", 5)

    with pytest.raises(InvalidResolutionDecisionError):
        record_resolution_decision_pair(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            source_entity=team,
            candidate_entity=org,
            source_kind="cross_type_name",
            evidence_label="cross_type_name_match",
            evidence_value="florida state",
        )

    decision = record_resolution_decision_pair(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_entity=team,
        candidate_entity=org,
        source_kind="cross_type_name",
        evidence_label="cross_type_name_match",
        evidence_value="florida state",
        allow_cross_type=True,
    )
    assert decision.entity_type_name == "sports_team"


def test_propose_pairs_representatives_and_idempotency(
    db_session: Session, project: Project
) -> None:
    seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    ensure_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
    )
    _entity(db_session, project, "Florida State", "sports_team", 20)
    _entity(db_session, project, "Florida State!", "organization", 5)
    _entity(db_session, project, "Florida State", "university", 2)
    # Same-type duplicate must NOT pair here (within-type lanes own it).
    _entity(db_session, project, "Florida State", "sports_team", 1)
    # Single-type names produce no group.
    _entity(db_session, project, "Jarvon Caldwell", "sports_team", 3)

    counts = propose_cross_type_pairs(
        db_session,
        project=project,
        compatible_types=("sports_team", "organization", "university"),
    )

    assert counts["groups"] == 1
    assert counts["pairs_proposed"] == 2  # team rep vs org rep, team rep vs uni rep
    decisions = db_session.exec(
        select(EntityResolutionDecision).where(
            col(EntityResolutionDecision.source_kind) == "cross_type_name"
        )
    ).all()
    assert len(decisions) == 2
    candidates = db_session.exec(
        select(EntityResolutionCandidate).where(
            col(EntityResolutionCandidate.source_kind) == "cross_type_name"
        )
    ).all()
    assert len(candidates) == 2
    assert all(c.action == "review" for c in candidates)
    assert all(c.decision_id is not None for c in candidates)

    again = propose_cross_type_pairs(
        db_session,
        project=project,
        compatible_types=("sports_team", "organization", "university"),
    )
    assert again["pairs_proposed"] == 0
    assert again["pairs_existing"] == 2


def test_cross_type_decision_accepts_and_merges(db_session: Session, project: Project) -> None:
    """The accept path must merge cross-type pairs (keeper type wins)."""

    from backend.modules.ontology.resolution.decisions import accept_decision

    team = _entity(db_session, project, "Florida State", "sports_team", 20)
    org = _entity(db_session, project, "Florida State", "organization", 5)
    decision = record_resolution_decision_pair(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_entity=team,
        candidate_entity=org,
        source_kind="cross_type_name",
        evidence_label="cross_type_name_match",
        evidence_value="florida state",
        allow_cross_type=True,
    )

    result = accept_decision(
        db_session,
        decision_id=decision.id,
        tenant_id=project.tenant_id,
        keeper_entity_id=team.id,
        actor_id=None,
    )

    assert result.keeper.id == team.id
    assert result.keeper.entity_type == "sports_team"
    assert result.retired_entity_id == org.id

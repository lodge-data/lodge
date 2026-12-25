"""Accepting a merge with a canonical-name override."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.decision_activation import apply_accepted_decisions
from backend.modules.ontology.resolution.decisions import accept_decision
from backend.tests.support.database_roles import system_scope


def _entity(db_session: Session, project: Project, name: str, aliases: list[str]) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="sports_team",
        canonical_name=name,
        aliases=aliases,
        properties={},
        mention_count=3,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def test_accept_with_canonical_override_renames_and_keeps_all_surfaces(
    db_session: Session, project: Project
) -> None:
    keeper = _entity(
        db_session,
        project,
        "Lakeside Lutheran Football (2016)",
        ["Lakeside Lutheran Football"],
    )
    retired = _entity(
        db_session,
        project,
        "Lakeside Lutheran Football (2018)",
        [],
    )
    pair_key = ":".join(sorted([str(keeper.id), str(retired.id)]))
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="sports_team",
        pair_key=pair_key,
        source_entity_id=keeper.id,
        candidate_entity_id=retired.id,
        status=RESOLUTION_DECISION_PROPOSED,
        source_kind="probabilistic",
        evidence_label="name_similarity",
        evidence_value="0.90",
        evidence={},
    )
    db_session.add(decision)
    db_session.flush()

    result = accept_decision(
        db_session,
        decision_id=decision.id,
        tenant_id=project.tenant_id,
        keeper_entity_id=keeper.id,
        actor_id=None,
        canonical_name="Lakeside Lutheran Football",
    )
    # Accepting records the choice; applying it folds the retired names in.
    with system_scope(db_session):
        apply_accepted_decisions(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            decision_ids=[decision.id],
            actor_id=None,
            label="test",
        )

    survivor = db_session.get(Entity, result.keeper.id)
    assert survivor is not None
    db_session.refresh(survivor)
    # The timeless program name becomes canonical...
    assert survivor.canonical_name == "Lakeside Lutheran Football"
    # ...and every prior surface form survives in the alias set.
    assert "Lakeside Lutheran Football (2016)" in (survivor.aliases or [])
    assert "Lakeside Lutheran Football (2018)" in (survivor.aliases or [])
    # The chosen name is not duplicated into aliases.
    assert "Lakeside Lutheran Football" not in (survivor.aliases or [])

"""Governed sports vocabulary: seeding, edge remap, ungoverned routing."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.scripts.ontology.ontology_seed_sports_relationship_vocabulary import (
    remap_edges,
    route_ungoverned,
    seed_vocabulary,
)


def _edge(
    db_session: Session,
    project: Project,
    from_entity: Entity,
    to_entity: Entity,
    relationship_type: str,
) -> EntityRelationship:
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type=relationship_type,
        properties={},
        review_status="accepted",
    )
    db_session.add(edge)
    db_session.flush()
    return edge


def _entity(db_session: Session, project: Project, name: str, entity_type: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def test_seed_remap_and_route(db_session: Session, project: Project) -> None:
    coach = _entity(db_session, project, "Garrin Pattlow", "person")
    team = _entity(db_session, project, "TCU", "sports_team")
    governed_alias = _edge(db_session, project, coach, team, "became_head_coach_of")
    already_canonical = _edge(db_session, project, coach, team, "coaches")
    narrative = _edge(db_session, project, coach, team, "agreed_to_part_ways_with")

    first = seed_vocabulary(db_session, project)
    assert first["created"] > 0
    # Idempotent: a second pass creates nothing and changes nothing.
    second = seed_vocabulary(db_session, project)
    assert second["created"] == 0
    assert second["updated_aliases"] == 0

    remapped = remap_edges(db_session, project)
    assert remapped["edges_remapped"] == 1
    db_session.refresh(governed_alias)
    assert governed_alias.relationship_type == "coaches"
    # The original surface predicate survives as provenance.
    assert governed_alias.properties["predicate_governed_from"] == "became_head_coach_of"

    routed = route_ungoverned(db_session, project)
    assert routed["edges_routed_to_review"] == 1
    db_session.refresh(narrative)
    assert narrative.review_status == "proposed"
    # The demote marker records that routing (not a reviewer) proposed it.
    assert narrative.properties["__vocab_routed__"] is True
    db_session.refresh(already_canonical)
    assert already_canonical.review_status == "accepted"


def test_route_restores_only_script_demoted_edges(db_session: Session, project: Project) -> None:
    player = _entity(db_session, project, "Jorin Wexcombe", "person")
    team = _entity(db_session, project, "Boston College", "sports_team")
    # Demoted by a previous routing pass (carries the marker).
    script_demoted = _edge(db_session, project, player, team, "plays_for")
    script_demoted.review_status = "proposed"
    script_demoted.properties = {"__vocab_routed__": True}
    # Proposed by a human reviewer (no marker) — must stay proposed.
    human_proposed = _edge(db_session, project, team, player, "has_player")
    human_proposed.review_status = "proposed"
    db_session.add(script_demoted)
    db_session.add(human_proposed)
    db_session.flush()

    seed_vocabulary(db_session, project)
    routed = route_ungoverned(db_session, project)

    assert routed["edges_restored_accepted"] == 1
    db_session.refresh(script_demoted)
    db_session.refresh(human_proposed)
    assert script_demoted.review_status == "accepted"
    assert "__vocab_routed__" not in (script_demoted.properties or {})
    assert human_proposed.review_status == "proposed"

"""A confirmed merge shows in the kept record's own activity."""

from __future__ import annotations

from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.decisions import accept_decision


def _part(db_session: Session, project: Project, name: str, properties: dict) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="part",
        canonical_name=name,
        aliases=[],
        properties=properties,
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def test_accepting_a_match_records_the_merge_on_the_kept_record(
    db_session: Session, project: Project, admin_user
) -> None:
    keeper = _part(db_session, project, "KA-PLC214-1AG4", {"item_no": "100-21010"})
    retired = _part(db_session, project, "KA-PLC214-1AG4", {"eng_part_no": "E-PLC-0214"})
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="part",
        pair_key=":".join(sorted([str(keeper.id), str(retired.id)])),
        source_entity_id=keeper.id,
        candidate_entity_id=retired.id,
        status=RESOLUTION_DECISION_PROPOSED,
        source_kind="probabilistic",
        evidence_label="identifier",
        evidence_value="mfr_part_no",
        evidence={},
    )
    db_session.add(decision)
    db_session.flush()

    accept_decision(
        db_session,
        decision_id=decision.id,
        tenant_id=project.tenant_id,
        keeper_entity_id=keeper.id,
        actor_id=admin_user.id,
    )
    db_session.flush()

    [merged] = db_session.exec(
        select(DomainEvent)
        .where(DomainEvent.asset_kind == "entity")
        .where(DomainEvent.asset_id == keeper.id)
        .where(DomainEvent.verb == "entity.merged")
    ).all()
    assert merged.actor_id == admin_user.id
    assert merged.project_id == project.id
    assert merged.payload == {
        "decision_id": str(decision.id),
        "retired_entity_id": str(retired.id),
        "retired_name": "KA-PLC214-1AG4",
    }

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution import (
    activate_entity_graph_revision,
    create_entity_graph_revision,
    ensure_baseline_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.read_models.revision import canonical_entity_id_for_member
from backend.modules.ontology.resolution.decision_repair_batch import (
    create_queued_batch_restore_run,
)


def test_batch_restore_corrects_mixed_same_entity_and_specialization_outcomes(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add_all(
        [
            _type(project, "organization"),
            _type(project, "food_facility"),
        ]
    )
    canonical = _entity(db_session, project, "Acme Foods")
    duplicate = _entity(db_session, project, "ACME FOODS")
    facility = _entity(
        db_session,
        project,
        "Acme Foods - Madison",
        entity_type="food_facility",
    )
    source_run = _source_run(db_session, project)
    same_entity = _rejected_model_distinct_decision(
        db_session, project, source_run, canonical, duplicate
    )
    specialization = _rejected_model_distinct_decision(
        db_session, project, source_run, facility, canonical
    )
    _activate_empty_revision(db_session, project)

    restore_run = create_queued_batch_restore_run(
        db_session,
        decision_ids=[same_entity.id, specialization.id],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Correct both false-distinct outcomes.",
        resolved_outcomes={specialization.id: "specialization_left_to_right"},
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=restore_run.id)

    db_session.refresh(restore_run)
    db_session.refresh(same_entity)
    db_session.refresh(specialization)
    assert restore_run.status == RESOLUTION_RUN_COMPLETED
    assert restore_run.counts["decisions_restored"] == 2
    assert same_entity.status == RESOLUTION_DECISION_ACCEPTED
    assert same_entity.resolved_outcome == "same_entity"
    assert specialization.status == RESOLUTION_DECISION_REJECTED
    assert specialization.protected is True
    assert specialization.resolved_outcome == "specialization_left_to_right"
    assert specialization.resolution_disposition == "corrected"
    revision_id = restore_run.metadata_json["restore"]["revision_id"]
    assert canonical_entity_id_for_member(
        db_session, active_revision_id=revision_id, entity_id=canonical.id
    ) == canonical_entity_id_for_member(
        db_session, active_revision_id=revision_id, entity_id=duplicate.id
    )
    relationship = db_session.exec(
        select(EntityRelationship).where(
            EntityRelationship.project_id == project.id,
            EntityRelationship.relationship_type == "specialization_of",
            EntityRelationship.from_entity_id == facility.id,
            EntityRelationship.to_entity_id == canonical.id,
        )
    ).one()
    assert relationship.properties["operator_correction"]["decision_id"] == str(
        specialization.id
    )


def _rejected_model_distinct_decision(
    session: Session,
    project: Project,
    source_run: EntityResolutionRun,
    source: Entity,
    candidate: Entity,
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=source_run.entity_type_name,
        pair_key=":".join(sorted((str(source.id), str(candidate.id)))),
        source_entity_id=source.id,
        candidate_entity_id=candidate.id,
        source_entity_snapshot={"id": str(source.id), "entity_type": source.entity_type},
        candidate_entity_snapshot={"id": str(candidate.id), "entity_type": candidate.entity_type},
        source_kind="learned_auto",
        evidence_label="distinct",
        evidence_value="0.61",
        status=RESOLUTION_DECISION_REJECTED,
        resolution_run_id=source_run.id,
        protected=False,
        predicted_outcome="distinct",
        predicted_confidence=0.61,
        resolved_outcome="distinct",
        resolution_disposition="auto_applied",
        decided_at=datetime.now(timezone.utc),
    )
    session.add(decision)
    session.flush()
    return decision


def _activate_empty_revision(session: Session, project: Project) -> None:
    ensure_baseline_entity_graph_revision(
        session, tenant_id=project.tenant_id, project_id=project.id
    )
    revision = create_entity_graph_revision(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[],
    )
    activate_entity_graph_revision(
        session, revision_id=revision.id, tenant_id=project.tenant_id
    )


def _source_run(session: Session, project: Project) -> EntityResolutionRun:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["source_id"],
    )
    session.add(contract)
    session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_COMPLETED,
        engine="learned_cross_encoder",
    )
    session.add(run)
    session.flush()
    return run


def _entity(
    session: Session,
    project: Project,
    name: str,
    *,
    entity_type: str = "organization",
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
    )
    session.add(entity)
    session.flush()
    return entity


def _type(project: Project, name: str) -> EntityTypeDefinition:
    return EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        stratum="world",
    )

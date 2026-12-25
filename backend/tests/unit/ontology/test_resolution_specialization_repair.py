from __future__ import annotations

from datetime import UTC, datetime

from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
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
from backend.modules.ontology.resolution.decision_repair_batch import (
    repair_accepted_decisions,
)


def test_specialization_repair_targets_live_canonical_entity(
    db_session: Session,
    project: Project,
) -> None:
    broad = _entity(db_session, project, "Broad company")
    broad_alias = _entity(db_session, project, "Broad company alias")
    plant = _entity(db_session, project, "Broad company plant")
    source_run = _source_run(db_session, project)
    retained = _decision(
        db_session,
        project,
        broad,
        broad_alias,
        source_run,
        winner=broad,
    )
    corrected = _decision(
        db_session,
        project,
        broad_alias,
        plant,
        source_run,
        winner=broad_alias,
    )
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    merged_revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[retained.id, corrected.id],
    )
    activate_entity_graph_revision(
        db_session,
        revision_id=merged_revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.refresh(broad_alias)
    assert broad_alias.archived_at is not None

    repair_accepted_decisions(
        db_session,
        decision_ids=[corrected.id],
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Plant is narrower than the company.",
        resolved_outcomes={corrected.id: "specialization_right_to_left"},
    )

    relationship = db_session.exec(
        select(EntityRelationship).where(
            EntityRelationship.project_id == project.id,
            EntityRelationship.relationship_type == "specialization_of",
            EntityRelationship.from_entity_id == plant.id,
            EntityRelationship.to_entity_id == broad.id,
        )
    ).one()
    correction = relationship.properties["operator_correction"]
    assert correction["original_to_entity_id"] == str(broad_alias.id)


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
    )
    session.add(entity)
    session.flush()
    return entity


def _source_run(session: Session, project: Project) -> EntityResolutionRun:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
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


def _decision(
    session: Session,
    project: Project,
    left: Entity,
    right: Entity,
    source_run: EntityResolutionRun,
    *,
    winner: Entity,
) -> EntityResolutionDecision:
    retired = right if winner.id == left.id else left
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted((str(left.id), str(right.id)))),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id), "canonical_name": left.canonical_name},
        candidate_entity_snapshot={"id": str(right.id), "canonical_name": right.canonical_name},
        source_kind="learned_cross_encoder",
        evidence_label="same_entity",
        evidence_value="0.99",
        status=RESOLUTION_DECISION_ACCEPTED,
        resolution_run_id=source_run.id,
        protected=True,
        winner_entity_id=winner.id,
        retired_entity_id=retired.id,
        predicted_outcome="same_entity",
        predicted_confidence=0.99,
        resolved_outcome="same_entity",
        resolution_disposition="auto_applied",
        decided_at=datetime.now(UTC),
    )
    session.add(decision)
    session.flush()
    return decision

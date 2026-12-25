from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import event
from sqlmodel import Session, select

from backend.api.admin_entity.resolution_repairs import (
    DecisionBatchRepairBody,
    DecisionBatchRestoreBody,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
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
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.read_models.revision import canonical_entity_id_for_member
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.decision_repair_batch import (
    create_queued_batch_repair_run,
    create_queued_batch_restore_run,
)


def test_batch_requests_accept_one_graph_sized_batch() -> None:
    decision_ids = [uuid.uuid4() for _ in range(10_000)]

    repair = DecisionBatchRepairBody(decision_ids=decision_ids)
    restore = DecisionBatchRestoreBody(decision_ids=decision_ids)

    assert repair.decision_ids == decision_ids
    assert restore.decision_ids == decision_ids
    with pytest.raises(ValidationError):
        DecisionBatchRepairBody(decision_ids=[*decision_ids, uuid.uuid4()])
    with pytest.raises(ValidationError):
        DecisionBatchRestoreBody(decision_ids=[*decision_ids, uuid.uuid4()])

    directional = DecisionBatchRepairBody(
        decision_ids=[decision_ids[0]],
        resolved_outcomes={decision_ids[0]: "specialization_right_to_left"},
    )
    assert directional.resolved_outcomes == {decision_ids[0]: "specialization_right_to_left"}
    restore_directional = DecisionBatchRestoreBody(
        decision_ids=[decision_ids[0]],
        resolved_outcomes={decision_ids[0]: "specialization_left_to_right"},
    )
    assert restore_directional.resolved_outcomes == {
        decision_ids[0]: "specialization_left_to_right"
    }


def test_batch_queue_validation_uses_set_queries(
    db_session: Session,
    project: Project,
) -> None:
    canonical = _entity(db_session, project, "Canonical")
    first_run = _source_run(db_session, project)
    source_runs = [first_run]
    for _ in range(7):
        source_run = EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=first_run.contract_id,
            contract_version=first_run.contract_version,
            entity_type_name=first_run.entity_type_name,
            status=RESOLUTION_RUN_COMPLETED,
            engine="learned_cross_encoder",
        )
        db_session.add(source_run)
        source_runs.append(source_run)
    db_session.flush()
    decision_ids = [
        _accepted_decision(
            db_session,
            project,
            canonical,
            _entity(db_session, project, f"Candidate {index}"),
            source_run,
        ).id
        for index, source_run in enumerate(source_runs)
    ]
    tenant_id = project.tenant_id
    db_session.expire_all()

    statements: list[str] = []

    def capture_statement(conn, cursor, statement, parameters, context, executemany) -> None:
        statements.append(statement.lower())

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture_statement)
    try:
        create_queued_batch_repair_run(
            db_session,
            decision_ids=decision_ids,
            tenant_id=tenant_id,
            actor_id=None,
            note="Set-based validation.",
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture_statement)

    assert sum("from entity_merge_history" in statement for statement in statements) == 1
    assert sum("from entity_resolution_runs" in statement for statement in statements) == 1


def test_batch_queue_rejects_source_runs_from_another_project(
    db_session: Session,
    project: Project,
) -> None:
    other_project = Project(
        tenant_id=project.tenant_id,
        name="Other project",
        owner_id=project.owner_id,
    )
    db_session.add(other_project)
    db_session.flush()
    foreign_run = _source_run(db_session, other_project)
    left = _entity(db_session, project, "Left")
    right = _entity(db_session, project, "Right")
    decision = _accepted_decision(db_session, project, left, right, foreign_run)

    with pytest.raises(InvalidResolutionDecisionError, match="outside the decision project"):
        create_queued_batch_repair_run(
            db_session,
            decision_ids=[decision.id],
            tenant_id=project.tenant_id,
            actor_id=None,
            note="Invalid source scope.",
        )


def test_batch_repair_rebuilds_one_revision_without_bad_edges(
    db_session: Session,
    project: Project,
) -> None:
    canonical = _entity(db_session, project, "Canonical")
    duplicate = _entity(db_session, project, "Duplicate")
    wrong_city = _entity(db_session, project, "Wrong city")
    wrong_state = _entity(db_session, project, "Wrong state")
    source_run = _source_run(db_session, project)
    keep = _accepted_decision(db_session, project, canonical, duplicate, source_run)
    bad_city = _accepted_decision(db_session, project, canonical, wrong_city, source_run)
    bad_state = _accepted_decision(db_session, project, canonical, wrong_state, source_run)
    _activate_revision(db_session, project, [keep.id, bad_city.id, bad_state.id])

    repair_run = create_queued_batch_repair_run(
        db_session,
        decision_ids=[bad_city.id, bad_state.id],
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Conflicting locations.",
        resolved_outcomes={bad_city.id: "specialization_right_to_left"},
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=repair_run.id)

    db_session.refresh(repair_run)
    db_session.refresh(bad_city)
    db_session.refresh(bad_state)
    assert repair_run.status == RESOLUTION_RUN_COMPLETED
    assert repair_run.counts["decisions_repaired"] == 2
    assert bad_city.status == RESOLUTION_DECISION_REJECTED
    assert bad_state.status == RESOLUTION_DECISION_REJECTED
    assert bad_city.resolved_outcome == "specialization_right_to_left"
    assert bad_state.resolved_outcome == "distinct"
    revision_id = repair_run.metadata_json["repair"]["revision_id"]
    assert canonical_entity_id_for_member(
        db_session, active_revision_id=revision_id, entity_id=duplicate.id
    ) == canonical_entity_id_for_member(
        db_session, active_revision_id=revision_id, entity_id=canonical.id
    )
    assert (
        canonical_entity_id_for_member(
            db_session, active_revision_id=revision_id, entity_id=wrong_city.id
        )
        == wrong_city.id
    )
    assert (
        canonical_entity_id_for_member(
            db_session, active_revision_id=revision_id, entity_id=wrong_state.id
        )
        == wrong_state.id
    )
    specialization = db_session.exec(
        select(EntityRelationship).where(
            EntityRelationship.project_id == project.id,
            EntityRelationship.relationship_type == "specialization_of",
            EntityRelationship.from_entity_id == wrong_city.id,
            EntityRelationship.to_entity_id == canonical.id,
        )
    ).one()
    correction = specialization.properties["operator_correction"]
    assert correction["decision_id"] == str(bad_city.id)
    assert correction["resolved_outcome"] == "specialization_right_to_left"


def test_batch_restore_rebuilds_one_revision_with_all_restored_edges(
    db_session: Session,
    project: Project,
) -> None:
    canonical = _entity(db_session, project, "Canonical")
    first = _entity(db_session, project, "First")
    second = _entity(db_session, project, "Second")
    source_run = _source_run(db_session, project)
    first_decision = _accepted_decision(db_session, project, canonical, first, source_run)
    second_decision = _accepted_decision(db_session, project, canonical, second, source_run)
    _activate_revision(db_session, project, [first_decision.id, second_decision.id])
    repair_run = create_queued_batch_repair_run(
        db_session,
        decision_ids=[first_decision.id, second_decision.id],
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Mistaken repair.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=repair_run.id)

    restore_run = create_queued_batch_restore_run(
        db_session,
        decision_ids=[first_decision.id, second_decision.id],
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Restore both decisions.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=restore_run.id)

    db_session.refresh(restore_run)
    db_session.refresh(first_decision)
    db_session.refresh(second_decision)
    assert restore_run.status == RESOLUTION_RUN_COMPLETED
    assert restore_run.counts["decisions_restored"] == 2
    assert first_decision.status == RESOLUTION_DECISION_ACCEPTED
    assert second_decision.status == RESOLUTION_DECISION_ACCEPTED
    revision_id = restore_run.metadata_json["restore"]["revision_id"]
    for member in (first, second):
        assert canonical_entity_id_for_member(
            db_session, active_revision_id=revision_id, entity_id=canonical.id
        ) == canonical_entity_id_for_member(
            db_session, active_revision_id=revision_id, entity_id=member.id
        )


def test_batch_restore_corrects_unprotected_model_distinct_decisions(
    db_session: Session,
    project: Project,
) -> None:
    canonical = _entity(db_session, project, "Fernwell Farms USA")
    duplicate = _entity(db_session, project, "FERNWELL FARMS USA")
    source_run = _source_run(db_session, project)
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted((str(canonical.id), str(duplicate.id)))),
        source_entity_id=canonical.id,
        candidate_entity_id=duplicate.id,
        source_entity_snapshot={"id": str(canonical.id), "entity_type": "organization"},
        candidate_entity_snapshot={"id": str(duplicate.id), "entity_type": "organization"},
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
    db_session.add(decision)
    db_session.flush()
    _activate_revision(db_session, project, [])

    restore_run = create_queued_batch_restore_run(
        db_session,
        decision_ids=[decision.id],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Operator confirmed these records are the same facility.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=restore_run.id)

    db_session.refresh(restore_run)
    db_session.refresh(decision)
    assert restore_run.status == RESOLUTION_RUN_COMPLETED
    assert restore_run.counts["decisions_restored"] == 1
    assert decision.status == RESOLUTION_DECISION_ACCEPTED
    assert decision.protected is True
    assert decision.resolved_outcome == "same_entity"
    assert decision.resolution_disposition == "corrected"
    revision_id = restore_run.metadata_json["restore"]["revision_id"]
    assert canonical_entity_id_for_member(
        db_session,
        active_revision_id=revision_id,
        entity_id=canonical.id,
    ) == canonical_entity_id_for_member(
        db_session,
        active_revision_id=revision_id,
        entity_id=duplicate.id,
    )


def test_batch_restore_rejects_unprotected_non_model_rejection(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "Left")
    right = _entity(db_session, project, "Right")
    source_run = _source_run(db_session, project)
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted((str(left.id), str(right.id)))),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id)},
        candidate_entity_snapshot={"id": str(right.id)},
        source_kind="manual",
        evidence_label="manual",
        evidence_value="manual rejection",
        status=RESOLUTION_DECISION_REJECTED,
        resolution_run_id=source_run.id,
        protected=False,
        resolved_outcome="distinct",
    )
    db_session.add(decision)
    db_session.flush()

    with pytest.raises(
        InvalidResolutionDecisionError,
        match="model-predicted distinct",
    ):
        create_queued_batch_restore_run(
            db_session,
            decision_ids=[decision.id],
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            note="Invalid restore.",
        )


def _activate_revision(
    session: Session,
    project: Project,
    decision_ids: list[uuid.UUID],
) -> None:
    ensure_baseline_entity_graph_revision(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    revision = create_entity_graph_revision(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=decision_ids,
    )
    activate_entity_graph_revision(
        session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )


def _accepted_decision(
    session: Session,
    project: Project,
    left: Entity,
    right: Entity,
    source_run: EntityResolutionRun,
) -> EntityResolutionDecision:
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
        winner_entity_id=left.id,
        retired_entity_id=right.id,
        predicted_outcome="same_entity",
        predicted_confidence=0.99,
        resolved_outcome="same_entity",
        resolution_disposition="auto_applied",
        decided_at=datetime.now(timezone.utc),
    )
    session.add(decision)
    session.flush()
    return decision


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

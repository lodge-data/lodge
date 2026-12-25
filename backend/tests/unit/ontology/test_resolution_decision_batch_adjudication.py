from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_QUEUED,
    EntityGraphRevision,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution import ensure_baseline_entity_graph_revision
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.read_models.revision import canonical_entity_id_for_member
from backend.modules.ontology.resolution.decision_adjudication_batch import (
    create_queued_batch_adjudication_run,
)
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)


def test_admin_batch_adjudication_queues_explicit_verdicts(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _entity(db_session, project, "Source")
    candidate = _entity(db_session, project, "Candidate")
    decision = _proposed_decision(
        db_session,
        project,
        source,
        candidate,
        _source_run(db_session, project),
    )
    db_session.commit()
    enqueued: list[uuid.UUID] = []

    import backend.api.admin_entity.resolution_repairs as routes

    monkeypatch.setattr(
        routes,
        "enqueue_entity_resolution_run",
        lambda *, run_id: enqueued.append(run_id),
    )

    response = admin_client.post(
        "/api/admin/entity-resolution-decisions/batch-adjudicate",
        json={
            "accept_decision_ids": [str(decision.id)],
            "reject_decision_ids": [],
            "note": "Reviewed evidence.",
        },
    )

    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["status"] == RESOLUTION_RUN_QUEUED
    assert payload["accepted_decision_count"] == 1
    assert payload["rejected_decision_count"] == 0
    assert enqueued == [uuid.UUID(payload["run_id"])]


def test_batch_adjudication_applies_one_graph_revision_without_physical_merges(
    db_session: Session,
    project: Project,
) -> None:
    source = _entity(db_session, project, "Source")
    duplicate = _entity(db_session, project, "SOURCE")
    distinct = _entity(db_session, project, "Different role")
    source_run = _source_run(db_session, project)
    accepted = _proposed_decision(db_session, project, source, duplicate, source_run)
    rejected = _proposed_decision(db_session, project, source, distinct, source_run)
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )

    run = create_queued_batch_adjudication_run(
        db_session,
        accept_decision_ids=[accepted.id],
        reject_decision_ids=[rejected.id],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Evidence-classified post-fixpoint adjudication.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=run.id)

    db_session.refresh(run)
    db_session.refresh(accepted)
    db_session.refresh(rejected)
    assert run.status == RESOLUTION_RUN_COMPLETED
    assert run.counts == {
        "decisions_accepted": 1,
        "decisions_rejected": 1,
        "retained_decisions": 1,
        "decisions_blocked": 0,
    }
    assert accepted.status == RESOLUTION_DECISION_ACCEPTED
    assert accepted.protected is True
    assert accepted.resolved_outcome == "same_entity"
    assert accepted.resolution_disposition == "confirmed"
    assert rejected.status == RESOLUTION_DECISION_REJECTED
    assert rejected.protected is True
    assert rejected.resolved_outcome == "distinct"
    assert rejected.resolution_disposition == "corrected"
    revision_id = run.metadata_json["adjudication"]["revision_id"]
    assert canonical_entity_id_for_member(
        db_session,
        active_revision_id=revision_id,
        entity_id=source.id,
    ) == canonical_entity_id_for_member(
        db_session,
        active_revision_id=revision_id,
        entity_id=duplicate.id,
    )
    assert (
        canonical_entity_id_for_member(
            db_session,
            active_revision_id=revision_id,
            entity_id=distinct.id,
        )
        == distinct.id
    )
    assert (
        db_session.exec(
            select(EntityMergeHistory).where(
                EntityMergeHistory.decision_id.in_([accepted.id, rejected.id])
            )
        ).all()
        == []
    )


def test_batch_adjudication_overlays_active_revision_without_replaying_history(
    db_session: Session,
    project: Project,
) -> None:
    first = _entity(db_session, project, "Texas A&M Aggies")
    second = _entity(db_session, project, "Texas A&M University")
    third = _entity(db_session, project, "Aggies")
    source_run = _source_run(db_session, project)
    first_pair = _proposed_decision(db_session, project, first, second, source_run)
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    first_run = create_queued_batch_adjudication_run(
        db_session,
        accept_decision_ids=[first_pair.id],
        reject_decision_ids=[],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Exact-ID team merge.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=first_run.id)
    db_session.refresh(first_run)
    first_revision_id = uuid.UUID(first_run.metadata_json["adjudication"]["revision_id"])

    third_pair = _proposed_decision(db_session, project, first, third, source_run)
    second_run = create_queued_batch_adjudication_run(
        db_session,
        accept_decision_ids=[third_pair.id],
        reject_decision_ids=[],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Luna team merge.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=second_run.id)
    db_session.refresh(second_run)
    overlay = db_session.get(
        EntityGraphRevision,
        uuid.UUID(second_run.metadata_json["adjudication"]["revision_id"]),
    )

    assert overlay is not None
    assert overlay.parent_revision_id == first_revision_id
    assert overlay.metadata_json["source_decision_ids"] == [str(third_pair.id)]
    assert second_run.counts["retained_decisions"] == 1
    canonicals = {
        canonical_entity_id_for_member(
            db_session,
            active_revision_id=overlay.id,
            entity_id=entity.id,
        )
        for entity in (first, second, third)
    }
    assert len(canonicals) == 1


def test_batch_adjudication_overlay_keeps_parent_canonical_with_live_relationship(
    db_session: Session,
    project: Project,
) -> None:
    parent_team = _entity(db_session, project, "Duke Blue Devils")
    alias_team = _entity(db_session, project, "Duke University")
    richer_team = _entity(db_session, project, "Duke", mention_count=100)
    opponent = _entity(db_session, project, "UNC Tar Heels")
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="played_against",
            display_name="Played against",
            from_entity_type=ENTITY_TYPE_WILDCARD,
            to_entity_type=ENTITY_TYPE_WILDCARD,
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=parent_team.id,
            to_entity_id=opponent.id,
            relationship_type="played_against",
            source_asset_kind="test",
            source_asset_id=uuid.uuid4(),
            source_locator={"fixture": "overlay-parent-canonical"},
            projector_id="test",
        )
    )
    source_run = _source_run(db_session, project)
    first_pair = _proposed_decision(db_session, project, parent_team, alias_team, source_run)
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    first_run = create_queued_batch_adjudication_run(
        db_session,
        accept_decision_ids=[first_pair.id],
        reject_decision_ids=[],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Exact-ID team merge.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=first_run.id)
    db_session.refresh(first_run)
    parent_revision_id = uuid.UUID(first_run.metadata_json["adjudication"]["revision_id"])
    parent_canonical_id = canonical_entity_id_for_member(
        db_session,
        active_revision_id=parent_revision_id,
        entity_id=parent_team.id,
    )
    assert parent_canonical_id == canonical_entity_id_for_member(
        db_session,
        active_revision_id=parent_revision_id,
        entity_id=alias_team.id,
    )

    second_pair = _proposed_decision(db_session, project, parent_team, richer_team, source_run)
    second_run = create_queued_batch_adjudication_run(
        db_session,
        accept_decision_ids=[second_pair.id],
        reject_decision_ids=[],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Luna team merge onto a live relationship.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=second_run.id)
    db_session.refresh(second_run)
    overlay = db_session.get(
        EntityGraphRevision,
        uuid.UUID(second_run.metadata_json["adjudication"]["revision_id"]),
    )

    assert overlay is not None
    assert overlay.parent_revision_id == parent_revision_id
    assert overlay.status == GRAPH_REVISION_ACTIVE
    assert overlay.metadata_json["relationship_integrity"]["passed"] is True
    assert overlay.metadata_json["relationship_integrity"]["counts"]["missing_endpoint_edges"] == 0
    for entity in (parent_team, alias_team, richer_team):
        assert (
            canonical_entity_id_for_member(
                db_session,
                active_revision_id=overlay.id,
                entity_id=entity.id,
            )
            == parent_canonical_id
        )


def test_batch_adjudication_rejects_overlap_and_terminal_decisions(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "Left")
    right = _entity(db_session, project, "Right")
    decision = _proposed_decision(
        db_session,
        project,
        left,
        right,
        _source_run(db_session, project),
    )

    with pytest.raises(InvalidResolutionDecisionError, match="overlap"):
        create_queued_batch_adjudication_run(
            db_session,
            accept_decision_ids=[decision.id],
            reject_decision_ids=[decision.id],
            tenant_id=project.tenant_id,
            actor_id=None,
            note=None,
        )

    decision.status = RESOLUTION_DECISION_REJECTED
    db_session.add(decision)
    db_session.flush()
    with pytest.raises(InvalidResolutionDecisionError, match="only proposed"):
        create_queued_batch_adjudication_run(
            db_session,
            accept_decision_ids=[],
            reject_decision_ids=[decision.id],
            tenant_id=project.tenant_id,
            actor_id=None,
            note=None,
        )


def _entity(session: Session, project: Project, name: str, *, mention_count: int = 1) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        aliases=[],
        properties={},
        source_documents=[],
        mention_count=mention_count,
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
        deterministic_rules={},
        probabilistic_rules={},
        auto_merge_threshold=0.95,
        review_threshold=0.5,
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


def _proposed_decision(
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
        source_entity_snapshot={
            "id": str(left.id),
            "entity_type": left.entity_type,
            "canonical_name": left.canonical_name,
        },
        candidate_entity_snapshot={
            "id": str(right.id),
            "entity_type": right.entity_type,
            "canonical_name": right.canonical_name,
        },
        source_kind="learned_auto",
        evidence_label="same_entity",
        evidence_value="0.9",
        status=RESOLUTION_DECISION_PROPOSED,
        protected=False,
        resolution_run_id=source_run.id,
        predicted_outcome="same_entity",
        predicted_confidence=0.9,
    )
    session.add(decision)
    session.flush()
    return decision

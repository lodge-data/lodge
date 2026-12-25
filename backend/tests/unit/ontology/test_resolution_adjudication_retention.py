"""Worker receipts distinguish accepted verdicts from retained graph merges."""

import uuid

from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution import ensure_baseline_entity_graph_revision
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.read_models.revision import canonical_entity_id_for_member
from backend.modules.ontology.resolution.decision_adjudication_batch import (
    create_queued_batch_adjudication_run,
)
from backend.tests.unit.ontology.test_resolution_decision_batch_adjudication import (
    _entity,
    _proposed_decision,
    _source_run,
)


def test_batch_adjudication_blocks_cannot_link_through_parent_component(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "Left")
    middle = _entity(db_session, project, "Middle")
    right = _entity(db_session, project, "Right")
    source_run = _source_run(db_session, project)
    left_middle = _proposed_decision(db_session, project, left, middle, source_run)
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    first_run = create_queued_batch_adjudication_run(
        db_session,
        accept_decision_ids=[left_middle.id],
        reject_decision_ids=[],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Seed component.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=first_run.id)
    db_session.refresh(first_run)
    parent_revision_id = uuid.UUID(first_run.metadata_json["adjudication"]["revision_id"])

    cannot_link = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted((str(middle.id), str(right.id)))),
        source_entity_id=middle.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(middle.id), "canonical_name": middle.canonical_name},
        candidate_entity_snapshot={"id": str(right.id), "canonical_name": right.canonical_name},
        source_kind="operator",
        evidence_label="distinct",
        evidence_value="1",
        status=RESOLUTION_DECISION_REJECTED,
        resolution_run_id=source_run.id,
        protected=True,
        predicted_outcome="distinct",
        predicted_confidence=1.0,
        resolved_outcome="distinct",
        resolution_disposition="corrected",
    )
    db_session.add(cannot_link)
    db_session.flush()
    left_right = _proposed_decision(db_session, project, left, right, source_run)
    second_run = create_queued_batch_adjudication_run(
        db_session,
        accept_decision_ids=[left_right.id],
        reject_decision_ids=[],
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Would join a protected distinct pair.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=second_run.id)
    db_session.refresh(second_run)
    overlay_id = uuid.UUID(second_run.metadata_json["adjudication"]["revision_id"])
    overlay = db_session.get(EntityGraphRevision, overlay_id)

    assert overlay is not None
    assert overlay.parent_revision_id == parent_revision_id
    assert second_run.counts == {
        "decisions_accepted": 1,
        "decisions_rejected": 0,
        "retained_decisions": 0,
        "decisions_blocked": 1,
    }
    assert second_run.metadata_json["adjudication"]["blocked_decision_ids"] == [str(left_right.id)]
    assert second_run.metadata_json["adjudication"]["retained_decision_count"] == 0
    assert canonical_entity_id_for_member(
        db_session,
        active_revision_id=overlay_id,
        entity_id=left.id,
    ) == canonical_entity_id_for_member(
        db_session,
        active_revision_id=overlay_id,
        entity_id=middle.id,
    )
    assert (
        canonical_entity_id_for_member(
            db_session,
            active_revision_id=overlay_id,
            entity_id=right.id,
        )
        == right.id
    )

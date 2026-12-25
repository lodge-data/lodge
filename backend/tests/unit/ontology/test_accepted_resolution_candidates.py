import uuid

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.accepted_candidates import (
    graph_changing_auto_merge_candidates,
    unapplied_accepted_auto_merge_candidates,
)
from backend.modules.ontology.identity_resolution.outcomes import SAME_ENTITY


def test_unapplied_accepted_candidates_require_two_active_endpoints(
    db_session: Session,
    project: Project,
) -> None:
    winner, retired = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=name,
        )
        for name in ("Acme Foods", "ACME FOODS LLC")
    ]
    db_session.add_all([winner, retired])
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=uuid.uuid4(),
        contract_version=1,
        entity_type_name="facility",
    )
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="facility",
        pair_key=":".join(sorted((str(winner.id), str(retired.id)))),
        source_entity_id=winner.id,
        candidate_entity_id=retired.id,
        winner_entity_id=winner.id,
        retired_entity_id=retired.id,
        source_kind="learned_sample",
        evidence_label=SAME_ENTITY,
        evidence_value="accepted by M3",
        status=RESOLUTION_DECISION_ACCEPTED,
        resolved_outcome=SAME_ENTITY,
        resolution_disposition="auto_applied",
    )
    db_session.add(decision)
    db_session.flush()

    candidates = unapplied_accepted_auto_merge_candidates(db_session, run=run)

    assert len(candidates) == 1
    assert candidates[0].decision_id == decision.id
    assert candidates[0].source_entity_id == winner.id
    assert candidates[0].candidate_entity_id == retired.id

    retired.archived_at = utcnow()
    db_session.add(retired)
    db_session.flush()

    assert unapplied_accepted_auto_merge_candidates(db_session, run=run) == []


def test_graph_changing_candidates_skip_active_and_batch_redundant_edges(
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=name,
        )
        for name in ("A", "B", "C", "D")
    ]
    db_session.add_all(entities)
    db_session.flush()
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
    )
    db_session.add(revision)
    db_session.flush()
    canonical = entities[0]
    # Reverse overrides can coexist in sparse revision ancestry when canonical
    # ownership changed. They still describe one connected component.
    db_session.add_all(
        [
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=entities[1].id,
                member_entity_id=entities[0].id,
                membership_status="merged",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=entities[1].id,
                membership_status="merged",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=entities[2].id,
                membership_status="merged",
            ),
        ]
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.flush()

    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=uuid.uuid4(),
        contract_version=1,
        entity_type_name="facility",
    )
    candidates = [
        _candidate(run, left=entities[0], right=entities[1]),
        _candidate(run, left=entities[1], right=entities[2]),
        _candidate(run, left=entities[0], right=entities[3]),
        _candidate(run, left=entities[2], right=entities[3]),
    ]

    changing = graph_changing_auto_merge_candidates(
        db_session,
        run=run,
        candidates=candidates,
    )

    assert changing == [candidates[2]]


def _candidate(
    run: EntityResolutionRun,
    *,
    left: Entity,
    right: Entity,
) -> EntityResolutionCandidate:
    return EntityResolutionCandidate(
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        run_id=run.id,
        contract_id=run.contract_id,
        contract_version=run.contract_version,
        entity_type_name=run.entity_type_name,
        pair_key=f"{left.id}:{right.id}",
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_kind="test",
        action=RESOLUTION_CANDIDATE_AUTO_MERGE,
        decision_id=uuid.uuid4(),
    )

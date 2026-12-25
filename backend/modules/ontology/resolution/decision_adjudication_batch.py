"""Graph-only batch adjudication for proposed resolution decisions."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.active_revision_access import active_entity_graph_revision
from backend.modules.ontology.cross_project_resolution.decision_guard import refuse_merge
from backend.modules.ontology.identity_resolution import activate_entity_graph_revision
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    lock_entity_graph_revision_project,
)
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)
from backend.modules.ontology.resolution.decision_merge import record_resolution_outcome
from backend.modules.ontology.resolution.decision_repair import (
    _compile_repair_revision,
    _create_queued_graph_repair_run,
    _source_run_for_decisions,
)
from backend.modules.ontology.resolution.decision_repair_batch import (
    _repair_decisions,
)
from backend.modules.ontology.resolution.decision_repair_results import (
    BatchAdjudicationResult,
)

MAX_BATCH_ADJUDICATION_DECISIONS = 100_000
_CHECKPOINT_INTERVAL = 1_000


def create_queued_batch_adjudication_run(
    session: Session,
    *,
    accept_decision_ids: list[uuid.UUID],
    reject_decision_ids: list[uuid.UUID],
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None,
    include_all_tenants: bool = False,
) -> EntityResolutionRun:
    """Validate explicit verdict sets and persist one durable worker run."""

    accepted_ids, rejected_ids = _normalized_verdict_ids(
        accept_decision_ids,
        reject_decision_ids,
    )
    decisions = _repair_decisions(
        session,
        decision_ids=[*accepted_ids, *rejected_ids],
        tenant_id=tenant_id,
        include_all_tenants=include_all_tenants,
    )
    _validate_proposed_decisions(decisions)
    source_run = _source_run_for_decisions(
        session,
        decisions=decisions,
        missing_message="batch adjudication requires original model runs",
        scope_message="batch adjudication original model run is outside the decision project",
    )
    return _create_queued_graph_repair_run(
        session,
        decision=decisions[0],
        source_run=source_run,
        actor_id=actor_id,
        requested={
            "job_kind": "decision_adjudication_batch",
            "accept_decision_ids": [str(decision_id) for decision_id in accepted_ids],
            "reject_decision_ids": [str(decision_id) for decision_id in rejected_ids],
            "note": note,
        },
    )


def adjudicate_proposed_decisions(
    session: Session,
    *,
    accept_decision_ids: list[uuid.UUID],
    reject_decision_ids: list[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None,
    checkpoint: Callable[[], None] | None = None,
) -> BatchAdjudicationResult:
    """Apply explicit verdicts and overlay one reversible graph revision."""

    accepted_ids, rejected_ids = _normalized_verdict_ids(
        accept_decision_ids,
        reject_decision_ids,
    )
    all_ids = [*accepted_ids, *rejected_ids]
    lock_entity_graph_revision_project(session, tenant_id=tenant_id, project_id=project_id)
    decisions = _repair_decisions(
        session,
        decision_ids=all_ids,
        tenant_id=tenant_id,
    )
    _validate_proposed_decisions(decisions)
    if any(
        decision.project_id != project_id or decision.tenant_id != tenant_id
        for decision in decisions
    ):
        raise InvalidResolutionDecisionError(
            "batch adjudication decisions must share one tenant and project"
        )
    active_revision = active_entity_graph_revision(session, project_id=project_id)
    if active_revision is None or active_revision.tenant_id != tenant_id:
        raise InvalidResolutionDecisionError("project has no active attributable graph revision")

    accepted_id_set = set(accepted_ids)
    now = utcnow()
    for index, decision in enumerate(decisions, 1):
        accepted = decision.id in accepted_id_set
        decision.status = RESOLUTION_DECISION_ACCEPTED if accepted else RESOLUTION_DECISION_REJECTED
        decision.protected = True
        decision.decided_by = actor_id
        decision.decided_at = now
        decision.decision_note = note
        decision.winner_entity_id = decision.source_entity_id if accepted else None
        decision.retired_entity_id = decision.candidate_entity_id if accepted else None
        record_resolution_outcome(
            decision,
            resolved_outcome="same_entity" if accepted else "distinct",
        )
        session.add(decision)
        if checkpoint is not None and index % _CHECKPOINT_INTERVAL == 0:
            checkpoint()
    session.flush()

    revision = _compile_repair_revision(
        session,
        decision=decisions[0],
        previous_revision=active_revision,
        source_decision_ids=accepted_ids,
        actor_id=actor_id,
        checkpoint=checkpoint,
        inherit_previous=True,
    )
    revision.label = f"Adjudicate {len(decisions)} proposed resolution decisions"
    blocked_ids = tuple(
        uuid.UUID(value)
        for value in revision.metadata_json.get("protected_cannot_link_blocked_decision_ids", [])
    )
    retained_count = len(accepted_ids) - len(set(blocked_ids) & accepted_id_set)
    revision.metadata_json = {
        **dict(revision.metadata_json or {}),
        "adjudicated_decision_count": len(decisions),
        "accepted_decision_count": len(accepted_ids),
        "rejected_decision_count": len(rejected_ids),
        "retained_decision_count": retained_count,
        "accepted_decision_ids": [str(decision_id) for decision_id in accepted_ids],
        "rejected_decision_ids": [str(decision_id) for decision_id in rejected_ids],
    }
    session.add(revision)
    activate_entity_graph_revision(
        session,
        revision_id=revision.id,
        tenant_id=tenant_id,
        actor_id=actor_id,
    )
    for index, decision in enumerate(decisions, 1):
        publish_and_persist(
            session,
            build_domain_event(
                tenant_id=tenant_id,
                actor_id=actor_id,
                verb="entity.resolution.decision.adjudicated",
                asset_kind="entity_resolution_decision",
                asset_id=decision.id,
                project_id=project_id,
                payload={
                    "decision_id": str(decision.id),
                    "resolved_outcome": decision.resolved_outcome,
                    "previous_revision_id": str(active_revision.id),
                    "adjudication_revision_id": str(revision.id),
                    "batch_size": len(decisions),
                },
            ),
        )
        if checkpoint is not None and index % _CHECKPOINT_INTERVAL == 0:
            checkpoint()
    session.flush()
    return BatchAdjudicationResult(
        revision_id=revision.id,
        revision_number=revision.revision_number,
        accepted_decision_count=len(accepted_ids),
        rejected_decision_count=len(rejected_ids),
        retained_decision_count=retained_count,
        blocked_decision_ids=blocked_ids,
    )


def _normalized_verdict_ids(
    accept_decision_ids: list[uuid.UUID],
    reject_decision_ids: list[uuid.UUID],
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    accepted_ids = list(dict.fromkeys(accept_decision_ids))
    rejected_ids = list(dict.fromkeys(reject_decision_ids))
    if not accepted_ids and not rejected_ids:
        raise InvalidResolutionDecisionError("batch adjudication requires at least one decision")
    if len(accepted_ids) + len(rejected_ids) > MAX_BATCH_ADJUDICATION_DECISIONS:
        raise InvalidResolutionDecisionError(
            f"batch adjudication supports at most {MAX_BATCH_ADJUDICATION_DECISIONS} decisions"
        )
    overlap = set(accepted_ids) & set(rejected_ids)
    if overlap:
        raise InvalidResolutionDecisionError(
            "batch adjudication accept and reject decision sets overlap"
        )
    return accepted_ids, rejected_ids


def _validate_proposed_decisions(decisions: list[EntityResolutionDecision]) -> None:
    for decision in decisions:
        refuse_merge(decision)
        if decision.status != RESOLUTION_DECISION_PROPOSED:
            raise InvalidResolutionDecisionError("only proposed decisions can be batch adjudicated")
        if decision.source_entity_id is None or decision.candidate_entity_id is None:
            raise InvalidResolutionDecisionError(
                "batch adjudication requires both original entity endpoints"
            )


__all__ = [
    "MAX_BATCH_ADJUDICATION_DECISIONS",
    "adjudicate_proposed_decisions",
    "create_queued_batch_adjudication_run",
]

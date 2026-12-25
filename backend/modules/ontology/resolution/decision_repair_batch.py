"""Batch repair for non-destructive entity-resolution decisions."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.active_revision_access import active_entity_graph_revision
from backend.modules.ontology.identity_resolution import activate_entity_graph_revision
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    lock_entity_graph_revision_project,
)
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
    ResolutionDecisionNotFoundError,
)
from backend.modules.ontology.resolution.decision_merge import record_resolution_outcome
from backend.modules.ontology.resolution.decision_repair import (
    _accepted_project_decision_ids,
    _compile_repair_revision,
    _create_queued_graph_repair_run,
    _source_run_for_decisions,
    _validate_repairable_decisions,
    _validate_restorable_decisions,
    shown_decision_ids,
    unheld_decision_count,
)
from backend.modules.ontology.resolution.decision_repair_results import (
    BatchRepairResult,
    BatchRestoreResult,
    DecisionSetMutation,
)
from backend.modules.ontology.resolution.decision_repair_specialization import (
    apply_specialization_corrections,
    validate_repair_outcome,
    validate_restore_outcome,
)


def create_queued_batch_repair_run(
    session: Session,
    *,
    decision_ids: list[uuid.UUID],
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None,
    resolved_outcomes: Mapping[uuid.UUID, str] | None = None,
    include_all_tenants: bool = False,
) -> EntityResolutionRun:
    """Validate a batch and persist one durable repair run."""

    ids = list(dict.fromkeys(decision_ids))
    if not ids:
        raise InvalidResolutionDecisionError("batch repair requires at least one decision")
    decisions = _repair_decisions(
        session,
        decision_ids=ids,
        tenant_id=tenant_id,
        include_all_tenants=include_all_tenants,
    )
    outcomes = dict(resolved_outcomes or {})
    if set(outcomes) - set(ids):
        raise InvalidResolutionDecisionError("repair outcomes contain an unknown decision")
    _validate_repairable_decisions(session, decisions=decisions)
    for decision in decisions:
        validate_repair_outcome(outcomes.get(decision.id, "distinct"))
    source_run = _source_run_for_decisions(
        session,
        decisions=decisions,
        missing_message="batch repair requires original model runs",
        scope_message="batch repair original model run is outside the decision project",
    )
    return _create_queued_graph_repair_run(
        session,
        decision=decisions[0],
        source_run=source_run,
        actor_id=actor_id,
        requested={
            "job_kind": "decision_repair_batch",
            "decision_ids": [str(decision_id) for decision_id in ids],
            "note": note,
            "resolved_outcomes": {
                str(decision_id): outcome for decision_id, outcome in outcomes.items()
            },
        },
    )


def create_queued_batch_restore_run(
    session: Session,
    *,
    decision_ids: list[uuid.UUID],
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None,
    resolved_outcomes: Mapping[uuid.UUID, str] | None = None,
    include_all_tenants: bool = False,
) -> EntityResolutionRun:
    """Validate rejected decisions and persist one durable restore run."""

    ids = list(dict.fromkeys(decision_ids))
    if not ids:
        raise InvalidResolutionDecisionError("batch restore requires at least one decision")
    decisions = _repair_decisions(
        session,
        decision_ids=ids,
        tenant_id=tenant_id,
        include_all_tenants=include_all_tenants,
    )
    outcomes = dict(resolved_outcomes or {})
    if set(outcomes) - set(ids):
        raise InvalidResolutionDecisionError("restore outcomes contain an unknown decision")
    _validate_restorable_decisions(session, decisions=decisions)
    for decision in decisions:
        validate_restore_outcome(outcomes.get(decision.id, "same_entity"))
    source_run = _source_run_for_decisions(
        session,
        decisions=decisions,
        missing_message="batch restore requires original model runs",
        scope_message="batch restore original model run is outside the decision project",
    )
    return _create_queued_graph_repair_run(
        session,
        decision=decisions[0],
        source_run=source_run,
        actor_id=actor_id,
        requested={
            "job_kind": "decision_restore_batch",
            "decision_ids": [str(decision_id) for decision_id in ids],
            "note": note,
            "resolved_outcomes": {
                str(decision_id): outcome for decision_id, outcome in outcomes.items()
            },
        },
    )


def repair_accepted_decisions(
    session: Session,
    *,
    decision_ids: list[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None,
    resolved_outcomes: dict[uuid.UUID, str] | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> BatchRepairResult:
    """Reject many incorrect edges and rebuild the active graph once."""

    repaired = _repair_decision_set(
        session,
        decision_ids=decision_ids,
        project_id=project_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        note=note,
        resolved_outcomes=resolved_outcomes,
        checkpoint=checkpoint,
        batch_metadata=True,
    )
    return BatchRepairResult(
        revision_id=repaired.revision.id,
        revision_number=repaired.revision.revision_number,
        repaired_decision_count=len(repaired.decisions),
        retained_decision_count=repaired.retained_decision_count,
    )


def _repair_decision_set(
    session: Session,
    *,
    decision_ids: list[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None,
    resolved_outcomes: Mapping[uuid.UUID, str] | None = None,
    checkpoint: Callable[[], None] | None = None,
    include_all_tenants: bool = False,
    batch_metadata: bool,
) -> DecisionSetMutation:
    ids = list(dict.fromkeys(decision_ids))
    lock_entity_graph_revision_project(session, tenant_id=tenant_id, project_id=project_id)
    decisions = _repair_decisions(
        session,
        decision_ids=ids,
        tenant_id=tenant_id,
        include_all_tenants=include_all_tenants,
        single_request=not batch_metadata,
    )
    if any(decision.project_id != project_id for decision in decisions):
        message = (
            "batch repair decision is outside the run project"
            if batch_metadata
            else "repair decision is outside the run project"
        )
        raise InvalidResolutionDecisionError(message)
    effective_tenant_id = (
        decisions[0].tenant_id if include_all_tenants and tenant_id is None else tenant_id
    )
    if any(decision.tenant_id != effective_tenant_id for decision in decisions):
        raise InvalidResolutionDecisionError("batch repair decisions must share one project")
    outcomes = dict(resolved_outcomes or {})
    if set(outcomes) - set(ids):
        raise InvalidResolutionDecisionError("repair outcomes contain an unknown decision")
    _validate_repairable_decisions(session, decisions=decisions)
    for decision in decisions:
        validate_repair_outcome(outcomes.get(decision.id, "distinct"))
    active_revision = active_entity_graph_revision(session, project_id=project_id)
    if active_revision is None or active_revision.tenant_id != effective_tenant_id:
        raise InvalidResolutionDecisionError("project has no active attributable graph revision")

    now = utcnow()
    for decision in decisions:
        decision.status = RESOLUTION_DECISION_REJECTED
        decision.protected = True
        decision.decided_by = actor_id
        decision.decided_at = now
        decision.decision_note = note
        record_resolution_outcome(
            decision,
            resolved_outcome=outcomes.get(decision.id, "distinct"),
        )
        session.add(decision)
    session.flush()

    retained_ids = _accepted_project_decision_ids(
        session,
        project_id=project_id,
        tenant_id=effective_tenant_id,
        revision_id=active_revision.id,
    )
    # Every retained decision is a merge the active graph already holds.
    revision = _compile_repair_revision(
        session,
        decision=decisions[0],
        previous_revision=active_revision,
        source_decision_ids=sorted(retained_ids, key=str),
        newly_applied_decision_ids=(),
        actor_id=actor_id,
        checkpoint=checkpoint,
    )
    if batch_metadata:
        revision.label = f"Repair {len(decisions)} resolution decisions"
        revision.metadata_json = {
            **dict(revision.metadata_json or {}),
            "corrected_decision_count": len(decisions),
            "corrected_decision_ids": [str(decision.id) for decision in decisions],
        }
        session.add(revision)
    activate_entity_graph_revision(
        session,
        revision_id=revision.id,
        tenant_id=effective_tenant_id,
        actor_id=actor_id,
    )
    # Undoing a merge needs no separate alias rebuild: activation derives the
    # keeper's properties and aliases from the members still merged in, so the
    # ejected entity's names leave with it.
    apply_specialization_corrections(
        session,
        decisions=decisions,
        resolved_outcomes=outcomes,
        tenant_id=effective_tenant_id,
        project_id=project_id,
        actor_id=actor_id,
        note=note,
        batch_id=f"decision-repair:{revision.id}",
    )
    for decision in decisions:
        publish_and_persist(
            session,
            build_domain_event(
                tenant_id=effective_tenant_id,
                actor_id=actor_id,
                verb="entity.resolution.decision.repaired",
                asset_kind="entity_resolution_decision",
                asset_id=decision.id,
                project_id=project_id,
                payload={
                    "decision_id": str(decision.id),
                    "previous_revision_id": str(active_revision.id),
                    "repair_revision_id": str(revision.id),
                    **(
                        {"batch_size": len(decisions)}
                        if batch_metadata
                        else {
                            "retained_decision_count": len(retained_ids),
                            "resolved_outcome": outcomes.get(decision.id, "distinct"),
                        }
                    ),
                },
            ),
        )
    session.flush()
    return DecisionSetMutation(
        decisions=decisions,
        revision=revision,
        retained_decision_count=len(retained_ids),
    )


def restore_repaired_decisions(
    session: Session,
    *,
    decision_ids: list[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None,
    resolved_outcomes: dict[uuid.UUID, str] | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> BatchRestoreResult:
    """Correct rejected pairs and rebuild the graph once."""

    restored = _restore_decision_set(
        session,
        decision_ids=decision_ids,
        project_id=project_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        note=note,
        resolved_outcomes=resolved_outcomes,
        checkpoint=checkpoint,
        batch_metadata=True,
    )
    return BatchRestoreResult(
        revision_id=restored.revision.id,
        revision_number=restored.revision.revision_number,
        restored_decision_count=len(restored.decisions),
        retained_decision_count=restored.retained_decision_count,
    )


def _restore_decision_set(
    session: Session,
    *,
    decision_ids: list[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None,
    resolved_outcomes: Mapping[uuid.UUID, str] | None = None,
    checkpoint: Callable[[], None] | None = None,
    batch_metadata: bool,
) -> DecisionSetMutation:
    ids = list(dict.fromkeys(decision_ids))
    lock_entity_graph_revision_project(session, tenant_id=tenant_id, project_id=project_id)
    decisions = _repair_decisions(
        session,
        decision_ids=ids,
        tenant_id=tenant_id,
        single_request=not batch_metadata,
    )
    if any(decision.project_id != project_id for decision in decisions):
        message = (
            "batch restore decision is outside the run project"
            if batch_metadata
            else "restore decision is outside the run project"
        )
        raise InvalidResolutionDecisionError(message)
    outcomes = dict(resolved_outcomes or {})
    if set(outcomes) - set(ids):
        raise InvalidResolutionDecisionError("restore outcomes contain an unknown decision")
    _validate_restorable_decisions(session, decisions=decisions)
    for decision in decisions:
        validate_restore_outcome(outcomes.get(decision.id, "same_entity"))
    active_revision = active_entity_graph_revision(session, project_id=project_id)
    if active_revision is None or active_revision.tenant_id != tenant_id:
        raise InvalidResolutionDecisionError("project has no active attributable graph revision")

    now = utcnow()
    for decision in decisions:
        outcome = outcomes.get(decision.id, "same_entity")
        decision.status = (
            RESOLUTION_DECISION_ACCEPTED
            if outcome == "same_entity"
            else RESOLUTION_DECISION_REJECTED
        )
        decision.protected = True
        decision.decided_by = actor_id
        decision.decided_at = now
        decision.decision_note = note
        record_resolution_outcome(decision, resolved_outcome=outcome)
        session.add(decision)
    session.flush()

    # A restore only adds pairs. It builds on the active graph, so every merge
    # that graph holds stays as it is and only the restored pairs are checked
    # against cannot-links. Restating the whole graph instead re-ran every
    # held merge through today's cannot-links and dropped the ones they now
    # forbid, archiving entities that edges still name.
    restored_ids = sorted(
        (decision.id for decision in decisions if decision.status == RESOLUTION_DECISION_ACCEPTED),
        key=str,
    )
    revision = _compile_repair_revision(
        session,
        decision=decisions[0],
        previous_revision=active_revision,
        source_decision_ids=restored_ids,
        newly_applied_decision_ids=restored_ids,
        actor_id=actor_id,
        checkpoint=checkpoint,
        inherit_previous=True,
        on_blocked=_refuse_blocked_restore,
    )
    unheld = unheld_decision_count(session, revision_id=revision.id, decision_ids=restored_ids)
    if unheld:
        raise InvalidResolutionDecisionError(
            f"the restored graph does not hold {unheld} of the restored pairs; nothing was changed"
        )
    if batch_metadata:
        revision.label = f"Restore {len(decisions)} resolution decisions"
        revision.metadata_json = {
            **dict(revision.metadata_json or {}),
            "restored_decision_count": len(decisions),
            "restored_decision_ids": [str(decision.id) for decision in decisions],
        }
        session.add(revision)
    activate_entity_graph_revision(
        session,
        revision_id=revision.id,
        tenant_id=tenant_id,
        actor_id=actor_id,
    )
    # Undoing a merge needs no separate alias rebuild: activation derives the
    # keeper's properties and aliases from the members still merged in, so the
    # ejected entity's names leave with it.
    apply_specialization_corrections(
        session,
        decisions=decisions,
        resolved_outcomes=outcomes,
        tenant_id=tenant_id,
        project_id=project_id,
        actor_id=actor_id,
        note=note,
        batch_id=f"decision-restore:{revision.id}",
    )
    for decision in decisions:
        publish_and_persist(
            session,
            build_domain_event(
                tenant_id=tenant_id,
                actor_id=actor_id,
                verb="entity.resolution.decision.repair_restored",
                asset_kind="entity_resolution_decision",
                asset_id=decision.id,
                project_id=project_id,
                payload={
                    "decision_id": str(decision.id),
                    "previous_revision_id": str(active_revision.id),
                    "restore_revision_id": str(revision.id),
                    **({"batch_size": len(decisions)} if batch_metadata else {}),
                },
            ),
        )
    session.flush()
    return DecisionSetMutation(
        decisions=decisions,
        revision=revision,
        retained_decision_count=len(restored_ids),
    )


def _refuse_blocked_restore(blocked: list[uuid.UUID]) -> None:
    raise InvalidResolutionDecisionError(
        f"{len(blocked)} restored pairs are ruled distinct by a protected decision "
        f"(decisions {shown_decision_ids(blocked)}); settle that decision first. "
        "Nothing was changed."
    )


def _repair_decisions(
    session: Session,
    *,
    decision_ids: list[uuid.UUID],
    tenant_id: uuid.UUID | None,
    include_all_tenants: bool = False,
    single_request: bool = False,
) -> list[EntityResolutionDecision]:
    stmt = select(EntityResolutionDecision).where(
        col(EntityResolutionDecision.id).in_(decision_ids)
    )
    if not include_all_tenants:
        if tenant_id is None:
            stmt = stmt.where(col(EntityResolutionDecision.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(EntityResolutionDecision.tenant_id) == tenant_id)
    decisions = list(session.exec(stmt).all())
    if len(decisions) != len(decision_ids):
        if single_request:
            raise ResolutionDecisionNotFoundError("resolution decision not found")
        raise InvalidResolutionDecisionError("one or more batch repair decisions were not found")
    decisions_by_id = {decision.id: decision for decision in decisions}
    return [decisions_by_id[decision_id] for decision_id in decision_ids]


__all__ = [
    "BatchRepairResult",
    "BatchRestoreResult",
    "create_queued_batch_repair_run",
    "create_queued_batch_restore_run",
    "repair_accepted_decisions",
    "restore_repaired_decisions",
]

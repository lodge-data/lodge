"""Accepting and rejecting reviewed entity-resolution decisions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlmodel import Session, col, select

import backend.modules.ontology.resolution.helpers as helpers
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityMergeHistory,
    EntityResolutionDecision,
    is_human_decision,
)
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.cross_project_resolution.decision_guard import refuse_merge
from backend.modules.ontology.identity_resolution.model_result_origin import (
    MODEL_RESULT_ORIGIN,
    read_model_origin,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.resolution.cannot_link_guard import (
    CannotLinkOverride,
    merge_conflicts,
    require_overridden,
)
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)
from backend.modules.ontology.resolution.decision_queries import get_decision
from backend.modules.project_branches.scope_refusals import cross_scope_write_detail

SAME_ENTITY_OUTCOME = "same_entity"
DISTINCT_OUTCOME = "distinct"
# Recorded in ``EntityMergeHistory.relationship_rebase_summary``. A revision
# merge leaves the retired entity in place, archived behind a membership, so it
# can be split again. Histories without it are legacy physical merges, whose
# retired row was deleted.
MERGE_MODE_KEY = "merge_mode"
MERGE_MODE_REVISION = "revision"


@dataclass(frozen=True)
class AcceptedResolutionDecision:
    """Result of accepting one duplicate-pair decision."""

    decision: EntityResolutionDecision
    keeper: Entity
    retired_entity_id: uuid.UUID
    merge_history: EntityMergeHistory


def _refuse_cross_scope_review(decision: EntityResolutionDecision, *, action: str) -> None:
    """Decisions are exact-scope: a branch reviews only the decisions it produced."""

    detail = cross_scope_write_detail(decision, noun="resolution decision", action=action)
    if detail is not None:
        raise InvalidResolutionDecisionError(detail)


def _refuse_pair_held_by_person(session: Session, decision: EntityResolutionDecision) -> None:
    """A twin of this pair in another keyspace may hold a person's decision.

    Accepting the twin would contradict it; the manual merge path, which can
    carry an explicit override, is the only way across a human cannot-link.
    """

    held = session.exec(
        select(EntityResolutionDecision)
        .where(col(EntityResolutionDecision.project_id) == decision.project_id)
        .where(col(EntityResolutionDecision.tenant_id).is_not_distinct_from(decision.tenant_id))
        .where(col(EntityResolutionDecision.pair_key) == decision.pair_key)
        .where(col(EntityResolutionDecision.id) != decision.id)
    ).all()
    for other in held:
        if is_human_decision(other):
            raise InvalidResolutionDecisionError(
                f"this entity pair is already {other.status} by human decision {other.id}"
            )


def reject_decision(
    session: Session,
    *,
    decision_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None = None,
    include_all_tenants: bool = False,
    resolved_outcome: str = DISTINCT_OUTCOME,
    decided_via: str | None = None,
) -> EntityResolutionDecision:
    """Record a person's cannot-link. It is protected: no run, rebuild, branch
    merge or agent changes it, only another person's explicit decision."""

    return _record_rejection(
        session,
        decision_id=decision_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        note=note,
        include_all_tenants=include_all_tenants,
        resolved_outcome=resolved_outcome,
        decided_via=decided_via,
        protected=True,
    )


def finalize_insufficient_context(
    session: Session,
    *,
    decision_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None = None,
) -> EntityResolutionDecision:
    """Close a pair the adjudicator could not decide, without a cannot-link.

    The evidence was too sparse to say the two are different, so the row stays
    unprotected: it is not a person's decision, and a later run with more
    evidence may propose the pair again.
    """

    return _record_rejection(
        session,
        decision_id=decision_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        note=note,
        include_all_tenants=False,
        resolved_outcome=DISTINCT_OUTCOME,
        decided_via=None,
        protected=False,
    )


def _record_rejection(
    session: Session,
    *,
    decision_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None,
    include_all_tenants: bool,
    resolved_outcome: str,
    decided_via: str | None,
    protected: bool,
) -> EntityResolutionDecision:
    decision = get_decision(
        session,
        decision_id=decision_id,
        tenant_id=tenant_id,
        include_all_tenants=include_all_tenants,
    )
    effective_tenant_id = (
        decision.tenant_id if include_all_tenants and tenant_id is None else tenant_id
    )
    _refuse_cross_scope_review(decision, action="reject it")
    if decision.status == RESOLUTION_DECISION_ACCEPTED:
        raise InvalidResolutionDecisionError("accepted resolution decisions cannot be rejected")
    decision.status = RESOLUTION_DECISION_REJECTED
    decision.protected = protected
    decision.decided_by = actor_id
    decision.decided_via = decided_via
    decision.decided_at = utcnow()
    decision.decision_note = note
    record_resolution_outcome(decision, resolved_outcome=resolved_outcome)
    session.add(decision)
    session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=effective_tenant_id,
            actor_id=actor_id,
            verb="entity.resolution.decision.rejected",
            asset_kind="entity_resolution_decision",
            asset_id=decision.id,
            project_id=decision.project_id,
            payload={
                "decision_id": str(decision.id),
                "pair_key": decision.pair_key,
                "protected": protected,
            },
        ),
    )
    return decision


def accept_decision(
    session: Session,
    *,
    decision_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    keeper_entity_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    note: str | None = None,
    canonical_name: str | None = None,
    include_all_tenants: bool = False,
    decided_via: str | None = None,
    override: CannotLinkOverride | None = None,
) -> AcceptedResolutionDecision:
    """Accept a duplicate decision with ``keeper_entity_id`` as the survivor.

    Accepting records the decision only. The merge itself is applied when the
    caller compiles and activates the decision into an entity graph revision
    (``apply_accepted_decisions``): the retired entity stays as an archived
    member of the keeper, so every fact attached to it is kept and the merge
    can be split again.

    A human cannot-link between the two entities' components (each endpoint
    with everything already merged into it) refuses the accept with
    :class:`ProtectedCannotLinkError`, unless ``override`` is a person's
    explicit decision naming it; the manual merge path builds and audits one.

    ``canonical_name`` optionally overrides the surviving entity's display
    name -- e.g. merging season-scoped variants ('Lakeside Lutheran
    Football (2016)' + '(2018)') onto the timeless program name. The
    replaced name is preserved in the alias set, so no surface form is
    lost.
    """

    decision = get_decision(
        session,
        decision_id=decision_id,
        tenant_id=tenant_id,
        include_all_tenants=include_all_tenants,
    )
    effective_tenant_id = (
        decision.tenant_id if include_all_tenants and tenant_id is None else tenant_id
    )
    _refuse_cross_scope_review(decision, action="accept it")
    refuse_merge(decision)
    if decision.status != RESOLUTION_DECISION_PROPOSED:
        raise InvalidResolutionDecisionError("only proposed resolution decisions can be accepted")
    if decision.source_entity_id is None or decision.candidate_entity_id is None:
        raise InvalidResolutionDecisionError("resolution decision no longer has two live endpoints")
    _refuse_pair_held_by_person(session, decision)
    endpoint_ids = {decision.source_entity_id, decision.candidate_entity_id}
    if keeper_entity_id not in endpoint_ids:
        raise InvalidResolutionDecisionError("keeper_entity_id must be one decision endpoint")

    keeper = session.get(Entity, keeper_entity_id)
    retired_id = next(entity_id for entity_id in endpoint_ids if entity_id != keeper_entity_id)
    retired = session.get(Entity, retired_id)
    if keeper is None or retired is None:
        raise InvalidResolutionDecisionError("resolution decision endpoint was already retired")
    _validate_merge_endpoints(
        decision,
        keeper=keeper,
        retired=retired,
        tenant_id=effective_tenant_id,
    )
    require_overridden(
        merge_conflicts(
            session,
            project_id=decision.project_id,
            tenant_id=decision.tenant_id,
            entity_type_name=keeper.entity_type,
            entity_ids={keeper.id, retired.id},
        ),
        override,
    )

    keeper_before = helpers.entity_snapshot(keeper)
    retired_before = helpers.entity_snapshot(retired)
    relationship_summary = helpers.relationship_rebase_summary(
        session,
        retired_id=retired.id,
    )
    profile_summary = helpers.profile_rebase_summary(session, retired_id=retired.id)
    helpers.supersede_open_decisions_for_retired_entity(
        session,
        retired_entity_id=retired.id,
        accepted_decision_id=decision.id,
        actor_id=actor_id,
    )

    chosen = (canonical_name or "").strip()[:512]
    renamed = bool(chosen) and chosen != keeper.canonical_name
    # Inside a branch the survivor is always a branch working copy: the fold of
    # its duplicates' edits and any rename land there, never on Main's row. The
    # copy's id is the keeper the decision and the caller must name.
    if renamed or current_project_branch_id() is not None:
        keeper = ensure_branch_entity(session, keeper)
    if renamed:
        aliases = [a for a in (keeper.aliases or []) if a != chosen]
        if keeper.canonical_name and keeper.canonical_name not in aliases:
            aliases.append(keeper.canonical_name)
        keeper.aliases = aliases
        keeper.canonical_name = chosen
        session.add(keeper)
        session.flush()
        session.refresh(keeper)

    origin = read_model_origin(decision.prediction_metadata)
    history = EntityMergeHistory(
        tenant_id=effective_tenant_id,
        project_id=decision.project_id,
        decision_id=decision.id,
        entity_type_name=decision.entity_type_name,
        keeper_entity_id=keeper.id,
        retired_entity_id=retired_id,
        keeper_entity_snapshot_before=keeper_before,
        retired_entity_snapshot_before=retired_before,
        keeper_entity_snapshot_after=helpers.entity_snapshot(keeper),
        relationship_rebase_summary={
            MERGE_MODE_KEY: MERGE_MODE_REVISION,
            **relationship_summary,
            **({MODEL_RESULT_ORIGIN: origin} if origin is not None else {}),
        },
        profile_rebase_summary=profile_summary,
        merged_by=actor_id,
        merged_at=utcnow(),
    )
    session.add(history)

    decision.status = RESOLUTION_DECISION_ACCEPTED
    decision.protected = True
    decision.winner_entity_id = keeper.id
    decision.retired_entity_id = retired_id
    decision.decided_by = actor_id
    decision.decided_via = decided_via
    decision.decided_at = utcnow()
    decision.decision_note = note
    record_resolution_outcome(decision, resolved_outcome=SAME_ENTITY_OUTCOME)
    session.add(decision)
    session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=effective_tenant_id,
            actor_id=actor_id,
            verb="entity.resolution.decision.accepted",
            asset_kind="entity_resolution_decision",
            asset_id=decision.id,
            project_id=decision.project_id,
            payload={
                "decision_id": str(decision.id),
                "pair_key": decision.pair_key,
                "winner_entity_id": str(keeper.id),
                "retired_entity_id": str(retired_id),
            },
        ),
    )
    # The decision's own event is keyed to the decision. The kept record's
    # activity shows the merge too, with who confirmed it.
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=effective_tenant_id,
            actor_id=actor_id,
            verb="entity.merged",
            asset_kind="entity",
            asset_id=keeper.id,
            project_id=decision.project_id,
            payload={
                "decision_id": str(decision.id),
                "retired_entity_id": str(retired_id),
                "retired_name": retired_before.get("canonical_name"),
            },
        ),
    )
    return AcceptedResolutionDecision(
        decision=decision,
        keeper=keeper,
        retired_entity_id=retired_id,
        merge_history=history,
    )


def record_resolution_outcome(
    decision: EntityResolutionDecision,
    *,
    resolved_outcome: str,
) -> None:
    """Persist whether the terminal action confirmed or corrected the scorer."""

    decision.resolved_outcome = resolved_outcome
    if decision.predicted_outcome is None:
        decision.resolution_disposition = "manual"
    elif decision.predicted_outcome == resolved_outcome:
        decision.resolution_disposition = "confirmed"
    else:
        decision.resolution_disposition = "corrected"


def _expected_endpoint_type(decision: EntityResolutionDecision, entity: Entity) -> str:
    """What type this endpoint had when the pair was proposed.

    Same-type decisions expect ``entity_type_name`` on both ends. A
    cross-type decision (deliberate lane for extraction type splits)
    expects each endpoint to still match its point-in-time snapshot —
    the drift check's real intent — rather than one shared type.
    """

    for snapshot, endpoint_id in (
        (decision.source_entity_snapshot, decision.source_entity_id),
        (decision.candidate_entity_snapshot, decision.candidate_entity_id),
    ):
        if endpoint_id == entity.id and snapshot:
            snapshot_type = str(snapshot.get("entity_type") or "")
            if snapshot_type:
                return snapshot_type
    return decision.entity_type_name


def _validate_merge_endpoints(
    decision: EntityResolutionDecision,
    *,
    keeper: Entity,
    retired: Entity,
    tenant_id: uuid.UUID | None,
) -> None:
    for entity in (keeper, retired):
        if entity.tenant_id != tenant_id:
            raise InvalidResolutionDecisionError("resolution endpoint belongs to another tenant")
        if entity.project_id != decision.project_id:
            raise InvalidResolutionDecisionError("resolution endpoint belongs to another project")
        if entity.entity_type != _expected_endpoint_type(decision, entity):
            raise InvalidResolutionDecisionError("resolution endpoint entity type changed")
        if entity.archived_at is not None:
            raise InvalidResolutionDecisionError("archived entities cannot be merged")


__all__ = [
    "MERGE_MODE_KEY",
    "MERGE_MODE_REVISION",
    "AcceptedResolutionDecision",
    "reject_decision",
    "finalize_insufficient_context",
    "accept_decision",
    "record_resolution_outcome",
]

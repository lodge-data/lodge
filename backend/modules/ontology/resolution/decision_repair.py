"""Repair non-destructive accepted resolution decisions through graph revisions."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, column, func, table, text
from sqlalchemy.sql.expression import TableClause
from sqlmodel import Session, col, select
from sqlmodel.sql.expression import SelectOfScalar

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityGraphRevision,
    EntityResolutionRun,
)
from backend.modules.ontology.cross_project_resolution.decision_guard import refuse_merge
from backend.modules.ontology.identity_resolution.revisions.revision_decision_parent_edges import (
    mask_retracted_parent_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decisions import (
    _apply_accepted_decision_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    _next_revision_number,
    _revision_manifest,
)
from backend.modules.ontology.identity_resolution.revisions.revision_lifecycle import (
    EVIDENCE_DECISION_IDS_METADATA_KEY,
)
from backend.modules.ontology.identity_resolution.revisions.revision_memberships import (
    _entity_graph_revision_signature,
    current_effective_revision_membership_count,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.revisions.survivor_elections import (
    ELECTION_SOURCE_METADATA_KEY,
)
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)
from backend.modules.ontology.resolution.decision_merge import (
    MERGE_MODE_KEY,
    MERGE_MODE_REVISION,
)
from backend.modules.ontology.resolution.decision_queries import get_decision
from backend.modules.ontology.resolution.decision_repair_replay import (
    ReplayScope,
    branch_visible_decisions,
    replayable_decision_ids,
)
from backend.modules.ontology.resolution.decision_repair_specialization import (
    validate_repair_outcome,
)
from backend.modules.ontology.resolution.helpers import tenant_filter


@dataclass(frozen=True)
class RepairedResolutionDecision:
    decision: EntityResolutionDecision
    revision: EntityGraphRevision
    retained_decision_count: int


def create_queued_repair_run(
    session: Session,
    *,
    decision_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None = None,
    resolved_outcome: str = "distinct",
    include_all_tenants: bool = False,
) -> EntityResolutionRun:
    """Validate a repair request and persist an idempotent queued worker run."""

    decision = get_decision(
        session,
        decision_id=decision_id,
        tenant_id=tenant_id,
        include_all_tenants=include_all_tenants,
    )
    _validate_repairable_decision(session, decision=decision)
    validate_repair_outcome(resolved_outcome)
    active_runs = session.exec(
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.project_id) == decision.project_id)
        .where(
            col(EntityResolutionRun.status).in_(
                (
                    RESOLUTION_RUN_QUEUED,
                    RESOLUTION_RUN_RUNNING,
                    RESOLUTION_RUN_CANCELLING,
                )
            )
        )
        .order_by(col(EntityResolutionRun.created_at).desc())
    ).all()
    for run in active_runs:
        requested = dict((run.metadata_json or {}).get("requested") or {})
        if requested.get("job_kind") == "decision_repair" and str(
            requested.get("decision_id")
        ) == str(decision.id):
            return run

    source_run = _source_run_for_decisions(
        session,
        decisions=[decision],
        missing_message="repair requires the original model resolution run",
        scope_message="original resolution run is outside the decision project",
    )
    return _create_queued_graph_repair_run(
        session,
        decision=decision,
        source_run=source_run,
        actor_id=actor_id,
        requested={
            "job_kind": "decision_repair",
            "decision_id": str(decision.id),
            "note": note,
            "resolved_outcome": resolved_outcome,
        },
    )


def create_queued_restore_run(
    session: Session,
    *,
    decision_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None = None,
    include_all_tenants: bool = False,
) -> EntityResolutionRun:
    """Persist a worker run that restores one rejected pair as same-entity."""

    decision = get_decision(
        session,
        decision_id=decision_id,
        tenant_id=tenant_id,
        include_all_tenants=include_all_tenants,
    )
    _validate_restorable_decision(session, decision=decision)
    source_run = _source_run_for_decisions(
        session,
        decisions=[decision],
        missing_message="restore requires the original model resolution run",
        scope_message="restore requires the original model resolution run",
    )
    return _create_queued_graph_repair_run(
        session,
        decision=decision,
        source_run=source_run,
        actor_id=actor_id,
        requested={
            "job_kind": "decision_restore",
            "decision_id": str(decision.id),
            "note": note,
        },
    )


def repair_accepted_decision(
    session: Session,
    *,
    decision_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None = None,
    resolved_outcome: str = "distinct",
    include_all_tenants: bool = False,
) -> RepairedResolutionDecision:
    """Reject one accepted revision edge and atomically rebuild the active graph."""

    from backend.modules.ontology.resolution.decision_repair_batch import (
        _repair_decision_set,
    )

    repaired = _repair_decision_set(
        session,
        decision_ids=[decision_id],
        project_id=project_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        note=note,
        resolved_outcomes={decision_id: resolved_outcome},
        include_all_tenants=include_all_tenants,
        batch_metadata=False,
    )
    return RepairedResolutionDecision(
        decision=repaired.decisions[0],
        revision=repaired.revision,
        retained_decision_count=repaired.retained_decision_count,
    )


def restore_repaired_decision(
    session: Session,
    *,
    decision_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    note: str | None = None,
) -> RepairedResolutionDecision:
    """Restore one rejected pair as same-entity and rebuild the active graph."""

    from backend.modules.ontology.resolution.decision_repair_batch import (
        _restore_decision_set,
    )

    restored = _restore_decision_set(
        session,
        decision_ids=[decision_id],
        project_id=project_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        note=note,
        batch_metadata=False,
    )
    return RepairedResolutionDecision(
        decision=restored.decisions[0],
        revision=restored.revision,
        retained_decision_count=restored.retained_decision_count,
    )


def _physical_merge_decision_ids(
    session: Session,
    *,
    decision_ids: list[uuid.UUID],
) -> set[uuid.UUID]:
    if not decision_ids:
        return set()
    return {
        physical_decision_id
        for physical_decision_id in session.exec(
            select(EntityMergeHistory.decision_id)
            .where(col(EntityMergeHistory.decision_id).in_(decision_ids))
            .where(col(EntityMergeHistory.decision_id).is_not(None))
            # A revision merge kept the retired entity, so it can be split.
            .where(
                EntityMergeHistory.relationship_rebase_summary[
                    MERGE_MODE_KEY
                ].astext.is_distinct_from(MERGE_MODE_REVISION)
            )
        ).all()
        if physical_decision_id is not None
    }


def _validate_repairable_decision(
    session: Session,
    *,
    decision: EntityResolutionDecision,
) -> None:
    _validate_repairable_decisions(session, decisions=[decision])


def _validate_repairable_decisions(
    session: Session,
    *,
    decisions: list[EntityResolutionDecision],
) -> None:
    physical_merge_ids = _physical_merge_decision_ids(
        session,
        decision_ids=[decision.id for decision in decisions],
    )
    for decision in decisions:
        _validate_repairable_decision_without_io(
            decision=decision,
            has_physical_merge=decision.id in physical_merge_ids,
        )


def _validate_repairable_decision_without_io(
    *,
    decision: EntityResolutionDecision,
    has_physical_merge: bool,
) -> None:
    if decision.status != RESOLUTION_DECISION_ACCEPTED:
        raise InvalidResolutionDecisionError("only accepted decisions can be repaired")
    if has_physical_merge:
        raise InvalidResolutionDecisionError(
            "this decision used a physical merge and cannot be repaired automatically"
        )
    if decision.source_entity_id is None or decision.candidate_entity_id is None:
        raise InvalidResolutionDecisionError("repair requires both original entity endpoints")


def _validate_restorable_decision(
    session: Session,
    *,
    decision: EntityResolutionDecision,
) -> None:
    _validate_restorable_decisions(session, decisions=[decision])


def _validate_restorable_decisions(
    session: Session,
    *,
    decisions: list[EntityResolutionDecision],
) -> None:
    physical_merge_ids = _physical_merge_decision_ids(
        session,
        decision_ids=[decision.id for decision in decisions],
    )
    for decision in decisions:
        _validate_restorable_decision_without_io(
            decision=decision,
            has_physical_merge=decision.id in physical_merge_ids,
        )


def _validate_restorable_decision_without_io(
    *,
    decision: EntityResolutionDecision,
    has_physical_merge: bool,
) -> None:
    refuse_merge(decision)
    if decision.status != RESOLUTION_DECISION_REJECTED:
        raise InvalidResolutionDecisionError("only rejected decisions can be restored")
    if not decision.protected and (
        decision.predicted_outcome != "distinct" or decision.resolved_outcome != "distinct"
    ):
        raise InvalidResolutionDecisionError(
            "unprotected restore requires a model-predicted distinct decision"
        )
    if has_physical_merge:
        raise InvalidResolutionDecisionError("physical merge decisions cannot be restored")
    if decision.source_entity_id is None or decision.candidate_entity_id is None:
        raise InvalidResolutionDecisionError("restore requires both original entity endpoints")


def _source_run_for_decisions(
    session: Session,
    *,
    decisions: list[EntityResolutionDecision],
    missing_message: str,
    scope_message: str,
) -> EntityResolutionRun:
    if not decisions:
        raise InvalidResolutionDecisionError(missing_message)
    project_ids = {decision.project_id for decision in decisions}
    tenant_ids = {decision.tenant_id for decision in decisions}
    if len(project_ids) != 1 or len(tenant_ids) != 1:
        raise InvalidResolutionDecisionError(scope_message)
    run_ids = {decision.resolution_run_id for decision in decisions}
    if None in run_ids:
        raise InvalidResolutionDecisionError(missing_message)
    typed_run_ids = {run_id for run_id in run_ids if run_id is not None}
    source_runs = list(
        session.exec(
            select(EntityResolutionRun).where(col(EntityResolutionRun.id).in_(typed_run_ids))
        ).all()
    )
    source_runs_by_id = {run.id: run for run in source_runs}
    if len(source_runs_by_id) != len(typed_run_ids):
        raise InvalidResolutionDecisionError(missing_message)
    project_id = decisions[0].project_id
    tenant_id = decisions[0].tenant_id
    if any(
        run.project_id != project_id or run.tenant_id != tenant_id
        for run in source_runs_by_id.values()
    ):
        raise InvalidResolutionDecisionError(scope_message)
    first_run_id = decisions[0].resolution_run_id
    assert first_run_id is not None
    return source_runs_by_id[first_run_id]


def _create_queued_graph_repair_run(
    session: Session,
    *,
    decision: EntityResolutionDecision,
    source_run: EntityResolutionRun,
    actor_id: uuid.UUID | None,
    requested: dict,
) -> EntityResolutionRun:
    return create_queued_graph_repair_run(
        session,
        tenant_id=decision.tenant_id,
        project_id=decision.project_id,
        entity_type_name=decision.entity_type_name,
        source_run=source_run,
        actor_id=actor_id,
        requested=requested,
    )


def create_queued_graph_repair_run(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    source_run: EntityResolutionRun,
    actor_id: uuid.UUID | None,
    requested: dict,
) -> EntityResolutionRun:
    """Persist a queued ``graph_repair`` run under ``source_run``'s contract."""

    run = EntityResolutionRun(
        tenant_id=tenant_id,
        project_id=project_id,
        contract_id=source_run.contract_id,
        contract_version=source_run.contract_version,
        entity_type_name=entity_type_name,
        status=RESOLUTION_RUN_QUEUED,
        engine="graph_repair",
        created_by=actor_id,
        counts={},
        metadata_json={"revision_first": True, "requested": requested},
    )
    session.add(run)
    session.flush()
    return run


_REVISION_CANONICALS_TABLE = "tmp_repair_revision_canonicals"
_TEMP_TABLE_NAME_RE = re.compile(r"tmp_[a-z0-9_]+")


def revision_canonicals_table(name: str = _REVISION_CANONICALS_TABLE) -> TableClause:
    """A staged ``member -> canonical`` snapshot of one revision's graph."""

    return table(name, column("member_entity_id"), column("canonical_entity_id"))


def accepted_pair_decisions(
    *, project_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> SelectOfScalar[uuid.UUID]:
    """Ids of the project's accepted decisions that name both entities."""

    stmt = (
        select(EntityResolutionDecision.id)
        .where(col(EntityResolutionDecision.project_id) == project_id)
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_ACCEPTED)
        .where(col(EntityResolutionDecision.source_entity_id).is_not(None))
        .where(col(EntityResolutionDecision.candidate_entity_id).is_not(None))
    )
    return tenant_filter(stmt, EntityResolutionDecision, tenant_id)


def join_pair_held(
    stmt: SelectOfScalar[Any], canonicals: TableClause, *, prefix: str
) -> tuple[SelectOfScalar[Any], ColumnElement[bool]]:
    """Join a decision select to staged canonicals; the condition that the
    staged graph merges the decision's two entities."""

    source_id = col(EntityResolutionDecision.source_entity_id)
    candidate_id = col(EntityResolutionDecision.candidate_entity_id)
    left = canonicals.alias(f"{prefix}_left")
    right = canonicals.alias(f"{prefix}_right")
    joined = stmt.outerjoin(left, left.c.member_entity_id == source_id).outerjoin(
        right, right.c.member_entity_id == candidate_id
    )
    return joined, func.coalesce(left.c.canonical_entity_id, source_id) == func.coalesce(
        right.c.canonical_entity_id, candidate_id
    )


def _accepted_project_decision_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    revision_id: uuid.UUID,
) -> list[uuid.UUID]:
    """Accepted decisions the revision's graph already holds.

    A repair takes merges out of the graph people see; it never applies one
    that graph does not hold. An accepted decision can sit outside it: a
    branch keeps Main's graph from its fork, and a decision can be accepted
    without its revision ever activating. Replaying those from scratch merged
    records nobody merged and orphaned the edges into them.
    """

    stage_revision_canonicals(session, revision_id=revision_id)
    stmt, held = join_pair_held(
        accepted_pair_decisions(project_id=project_id, tenant_id=tenant_id),
        revision_canonicals_table(),
        prefix="revision",
    )
    return list(session.exec(branch_visible_decisions(stmt.where(held))).all())


def stage_revision_canonicals(
    session: Session,
    *,
    revision_id: uuid.UUID,
    table_name: str = _REVISION_CANONICALS_TABLE,
    member_entity_ids: list[uuid.UUID] | None = None,
) -> None:
    """Stage the revision's effective ``member -> canonical`` rows.

    ``member_entity_ids`` bounds the snapshot to the entities a caller reads.
    """

    if _TEMP_TABLE_NAME_RE.fullmatch(table_name) is None:
        raise ValueError(f"unsafe temp table name: {table_name!r}")
    session.execute(
        text(
            f"""
            CREATE TEMP TABLE IF NOT EXISTS {table_name} (
                member_entity_id uuid PRIMARY KEY,
                canonical_entity_id uuid NOT NULL
            ) ON COMMIT DROP
            """
        )
    )
    session.execute(text(f"TRUNCATE {table_name}"))
    bounded = member_entity_ids is not None
    membership_cte = effective_revision_membership_cte(
        revision_param="revision_id",
        output_member_entity_ids_param="member_entity_ids" if bounded else None,
    )
    session.execute(
        text(
            f"""
            WITH RECURSIVE
            {membership_cte}
            INSERT INTO {table_name} (member_entity_id, canonical_entity_id)
            SELECT member_entity_id, canonical_entity_id
            FROM effective_revision_memberships
            """
        ),
        {
            "revision_id": revision_id,
            **({"member_entity_ids": member_entity_ids} if bounded else {}),
        },
    )
    session.execute(text(f"ANALYZE {table_name}"))


_HELD_CHECK_CANONICALS = "tmp_repair_held_check_canonicals"


def decision_endpoint_ids(session: Session, decisions: ColumnElement[bool]) -> list[uuid.UUID]:
    """Both entities of every decision ``decisions`` selects."""

    rows = session.execute(
        select(EntityResolutionDecision.source_entity_id)
        .where(decisions)
        .union(select(EntityResolutionDecision.candidate_entity_id).where(decisions))
    ).scalars()
    return [value for value in rows if value is not None]


def shown_decision_ids(decision_ids: list[uuid.UUID], *, limit: int = 10) -> str:
    """The first ``limit`` ids for an error message, marked when more exist."""

    shown = ", ".join(str(value) for value in decision_ids[:limit])
    return f"{shown}, ..." if len(decision_ids) > limit else shown


def unheld_decision_count(
    session: Session, *, revision_id: uuid.UUID, decision_ids: Collection[uuid.UUID]
) -> int:
    """How many of ``decision_ids`` pair entities the revision does not merge."""

    if not decision_ids:
        return 0
    ids = list(decision_ids)
    stage_revision_canonicals(
        session,
        revision_id=revision_id,
        table_name=_HELD_CHECK_CANONICALS,
        member_entity_ids=decision_endpoint_ids(session, col(EntityResolutionDecision.id).in_(ids)),
    )
    stmt, held = join_pair_held(
        select(func.count()).select_from(EntityResolutionDecision),
        revision_canonicals_table(_HELD_CHECK_CANONICALS),
        prefix="held",
    )
    return int(session.exec(stmt.where(col(EntityResolutionDecision.id).in_(ids), ~held)).one())


def _compile_repair_revision(
    session: Session,
    *,
    decision: EntityResolutionDecision,
    previous_revision: EntityGraphRevision,
    source_decision_ids: list[uuid.UUID],
    actor_id: uuid.UUID | None,
    checkpoint: Callable[[], None] | None = None,
    inherit_previous: bool = False,
    newly_applied_decision_ids: Collection[uuid.UUID] | None = None,
    on_blocked: Callable[[list[uuid.UUID]], None] | None = None,
) -> EntityGraphRevision:
    """Compile ``source_decision_ids`` into a new inactive repair revision."""

    return compile_replay_revision(
        session,
        scope=ReplayScope.of_decision(decision),
        previous_revision=previous_revision,
        source_decision_ids=source_decision_ids,
        actor_id=actor_id,
        label=f"Repair resolution decision {decision.id}",
        source_kind="operator_repair",
        metadata={"corrected_decision_id": str(decision.id)},
        checkpoint=checkpoint,
        inherit_previous=inherit_previous,
        newly_applied_decision_ids=newly_applied_decision_ids,
        on_blocked=on_blocked,
    )


def compile_replay_revision(
    session: Session,
    *,
    scope: ReplayScope,
    previous_revision: EntityGraphRevision,
    source_decision_ids: list[uuid.UUID],
    actor_id: uuid.UUID | None,
    label: str,
    source_kind: str,
    metadata: dict[str, Any],
    checkpoint: Callable[[], None] | None = None,
    inherit_previous: bool = False,
    newly_applied_decision_ids: Collection[uuid.UUID] | None = None,
    on_blocked: Callable[[list[uuid.UUID]], None] | None = None,
) -> EntityGraphRevision:
    """Compile ``source_decision_ids`` into a new inactive revision.

    With ``inherit_previous`` the revision is a child of ``previous_revision``
    and adds the sources to it; without, it restates the graph from the
    sources alone. ``newly_applied_decision_ids`` names the sources that are
    not merges ``previous_revision`` already holds; only they have their
    hard-identifier evidence verified. ``None`` verifies every source.
    ``on_blocked`` sees the sources a cannot-link blocks before anything is
    written, so a caller that refuses them refuses without compiling.
    """

    parent_revision_id = previous_revision.id if inherit_previous else None
    replay_decision_ids, blocked_decision_ids = replayable_decision_ids(
        session,
        scope=scope,
        source_decision_ids=source_decision_ids,
        checkpoint=checkpoint,
        previous_revision_id=parent_revision_id,
    )
    if on_blocked is not None and blocked_decision_ids:
        on_blocked(blocked_decision_ids)
    evidence_decision_ids = _newly_applied_replay_ids(
        replay_decision_ids, newly_applied_decision_ids
    )
    revision = EntityGraphRevision(
        tenant_id=scope.tenant_id,
        project_id=scope.project_id,
        revision_number=_next_revision_number(
            session,
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
        ),
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=parent_revision_id,
        label=label,
        source_kind=source_kind,
        created_by=actor_id,
        metadata_json={
            **_revision_manifest(
                session,
                project_id=scope.project_id,
                tenant_id=scope.tenant_id,
                source_kind=source_kind,
                source_run_id=None,
                source_decision_id=None,
                source_decision_ids=replay_decision_ids,
            ),
            **metadata,
            "previous_revision_id": str(previous_revision.id),
            # A parentless replay keeps the survivors the revision it repairs
            # recorded; ranking would re-elect them from mutable counts.
            ELECTION_SOURCE_METADATA_KEY: str(previous_revision.id),
            **(
                {}
                if evidence_decision_ids is None
                else {
                    EVIDENCE_DECISION_IDS_METADATA_KEY: [
                        str(decision_id) for decision_id in evidence_decision_ids
                    ]
                }
            ),
            "protected_cannot_link_blocked_decision_ids": [
                str(decision_id) for decision_id in blocked_decision_ids
            ],
        },
    )
    session.add(revision)
    session.flush()
    strategy = _apply_accepted_decision_memberships(
        session,
        revision=revision,
        source_run_id=None,
        source_decision_id=None,
        source_decision_ids=replay_decision_ids,
        replay_revision_id=None,
        include_archived_rank_candidates=True,
        evidence_decision_ids=evidence_decision_ids,
    )
    mask_retracted_parent_memberships(session, revision=revision)
    membership_count = current_effective_revision_membership_count(
        session,
        revision=revision,
    )
    revision.metadata_json = {
        **dict(revision.metadata_json or {}),
        "membership_mode": "canonical_overrides",
        "membership_apply_strategy": strategy,
        "membership_count": membership_count,
    }
    revision.graph_signature = _entity_graph_revision_signature(
        session,
        revision=revision,
        parent=previous_revision if inherit_previous else None,
    )
    session.add(revision)
    session.flush()
    return revision


def _newly_applied_replay_ids(
    replay_decision_ids: list[uuid.UUID],
    newly_applied_decision_ids: Collection[uuid.UUID] | None,
) -> list[uuid.UUID] | None:
    if newly_applied_decision_ids is None:
        return None
    newly_applied = set(newly_applied_decision_ids)
    if not newly_applied:
        return []
    return [decision_id for decision_id in replay_decision_ids if decision_id in newly_applied]

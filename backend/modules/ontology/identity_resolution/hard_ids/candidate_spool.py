"""Transaction-scoped storage for high-cardinality hard-ID candidates."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import branch_scope_sql_params
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_retention import (
    should_persist_decision_candidate,
)
from backend.modules.ontology.identity_resolution.candidates.component_validation import (
    RELATIONSHIP_COLLAPSE_BLOCK_REASON,
)
from backend.modules.ontology.identity_resolution.common import (
    persist_candidates_tolerating_retirement,
)
from backend.modules.ontology.identity_resolution.decisions.branch_visibility import (
    settled_decision_branch_sql,
)
from backend.modules.ontology.identity_resolution.decisions.decisions import (
    _write_candidate_decisions,
)
from backend.modules.ontology.identity_resolution.hard_ids.candidate_spool_sql import (
    ANALYZE_ENDPOINTS_SQL,
    CREATE_ENDPOINTS_SQL,
    CREATE_EXCLUSIONS_SQL,
    CREATE_SPOOL_SQL,
    HAS_AFFECTED_MEMBERSHIP_SQL,
    HAS_DIRECT_PROTECTED_CANNOT_LINK_SQL,
    HAS_INCOMPATIBLE_ENDPOINT_REQUIREMENT_SQL,
    HAS_REUSED_ENDPOINT_SQL,
    INDEX_SPOOL_SQL,
    INSERT_EXCLUSION_SQL,
    MARK_RECONCILED_SQL,
    MARK_RELATIONSHIP_COLLAPSES_SQL,
    POPULATE_ENDPOINTS_SQL,
    POPULATE_SPOOL_SQL,
    SPOOL_STATS_SQL,
    STREAM_SPOOL_SQL,
    TRUNCATE_ENDPOINTS_SQL,
    TRUNCATE_EXCLUSIONS_SQL,
    TRUNCATE_SPOOL_SQL,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.types import pair_key
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.runs.progress import (
        ResolutionRunProgress,
        SessionFactory,
    )

_WRITE_BATCH_SIZE = 1_000
_RECONCILED_ACTION = "reconciled_accepted"


@dataclass(frozen=True)
class HardIdentifierSpoolStats:
    candidate_pairs: int
    identifier_blocks: int
    largest_identifier_block: int
    duplicate_entities_loaded: int
    auto_merge: int
    review: int
    reconciled: int


def hard_identifier_spool_fast_path_blocker(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    active_revision_id: uuid.UUID | None,
) -> str | None:
    """Return why component validation cannot use isolated hard-ID groups."""

    if contract.cannot_link_rules:
        return "property_cannot_link_rules"
    if hard_identifier_spool_has_reused_endpoint(session):
        return "candidate_endpoint_reused"
    if active_revision_id is not None:
        membership_cte = effective_revision_membership_cte(include_self_overrides=True)
        has_membership = session.execute(
            text(HAS_AFFECTED_MEMBERSHIP_SQL.format(membership_cte=membership_cte)),
            {"active_revision_id": active_revision_id},
        ).scalar_one()
        if bool(has_membership):
            return "affected_active_membership"
    params = {
        "project_id": run.project_id,
        "tenant_id": run.tenant_id,
        "entity_type_name": contract.entity_type_name,
        **branch_scope_sql_params(),
    }
    protected_sql = HAS_DIRECT_PROTECTED_CANNOT_LINK_SQL.format(
        decision_branch_sql=settled_decision_branch_sql("decision")
    )
    if bool(session.execute(text(protected_sql), params).scalar_one()):
        return "protected_cannot_link"
    if bool(session.execute(text(HAS_INCOMPATIBLE_ENDPOINT_REQUIREMENT_SQL), params).scalar_one()):
        return "incompatible_relationship_endpoint_type"
    return None


def populate_hard_identifier_spool(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    namespace: str,
    pair_actions: dict[str, str],
) -> HardIdentifierSpoolStats:
    """Materialize exact ranked pairs in PostgreSQL, not the worker heap."""

    session.execute(text(CREATE_SPOOL_SQL))
    session.execute(text(CREATE_EXCLUSIONS_SQL))
    session.execute(text(CREATE_ENDPOINTS_SQL))
    session.execute(text(TRUNCATE_SPOOL_SQL))
    session.execute(text(TRUNCATE_EXCLUSIONS_SQL))
    session.execute(text(TRUNCATE_ENDPOINTS_SQL))
    keys = sorted(pair_actions)
    for start in range(0, len(keys), _WRITE_BATCH_SIZE):
        session.execute(
            text(INSERT_EXCLUSION_SQL),
            [{"pair_key": key} for key in keys[start : start + _WRITE_BATCH_SIZE]],
        )
    session.execute(
        text(POPULATE_SPOOL_SQL),
        {
            "tenant_id": run.tenant_id,
            "project_id": run.project_id,
            "entity_type_name": contract.entity_type_name,
            "namespace": namespace,
            "auto_merge_action": RESOLUTION_CANDIDATE_AUTO_MERGE,
            **branch_scope_sql_params(),
        },
    )
    session.execute(
        text(MARK_RECONCILED_SQL.format(
            decision_branch_sql=settled_decision_branch_sql("decision")
        )),
        {
            "project_id": run.project_id,
            "tenant_id": run.tenant_id,
            "entity_type_name": contract.entity_type_name,
            "reconciled_action": _RECONCILED_ACTION,
            **branch_scope_sql_params(),
        },
    )
    session.execute(text(POPULATE_ENDPOINTS_SQL))
    session.execute(text(ANALYZE_ENDPOINTS_SQL))
    for statement in INDEX_SPOOL_SQL:
        session.execute(text(statement))
    return hard_identifier_spool_stats(session)


def hard_identifier_spool_has_reused_endpoint(session: Session) -> bool:
    return bool(session.execute(text(HAS_REUSED_ENDPOINT_SQL)).scalar_one())


def mark_direct_relationship_collapses(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> int:
    rows = session.execute(
        text(MARK_RELATIONSHIP_COLLAPSES_SQL),
        {
            "project_id": run.project_id,
            "tenant_id": run.tenant_id,
            "review_action": RESOLUTION_CANDIDATE_REVIEW,
            "auto_merge_action": RESOLUTION_CANDIDATE_AUTO_MERGE,
            "reconciled_action": _RECONCILED_ACTION,
            "specialization_type": SPECIALIZATION_RELATIONSHIP_TYPE,
            **branch_scope_sql_params(),
        },
    )
    return sum(1 for _row in rows)


def hard_identifier_spool_stats(session: Session) -> HardIdentifierSpoolStats:
    row = session.execute(
        text(SPOOL_STATS_SQL),
        {
            "auto_merge_action": RESOLUTION_CANDIDATE_AUTO_MERGE,
            "review_action": RESOLUTION_CANDIDATE_REVIEW,
            "reconciled_action": _RECONCILED_ACTION,
        },
    ).one()
    return HardIdentifierSpoolStats(
        candidate_pairs=int(row.candidate_pairs or 0),
        identifier_blocks=int(row.identifier_blocks or 0),
        largest_identifier_block=int(row.largest_identifier_block or 0),
        duplicate_entities_loaded=int(row.duplicate_entities_loaded or 0),
        auto_merge=int(row.auto_merge or 0),
        review=int(row.review or 0),
        reconciled=int(row.reconciled or 0),
    )


def iter_hard_identifier_candidate_batches(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
) -> Iterator[list[EntityResolutionCandidate]]:
    after_pair_key: str | None = None
    while True:
        rows = session.execute(
            text(STREAM_SPOOL_SQL),
            {
                "after_pair_key": after_pair_key,
                "batch_size": _WRITE_BATCH_SIZE,
                "reconciled_action": _RECONCILED_ACTION,
            },
        ).all()
        if not rows:
            return
        batch: list[EntityResolutionCandidate] = []
        for row in rows:
            action = str(row.action)
            namespace = str(row.namespace_name)
            normalized_value = str(row.normalized_value)
            held = action == RESOLUTION_CANDIDATE_REVIEW
            evidence: dict[str, object] = {
                "namespace": namespace,
                "normalized_value": normalized_value,
                "conflicts": [],
            }
            if held:
                evidence["auto_merge_blocked_reasons"] = [RELATIONSHIP_COLLAPSE_BLOCK_REASON]
            batch.append(
                EntityResolutionCandidate(
                    tenant_id=run.tenant_id,
                    project_id=run.project_id,
                    run_id=run.id,
                    contract_id=contract.id,
                    contract_version=contract.version,
                    entity_type_name=contract.entity_type_name,
                    pair_key=pair_key(row.source_entity_id, row.candidate_entity_id),
                    source_entity_id=row.source_entity_id,
                    candidate_entity_id=row.candidate_entity_id,
                    source_kind="hard_identifier",
                    score=1.0,
                    action=action,
                    explanation=(
                        "The pair shares a hard identifier, but merging its "
                        "components would collapse an accepted relationship into a "
                        "self-loop; held for repair."
                        if held
                        else f"Matching hard identifier {namespace}={normalized_value}."
                    ),
                    evidence=evidence,
                )
            )
        yield batch
        after_pair_key = str(rows[-1].pair_key)


def write_hard_identifier_spool_decisions(
    session: Session,
    *,
    durable_session_factory: SessionFactory | None,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    actor_id: uuid.UUID | None,
    apply_auto_merge: bool,
    stage_timings: dict[str, float],
    progress: ResolutionRunProgress | None,
) -> tuple[int, int, set[uuid.UUID]]:
    """Persist one bounded ORM batch at a time from the external spool."""

    written = 0
    stored = 0
    frontier_entity_ids: set[uuid.UUID] = set()
    for batch in iter_hard_identifier_candidate_batches(
        session,
        run=run,
        contract=contract,
    ):
        if progress is not None:
            progress.checkpoint()
        frontier_entity_ids.update(
            entity_id
            for candidate in batch
            for entity_id in (candidate.source_entity_id, candidate.candidate_entity_id)
            if entity_id is not None
        )
        if durable_session_factory is None:
            batch_written, batch_stored = _write_hard_identifier_batch(
                session,
                run=run,
                contract=contract,
                candidates=batch,
                actor_id=actor_id,
                apply_auto_merge=apply_auto_merge,
                stage_timings=stage_timings,
            )
            written += batch_written
            stored += batch_stored
        else:
            with durable_session_factory() as durable_session:
                batch_written, batch_stored = _write_hard_identifier_batch(
                    durable_session,
                    run=run,
                    contract=contract,
                    candidates=batch,
                    actor_id=actor_id,
                    apply_auto_merge=apply_auto_merge,
                    stage_timings=stage_timings,
                )
                durable_session.commit()
                written += batch_written
                stored += batch_stored
    return written, stored, frontier_entity_ids


def _write_hard_identifier_batch(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    candidates: list[EntityResolutionCandidate],
    actor_id: uuid.UUID | None,
    apply_auto_merge: bool,
    stage_timings: dict[str, float],
) -> tuple[int, int]:
    review_candidates = [
        candidate for candidate in candidates if candidate.action == RESOLUTION_CANDIDATE_REVIEW
    ]
    if not should_persist_decision_candidate(
        contract,
        RESOLUTION_CANDIDATE_REVIEW,
        default_retain_actions={RESOLUTION_CANDIDATE_REVIEW},
    ):
        review_candidates = []
    persisted_candidates, _dropped = persist_candidates_tolerating_retirement(
        session, candidates=review_candidates, run_id=run.id
    )
    written = _write_candidate_decisions(
        session,
        run=run,
        candidates=candidates,
        actor_id=actor_id,
        apply_auto_merge=apply_auto_merge,
        stage_timings=stage_timings,
    )
    return written, len(persisted_candidates)


__all__ = [
    "HardIdentifierSpoolStats",
    "hard_identifier_spool_has_reused_endpoint",
    "hard_identifier_spool_fast_path_blocker",
    "hard_identifier_spool_stats",
    "iter_hard_identifier_candidate_batches",
    "mark_direct_relationship_collapses",
    "populate_hard_identifier_spool",
    "write_hard_identifier_spool_decisions",
]

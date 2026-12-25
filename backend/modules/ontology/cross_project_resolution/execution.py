"""Execute a queued cross-project resolution run in the resolution worker.

The run is an ordinary ``entity_resolution_runs`` row whose request names a
target project and the declared link type (``job_kind = cross_project_link``), so
the one-active-run index, lease, progress, cancel and retry all apply unchanged.

Stages: ``preflight`` rechecks the initiator, the link type, and that the
contract's blocking can run across projects; ``embedding_refresh`` embeds new or
changed records of both sides when the contract blocks on embeddings;
``blocking`` runs the contract's blocking lanes, the within-project lane code
pointed at the target project (``blocking``); ``scoring`` adjudicates them through the
contract's normal cascade (M3, then the LLM judge, then people); ``apply`` writes
one candidate row per pair and

* ``same_entity`` with ``apply_auto_merge``: the link, plus an auto-applied
  decision;
* ``distinct``: a ``cannot_link`` candidate only;
* anything else, or ``same_entity`` without ``apply_auto_merge``: a proposed
  decision in the source project's review queue.

A confident ``same_entity`` is linked only when it singles its target out: a
source with another ``same_entity`` target in the run, a link or open
``same_entity`` proposal to another target already, or a place in a SQL block
too large to expand has every such pair held for review instead,
naming the competing targets (``ambiguity``). A run whose blocking was truncated
links nothing automatically: every confident match goes to review.

Pairs already linked, held by a person's decision or an earlier auto-applied
link, or still open in the review queue are skipped before adjudication, so a
person's verdict outlives re-runs and a pending review is not judged twice.
Everything after the running transition commits in one transaction; progress
writes commit on their own and double as the cancel probe. Logs and progress
carry counts only, never a record's values.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import nullcontext
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.core.project_branches.runtime import project_branch_is_active
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_constants import (
    CROSS_PROJECT_LINK_SOURCE_KIND,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
)
from backend.modules.ontology.cross_project_resolution.access import (
    authorize_run,
    link_type,
    require_adjudicating_strategy,
)
from backend.modules.ontology.cross_project_resolution.adjudication import (
    adjudicate_pairs,
    read_pair_entities,
)
from backend.modules.ontology.cross_project_resolution.ambiguity import (
    HELD_FOR_REVIEW_KEY,
    OVERSIZED_BLOCK,
    ambiguous_target_metadata,
    competing_targets,
    held_targets,
    targets_by_source,
)
from backend.modules.ontology.cross_project_resolution.blocking import (
    BlockingScope,
    block_cross_project_pairs,
    require_cross_project_blocking,
)
from backend.modules.ontology.cross_project_resolution.decided_pairs import decided_pairs
from backend.modules.ontology.cross_project_resolution.links import (
    BLOCKING_LANES_KEY,
    LINK_TYPE_KEY,
    SOURCE_TYPE_KEY,
    TARGET_PROJECT_KEY,
    create_link,
    record_pair_decision,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_reconciliation import (
    contract_uses_embedding_ann,
    run_resolution_embedding_preflight,
)
from backend.modules.ontology.identity_resolution.candidates.merge_policy import (
    auto_merge_min_confidence,
    cannot_link_min_confidence,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_transaction import (
    active_scoring_transaction,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    publish_resolution_run_terminal_event,
)
from backend.modules.ontology.identity_resolution.runs.run_failures import (
    persist_cancelled_resolution_run,
    persist_failed_resolution_run,
)
from backend.modules.ontology.identity_resolution.types import ResolutionRunCancelled
from backend.modules.ontology.resolution import helpers
from backend.modules.ontology.resolution.decision_proposals import resolution_pair_key

logger = logging.getLogger(__name__)

Pair = tuple[uuid.UUID, uuid.UUID]


def execute_cross_project_run(
    session: Session,
    *,
    run: EntityResolutionRun,
    requested: dict[str, Any],
    progress: Any,
    checkpoint_store: Any,
) -> None:
    """Run the pass to a terminal status; failures are persisted on the run, then raised."""

    run.status = RESOLUTION_RUN_RUNNING
    run.started_at = utcnow()
    session.add(run)
    session.commit()
    try:
        counts = _resolve(
            session,
            run=run,
            requested=requested,
            progress=progress,
            checkpoint_store=checkpoint_store,
        )
        if progress is not None:
            progress.stage("finalize")
        run.status = RESOLUTION_RUN_COMPLETED
        run.error_text = None
        run.completed_at = utcnow()
        run.counts = counts
        session.add(run)
        publish_resolution_run_terminal_event(session, run=run)
        session.commit()
    except ResolutionRunCancelled:
        persist_cancelled_resolution_run(session, run=run)
        if progress is not None:
            progress.cancelled()
        return
    except Exception as exc:
        persist_failed_resolution_run(session, run=run, error=exc)
        raise
    if progress is not None:
        progress.finish()


def _resolve(
    session: Session,
    *,
    run: EntityResolutionRun,
    requested: dict[str, Any],
    progress: Any,
    checkpoint_store: Any,
) -> dict[str, Any]:
    checkpoint = progress.checkpoint if progress is not None else None
    if progress is not None:
        progress.stage("preflight")
    target_project_id = uuid.UUID(str(requested[TARGET_PROJECT_KEY]))
    access = authorize_run(
        session,
        initiator_id=run.created_by,
        source_project_id=run.project_id,
        target_project_id=target_project_id,
    )
    link = link_type(
        session,
        source_project_id=run.project_id,
        target_project_id=target_project_id,
        relationship_type=str(requested[LINK_TYPE_KEY]),
        entity_type_name=str(requested[SOURCE_TYPE_KEY]),
    )
    contract = session.get(EntityResolutionContract, run.contract_id)
    if contract is None:
        raise ValueError("the run's resolution contract no longer exists")
    require_adjudicating_strategy(contract.strategy)
    require_cross_project_blocking(dict(contract.splink_blocking_config or {}))
    scope = BlockingScope(
        tenant_id=run.tenant_id,
        source_project_id=run.project_id,
        target_project_id=target_project_id,
        source_entity_type=link.source_entity_type,
        target_entity_type=link.target_entity_type,
        source_tuple_ids=access.source_tuple_ids,
        target_tuple_ids=access.target_tuple_ids,
    )

    embedding_refresh = _refresh_embeddings(
        session, run=run, contract=contract, scope=scope, progress=progress
    )

    if progress is not None:
        progress.stage("blocking")
    blocked = block_cross_project_pairs(
        session, run=run, contract=contract, scope=scope, checkpoint=checkpoint
    )
    decided = decided_pairs(
        session,
        run=run,
        target_project_id=target_project_id,
        link_name=link.name,
        pairs=set(blocked.pairs),
    )
    pairs = {pair: lanes for pair, lanes in blocked.pairs.items() if pair not in decided}
    holdings = held_targets(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        target_project_id=target_project_id,
        link_name=link.name,
    )

    if progress is not None:
        progress.stage("scoring")
        progress.scoring_total_add(len(pairs))
    entities = read_pair_entities(
        session, run=run, target_project_id=target_project_id, pairs=pairs
    )
    # Scoring can run for hours while this pass's transaction sits idle, and
    # PostgreSQL ends a transaction idle past its timeout (10 minutes in production),
    # which would cost the run its connection. Same guard as the within-project pass
    # (classification.py).
    with active_scoring_transaction(session):
        outcomes, backends = adjudicate_pairs(
            session,
            contract=contract,
            entities=entities,
            pairs=pairs,
            progress=progress,
            checkpoint_store=checkpoint_store,
        )

    if progress is not None:
        progress.stage("apply")
    # A truncated lane never proposed some pairs, so no source is known to be unambiguous.
    apply_links = bool(requested.get("apply_auto_merge", True)) and not blocked.truncated
    keyspace = helpers.governing_decision_keyspace(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_type_name=link.source_entity_type,
    )
    existing = helpers.decisions_for_pairs(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_type_name=link.source_entity_type,
        pair_keys=[resolution_pair_key(*pair) for pair in pairs],
    )
    actions = {
        RESOLUTION_CANDIDATE_LINK: 0,
        RESOLUTION_CANDIDATE_REVIEW: 0,
        RESOLUTION_CANDIDATE_CANNOT_LINK: 0,
    }
    candidates: list[EntityResolutionCandidate] = []
    link_floor = auto_merge_min_confidence(contract)
    distinct_floor = cannot_link_min_confidence(contract)
    resolutions = {
        pair: outcomes.get(resolution_pair_key(*pair)) or PairResolution(INSUFFICIENT_CONTEXT, 0.0)
        for pair in pairs
    }
    # Every target each source holds or is judged the same as, for the ambiguity guard.
    same_targets = targets_by_source(
        [
            *(pair for pair, judged in resolutions.items() if judged.outcome == SAME_ENTITY),
            *holdings.held_pairs(),
        ]
    )
    ambiguous_sources: set[uuid.UUID] = set()
    for index, (pair, lanes) in enumerate(sorted(pairs.items()), 1):
        source, target = entities[pair[0]], entities[pair[1]]
        key = resolution_pair_key(*pair)
        resolution = resolutions[pair]
        min_confidence = distinct_floor if resolution.outcome == DISTINCT else link_floor
        action = (
            _action(resolution.outcome, apply_links=apply_links)
            if resolution.confidence >= min_confidence
            else RESOLUTION_CANDIDATE_REVIEW
        )
        metadata = {
            TARGET_PROJECT_KEY: str(target_project_id),
            LINK_TYPE_KEY: link.name,
            "backend": backends.get(key),
            "model": resolution.model,
            BLOCKING_LANES_KEY: sorted(lanes),
        }
        if resolution.outcome == SAME_ENTITY:
            held = _ambiguity(
                pair, same_targets=same_targets, oversized_sources=blocked.oversized_sources
            )
            metadata.update(held)
            if held and action == RESOLUTION_CANDIDATE_LINK:
                action = RESOLUTION_CANDIDATE_REVIEW
                ambiguous_sources.add(pair[0])
        actions[action] += 1
        decision = None
        if action == RESOLUTION_CANDIDATE_LINK:
            create_link(
                session,
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                source_entity_id=source.id,
                target_entity_id=target.id,
                link=link,
                actor_id=run.created_by,
                metadata={"resolution_run_id": str(run.id)},
            )
        if action != RESOLUTION_CANDIDATE_CANNOT_LINK:
            decision = record_pair_decision(
                session,
                run_id=run.id,
                source=source,
                target=target,
                existing=existing.get(key),
                keyspace=keyspace,
                evidence_value=f"blocked by {', '.join(sorted(lanes))}",
                resolution=resolution,
                metadata=metadata,
                linked=action == RESOLUTION_CANDIDATE_LINK,
            )
        candidates.append(
            EntityResolutionCandidate(
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                run_id=run.id,
                contract_id=run.contract_id,
                contract_version=run.contract_version,
                entity_type_name=run.entity_type_name,
                pair_key=key,
                source_entity_id=source.id,
                candidate_entity_id=target.id,
                source_kind=CROSS_PROJECT_LINK_SOURCE_KIND,
                score=resolution.confidence,
                action=action,
                explanation=resolution.rationale,
                evidence={"outcome": resolution.outcome, **metadata},
                decision_id=decision.id if decision is not None else None,
            )
        )
        if checkpoint is not None and index % 500 == 0:
            checkpoint()
    # Decisions first: candidates reference them, and no ORM relationship orders the inserts.
    session.flush()
    session.add_all(candidates)
    session.flush()
    if actions[RESOLUTION_CANDIDATE_LINK]:
        from backend.modules.asset_graph.assets.network_graph_projection import (
            refresh_network_projection_after_write,
        )

        refresh_network_projection_after_write(
            session, project_id=run.project_id, source="entity_resolution_cross_project_link"
        )
    branch = current_project_branch_id()
    if branch is not None and not project_branch_is_active(session, branch, lock=True):
        raise ValueError("The source project branch closed during resolution")
    counts = {
        "target_project_id": str(target_project_id),
        "link_relationship_type": link.name,
        "source_records": blocked.source_count,
        "target_records": blocked.target_count,
        "blocked_pairs": len(blocked.pairs),
        "skipped_decided_or_in_review_pairs": len(blocked.pairs) - len(pairs),
        "adjudicated_pairs": len(pairs),
        "links_created": actions[RESOLUTION_CANDIDATE_LINK],
        "review_pairs": actions[RESOLUTION_CANDIDATE_REVIEW],
        "cannot_link_pairs": actions[RESOLUTION_CANDIDATE_CANNOT_LINK],
        "ambiguous_sources_held_for_review": len(ambiguous_sources),
        "sources_in_oversized_blocks": len(blocked.oversized_sources),
        "blocking_truncated": blocked.truncated,
        "blocking_ms": blocked.elapsed_ms,
        **blocked.stats,
        **embedding_refresh,
    }
    logger.info("cross-project resolution run %s: %s", run.id, counts)
    return counts


def _ambiguity(
    pair: Pair,
    *,
    same_targets: dict[uuid.UUID, set[uuid.UUID]],
    oversized_sources: frozenset[uuid.UUID],
) -> dict[str, Any]:
    """Why a ``same_entity`` pair may not be linked by a machine; empty when it may."""

    competing = competing_targets(pair, candidates=same_targets)
    if competing:
        return ambiguous_target_metadata(competing)
    if pair[0] in oversized_sources:
        return {HELD_FOR_REVIEW_KEY: OVERSIZED_BLOCK}
    return {}


def _refresh_embeddings(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    scope: BlockingScope,
    progress: Any,
) -> dict[str, int]:
    """Embed both sides' new or changed readable records before the embedding lane.

    The same preflight a within-project run takes, once per side: the source in
    its selected branch, the target in its owner's Main. Each batch commits, so
    a cancelled or failed run keeps what it embedded.
    """

    if not contract_uses_embedding_ann(contract):
        return {}
    if progress is not None:
        progress.stage("embedding_refresh")
    checkpoint = progress.checkpoint if progress is not None else None
    # Read before Main is selected: a branch run's own row is not visible from Main,
    # and the per-batch commits expire it.
    tenant_id, actor_id = run.tenant_id, run.created_by
    counts: dict[str, int] = {}
    sides = (
        ("source", scope.source_project_id, scope.source_pool(), nullcontext()),
        ("target", scope.target_project_id, scope.target_pool(), selected_branch_scope(None)),
    )
    for side, project_id, pool, branch in sides:
        # The previous side's batch commits expired the contract; reload it here,
        # in the run's scope, because a branch-owned contract is invisible from Main.
        session.refresh(contract)
        with branch:
            stats = run_resolution_embedding_preflight(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                contract=contract,
                actor_id=actor_id,
                batch_checkpoint=checkpoint,
                pool=pool,
            )
        for key, value in (stats or {}).items():
            counts[f"{side}_embeddings_{key}"] = int(value)
    return counts


def _action(outcome: str, *, apply_links: bool) -> str:
    if outcome == SAME_ENTITY and apply_links:
        return RESOLUTION_CANDIDATE_LINK
    if outcome == DISTINCT:
        return RESOLUTION_CANDIDATE_CANNOT_LINK
    # Uncertain, specialization (no cross-project specialization edge exists), or a
    # match the request asked to hold for review.
    return RESOLUTION_CANDIDATE_REVIEW


__all__ = ["execute_cross_project_run"]

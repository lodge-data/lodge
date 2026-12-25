"""Iterate bounded resolution passes to a fixpoint (program doc 9, scale).

A single resolution run is bounded by ``max_candidate_pairs`` and by the
per-entity blocking safety cap, so on a very large entity set one pass
cannot generate every candidate. The completeness guarantee therefore
does not come from one big run -- it comes from iterating:

  pass 1: block + score + apply terminal decisions within the ANN frontier
  pass 2: re-block after those decided neighbors are excluded and after any
          merge revision shrinks the canonical set
  ...    repeat until no fresh candidate remains

Every terminal pair decision consumes a frontier slot, so distinct and
specialization outcomes expose farther ANN neighbors even when no merge occurs.
The controller reports honestly whether the
fixpoint is *complete* (no pass ever truncated or saturated) or whether
dense regions persisted (saturation/truncation at the fixpoint), which is
the signal that region-scoped sharding -- the efficiency layer on top of
this correctness layer -- is needed for that corpus.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityGraphRevision, EntityResolutionRun
from backend.modules.ontology.identity_resolution.candidates.candidates import (
    _EMBEDDING_SAFETY_CAP_CEILING,
    DEFAULT_EMBEDDING_TOP_K,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model_sync import (
    complete_pending_read_model,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    activate_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.runs.progress import ResolutionRunProgress
from backend.modules.ontology.identity_resolution.runs.run_maintenance import (
    record_committed_identity_resolution_run_table_maintenance,
)
from backend.modules.ontology.identity_resolution.runs.runs import (
    run_contract_resolution,
)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.durable_checkpoints import (
        ResolutionCheckpointStore,
    )
    from backend.modules.ontology.identity_resolution.runs.progress import SessionFactory

DEFAULT_MAX_PASSES = 100

# When a pass saturates (a packet has more within-distance neighbors than the
# ANN reservoir captured), grow the reservoir geometrically for the next pass so
# a dense packet of thousands of duplicates is captured in a few passes instead
# of saturating every pass. The multiplier cap is sized so ``base * multiplier``
# reaches the reservoir ceiling for the *default* base; a contract that overrides
# ``embedding_top_k`` higher hits the downstream clamp sooner (the extra escalation
# steps are bounded no-ops within ``max_passes``), so the cap stays default-derived
# rather than threading the per-contract base through the loop.
_RESERVOIR_ESCALATION_FACTOR = 4
_MAX_RESERVOIR_MULTIPLIER = max(1, _EMBEDDING_SAFETY_CAP_CEILING // DEFAULT_EMBEDDING_TOP_K)


def _grow_reservoir_multiplier(multiplier: int) -> int:
    """One geometric escalation step, clamped to the multiplier ceiling."""

    return min(_MAX_RESERVOIR_MULTIPLIER, multiplier * _RESERVOIR_ESCALATION_FACTOR)


def _next_reservoir_multiplier(*, current: int, saturated: bool) -> int:
    if not saturated:
        return 1
    return _grow_reservoir_multiplier(current)


def next_pass_requires_sql_blocking(
    *, applied_auto_merges: int, sql_blocking_truncated: bool
) -> bool:
    """Rerun SQL only when the canonical set or its SQL frontier changed."""

    return applied_auto_merges > 0 or sql_blocking_truncated


@dataclass
class ResolutionPass:
    pass_number: int
    auto_merges: int
    candidate_pairs_truncated: bool
    saturated_entities: int
    revision_id: uuid.UUID | None
    sql_blocking_truncated: bool = False
    applied_auto_merges: int = 0
    accepted_merge_reconciliations: int = 0
    reservoir_multiplier: int = 1
    # The other dispositions this pass produced (auto_merge is ``auto_merges``).
    review: int = 0
    cannot_link: int = 0
    specialization: int = 0
    run_id: uuid.UUID | None = None
    fresh_candidates: int = 0
    blind_entities: int = 0
    activation_gate_blocked: bool = False


@dataclass
class FixpointResult:
    passes: list[ResolutionPass] = field(default_factory=list)
    converged: bool = False  # a pass produced no fresh candidate
    frontier_exhausted: bool = False  # the final pass covered its full frontier
    complete: bool = False  # converged AND no pass truncated/saturated
    total_auto_merges: int = 0
    total_applied_auto_merges: int = 0
    # Categorical outcome totals across all passes (auto_merge == total_auto_merges).
    total_review: int = 0
    total_cannot_link: int = 0
    total_specialization: int = 0
    remaining_review: int = 0
    access_input_review_required: bool = False

    @property
    def pass_count(self) -> int:
        return len(self.passes)


def resolve_to_fixpoint(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract_id: uuid.UUID | None = None,
    entity_type_name: str | None = None,
    actor_id: uuid.UUID | None = None,
    max_passes: int = DEFAULT_MAX_PASSES,
    apply_auto_merge: bool = True,
    progress: ResolutionRunProgress | None = None,
    cycle_run_id: uuid.UUID | None = None,
    commit_each_pass: bool = False,
    checkpoint_store: ResolutionCheckpointStore | None = None,
    durable_session_factory: SessionFactory | None = None,
    pass_number_offset: int = 0,
    initial_reservoir_multiplier: int = 1,
    initial_embedding_frontier_entity_ids: set[uuid.UUID] | None = None,
    initial_include_sql_blocking: bool = True,
) -> FixpointResult:
    """Run committed resolution passes until the fresh candidate frontier is empty.

    Each pass activates its revision before the next so the next pass sees
    the merged canonical set. When a pass saturates (the ANN reservoir bound a
    packet's neighborhood), the reservoir is grown for the next pass; an empty
    frontier only stops the loop once a larger reservoir cannot help (no
    saturation, or the reservoir is already at the ceiling). ``complete`` is True
    only when the converged fixpoint's final pass had no truncation or saturation
    -- otherwise dense regions remain and finer (region-scoped) blocking is
    required. Transient saturation while the reservoir escalates does not mark
    the run incomplete.
    """

    result = FixpointResult()
    multiplier = min(max(initial_reservoir_multiplier, 1), _MAX_RESERVOIR_MULTIPLIER)
    truncation_seen = False
    activation_gate_blocked_seen = False
    embedding_frontier_entity_ids = initial_embedding_frontier_entity_ids
    include_sql_blocking = initial_include_sql_blocking
    reuse_open_reviews = False

    remaining_passes = max(0, max_passes - pass_number_offset)
    for pass_index in range(1, remaining_passes + 1):
        pass_number = pass_number_offset + pass_index
        if progress is not None:
            progress.begin_pass(pass_number, pass_total=max_passes)
        run_result = run_contract_resolution(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            contract_id=contract_id,
            entity_type_name=entity_type_name,
            actor_id=actor_id,
            apply_auto_merge=apply_auto_merge,
            compile_graph_revision=True,
            # A pass activates only a revision that applies decisions, so a
            # refresh compiled only for membership-count drift would sit
            # inactive, and they would pile up.
            refresh_drifted_active_revision=False,
            embedding_safety_cap_multiplier=multiplier,
            embedding_frontier_entity_ids=embedding_frontier_entity_ids,
            include_sql_blocking=include_sql_blocking,
            progress=progress,
            checkpoint_store=checkpoint_store,
            durable_session_factory=durable_session_factory,
            cycle_run_id=cycle_run_id,
            reuse_open_reviews=reuse_open_reviews,
        )
        counts = run_result.run.counts or {}
        auto_merges = int(counts.get("auto_merge") or 0)
        fresh_candidates = int(counts.get("candidates_generated", auto_merges) or 0)
        review = int(counts.get("review_total") or 0)
        cannot_link = int(counts.get("cannot_link") or 0)
        specialization = int(counts.get("specialization") or 0)
        run_metadata = getattr(run_result.run, "metadata_json", None) or {}
        specialization_created = int(
            run_metadata.get("specialization_apply", {}).get(
                "specialization_relationships_created", 0
            )
            or 0
        )
        truncated = bool(counts.get("candidate_pairs_truncated"))
        sql_blocking_truncated = bool(counts.get("sql_blocking_truncated"))
        saturated = int(counts.get("saturated_entities") or 0)
        blind_entities = int(counts.get("embedding_ann_blind_entities") or 0)
        revision_id = (
            run_result.graph_revision.id if run_result.graph_revision is not None else None
        )
        applied_auto_merges = int(
            counts.get(
                "revision_application_decisions",
                counts.get(
                    "graph_changing_decisions",
                    auto_merges if revision_id is not None else 0,
                ),
            )
            or 0
        )
        accepted_merge_reconciliations = int(counts.get("accepted_merge_reconciliations") or 0)
        activation_gate_blocked = bool(counts.get("activation_gate_blocked"))

        # Activate so the merged canonical set is what the next pass blocks.
        # The pass's own reporter rides along. With ``commit_each_pass`` the
        # entity rewrite is deferred past the pass commit and applied in
        # committed batches below: the graph is active in seconds, the
        # database never holds the rewrite in one transaction, and a cancel
        # or crash leaves a pending marker the next run finishes first.
        activated_revision: EntityGraphRevision | None = None
        access_review_required = False
        if revision_id is not None and applied_auto_merges > 0:
            from backend.modules.permissions.data_access.resolution_authority import (
                resolution_actor_admitted,
            )

            access_review_required = not resolution_actor_admitted(session, project_id, actor_id)
            if access_review_required:
                assert run_result.graph_revision is not None
                run_result.graph_revision.metadata_json = {
                    **dict(run_result.graph_revision.metadata_json or {}),
                    "access_input_review_required": True,
                }
                session.add(run_result.graph_revision)
                applied_auto_merges = 0
                activation_gate_blocked = True
            else:
                activated_revision = activate_entity_graph_revision(
                    session,
                    revision_id=revision_id,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    run_progress=progress,
                    apply_read_model_in_transaction=not commit_each_pass,
                )

        result.passes.append(
            ResolutionPass(
                pass_number=pass_number,
                auto_merges=auto_merges,
                applied_auto_merges=applied_auto_merges,
                accepted_merge_reconciliations=accepted_merge_reconciliations,
                candidate_pairs_truncated=truncated,
                sql_blocking_truncated=sql_blocking_truncated,
                saturated_entities=saturated,
                revision_id=revision_id,
                reservoir_multiplier=multiplier,
                review=review,
                cannot_link=cannot_link,
                specialization=specialization,
                run_id=run_result.run.id,
                fresh_candidates=fresh_candidates,
                blind_entities=blind_entities,
                activation_gate_blocked=activation_gate_blocked,
            )
        )
        result.total_auto_merges += auto_merges
        result.total_applied_auto_merges += applied_auto_merges
        result.total_review += review
        result.total_cannot_link += cannot_link
        result.total_specialization += specialization
        truncation_seen = truncation_seen or truncated
        activation_gate_blocked_seen = activation_gate_blocked_seen or activation_gate_blocked
        embedding_frontier_entity_ids = set(
            getattr(run_result, "frontier_entity_ids", set()) or set()
        )
        include_sql_blocking = next_pass_requires_sql_blocking(
            applied_auto_merges=applied_auto_merges,
            sql_blocking_truncated=sql_blocking_truncated,
        )
        reuse_open_reviews = applied_auto_merges == 0

        if cycle_run_id is not None:
            run_result.run.metadata_json = {
                **dict(run_result.run.metadata_json or {}),
                "resolution_cycle": {
                    "cycle_run_id": str(cycle_run_id),
                    "pass_number": pass_number,
                    "reservoir_multiplier": multiplier,
                },
            }
            session.add(run_result.run)
        if commit_each_pass:
            if cycle_run_id is not None:
                _persist_cycle_pass(
                    session,
                    cycle_run_id=cycle_run_id,
                    resolution_pass=result.passes[-1],
                )
            if checkpoint_store is not None:
                checkpoint_store.assert_lease()
            session.commit()
            if activated_revision is not None:
                # Whichever revision is active now (the pass's own, or the
                # checkpoint that flattened the chain) carries the rewrite.
                complete_pending_read_model(
                    session,
                    project_id=project_id,
                    run_progress=progress,
                    run_actor_id=actor_id,
                )
            record_committed_identity_resolution_run_table_maintenance(
                session,
                run=run_result.run,
            )

        if access_review_required:
            result.access_input_review_required = True
            break

        # Saturation = the ANN reservoir bound a packet's neighborhood, so a
        # bigger reservoir next pass can capture it. Truncation is the blocking
        # shard memory ceiling, which sharding -- not the reservoir -- addresses,
        # so it never drives reservoir escalation and always withholds complete.
        saturated_pressure = saturated > 0
        effective_reservoir = int(counts.get("embedding_safety_cap") or 0)
        configured_reservoir_ceiling = int(
            counts.get("embedding_reservoir_ceiling") or _EMBEDDING_SAFETY_CAP_CEILING
        )
        reservoir_maxed = (
            effective_reservoir >= configured_reservoir_ceiling
            if effective_reservoir > 0
            else multiplier >= _MAX_RESERVOIR_MULTIPLIER
        )

        # Candidate counts are proposals, not proof that graph state changed. In
        # particular, activation gates can withhold every auto-merge. Counting
        # those withheld proposals as progress repeats the same pass forever.
        terminal_decisions = applied_auto_merges + cannot_link + specialization_created
        # Review candidates do not consume a frontier slot and can recur
        # unchanged forever. A review-only pass is therefore a fixpoint: retain
        # the review queue, but do not schedule an identical pass.
        if fresh_candidates == 0 or terminal_decisions == 0:
            if not saturated_pressure or reservoir_maxed:
                result.converged = True
                break
            multiplier = _next_reservoir_multiplier(current=multiplier, saturated=True)
            continue

        # Merges happened: keep escalating while the region stays saturated so it
        # closes fast; relax to the calibrated base once saturation clears.
        if saturated_pressure and not reservoir_maxed:
            multiplier = _next_reservoir_multiplier(current=multiplier, saturated=True)
        elif not saturated_pressure:
            multiplier = 1

    last = result.passes[-1] if result.passes else None
    final_saturated = bool(last and last.saturated_entities > 0)
    final_blind = bool(last and last.blind_entities > 0)
    final_truncated = bool(last and last.candidate_pairs_truncated)
    result.remaining_review = int(last.review if last is not None else 0)
    result.frontier_exhausted = (
        result.converged
        and last is not None
        and last.fresh_candidates == 0
        and not final_truncated
        and not final_saturated
        and not final_blind
    )
    result.complete = (
        result.frontier_exhausted
        and not truncation_seen
        and not activation_gate_blocked_seen
        and result.remaining_review == 0
    )
    return result


def _persist_cycle_pass(
    session: Session,
    *,
    cycle_run_id: uuid.UUID,
    resolution_pass: ResolutionPass,
) -> None:
    """Append one committed-pass manifest to the root before its commit."""

    root = session.get(EntityResolutionRun, cycle_run_id)
    if root is None:
        raise RuntimeError(f"resolution cycle root {cycle_run_id} disappeared")
    cycle = dict((root.metadata_json or {}).get("resolution_cycle") or {})
    passes = list(cycle.get("passes") or [])
    payload = asdict(resolution_pass)
    for key in ("revision_id", "run_id"):
        if payload[key] is not None:
            payload[key] = str(payload[key])
    passes.append(payload)
    root.metadata_json = {
        **dict(root.metadata_json or {}),
        "resolution_cycle": {
            **cycle,
            "state": "running",
            "passes": passes,
            "next_reservoir_multiplier": _next_reservoir_multiplier(
                current=resolution_pass.reservoir_multiplier,
                saturated=resolution_pass.saturated_entities > 0,
            ),
        },
    }
    session.add(root)


__all__ = [
    "FixpointResult",
    "ResolutionPass",
    "next_pass_requires_sql_blocking",
    "resolve_to_fixpoint",
]

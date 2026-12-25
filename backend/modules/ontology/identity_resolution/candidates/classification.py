"""Classification and candidate persistence for one scored pair batch."""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_builders import (
    _new_candidate,
    _outcome_explanation,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_retention import (
    should_persist_decision_candidate,
)
from backend.modules.ontology.identity_resolution.candidates.claim_conflicts import (
    _claims_by_entity,
)
from backend.modules.ontology.identity_resolution.candidates.merge_policy import (
    AUTO_MERGE_BELOW_CONFIDENCE_FLOOR,
    _auto_apply_all_m3_outcomes,
    _component_consensus_auto_apply,
    _review_persistence_enabled,
    auto_merge_min_confidence,
    cannot_link_min_confidence,
)
from backend.modules.ontology.identity_resolution.candidates.pair_policy_cache import (
    PairPolicyCache,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
    BINARY_FS_REVISION_METADATA_KEY,
    BINARY_FS_SCORER_REVISION,
    BinaryFSConfig,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_validation import (
    AutoMergeValidation,
    only_soft_auto_merge_blocks,
    probabilistic_pair_auto_merge_validation,
    shared_claims,
    weak_claim_name_blocks,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_DETERMINISTIC_SQL,
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    RESOLUTION_ENGINE_LLM_JUDGE,
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_dispatch_labels import (
    _source_kind,
    _worst_scoring_backend,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_transaction import (
    active_scoring_transaction,
)
from backend.modules.ontology.identity_resolution.candidates.specialization_policy import (
    specialization_direction_block_reason,
)
from backend.modules.ontology.identity_resolution.common import (
    _entities_by_id,
    persist_candidates_tolerating_retirement,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    SPECIALIZATION_OUTCOMES,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.runs.progress import ResolutionRunProgress
from backend.modules.ontology.identity_resolution.type_scope import (
    TypeCandidateScope,
    rigid_family_keys,
    world_entity_types,
)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.durable_checkpoints import (
        ResolutionCheckpointStore,
    )

AdjudicatePairs = Callable[..., tuple[dict[str, PairResolution], dict[str, str], str | None] | None]
FlushTerminalCandidates = Callable[[list[EntityResolutionCandidate]], int]


@dataclass
class CandidateBatchState:
    """Accumulators and run-scoped source policy shared across scoring batches."""

    candidates: list[EntityResolutionCandidate] = field(default_factory=list)
    stored_candidates: int = 0
    action_totals: Counter = field(default_factory=Counter)
    outcome_totals: Counter = field(default_factory=Counter)
    source_kind_totals: Counter = field(default_factory=Counter)
    auto_merge_blocked_totals: Counter = field(default_factory=Counter)
    review_samples_stored: int = 0
    skipped_missing_entities: int = 0
    skipped_source_contract: int = 0
    entities_loaded: int = 0
    scoreable_pairs: int = 0
    prefiltered_conflict_pairs: int = 0
    scoring_backend: str = ""
    scoring_error: str | None = None
    hard_namespaces: set[str] = field(default_factory=set)
    weak_namespaces: set[str] = field(default_factory=set)
    concrete_identifier_roles: dict[str, dict[str, str]] = field(default_factory=dict)
    concrete_source_asset_conflicts: dict[str, set[str]] = field(default_factory=dict)
    concrete_strategies: dict[str, str] = field(default_factory=dict)
    concrete_property_rules: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    pair_policy_cache: PairPolicyCache | None = None
    registered_world_types: frozenset[str] | None = None
    flush_terminal_candidates: FlushTerminalCandidates | None = None
    streamed_action_totals: Counter = field(default_factory=Counter)
    streamed_decisions_written: int = 0


def score_and_classify_pairs(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    batch_pair_keys: list[str],
    pair_actions: dict[str, str],
    batch_truncated: bool,
    state: CandidateBatchState,
    scope: TypeCandidateScope,
    adjudicate_pairs: AdjudicatePairs,
    progress: ResolutionRunProgress | None = None,
    checkpoint_store: ResolutionCheckpointStore | None = None,
) -> None:
    """Score and classify one bounded batch of pair keys into ``state``."""

    fresh_keys = [key for key in batch_pair_keys if key not in pair_actions]
    if not fresh_keys:
        return
    batch_entity_ids = {uuid.UUID(part) for key in fresh_keys for part in key.split(":")}
    entity_lookup = _entities_by_id(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_type_name=contract.entity_type_name,
        entity_ids=batch_entity_ids,
        comparable_types=None if scope.all_world else frozenset(scope.comparable),
    )
    state.entities_loaded += len(entity_lookup)
    claims_by_entity = _claims_by_entity(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_ids=set(entity_lookup),
    )
    present_keys = {
        key
        for key in fresh_keys
        if all(uuid.UUID(part) in entity_lookup for part in key.split(":"))
    }
    state.skipped_missing_entities += len(set(fresh_keys) - present_keys)
    if state.pair_policy_cache is None:
        state.pair_policy_cache = PairPolicyCache(
            contract=contract,
            roles_by_type=state.concrete_identifier_roles,
            source_asset_conflicts_by_type=state.concrete_source_asset_conflicts,
            strategies_by_type=state.concrete_strategies,
            property_rules_by_type=state.concrete_property_rules,
        )
    pair_policy = state.pair_policy_cache
    conflicts_by_key = pair_policy.hard_identifier_conflicts_by_pair(
        present_keys, entity_lookup, claims_by_entity
    )
    property_conflicts_by_key = pair_policy.property_conflicts_by_pair(present_keys, entity_lookup)
    scoreable_keys = pair_policy.scoreable_pair_keys(present_keys, entity_lookup)
    state.skipped_source_contract += len(present_keys) - len(scoreable_keys)
    if not scoreable_keys:
        return
    # General categorical resolution can discover parent/child facets even when
    # IDs or properties differ. Binary contracts explicitly rule those out, so
    # a known hard conflict has no outcome worth asking a scorer to discover.
    prefiltered_keys = (
        scoreable_keys & (conflicts_by_key.keys() | property_conflicts_by_key.keys())
        if BinaryFSConfig.from_contract_metadata(contract.metadata_json).enabled
        else set()
    )
    adjudication_keys = scoreable_keys - prefiltered_keys
    state.prefiltered_conflict_pairs += len(prefiltered_keys)
    state.scoreable_pairs += len(adjudication_keys)
    pair_outcomes: dict[str, PairResolution] = {}
    pair_backends = dict.fromkeys(prefiltered_keys, RESOLUTION_ENGINE_DETERMINISTIC_SQL)
    scoring_error = None
    if adjudication_keys:
        if progress is not None:
            progress.scoring_total_add(len(adjudication_keys))
        adjudication_ids = {uuid.UUID(part) for key in adjudication_keys for part in key.split(":")}
        with active_scoring_transaction(session):
            adjudicated = adjudicate_pairs(
                session,
                contract=contract,
                entities=[entity_lookup[entity_id] for entity_id in adjudication_ids],
                scoreable_keys=adjudication_keys,
                progress=progress,
                checkpoint_store=checkpoint_store,
            )
        if adjudicated is None:
            raise RuntimeError("Adjudicator returned no result")
        pair_outcomes, scored_backends, scoring_error = adjudicated
        pair_backends.update(scored_backends)
    for backend in pair_backends.values():
        state.scoring_backend = _worst_scoring_backend(state.scoring_backend, backend)
    state.scoring_error = state.scoring_error or scoring_error

    weak_name_blocks = weak_claim_name_blocks(
        entity_lookup=entity_lookup,
        claims_by_entity=claims_by_entity,
        weak_namespaces=state.weak_namespaces,
    )
    family_keys = rigid_family_keys(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_types={entity.entity_type for entity in entity_lookup.values()},
    )
    if state.registered_world_types is None:
        state.registered_world_types = world_entity_types(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
        )
    persisted_candidates: list[EntityResolutionCandidate] = []
    streamed_candidates: list[EntityResolutionCandidate] = []
    for key in fresh_keys:
        if key in pair_actions or key not in scoreable_keys:
            continue
        left_id, right_id = (uuid.UUID(part) for part in key.split(":"))
        left = entity_lookup[left_id]
        right = entity_lookup[right_id]

        shared_weak_claims: set[tuple[str, str]] = set()
        auto_validation = AutoMergeValidation(allowed=False, blocked_reasons=[])
        component_consensus_auto_apply = False
        pair_scoring_backend = pair_backends.get(key, RESOLUTION_ENGINE_LLM_JUDGE)
        conflicts = conflicts_by_key.get(key, [])
        property_conflicts = property_conflicts_by_key.get(key, [])
        resolution = pair_outcomes.get(key) or PairResolution(INSUFFICIENT_CONTEXT, 0.0)
        specialization_block_reason = specialization_direction_block_reason(
            resolution.outcome,
            left_type=left.entity_type,
            right_type=right.entity_type,
            registered_world_types=state.registered_world_types,
        )
        m3_outcome_is_authoritative = (
            pair_scoring_backend == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
            and _auto_apply_all_m3_outcomes(contract)
        )
        if (conflicts or property_conflicts) and resolution.outcome not in SPECIALIZATION_OUTCOMES:
            rationale = (
                "Hard identifiers conflict."
                if conflicts
                else f"Configured properties conflict: {', '.join(property_conflicts)}."
            )
            resolution = PairResolution(DISTINCT, 1.0, rationale)
            action = RESOLUTION_CANDIDATE_CANNOT_LINK
            source_kind = "cannot_link"
            explanation = (
                "Blocked candidate pair cannot merge because hard identifiers conflict."
                if conflicts
                else "Blocked candidate pair cannot merge because configured properties conflict."
            )
        else:
            (
                action,
                source_kind,
                auto_validation,
                shared_weak_claims,
                component_consensus_auto_apply,
            ) = _classify_resolution(
                contract=contract,
                resolution=resolution,
                pair_scoring_backend=pair_scoring_backend,
                left=left,
                right=right,
                left_id=left_id,
                right_id=right_id,
                family_keys=family_keys,
                weak_namespaces=state.weak_namespaces,
                claims_by_entity=claims_by_entity,
                weak_name_blocks=weak_name_blocks,
                specialization_block_reason=specialization_block_reason,
                m3_outcome_is_authoritative=m3_outcome_is_authoritative,
                state=state,
            )
            explanation = _outcome_explanation(
                resolution.outcome, pair_scoring_backend, action=action
            )
            if specialization_block_reason is not None:
                explanation = (
                    "The adjudicator proposed a directional specialization that the "
                    "project type schema rejects; held for operator review."
                )

        state.action_totals[action] += 1
        state.outcome_totals[resolution.outcome] += 1
        state.source_kind_totals[source_kind] += 1
        if action == RESOLUTION_CANDIDATE_REVIEW and not _review_persistence_enabled(contract):
            pair_actions[key] = action
            continue
        candidate = _new_candidate(
            run=run,
            contract=contract,
            pair=key,
            source_entity_id=left_id,
            candidate_entity_id=right_id,
            source_kind=source_kind,
            score=resolution.confidence,
            action=action,
            explanation=explanation,
            evidence={
                "outcome": resolution.outcome,
                "confidence": resolution.confidence,
                "rationale": resolution.rationale,
                "scoring_backend": pair_scoring_backend,
                **_scorer_identity(pair_scoring_backend, resolution),
                "scoring_error": None if key in prefiltered_keys else state.scoring_error,
                "rejected_before_scoring": key in prefiltered_keys,
                "conflicts": conflicts,
                "property_conflicts": property_conflicts,
                "shared_weak_identifier_claims": [
                    {"namespace": namespace, "normalized_value": value}
                    for namespace, value in shared_weak_claims
                ],
                "auto_merge_blocked_reasons": auto_validation.blocked_reasons,
                "specialization_blocked_reason": specialization_block_reason,
                "component_consensus_auto_apply": component_consensus_auto_apply,
                "candidate_pairs_truncated": batch_truncated,
            },
        )
        persist_candidate = should_persist_decision_candidate(
            contract,
            action,
            default_retain_actions={
                RESOLUTION_CANDIDATE_REVIEW,
                RESOLUTION_CANDIDATE_SPECIALIZATION,
            },
        )
        if persist_candidate:
            state.candidates.append(candidate)
            persisted_candidates.append(candidate)
        elif (
            action == RESOLUTION_CANDIDATE_CANNOT_LINK
            and state.flush_terminal_candidates is not None
        ):
            streamed_candidates.append(candidate)
            state.streamed_action_totals[action] += 1
        else:
            state.candidates.append(candidate)
        pair_actions[key] = action
        if action == RESOLUTION_CANDIDATE_REVIEW:
            state.review_samples_stored += 1
    persisted_candidates, dropped = persist_candidates_tolerating_retirement(
        session, candidates=persisted_candidates, run_id=run.id
    )
    state.skipped_missing_entities += dropped
    state.stored_candidates += len(persisted_candidates)
    if streamed_candidates:
        assert state.flush_terminal_candidates is not None
        state.streamed_decisions_written += state.flush_terminal_candidates(streamed_candidates)


def _scorer_identity(backend: str, resolution: PairResolution) -> dict[str, Any]:
    """What produced the verdict, beyond the backend name.

    FS verdicts carry the scorer revision, which is what lets a later run tell a
    rejection the current FS would still reach from one it would not. Judge
    verdicts carry the model that judged, since the default judge model can
    fall back to another when it is unavailable.
    """

    identity: dict[str, Any] = {}
    if backend == RESOLUTION_ENGINE_PROBABILISTIC_FS:
        identity[BINARY_FS_REVISION_METADATA_KEY] = BINARY_FS_SCORER_REVISION
    if resolution.model is not None:
        identity["judge_model"] = resolution.model
    return identity


def _classify_resolution(
    *,
    contract: EntityResolutionContract,
    resolution: PairResolution,
    pair_scoring_backend: str,
    left: Any,
    right: Any,
    left_id: uuid.UUID,
    right_id: uuid.UUID,
    family_keys: dict[str, Any],
    weak_namespaces: set[str],
    claims_by_entity: dict[uuid.UUID, list[Any]],
    weak_name_blocks: dict[tuple[str, str], set[str]],
    specialization_block_reason: str | None,
    m3_outcome_is_authoritative: bool,
    state: CandidateBatchState,
) -> tuple[str, str, AutoMergeValidation, set[tuple[str, str]], bool]:
    shared_weak_claims: set[tuple[str, str]] = set()
    auto_validation = AutoMergeValidation(allowed=False, blocked_reasons=[])
    component_consensus_auto_apply = False
    if specialization_block_reason is not None:
        action = RESOLUTION_CANDIDATE_REVIEW
        source_kind = _source_kind(pair_scoring_backend, "sample")
    elif resolution.outcome == SAME_ENTITY:
        shared_weak_claims = shared_claims(
            left_id,
            right_id,
            namespaces=weak_namespaces,
            claims_by_entity=claims_by_entity,
        )
        auto_validation = probabilistic_pair_auto_merge_validation(
            contract,
            left_entity_type=left.entity_type,
            right_entity_type=right.entity_type,
            same_rigid_family=(
                family_keys.get(left.entity_type) is not None
                and family_keys.get(left.entity_type) == family_keys.get(right.entity_type)
            ),
            shared_weak_claims=shared_weak_claims,
            weak_claim_name_blocks=weak_name_blocks,
        )
        if m3_outcome_is_authoritative:
            left_type_key = family_keys.get(left.entity_type)
            right_type_key = family_keys.get(right.entity_type)
            type_boundary_allowed = (
                left_type_key is not None
                and right_type_key is not None
                and left_type_key[1] == right_type_key[1]
            )
            rigid_blocks = [] if type_boundary_allowed else ["incompatible_identity_type_boundary"]
            auto_validation = AutoMergeValidation(
                allowed=not rigid_blocks,
                blocked_reasons=rigid_blocks,
            )
        component_consensus_auto_apply = (
            pair_scoring_backend == RESOLUTION_ENGINE_LLM_JUDGE
            and contract.strategy == RESOLUTION_STRATEGY_PROBABILISTIC_AUTO
            and _component_consensus_auto_apply(contract, resolution)
            and only_soft_auto_merge_blocks(auto_validation.blocked_reasons)
        )
        # Last word on merging, above every other path including the M3
        # authoritative override and component consensus. A merge is the only
        # irreversible outcome here, so it is the one that needs a floor: the
        # scorer rated "C/FE" against its own China branch at 0.335 and nothing
        # read that number, so the pair merged and bridged two clusters.
        if resolution.confidence < auto_merge_min_confidence(contract):
            auto_validation = AutoMergeValidation(
                allowed=False,
                blocked_reasons=[
                    *auto_validation.blocked_reasons,
                    AUTO_MERGE_BELOW_CONFIDENCE_FLOOR,
                ],
            )
            component_consensus_auto_apply = False
        if auto_validation.allowed or component_consensus_auto_apply:
            action = RESOLUTION_CANDIDATE_AUTO_MERGE
            source_kind = _source_kind(pair_scoring_backend, "auto")
        else:
            state.auto_merge_blocked_totals.update(auto_validation.blocked_reasons)
            action = RESOLUTION_CANDIDATE_REVIEW
            source_kind = _source_kind(pair_scoring_backend, "sample")
    elif resolution.outcome in SPECIALIZATION_OUTCOMES:
        action = RESOLUTION_CANDIDATE_SPECIALIZATION
        source_kind = _source_kind(pair_scoring_backend, "specialization")
    elif resolution.outcome == DISTINCT:
        # Confidence decides, not a boolean. The old switch parked every distinct
        # verdict or none, so a 0.999 "these are different ranks" waited on a
        # human next to a genuine coin-flip.
        held_for_review = resolution.confidence < cannot_link_min_confidence(contract)
        action = (
            RESOLUTION_CANDIDATE_REVIEW if held_for_review else RESOLUTION_CANDIDATE_CANNOT_LINK
        )
        source_kind = _source_kind(pair_scoring_backend, "sample" if held_for_review else "reject")
    else:
        action = RESOLUTION_CANDIDATE_REVIEW
        source_kind = _source_kind(pair_scoring_backend, "sample")
    return (
        action,
        source_kind,
        auto_validation,
        shared_weak_claims,
        component_consensus_auto_apply,
    )

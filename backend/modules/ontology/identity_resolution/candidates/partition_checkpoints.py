"""Durable, restart-safe checkpoints for completed candidate partitions."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_input_custody import (
    candidate_input as _candidate_input,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_input_custody import (
    require_saved_candidate_inputs,
)
from backend.modules.ontology.identity_resolution.candidates.partition_checkpoint_codec import (
    ResolutionPartitionCheckpointError,
    decode_pair_state,
    deserialize_candidate,
    encode_pair_state,
    json_value,
    pair_digest,
    serialize_candidate,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_dispatch_labels import (
    _worst_scoring_backend,
)
from backend.modules.ontology.identity_resolution.common import (
    persist_candidates_tolerating_retirement,
)
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_CANDIDATE_PARTITION,
    ResolutionCheckpointStore,
)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.candidates.classification import (
        CandidateBatchState,
    )
    from backend.modules.ontology.identity_resolution.runs.progress import (
        ResolutionRunProgress,
    )

_PARTITION_SCHEMA = "lodge.entity_resolution.candidate_partition.v1"
_COUNTER_FIELDS = (
    "action_totals",
    "outcome_totals",
    "source_kind_totals",
    "auto_merge_blocked_totals",
    "streamed_action_totals",
)
_SCALAR_FIELDS = (
    "stored_candidates",
    "review_samples_stored",
    "skipped_missing_entities",
    "skipped_source_contract",
    "entities_loaded",
    "streamed_decisions_written",
    "scoreable_pairs",
    "prefiltered_conflict_pairs",
)


@dataclass(frozen=True)
class PartitionStateSnapshot:
    candidate_count: int
    counters: dict[str, Counter[str]]
    scalars: dict[str, int]


@dataclass(frozen=True)
class ProcessedPartition:
    lane_stats: dict[str, Any]
    fresh_pair_count: int


def capture_partition_state(state: CandidateBatchState) -> PartitionStateSnapshot:
    return PartitionStateSnapshot(
        candidate_count=len(state.candidates),
        counters={name: Counter(getattr(state, name)) for name in _COUNTER_FIELDS},
        scalars={name: int(getattr(state, name)) for name in _SCALAR_FIELDS},
    )


def candidate_partition_input_digest(
    *,
    checkpoint_store: ResolutionCheckpointStore,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    lane: str,
    shard_index: int,
    shard_count: int,
    settings: dict[str, Any],
    source_policy: Any,
    scope: Any,
    embedding_safety_cap_multiplier: int,
    embedding_frontier_entity_ids: set[uuid.UUID] | None,
) -> str:
    frontier = (
        None
        if embedding_frontier_entity_ids is None
        else hashlib.sha256(
            b"".join(sorted(entity_id.bytes for entity_id in embedding_frontier_entity_ids))
        ).hexdigest()
    )
    identity = {
        "schema": _PARTITION_SCHEMA,
        "root_run_id": str(checkpoint_store.run_id),
        "project_id": str(run.project_id),
        "contract_id": str(contract.id),
        "contract_version": contract.version,
        "evaluation_graph_revision_id": (run.metadata_json or {}).get(
            "evaluation_graph_revision_id"
        ),
        "lane": lane,
        "shard_index": shard_index,
        "shard_count": shard_count,
        "settings": settings,
        "source_policy": json_value(
            {
                name: getattr(source_policy, name)
                for name in (
                    "blocking_namespaces",
                    "hard_namespaces",
                    "weak_namespaces",
                    "concrete_roles",
                    "concrete_source_asset_conflicts",
                    "concrete_strategies",
                    "blocking_property_rules",
                    "concrete_property_rules",
                )
            }
        ),
        "scope": json_value(
            {
                "all_world": getattr(scope, "all_world", False),
                "comparable": getattr(scope, "comparable", ()),
                "excluded_non_world": getattr(scope, "excluded_non_world", ()),
            }
        ),
        "embedding_safety_cap_multiplier": embedding_safety_cap_multiplier,
        "embedding_frontier_digest": frontier,
    }
    raw = json.dumps(json_value(identity), sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def process_candidate_partition(
    session: Session,
    *,
    checkpoint_store: ResolutionCheckpointStore | None,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    state: CandidateBatchState,
    pair_actions: dict[str, str],
    seen_digests: set[bytes],
    progress: ResolutionRunProgress | None,
    lane: str,
    shard_index: int,
    shard_count: int,
    settings: dict[str, Any],
    source_policy: Any,
    scope: Any,
    embedding_safety_cap_multiplier: int,
    embedding_frontier_entity_ids: set[uuid.UUID] | None,
    scoring_batch_size: int,
    build_pair_result: Callable[[], Any],
    score_batch: Callable[[list[str], bool], None],
    load_excluded_pair_keys: Callable[[set[str]], Collection[str]] | None = None,
) -> ProcessedPartition | None:
    """Restore one complete partition or build, score, and checkpoint it."""

    if lane == "embedding_ann" and "embedding_ann" in (settings.get("blocking_rules") or []):
        from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
            MODEL_REQUESTER_KEY,
            require_contract_encoder,
        )

        require_contract_encoder(
            session,
            settings,
            actor_id=getattr(run, "created_by", None),
            project_id=run.project_id,
            requester_authority=(getattr(run, "metadata_json", None) or {}).get(
                MODEL_REQUESTER_KEY
            ),
            contract_id=contract.id,
            contract_version=contract.version,
        )

    input_digest = (
        candidate_partition_input_digest(
            checkpoint_store=checkpoint_store,
            run=run,
            contract=contract,
            lane=lane,
            shard_index=shard_index,
            shard_count=shard_count,
            settings=settings,
            source_policy=source_policy,
            scope=scope,
            embedding_safety_cap_multiplier=embedding_safety_cap_multiplier,
            embedding_frontier_entity_ids=embedding_frontier_entity_ids,
        )
        if checkpoint_store is not None
        else ""
    )
    restored = load_candidate_partition(
        session,
        checkpoint_store=checkpoint_store,
        input_digest=input_digest,
        run=run,
        contract=contract,
        state=state,
        pair_actions=pair_actions,
        seen_digests=seen_digests,
        progress=progress,
        lane=lane,
        shard_index=shard_index,
        shard_count=shard_count,
    )
    if restored is not None:
        return restored

    before = capture_partition_state(state)
    pair_input = _candidate_input(
        checkpoint_store,
        input_digest,
        build_pair_result,
        session=session,
        run=run,
        contract=contract,
        lane=lane,
    )
    if pair_input is None:
        return None
    pair_keys, lane_stats = pair_input
    persisted_terminal_pair_keys = (
        load_excluded_pair_keys(set(pair_keys)) if load_excluded_pair_keys is not None else ()
    )
    fresh = _fresh_pair_keys(
        pair_keys,
        seen_digests,
        excluded_pair_keys=pair_actions,
        persisted_terminal_pair_keys=persisted_terminal_pair_keys,
    )
    truncated = bool(lane_stats.get("candidate_pairs_truncated"))
    for start in range(0, len(fresh), scoring_batch_size):
        score_batch(fresh[start : start + scoring_batch_size], truncated)
    save_candidate_partition(
        session,
        checkpoint_store=checkpoint_store,
        input_digest=input_digest,
        run=run,
        state=state,
        before=before,
        fresh_pair_keys=fresh,
        pair_actions=pair_actions,
        lane_stats=lane_stats,
        progress=progress,
        lane=lane,
        shard_index=shard_index,
        shard_count=shard_count,
    )
    return ProcessedPartition(
        lane_stats=dict(lane_stats),
        fresh_pair_count=len(fresh),
    )


def load_candidate_partition(
    session: Session,
    *,
    checkpoint_store: ResolutionCheckpointStore | None,
    input_digest: str,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    state: CandidateBatchState,
    pair_actions: dict[str, str],
    seen_digests: set[bytes],
    progress: ResolutionRunProgress | None,
    lane: str,
    shard_index: int,
    shard_count: int,
) -> ProcessedPartition | None:
    if checkpoint_store is None:
        return None
    payload = checkpoint_store.load(
        kind=CHECKPOINT_CANDIDATE_PARTITION,
        input_digest=input_digest,
    )
    if payload is None:
        return None
    if payload.get("schema") != _PARTITION_SCHEMA:
        raise ResolutionPartitionCheckpointError("candidate partition schema is invalid")
    if (
        payload.get("lane") != lane
        or payload.get("shard_index") != shard_index
        or payload.get("shard_count") != shard_count
    ):
        raise ResolutionPartitionCheckpointError("candidate partition identity is invalid")

    require_saved_candidate_inputs(
        session, checkpoint_store, input_digest, run=run, contract=contract, lane=lane
    )
    pairs = decode_pair_state(str(payload.get("results") or ""))
    expected_pairs = int(payload.get("fresh_pair_count") or 0)
    if len(pairs) != expected_pairs:
        raise ResolutionPartitionCheckpointError("candidate partition pair count is invalid")
    for pair_key, action in pairs:
        seen_digests.add(pair_digest(pair_key))
        if action:
            pair_actions[pair_key] = action

    restored_candidates = [
        deserialize_candidate(item, run=run, contract=contract)
        for item in list(payload.get("candidates") or [])
    ]
    persisted_candidates = [
        candidate
        for candidate, item in zip(
            restored_candidates,
            list(payload.get("candidates") or []),
            strict=True,
        )
        if bool(item.get("persisted"))
    ]
    if persisted_candidates:
        retained, dropped = persist_candidates_tolerating_retirement(
            session,
            candidates=persisted_candidates,
            run_id=run.id,
        )
        if dropped or len(retained) != len(persisted_candidates):
            raise ResolutionPartitionCheckpointError(
                "candidate entities changed after the partition checkpoint; "
                "start a fresh resolution run"
            )
    state.candidates.extend(restored_candidates)
    for name, values in dict(payload.get("counter_deltas") or {}).items():
        if name not in _COUNTER_FIELDS:
            raise ResolutionPartitionCheckpointError(f"unknown counter delta {name!r}")
        getattr(state, name).update({str(key): int(value) for key, value in values.items()})
    for name, value in dict(payload.get("scalar_deltas") or {}).items():
        if name not in _SCALAR_FIELDS:
            raise ResolutionPartitionCheckpointError(f"unknown scalar delta {name!r}")
        setattr(state, name, int(getattr(state, name)) + int(value))
    state.scoring_backend = _worst_scoring_backend(
        state.scoring_backend,
        str(payload.get("scoring_backend") or ""),
    )
    state.scoring_error = state.scoring_error or payload.get("scoring_error")

    scoreable_pair_count = int(dict(payload.get("scalar_deltas") or {}).get("scoreable_pairs") or 0)
    if progress is not None:
        progress.partition_restored(
            scoreable_pairs=scoreable_pair_count,
        )
    return ProcessedPartition(
        lane_stats=dict(payload.get("lane_stats") or {}),
        fresh_pair_count=expected_pairs,
    )


def save_candidate_partition(
    session: Session,
    *,
    checkpoint_store: ResolutionCheckpointStore | None,
    input_digest: str,
    run: EntityResolutionRun,
    state: CandidateBatchState,
    before: PartitionStateSnapshot,
    fresh_pair_keys: list[str],
    pair_actions: dict[str, str],
    lane_stats: dict[str, Any],
    progress: ResolutionRunProgress | None,
    lane: str,
    shard_index: int,
    shard_count: int,
) -> None:
    if checkpoint_store is None:
        return
    candidate_delta = state.candidates[before.candidate_count :]
    payload = {
        "schema": _PARTITION_SCHEMA,
        "lane": lane,
        "shard_index": shard_index,
        "shard_count": shard_count,
        "fresh_pair_count": len(fresh_pair_keys),
        "results": encode_pair_state(fresh_pair_keys, pair_actions),
        "candidates": [
            serialize_candidate(candidate, persisted=candidate in session)
            for candidate in candidate_delta
        ],
        "counter_deltas": {
            name: dict(Counter(getattr(state, name)) - before.counters[name])
            for name in _COUNTER_FIELDS
        },
        "scalar_deltas": {
            name: int(getattr(state, name)) - before.scalars[name] for name in _SCALAR_FIELDS
        },
        "scoring_backend": state.scoring_backend,
        "scoring_error": state.scoring_error,
        "lane_stats": json_value(lane_stats),
    }
    checkpoint_store.save(
        kind=CHECKPOINT_CANDIDATE_PARTITION,
        input_digest=input_digest,
        payload=payload,
        row_count=len(fresh_pair_keys),
        metadata={
            "lane": lane,
            "shard_index": shard_index,
            "shard_count": shard_count,
            "run_id": str(run.id),
        },
    )


def _fresh_pair_keys(
    pair_keys: list[str],
    seen_digests: set[bytes],
    *,
    excluded_pair_keys: Collection[str],
    persisted_terminal_pair_keys: Collection[str] = (),
) -> list[str]:
    fresh: list[str] = []
    for pair_key in pair_keys:
        digest = pair_digest(pair_key)
        if digest in seen_digests:
            continue
        seen_digests.add(digest)
        if pair_key in excluded_pair_keys or pair_key in persisted_terminal_pair_keys:
            continue
        fresh.append(pair_key)
    return fresh


__all__ = [
    "PartitionStateSnapshot",
    "ProcessedPartition",
    "ResolutionPartitionCheckpointError",
    "candidate_partition_input_digest",
    "capture_partition_state",
    "load_candidate_partition",
    "process_candidate_partition",
    "save_candidate_partition",
]

"""Contract-config glue between candidate generation and the ANN embedding lane.

Split out of ``candidates.py``. Consumed by ``_probabilistic_candidates_from_db``
(still in ``candidates.py``).
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Collection
from dataclasses import replace
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    CrossProjectSides,
)
from backend.modules.ontology.identity_resolution.candidates.sql_blocking_lane import (
    MAX_SPLINK_CANDIDATE_PAIRS,
)
from backend.modules.ontology.identity_resolution.type_scope import TypeCandidateScope

# Hard bound on the reservoir. It has no thrifty default below this: the
# reservoir is a cheap ANN LIMIT, so lowering it saves no scoring and only
# buys more passes. See _effective_embedding_safety_cap.
_EMBEDDING_SAFETY_CAP_CEILING = 2_000
# Calibrated on encoder-v2 hard-negative checkpoint-1000:
# type-scoped recall@10 is >=0.9988 on the accepted 8k gate and 1.0 on the
# frozen 1k elbow slice. Contracts may still raise this for recall sweeps.
DEFAULT_EMBEDDING_TOP_K = 10
# The frontier is what the M3 adjudicator actually scores, so it -- not the
# reservoir above -- is what a run costs: pairs per pass is roughly
# entities x frontier_k. On a 47k-entity type at frontier_k=5 that is a
# quarter of a million adjudications per pass, which is days of GPU.
DEFAULT_EMBEDDING_FRONTIER_K = 3


def _effective_embedding_safety_cap(settings: dict[str, Any], multiplier: int) -> int:
    """The per-entity ANN reservoir for one blocking pass.

    ``embedding_top_k`` (default 10) is the calibrated base recall@k from the
    encoder eval -- right for the common case. ``multiplier`` (>= 1, escalated by
    the iterative fixpoint controller when a pass saturates) grows the reservoir
    for the dense tail, so a packet of thousands of duplicates is captured in a
    few passes instead of saturating every pass. The reservoir is a cheap ANN
    ``LIMIT`` decoupled from the expensive M3 frontier (``frontier_k``), so a
    larger reservoir buys recall without more scoring. Bounded by the ceiling.
    """

    base = max(int(settings.get("embedding_top_k") or DEFAULT_EMBEDDING_TOP_K), 1)
    return min(
        base * max(int(multiplier), 1),
        _effective_embedding_reservoir_ceiling(settings),
    )


def _effective_embedding_reservoir_ceiling(settings: dict[str, Any]) -> int:
    configured = max(
        int(settings.get("embedding_reservoir_ceiling") or _EMBEDDING_SAFETY_CAP_CEILING),
        1,
    )
    return min(configured, _EMBEDDING_SAFETY_CAP_CEILING)


def _effective_embedding_frontier_k(settings: dict[str, Any]) -> int:
    return min(
        max(int(settings.get("embedding_frontier_k") or DEFAULT_EMBEDDING_FRONTIER_K), 1),
        _EMBEDDING_SAFETY_CAP_CEILING,
    )


def _embedding_candidate_result(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    settings: dict[str, Any],
    scope: TypeCandidateScope | None = None,
    safety_cap_multiplier: int = 1,
    source_frontier_entity_ids: set[uuid.UUID] | None = None,
    excluded_pair_keys: Collection[str] | None = None,
    shard_count: int = 1,
    shard_index: int = 0,
    verified_contexts: set[str] | None = None,
    cross: CrossProjectSides | None = None,
) -> BlockedCandidatePairsResult | None:
    """ANN candidate pairs when the contract enables the embedding lane.

    Returns ``None`` when the lane is disabled; a misconfigured lane
    surfaces in stats instead of failing the run (SQL blocking still
    produced candidates).

    With ``cross`` the run's sources are searched against the neighbour pool
    (a cross-project pass), which reads its decisions itself.
    """

    rules = settings.get("blocking_rules") or []
    if "embedding_ann" not in rules:
        return None
    from backend.modules.ontology.identity_resolution.candidates.embedding_custody import (
        require_contract_model_inputs,
    )
    from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
        MODEL_REQUESTER_KEY,
        require_contract_encoder,
        uses_model_asset,
    )

    require_contract_encoder(
        session,
        settings,
        actor_id=getattr(run, "created_by", None),
        project_id=run.project_id,
        requester_authority=(getattr(run, "metadata_json", None) or {}).get(MODEL_REQUESTER_KEY),
        contract_id=contract.id,
        contract_version=contract.version,
    )
    model_version = str(settings.get("embedding_model_version") or "").strip()
    if not model_version:
        return BlockedCandidatePairsResult(
            pair_keys=[],
            entity_ids=set(),
            stats={"embedding_blocking_skipped": "missing embedding_model_version"},
        )
    from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
        embedding_blocked_candidate_pairs,
    )

    consumed_floor: set[str] = set()
    consumed_export_floor: set[str] = set()
    consumed_schema_markings: set[str] = set()
    verified = verified_contexts if verified_contexts is not None else set()

    def validate_inputs(inputs: list[dict]) -> None:
        from backend.modules.ontology.identity_resolution.candidates import model_input_checkpoints

        digest = model_input_checkpoints.context_digest(
            {
                "project_id": str(run.project_id),
                "model_version": model_version,
                "inputs": sorted(inputs, key=lambda item: item["entity_id"]),
            }
        )
        evidence = require_contract_model_inputs(
            session,
            run=run,
            contract=contract,
            model_inputs=inputs,
            verify_vectors=digest not in verified,
        )
        verified.add(digest)
        consumed_floor.update(evidence["read_tuples"])
        consumed_export_floor.update(evidence["export_tuples"])
        consumed_schema_markings.update(evidence["schema_markings"])

    result = embedding_blocked_candidate_pairs(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_type_name=contract.entity_type_name,
        contract_id=contract.id,
        run=run,
        scope=scope,
        model_version=model_version,
        # Distance is the real recall gate (a calibrated similarity
        # threshold, set per contract from the encoder's eval). top_k is
        # only a per-entity blow-up guard: when it binds, the entity is
        # reported saturated for the iterative pass, not silently
        # truncated. The legacy embedding_top_k key is still honored. The
        # fixpoint controller escalates ``safety_cap_multiplier`` on a
        # saturated pass so dense packets get a larger reservoir next pass.
        safety_cap=_effective_embedding_safety_cap(settings, safety_cap_multiplier),
        frontier_k=_effective_embedding_frontier_k(settings),
        exclude_existing_decisions=cross is None,
        excluded_pair_keys=excluded_pair_keys,
        source_frontier_entity_ids=source_frontier_entity_ids,
        shard_count=shard_count,
        shard_index=shard_index,
        ann_backend=str(settings.get("embedding_ann_backend") or "postgres"),
        ann_base_url=(str(settings.get("embedding_base_url") or "").strip() or None),
        ann_api_key_env=str(settings.get("embedding_api_key_env") or "").strip(),
        ann_batch_size=max(int(settings.get("embedding_ann_batch_size") or 512), 1),
        max_distance=min(max(float(settings.get("embedding_max_distance") or 0.25), 0.0), 1.0),
        max_candidate_pairs=MAX_SPLINK_CANDIDATE_PAIRS,
        validate_model_inputs=validate_inputs if uses_model_asset(settings) else None,
        cross=cross,
    )
    if uses_model_asset(settings):
        result = replace(
            result,
            model_input_floor=sorted(consumed_floor),
            model_input_export_floor=sorted(consumed_export_floor),
            model_input_schema_markings=sorted(consumed_schema_markings),
        )
    result.stats["embedding_reservoir_ceiling"] = _effective_embedding_reservoir_ceiling(settings)
    return result


_EMBEDDING_SUMMED_STATS = frozenset(
    {
        "candidate_pairs",
        "candidate_pairs_returned",
        "saturated_entities",
        "raw_neighbors_considered",
        "within_distance_neighbors",
        "same_component_neighbors_skipped",
        "duplicate_component_neighbors_skipped",
        "existing_decision_neighbors_skipped",
        "frontier_underfilled_components",
        "raw_under_frontier_components",
    }
)
_EMBEDDING_MAX_STATS = frozenset({"ann_total_entities", "ann_embedded_entities"})


def _aggregate_embedding_stats(
    stats: dict[str, Any],
    *,
    values: dict[str, Any],
    totals: Counter[str],
    maxima: Counter[str],
    cache_hits: list[bool],
) -> None:
    for key, value in stats.items():
        if key in {"source", "candidate_pairs_truncated", "embedding_shard_index"}:
            continue
        normalized = key if key.startswith("embedding") else f"embedding_{key}"
        if key in _EMBEDDING_SUMMED_STATS:
            totals[normalized] += int(value or 0)
        elif key in _EMBEDDING_MAX_STATS:
            maxima[normalized] = max(maxima[normalized], int(value or 0))
        elif key == "embedding_ann_cache_hit" and isinstance(value, bool):
            cache_hits.append(value)
        elif key != "embedding_shard_count":
            values[normalized] = value

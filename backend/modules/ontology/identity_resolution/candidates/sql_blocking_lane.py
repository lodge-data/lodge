"""SQL-blocking lane: sharded candidate-pair generation + shared batch limits.

Split out of ``candidates.py``. ``MAX_SPLINK_CANDIDATE_PAIRS`` is also the
shared per-batch cap for the embedding lane (``embedding_lane.py``) and the
scoring-batch size (``_probabilistic_candidates_from_db``, still in
``candidates.py``), so it's defined here as this lane's "true home" and
imported one-way elsewhere.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
    _blocked_candidate_pairs_from_db,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

logger = logging.getLogger(__name__)

MAX_SPLINK_BLOCK_SIZE = 1_000
# Per scoring BATCH, not coverage: generation auto-shards the block-key
# space so every in-scope pair is scored regardless of corpus size, and
# this bounds how many pairs one batch holds in memory at once.
MAX_SPLINK_CANDIDATE_PAIRS = 500_000
MAX_AUTO_BLOCKING_SHARDS = 256


def _sql_blocked_candidate_pairs(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    settings: dict[str, Any],
    weak_namespaces: set[str],
    max_block_size: int,
    max_candidate_pairs: int,
) -> BlockedCandidatePairsResult:
    """SQL blocking, optionally split into recall-safe block-key shards.

    With ``blocking_shards: N`` (default 1) the block-key space is hashed
    into N disjoint shards, each queried with a 1/N slice of the candidate
    budget and unioned. Because shards partition by block key, no block --
    and therefore no candidate pair -- spans two shards, so the union is
    recall-identical to one unsharded query while ensuring every region of
    the key space gets coverage instead of one region eating the budget.
    """

    shards = min(max(int(settings.get("blocking_shards") or 1), 1), 64)
    common: dict[str, Any] = dict(
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_type_name=contract.entity_type_name,
        weak_namespaces=weak_namespaces,
        cannot_link_rules=list(contract.cannot_link_rules or []),
        max_block_size=max_block_size,
    )
    if shards == 1:
        return _blocked_candidate_pairs_from_db(
            session, max_candidate_pairs=max_candidate_pairs, **common
        )

    per_shard = (max_candidate_pairs + shards - 1) // shards
    pair_keys: list[str] = []
    seen: set[str] = set()
    entity_ids: set[uuid.UUID] = set()
    truncated_shards = 0
    aggregate: Counter = Counter()
    for shard_index in range(shards):
        part = _blocked_candidate_pairs_from_db(
            session,
            max_candidate_pairs=per_shard,
            shard_count=shards,
            shard_index=shard_index,
            **common,
        )
        # Name shards and weak-identifier shards partition independently,
        # so a pair justified by both a name block and a weak block can
        # surface in two shards; dedup to match the unsharded SELECT
        # DISTINCT contract.
        for key in part.pair_keys:
            if key not in seen:
                seen.add(key)
                pair_keys.append(key)
        entity_ids |= part.entity_ids
        if part.stats.get("candidate_pairs_truncated"):
            truncated_shards += 1
        for key in (
            "eligible_blocks",
            "name_blocks",
            "weak_identifier_blocks",
            "property_blocks",
        ):
            aggregate[key] += int(part.stats.get(key) or 0)
    return BlockedCandidatePairsResult(
        pair_keys=pair_keys,
        entity_ids=entity_ids,
        stats={
            "source": "sql_blocked_candidate_pairs",
            "blocking_shards": shards,
            "blocking_shards_truncated": truncated_shards,
            "eligible_blocks": aggregate["eligible_blocks"],
            "name_blocks": aggregate["name_blocks"],
            "weak_identifier_blocks": aggregate["weak_identifier_blocks"],
            "property_blocks": aggregate["property_blocks"],
            "candidate_pairs": len(pair_keys),
            "candidate_pairs_returned": len(pair_keys),
            # A shard hitting its slice is the visible per-region signal,
            # mirroring embedding saturation.
            "candidate_pairs_truncated": truncated_shards > 0,
        },
    )


def _blocking_limit(
    settings: dict[str, Any],
    *,
    key: str,
    default: int,
    minimum: int,
    maximum: int,
    coverage_affecting: bool = False,
) -> int:
    """Read a tunable bound, clamping out-of-range values loudly.

    Failing a whole resolution run because a config asked for more than
    the safe maximum is the hostile-cap pattern; clamping keeps the run
    alive. The warning must be honest about what the clamp costs:
    ``max_candidate_pairs`` is a pure batch-memory bound (coverage is
    unaffected), but ``max_block_size`` gates which blocks generate at
    all — clamping it skips larger blocks, a recall impact the operator
    must hear about. Unparseable garbage still raises.
    """

    raw_value = settings.get(key, default)
    try:
        value = int(raw_value)
    except (TypeError, ValueError) as exc:
        raise InvalidResolutionContractError(f"{key} must be an integer") from exc
    clamped = min(max(value, minimum), maximum)
    if clamped != value:
        if coverage_affecting:
            logger.warning(
                "%s=%d exceeds the system ceiling; clamped to %d — blocks "
                "larger than %d members are SKIPPED from candidate "
                "generation (recall impact, surfaced as oversized_blocks)",
                key,
                value,
                clamped,
                clamped,
            )
        else:
            logger.warning(
                "%s=%d is outside [%d, %d]; clamping to %d (batch resource "
                "bound, coverage is unaffected)",
                key,
                value,
                minimum,
                maximum,
                clamped,
            )
    return clamped

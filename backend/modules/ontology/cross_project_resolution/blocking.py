"""Candidate pairs between a source project's records and another project's records.

A cross-project pass runs the contract's own blocking lanes, the same lane code
a within-project pass runs, with the neighbour side pointed at the target
project (``CrossProjectSides``):

* SQL blocks: identical normalised names, shared weak identifiers, and blocking
  property rules, each block expanded across the two sides only;
* ``name_trigram``: the ``pg_trgm`` neighbours at the contract threshold;
* ``name_abbreviation``: one-word labels against the full names they spell;
* ``embedding_ann``: the nearest embeddings within the contract distance,
  through the same frontier, from the target's embeddings.

The source follows its selected branch overlay and the target follows its
owner's Main. Both sides are restricted to unarchived records of their type
that the run's initiator may read: no access tuple, or a tuple in the set
``access.authorize_run`` returned for that side.

A source in a SQL block too large to expand was not compared with every target
sharing that key; it is named in ``oversized_sources`` and never linked
automatically (``ambiguity``). A truncated lane is reported in ``truncated``,
which withholds every automatic link of the run.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
)
from backend.modules.ontology.identity_resolution.candidates.blocking_lanes import (
    EMBEDDING_ANN_RULE,
    BlockingLanes,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    CandidatePool,
    CandidatePools,
    CrossProjectSides,
    concrete_type_scope,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
    pool_embedding_coverage,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    uses_model_asset,
)
from backend.modules.ontology.identity_resolution.candidates.name_abbreviation_lane import (
    NAME_ABBREVIATION_RULE,
)
from backend.modules.ontology.identity_resolution.candidates.name_trigram_blocking import (
    NAME_TRIGRAM_RULE,
    name_trigram_batch_size,
)
from backend.modules.ontology.identity_resolution.candidates.name_trigram_lane import (
    name_trigram_shard_count,
    require_trigram_index,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_orchestration import (
    blocking_shard_count,
    embedding_shard_count,
    sql_blocking_bounds,
)
from backend.modules.ontology.identity_resolution.candidates.source_contract_policy import (
    candidate_source_contract_policy,
)
from backend.modules.ontology.identity_resolution.contracts_blocking import (
    SQL_ONLY_BLOCKING_ERROR,
    blocking_config_requires_semantic_lane,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError
from backend.modules.ontology.read_models.revision import (
    active_entity_graph_revision_id_for_project,
)

Pair = tuple[uuid.UUID, uuid.UUID]

SQL_BLOCKS_LANE = "sql_blocks"
EMBEDDING_LANE = EMBEDDING_ANN_RULE
#: Bind prefix of the target pool; the source pool keeps the lanes' own names.
TARGET_PARAM_PREFIX = "neighbour_"


@dataclass(frozen=True)
class BlockingScope:
    tenant_id: uuid.UUID | None
    source_project_id: uuid.UUID
    target_project_id: uuid.UUID
    source_entity_type: str
    target_entity_type: str
    source_tuple_ids: frozenset[uuid.UUID]
    target_tuple_ids: frozenset[uuid.UUID]

    def source_pool(self) -> CandidatePool:
        return CandidatePool(
            project_id=self.source_project_id,
            scope=concrete_type_scope(self.source_entity_type),
            readable_tuple_ids=self.source_tuple_ids,
        )

    def target_pool(self) -> CandidatePool:
        return CandidatePool(
            project_id=self.target_project_id,
            scope=concrete_type_scope(self.target_entity_type),
            param_prefix=TARGET_PARAM_PREFIX,
            main_only=True,
            readable_tuple_ids=self.target_tuple_ids,
        )

    def cross(self, *, target_revision_id: uuid.UUID | None = None) -> CrossProjectSides:
        return CrossProjectSides(
            source=self.source_pool(),
            neighbour=self.target_pool(),
            neighbour_revision_id=target_revision_id,
        )

    def pools(self) -> CandidatePools:
        return CandidatePools(
            tenant_id=self.tenant_id, source=self.source_pool(), neighbour=self.target_pool()
        )


@dataclass(frozen=True)
class BlockedPairs:
    """``pairs`` maps (source id, target id) to the lanes that proposed the pair."""

    pairs: dict[Pair, frozenset[str]]
    source_count: int
    target_count: int
    #: Source records in a SQL block too large to expand.
    oversized_sources: frozenset[uuid.UUID]
    #: A lane stopped at its pair ceiling, so some candidates were never generated.
    truncated: bool
    #: Fresh pairs each lane added, and the embedding lane's coverage of both pools.
    stats: dict[str, Any]
    elapsed_ms: int


def require_cross_project_blocking(settings: dict[str, Any]) -> None:
    """Refuse a contract whose blocking a cross-project pass cannot run as configured."""

    if blocking_config_requires_semantic_lane(settings):
        raise InvalidResolutionContractError(SQL_ONLY_BLOCKING_ERROR)
    if EMBEDDING_LANE not in (settings.get("blocking_rules") or []):
        return
    if uses_model_asset(settings):
        raise InvalidResolutionContractError(
            "embedding_ann with a Lodge model asset encoder runs within one project: its "
            "inference receipts are authorized per project. Use the project embedder "
            "(embedding_provider: active) for a cross-project link."
        )
    backend = str(settings.get("embedding_ann_backend") or "postgres")
    if backend != "postgres":
        raise InvalidResolutionContractError(
            f"embedding_ann_backend {backend!r} indexes one project at a time; a "
            "cross-project link searches the PostgreSQL embedding index."
        )


def block_cross_project_pairs(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    scope: BlockingScope,
    checkpoint: Callable[[], None] | None = None,
) -> BlockedPairs:
    """Every candidate pair the contract's lanes propose, lane by lane and shard by shard.

    The caller has passed the contract through ``require_cross_project_blocking``.
    ``checkpoint`` (the run's progress probe) is called after each shard, which
    is where a requested cancel stops the run.
    """

    started = time.monotonic()
    settings = dict(contract.splink_blocking_config or {})
    pools = scope.pools()
    source_count, target_count = _record_counts(session, pools)
    collector = _PairCollector(session, pools, checkpoint)
    if source_count and target_count:
        lanes = _lanes(session, run=run, contract=contract, scope=scope, settings=settings)
        _run_lanes(lanes, settings=settings, source_count=source_count, collector=collector)
        collector.stats.update(_embedding_coverage(session, pools, lanes))
    return BlockedPairs(
        pairs={pair: frozenset(lanes) for pair, lanes in collector.pairs.items()},
        source_count=source_count,
        target_count=target_count,
        oversized_sources=frozenset(collector.oversized_sources),
        truncated=collector.truncated,
        stats={"lane_pairs": dict(collector.lane_pairs), **collector.stats},
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )


def _lanes(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    scope: BlockingScope,
    settings: dict[str, Any],
) -> BlockingLanes:
    # The target pool is its owner's Main, so it canonicalises through Main's revision.
    with selected_branch_scope(None):
        target_revision_id = active_entity_graph_revision_id_for_project(
            session, project_id=scope.target_project_id
        )
    max_block_size, _scoring_batch_size = sql_blocking_bounds(settings)
    return BlockingLanes(
        session=session,
        run=run,
        contract=contract,
        settings=settings,
        policy=candidate_source_contract_policy(
            session,
            tenant_id=scope.tenant_id,
            project_id=scope.source_project_id,
            contract=contract,
        ),
        entity_type_name=scope.source_entity_type,
        scope=concrete_type_scope(scope.source_entity_type),
        max_block_size=max_block_size,
        cross=scope.cross(target_revision_id=target_revision_id),
    )


def _run_lanes(
    lanes: BlockingLanes,
    *,
    settings: dict[str, Any],
    source_count: int,
    collector: _PairCollector,
) -> None:
    _max_block_size, scoring_batch_size = sql_blocking_bounds(settings)
    sql_shards = blocking_shard_count(
        settings,
        pair_upper_bound=lanes.sql_pair_upper_bound(),
        scoring_batch_size=scoring_batch_size,
    )
    for index in range(sql_shards):
        collector.add(SQL_BLOCKS_LANE, lanes.sql_shard(index, sql_shards))

    if lanes.trigram_threshold is not None:
        require_trigram_index(lanes.session, source_count)
        trigram_shards = name_trigram_shard_count(source_count, name_trigram_batch_size(settings))
        for index in range(trigram_shards):
            collector.add(NAME_TRIGRAM_RULE, lanes.trigram_shard(index, trigram_shards))

    if lanes.abbreviation_enabled:
        collector.add(NAME_ABBREVIATION_RULE, lanes.abbreviation())

    if lanes.embedding_enabled:
        embedding_shards = embedding_shard_count(settings, source_count=source_count)
        for index in range(embedding_shards):
            collector.add(EMBEDDING_LANE, lanes.embedding_shard(index, embedding_shards))


class _PairCollector:
    """Orients each lane's unordered pairs as (source, target) and merges the lanes."""

    def __init__(
        self,
        session: Session,
        pools: CandidatePools,
        checkpoint: Callable[[], None] | None,
    ) -> None:
        self._session = session
        self._pools = pools
        self._checkpoint = checkpoint
        #: Ids already placed: True for the source pool, False for the target pool,
        #: None for a record in neither (a revision's canonical record of another type).
        self._side: dict[uuid.UUID, bool | None] = {}
        self.pairs: dict[Pair, set[str]] = {}
        self.lane_pairs: dict[str, int] = {}
        self.oversized_sources: set[uuid.UUID] = set()
        self.truncated = False
        self.stats: dict[str, Any] = {}

    def add(self, lane: str, result: BlockedCandidatePairsResult | None) -> None:
        """Merge one shard's pairs, then let the run stop if a cancel was requested."""

        if result is not None:
            self._merge(lane, result)
        if self._checkpoint is not None:
            self._checkpoint()

    def _merge(self, lane: str, result: BlockedCandidatePairsResult) -> None:
        self.oversized_sources.update(result.oversized_source_entity_ids)
        self.truncated = self.truncated or bool(result.stats.get("candidate_pairs_truncated"))
        if "embedding_blocking_skipped" in result.stats:
            self.stats["embedding_blocking_skipped"] = result.stats["embedding_blocking_skipped"]
        self._place(result.entity_ids)
        fresh = 0
        for key in result.pair_keys:
            left, right = (uuid.UUID(part) for part in key.split(":"))
            pair = (left, right) if self._side.get(left) else (right, left)
            # A lane may name a record outside the pools; only a source-to-target pair counts.
            if self._side.get(pair[0]) is not True or self._side.get(pair[1]) is not False:
                continue
            if pair not in self.pairs:
                self.pairs[pair] = set()
                fresh += 1
            self.pairs[pair].add(lane)
        self.lane_pairs[lane] = self.lane_pairs.get(lane, 0) + fresh

    def _place(self, entity_ids: set[uuid.UUID]) -> None:
        """Record which pool each not-yet-placed id belongs to."""

        unplaced = sorted(str(value) for value in entity_ids if value not in self._side)
        if not unplaced:
            return
        source, neighbour = self._pools.source, self._pools.neighbour
        rows = self._session.execute(
            text(f"""
                SELECT e.id, true AS is_source FROM entities e
                WHERE e.id = ANY(CAST(:ids AS uuid[]))
                  AND {source.entity_predicate("e")}
                UNION ALL
                SELECT e.id, false FROM entities e
                WHERE e.id = ANY(CAST(:ids AS uuid[]))
                  AND {neighbour.entity_predicate("e")}
            """),
            {**self._pools.params(), "ids": unplaced},
        ).all()
        for value in unplaced:
            self._side[uuid.UUID(value)] = None
        for row in rows:
            self._side[row.id] = bool(row.is_source)


def _embedding_coverage(
    session: Session, pools: CandidatePools, lanes: BlockingLanes
) -> dict[str, int]:
    """How many of each pool's records the embedding lane could see, once per pass."""

    model_version = str(lanes.settings.get("embedding_model_version") or "").strip()
    if not lanes.embedding_enabled or not model_version:
        return {}
    stats: dict[str, int] = {}
    for prefix, pool in (("", pools.source), ("neighbour_", pools.neighbour)):
        total, embedded = pool_embedding_coverage(
            session,
            pools,
            pool,
            entity_type_name=lanes.entity_type_name,
            model_version=model_version,
        )
        stats[f"embedding_ann_{prefix}total_entities"] = total
        stats[f"embedding_ann_{prefix}embedded_entities"] = embedded
    return stats


def _record_counts(session: Session, pools: CandidatePools) -> tuple[int, int]:
    row = session.execute(
        text(f"""
            SELECT (SELECT count(*) FROM entities s WHERE {pools.source.entity_predicate("s")}),
                   (SELECT count(*) FROM entities t WHERE {pools.neighbour.entity_predicate("t")})
        """),
        pools.params(),
    ).one()
    return row[0], row[1]


__all__ = [
    "EMBEDDING_LANE",
    "SQL_BLOCKS_LANE",
    "BlockedPairs",
    "BlockingScope",
    "block_cross_project_pairs",
    "require_cross_project_blocking",
]

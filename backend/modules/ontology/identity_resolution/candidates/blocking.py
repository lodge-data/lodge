"""SQL-based candidate-pair blocking helpers."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.candidates.blocking_sql import (
    _blocked_pair_rows_sql,
    _blocked_pair_stats_sql,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    CandidatePools,
    CrossProjectSides,
)
from backend.modules.ontology.identity_resolution.candidates.property_blocking import (
    property_block_rules_json,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    TypeCandidateScope,
    candidate_type_scope,
)

logger = logging.getLogger(__name__)


def _empty_blocked_result() -> "BlockedCandidatePairsResult":
    return BlockedCandidatePairsResult(
        pair_keys=[],
        entity_ids=set(),
        stats={
            "source": "sql_blocked_candidate_pairs",
            "eligible_blocks": 0,
            "oversized_blocks": 0,
            "block_candidate_pair_upper_bound": 0,
            "candidate_pairs": 0,
            "candidate_pairs_returned": 0,
            "candidate_pairs_truncated": False,
        },
    )


@dataclass(frozen=True)
class BlockedCandidatePairsResult:
    pair_keys: list[str]
    entity_ids: set[uuid.UUID]
    stats: dict[str, int | bool | str | None]
    model_inputs: list[dict] | None = None
    model_input_floor: list[str] | None = None
    model_input_export_floor: list[str] | None = None
    model_input_schema_markings: list[str] | None = None
    #: Bipartite SQL blocking: source records in a block too large to expand,
    #: so not compared with every neighbour sharing that key.
    oversized_source_entity_ids: frozenset[uuid.UUID] = frozenset()


def _blocked_candidate_pairs_from_db(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    weak_namespaces: set[str],
    cannot_link_rules: list[dict[str, object]] | None = None,
    max_block_size: int,
    max_candidate_pairs: int,
    shard_count: int = 1,
    shard_index: int = 0,
    include_stats: bool = True,
    oversized_bridge_fanout: int = 0,
    scope: TypeCandidateScope | None = None,
    cross: CrossProjectSides | None = None,
) -> BlockedCandidatePairsResult:
    """Build candidate pairs with set-based Postgres blocking.

    ``shard_count``/``shard_index`` restrict the query to one hash-shard of
    the block-key space (block keys, not entity ids, so a block stays
    wholly in one shard and per-shard blocking is recall-exact). The
    default ``shard_count=1`` short-circuits the predicate, leaving the
    unsharded query unchanged.

    Candidates are no longer partitioned by exact type: ``entity_type_name``
    resolves to its comparable rigid family (same DAG root, same person-like
    class, world stratum only) via :func:`candidate_type_scope`, so two entities
    of different-but-comparable types can block together. Non-world scopes
    produce no candidates; pre-stratification projects behave as same-type-only.

    With ``cross`` every block pairs its source records with its neighbour-pool
    records only, and the source records of oversized blocks are reported.
    """

    if max_block_size < 2 or max_candidate_pairs < 1:
        return _empty_blocked_result()

    if scope is None:
        scope = candidate_type_scope(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type=entity_type_name,
        )
    pools = CandidatePools.resolve(
        tenant_id=tenant_id, project_id=project_id, scope=scope, cross=cross
    )
    if pools.is_empty:
        # A non-world scope (operational) is never a
        # resolution candidate.
        return _empty_blocked_result()

    params: dict[str, object] = {
        "weak_namespaces": sorted(weak_namespaces),
        "property_block_rules": property_block_rules_json(cannot_link_rules),
        "max_block_size": max_block_size,
        "pair_limit": max_candidate_pairs + 1,
        "shard_count": shard_count,
        "shard_index": shard_index,
        "oversized_bridge_fanout": max(oversized_bridge_fanout, 0),
        **pools.params(),
    }
    include_oversized_bridges = oversized_bridge_fanout > 0
    rows = session.execute(
        text(
            _blocked_pair_rows_sql(
                bool(weak_namespaces),
                include_oversized_bridges=include_oversized_bridges,
                pools=pools,
            )
        ),
        params,
    ).all()
    oversized_sources: frozenset[uuid.UUID] = frozenset()
    if pools.bipartite:
        oversized_sources = frozenset(
            _coerce_uuid(row.oversized_source_id)
            for row in rows
            if row.oversized_source_id is not None
        )
        rows = [row for row in rows if row.oversized_source_id is None]
    truncated = len(rows) > max_candidate_pairs
    rows = rows[:max_candidate_pairs]
    pair_keys: list[str] = []
    entity_ids: set[uuid.UUID] = set()
    for row in rows:
        pair_keys.append(str(row.pair_key))
        entity_ids.add(_coerce_uuid(row.left_id))
        entity_ids.add(_coerce_uuid(row.right_id))

    if include_stats:
        stats_row = session.execute(
            text(
                _blocked_pair_stats_sql(
                    bool(weak_namespaces),
                    include_oversized_bridges=include_oversized_bridges,
                    pools=pools,
                )
            ),
            params,
        ).one()
        stats: dict[str, int | bool | str] = {
            "source": "sql_blocked_candidate_pairs",
            "eligible_blocks": int(stats_row.eligible_blocks or 0),
            "name_blocks": int(stats_row.name_blocks or 0),
            "weak_identifier_blocks": int(stats_row.weak_identifier_blocks or 0),
            "property_blocks": int(stats_row.property_blocks or 0),
            "oversized_blocks": int(stats_row.oversized_blocks or 0),
            "oversized_name_blocks": int(stats_row.oversized_name_blocks or 0),
            "oversized_weak_identifier_blocks": int(
                stats_row.oversized_weak_identifier_blocks or 0
            ),
            "oversized_property_blocks": int(stats_row.oversized_property_blocks or 0),
            "block_candidate_pair_upper_bound": int(
                stats_row.block_candidate_pair_upper_bound or 0
            ),
            "oversized_bridge_blocks": int(getattr(stats_row, "oversized_bridge_blocks", 0) or 0),
            "oversized_bridge_pair_upper_bound": int(
                getattr(stats_row, "oversized_bridge_pair_upper_bound", 0) or 0
            ),
        }
    else:
        stats = {
            "source": "sql_blocked_candidate_pairs",
            "eligible_blocks": "skipped",
            "name_blocks": "skipped",
            "weak_identifier_blocks": "skipped",
            "property_blocks": "skipped",
            "oversized_blocks": "skipped",
            "oversized_name_blocks": "skipped",
            "oversized_weak_identifier_blocks": "skipped",
            "oversized_property_blocks": "skipped",
            "block_candidate_pair_upper_bound": "skipped",
            "oversized_bridge_blocks": "skipped",
            "oversized_bridge_pair_upper_bound": "skipped",
            "block_stats_skipped": True,
        }

    return BlockedCandidatePairsResult(
        pair_keys=pair_keys,
        entity_ids=entity_ids,
        oversized_source_entity_ids=oversized_sources,
        stats={
            **stats,
            "candidate_pairs": len(pair_keys),
            "candidate_pairs_returned": len(pair_keys),
            "candidate_pairs_truncated": truncated,
            "max_block_size": max_block_size,
            "max_candidate_pairs": max_candidate_pairs,
            "oversized_bridge_fanout": oversized_bridge_fanout,
        },
    )


def estimate_blocked_pair_upper_bound(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    weak_namespaces: set[str],
    cannot_link_rules: list[dict[str, object]] | None = None,
    max_block_size: int,
    scope: TypeCandidateScope | None = None,
    cross: CrossProjectSides | None = None,
) -> int:
    """Cheap aggregate upper bound on blocked pairs (no pair rows fetched).

    Drives auto-sharding: batch count scales with the corpus instead of a
    fixed cap silently truncating coverage.
    """

    if scope is None:
        scope = candidate_type_scope(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type=entity_type_name,
        )
    pools = CandidatePools.resolve(
        tenant_id=tenant_id, project_id=project_id, scope=scope, cross=cross
    )
    if pools.is_empty:
        return 0

    params: dict[str, object] = {
        "weak_namespaces": sorted(weak_namespaces),
        "property_block_rules": property_block_rules_json(cannot_link_rules),
        "max_block_size": max_block_size,
        "shard_count": 1,
        "shard_index": 0,
        **pools.params(),
    }
    stats_row = session.execute(
        text(
            _blocked_pair_stats_sql(
                bool(weak_namespaces),
                include_oversized_bridges=False,
                pools=pools,
            )
        ),
        params,
    ).one()
    return int(stats_row.block_candidate_pair_upper_bound or 0)


def _coerce_uuid(value: object) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))

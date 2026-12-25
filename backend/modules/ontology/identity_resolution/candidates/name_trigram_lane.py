"""Index-assisted fuzzy-name neighbour search for resolution candidates.

For every in-scope source entity the lane asks the ``pg_trgm`` GIN index on
``entities.canonical_name`` for names at or above the contract threshold
(``%`` under a transaction-local ``pg_trgm.similarity_threshold``) and keeps
the ``top_k`` most similar. ``pg_trgm`` lowercases and splits on
non-alphanumerics itself, so the raw column carries the same trigrams as the
normalised name the exact-name lane compares.

Sources are hash-partitioned by entity id into batches of about
``name_trigram_batch_size``; each batch is one bounded statement and one
durable candidate partition, so a resumed run skips finished batches, progress
is written per batch, and each write doubles as the cooperative cancel probe.

Property blocks declared with ``blocking: true`` are intersected here when the
comparison is exact in SQL: plain-text rules without value aliases on string
values that are pure ASCII. A pair whose values differ under that comparison
would be held apart by the same cannot-link rule after adjudication, so
filtering it first spends a neighbour slot and an adjudication on a viable
pair instead. Every other rule is left to the normal conflict check.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    CandidatePools,
    CrossProjectSides,
)
from backend.modules.ontology.identity_resolution.type_scope import TypeCandidateScope
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

LANE = "name_trigram"
# Below this many sources a sequential scan per probe is still quick, so a
# database created without migrations (tests) runs the lane unindexed.
UNINDEXED_SOURCE_LIMIT = 5_000
# One batch is one statement. Generous enough for hub-heavy names at the
# default batch size, short enough that a pathological threshold fails loudly.
STATEMENT_TIMEOUT_MS = 10 * 60 * 1_000


def require_trigram_index(session: Session, source_count: int) -> None:
    """Refuse a large search that would scan the table once per source.

    Migration 0008 creates ``idx_entities_name_trgm``; without a valid trigram
    index on ``canonical_name`` every probe is a sequential scan.
    """

    if source_count <= UNINDEXED_SOURCE_LIMIT:
        return
    indexed = session.execute(
        text(
            """
            SELECT EXISTS (
                SELECT 1
                FROM pg_index i
                JOIN pg_opclass o ON o.oid = ANY(i.indclass::oid[])
                WHERE i.indrelid = 'entities'::regclass
                  AND i.indisvalid
                  AND i.indpred IS NULL
                  AND o.opcname IN ('gin_trgm_ops', 'gist_trgm_ops')
                  AND pg_get_indexdef(i.indexrelid) LIKE '%canonical_name%'
            )
            """
        )
    ).scalar()
    if not indexed:
        raise InvalidResolutionContractError(
            f"name_trigram needs a valid pg_trgm index on entities.canonical_name to search "
            f"{source_count} entities; idx_entities_name_trgm is missing or invalid. An "
            "operator must rebuild it concurrently as a GIN index on canonical_name with "
            "gin_trgm_ops."
        )


def name_trigram_shard_count(source_count: int, batch_size: int) -> int:
    return max(-(-max(source_count, 0) // max(batch_size, 1)), 1)


def intersectable_property_rules(rules: list[dict[str, Any]] | None) -> list[list[str]]:
    """Paths of blocking property rules whose equality SQL can test exactly."""

    paths: list[list[str]] = []
    for rule in rules or []:
        if str(rule.get("kind") or "").strip() != "conflicting_property":
            continue
        if rule.get("blocking") is not True or rule.get("value_aliases"):
            continue
        if str(rule.get("normalization") or "text").strip() != "text":
            continue
        raw = rule.get("path")
        path = (
            [part for part in raw.split(".") if part]
            if isinstance(raw, str)
            else [str(part).strip() for part in raw if str(part).strip()]
            if isinstance(raw, list)
            else []
        )
        if path:
            paths.append(path)
    return paths


def _property_value_sql(alias: str, index: int) -> str:
    # Mirrors ``property_conflicts._normalize(..., "text")`` for ASCII strings:
    # uppercase alphanumerics with every separator removed. Anything else is
    # NULL here, which never excludes a pair.
    raw = f"({alias}.properties::jsonb #>> CAST(:prop_path_{index} AS text[]))"
    return f"""CASE
        WHEN jsonb_typeof({alias}.properties::jsonb #> CAST(:prop_path_{index} AS text[]))
             = 'string'
         AND {raw} ~ '^[ -~]*$'
        THEN NULLIF(upper(regexp_replace({raw}, '[^A-Za-z0-9]+', '', 'g')), '')
    END"""


def name_trigram_pairs_sql(property_paths: list[list[str]], pools: CandidatePools) -> str:
    source_values = "".join(
        f",\n                {_property_value_sql('e', i)} AS prop_{i}"
        for i in range(len(property_paths))
    )
    neighbour_filters = "".join(
        f"\n                  AND (s.prop_{i} IS NULL OR {_property_value_sql('c', i)} IS NULL"
        f" OR {_property_value_sql('c', i)} = s.prop_{i})"
        for i in range(len(property_paths))
    )
    return f"""
        WITH sources AS MATERIALIZED (
            SELECT e.id, e.canonical_name{source_values}
            FROM entities e
            WHERE {pools.source.entity_predicate("e")}
              AND (
                    :shard_count = 1
                    OR (((hashtext(e.id::text) % :shard_count) + :shard_count)
                        % :shard_count) = :shard_index
                  )
        )
        SELECT DISTINCT
            LEAST(s.id, n.id)::text || ':' || GREATEST(s.id, n.id)::text AS pair_key,
            LEAST(s.id, n.id) AS left_id,
            GREATEST(s.id, n.id) AS right_id
        FROM sources s
        CROSS JOIN LATERAL (
            SELECT c.id
            FROM entities c
            WHERE c.canonical_name % s.canonical_name
              AND c.id <> s.id
              AND {pools.neighbour.entity_predicate("c")}{neighbour_filters}
            ORDER BY similarity(c.canonical_name, s.canonical_name) DESC, c.id
            LIMIT :top_k
        ) n
        ORDER BY pair_key
    """


def name_trigram_shard_pairs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    scope: TypeCandidateScope,
    threshold: float,
    top_k: int,
    shard_count: int,
    shard_index: int,
    property_rules: list[dict[str, Any]] | None,
    statement_timeout_ms: int = STATEMENT_TIMEOUT_MS,
    cross: CrossProjectSides | None = None,
) -> BlockedCandidatePairsResult:
    """Pairs for one source batch, under a savepoint-scoped threshold and timeout.

    With ``cross`` the batch's sources are paired with the neighbour pool's
    records only (a cross-project pass).
    """

    paths = intersectable_property_rules(property_rules)
    pools = CandidatePools.resolve(
        tenant_id=tenant_id, project_id=project_id, scope=scope, cross=cross
    )
    params: dict[str, Any] = {
        "top_k": top_k,
        "shard_count": shard_count,
        "shard_index": shard_index,
        **{f"prop_path_{i}": path for i, path in enumerate(paths)},
        **pools.params(),
    }
    started = time.monotonic()
    try:
        with session.begin_nested():
            previous = session.execute(
                text(
                    "SELECT current_setting('statement_timeout'), "
                    "coalesce(current_setting('pg_trgm.similarity_threshold', true), '0.3')"
                )
            ).one()
            session.execute(
                text(
                    "SELECT set_config('statement_timeout', :timeout, true), "
                    "set_config('pg_trgm.similarity_threshold', :threshold, true)"
                ),
                {"timeout": str(int(statement_timeout_ms)), "threshold": str(threshold)},
            )
            rows = session.execute(text(name_trigram_pairs_sql(paths, pools)), params).all()
            session.execute(
                text(
                    "SELECT set_config('statement_timeout', :timeout, true), "
                    "set_config('pg_trgm.similarity_threshold', :threshold, true)"
                ),
                {"timeout": previous[0], "threshold": previous[1]},
            )
    except OperationalError as exc:
        if "statement timeout" not in str(exc):
            raise
        raise InvalidResolutionContractError(
            f"name_trigram batch {shard_index + 1}/{shard_count} exceeded "
            f"{statement_timeout_ms // 1000}s: too many names reach the "
            f"{threshold} similarity threshold. Raise name_trigram_threshold, add a "
            "blocking property rule, or lower name_trigram_batch_size."
        ) from exc
    pair_keys = [str(row.pair_key) for row in rows]
    entity_ids = {_uuid(row.left_id) for row in rows} | {_uuid(row.right_id) for row in rows}
    return BlockedCandidatePairsResult(
        pair_keys=pair_keys,
        entity_ids=entity_ids,
        stats={
            "source": LANE,
            "name_trigram_shard_index": shard_index,
            "name_trigram_shard_count": shard_count,
            "candidate_pairs": len(pair_keys),
            "candidate_pairs_returned": len(pair_keys),
            "candidate_pairs_truncated": False,
            "name_trigram_property_rules_intersected": len(paths),
            "name_trigram_ms": int((time.monotonic() - started) * 1000),
        },
    )


def run_name_trigram_lane(
    *,
    source_count: int,
    batch_size: int,
    process_shard: Callable[[int, int], Any],
    require_index: Callable[[int], None],
    progress: Any,
) -> tuple[int, int]:
    """Drive every source batch; returns ``(shards, fresh pairs added)``.

    ``process_shard(index, count)`` builds, scores, and checkpoints one batch
    and returns the partition result. Progress is written after each batch,
    which is also where a requested cancel stops the run.
    """

    shards = name_trigram_shard_count(source_count, batch_size)
    require_index(source_count)
    if progress is not None:
        progress.operation_start(
            "name_trigram_blocking",
            label="Finding similar names",
            unit="batches",
            total=shards,
        )
    added = 0
    for shard_index in range(shards):
        processed = process_shard(shard_index, shards)
        added += int(getattr(processed, "fresh_pair_count", 0) or 0)
        if progress is not None:
            progress.operation_progress_set(shard_index + 1)
    if progress is not None:
        progress.operation_clear()
    return shards, added


def _uuid(value: object) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))

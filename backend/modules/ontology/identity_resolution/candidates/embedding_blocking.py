"""ANN candidate blocking over entity embeddings (program doc 7C).

Embeddings live in ``entity_embeddings`` (one row per entity and model
version, refreshed idempotently via a rendered-text hash). Blocking
runs cosine KNN per entity inside the project/type/model scope and
emits the same ``BlockedCandidatePairsResult`` shape as SQL blocking,
so scoring backends are unchanged. This is the surface a trained
mention encoder plugs into: the encoder only changes which vectors get
written, never this query path.

The write path (rendering + upserting embeddings) lives in
``embedding_refresh.py``; both re-exported here for import-site
stability.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Collection
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    CandidatePool,
    CandidatePools,
    CrossProjectSides,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_custody import (
    CapturedAnnNeighbors,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_refresh import (
    EmbedTexts,
    refresh_entity_embeddings,
    render_entity_for_embedding,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_scope_sql import (
    branch_scope_sql_params,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_scope_sql import (
    embedding_tenant_predicate_sql as _embedding_tenant_predicate_sql,
)
from backend.modules.ontology.identity_resolution.candidates.postgres_ann import (
    postgres_embedding_neighbors,
)
from backend.modules.ontology.identity_resolution.candidates.remote_ann import (
    remote_embedding_neighbors,
)
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    terminal_decision_pair_keys,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    TypeCandidateScope,
    candidate_type_scope,
)
from backend.modules.ontology.read_models.revision import (
    active_entity_graph_revision_id_for_project,
)

logger = logging.getLogger(__name__)
_EXISTING_DECISION_LOOKUP_BATCH_SIZE = 20_000
# Below this fraction of a type's entities carrying an embedding for the
# active model version, the ANN lane is materially blind: new entities were
# ingested without a follow-up embedding refresh, so they are silently
# absent from every ANN candidate pair. We surface the gap loudly rather
# than let recall quietly rot.
_ANN_COVERAGE_WARN_BELOW = 0.95


def embedding_blocked_candidate_pairs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    contract_id: uuid.UUID | None = None,
    run: EntityResolutionRun | None = None,
    model_version: str,
    safety_cap: int,
    max_distance: float,
    max_candidate_pairs: int,
    shard_count: int = 1,
    shard_index: int = 0,
    ivfflat_probes: int | None = None,
    frontier_k: int | None = None,
    exclude_existing_decisions: bool = False,
    excluded_pair_keys: Collection[str] | None = None,
    source_frontier_entity_ids: set[uuid.UUID] | None = None,
    scope: TypeCandidateScope | None = None,
    ann_backend: str = "postgres",
    ann_base_url: str | None = None,
    ann_api_key_env: str = "",
    ann_batch_size: int = 512,
    validate_model_inputs: Callable[[list[dict]], None] | None = None,
    cross: CrossProjectSides | None = None,
) -> BlockedCandidatePairsResult:
    """Distance-primary candidate pairs: the neighborhood is everything
    within ``max_distance`` (a calibrated similarity threshold, not an
    arbitrary count). ``safety_cap`` is only a per-entity blow-up guard,
    and when it binds we record the entity as *saturated* rather than
    silently dropping the rest of its within-distance neighbors -- those
    surface as a signal for the iterative / transitive-closure pass
    instead of becoming a hidden recall hole.

    With ``cross`` each source's neighbours come from the neighbour pool only
    (another project's Main); the run's own decisions do not govern those
    pairs, so ``exclude_existing_decisions`` must be off.
    """

    if cross is not None and ann_backend != "postgres":
        raise ValueError(
            "a cross-project pass searches the PostgreSQL embedding index; the remote "
            f"ANN backend {ann_backend!r} indexes one project at a time"
        )
    if cross is not None and exclude_existing_decisions:
        raise ValueError("a cross-project pass reads its decisions itself")

    # Retrieve only within-distance neighbors. Applying the calibrated bound
    # inside the indexed lateral search avoids materializing safety_cap rows
    # for every source merely to discard nearly all of them in Python. HNSW's
    # iterative scan preserves filtered-query recall; hitting safety_cap still
    # proves that the bounded neighborhood may contain more rows and therefore
    # marks the source saturated. The optional frontier layer then
    # canonicalizes raw neighbors through the active graph revision and emits
    # only a small number of fresh component-boundary pairs per source
    # component. This keeps a large raw ANN reservoir for recall while keeping
    # expensive M3 scoring bounded.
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
        # A non-world scope never produces candidates.
        return BlockedCandidatePairsResult(
            pair_keys=[],
            entity_ids=set(),
            stats={
                "source": "embedding_ann_candidate_pairs",
                "candidate_pairs": 0,
                "embedding_input_count": 0,
            },
            model_inputs=[] if validate_model_inputs is not None else None,
        )
    active_revision_id = active_entity_graph_revision_id_for_project(
        session,
        project_id=project_id,
    )
    remote_result = None
    model_inputs = None
    rows: Any
    if ann_backend == "remote":
        if not ann_base_url:
            raise ValueError("remote ANN backend requires ann_base_url")
        remote_result = remote_embedding_neighbors(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            model_version=model_version,
            scope=scope,
            active_revision_id=active_revision_id,
            base_url=ann_base_url,
            api_key_env=ann_api_key_env,
            safety_cap=safety_cap,
            max_distance=max_distance,
            batch_size=ann_batch_size,
            shard_count=shard_count,
            shard_index=shard_index,
            source_frontier_entity_ids=source_frontier_entity_ids,
            validate_model_inputs=validate_model_inputs,
        )
        rows = remote_result.rows
        model_inputs = remote_result.model_inputs
    else:
        rows = postgres_embedding_neighbors(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            model_version=model_version,
            scope=scope,
            active_revision_id=active_revision_id,
            safety_cap=safety_cap,
            max_distance=max_distance,
            shard_count=shard_count,
            shard_index=shard_index,
            source_frontier_entity_ids=source_frontier_entity_ids,
            ivfflat_probes=ivfflat_probes,
            include_input_context=validate_model_inputs is not None,
            cross=cross,
        )
        if isinstance(rows, CapturedAnnNeighbors):
            model_inputs = rows.model_inputs
            rows = rows.rows
    if validate_model_inputs is not None:
        assert model_inputs is not None
        validate_model_inputs(model_inputs)

    # Group neighbors by canonical source component. Raw duplicate entities
    # inside an already-merged component share one frontier instead of each
    # burning their own M3 slots.
    by_component: dict[str, list[tuple[str, str, float]]] = {}
    raw_source_neighbors: dict[str, list[tuple[str, float]]] = {}
    for row in rows:
        left_id = str(row.left_id)
        left_canonical_id = str(row.left_canonical_id)
        right_canonical_id = str(row.right_canonical_id)
        distance = float(row.distance)
        by_component.setdefault(left_canonical_id, []).append(
            (left_id, right_canonical_id, distance)
        )
        raw_source_neighbors.setdefault(left_id, []).append((right_canonical_id, distance))
    for neighbors in by_component.values():
        neighbors.sort(key=lambda item: item[2])

    excluded_pair_keys = excluded_pair_keys if excluded_pair_keys is not None else ()
    existing_decision_pair_keys: set[str] = set()
    if exclude_existing_decisions:
        existing_decision_pair_keys = _existing_decision_pair_keys(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=entity_type_name,
            contract_id=contract_id,
            run=run,
            pair_keys={
                _ordered_pair_key(left_canonical_id, right_canonical_id)
                for left_canonical_id, neighbors in by_component.items()
                for _left_id, right_canonical_id, distance in neighbors
                if left_canonical_id != right_canonical_id and distance <= max_distance
            },
        )

    pair_keys: list[str] = []
    seen: set[str] = set()
    entity_ids: set[uuid.UUID] = set()
    saturated: set[str] = (
        {str(entity_id) for entity_id in remote_result.saturated_entity_ids}
        if remote_result is not None
        else set()
    )
    truncated = False
    raw_neighbors = 0
    within_distance_neighbors = 0
    skipped_same_component = 0
    skipped_duplicate_component = 0
    skipped_existing_decision = 0
    frontier_underfilled_components = 0
    raw_under_frontier_components = 0
    for left_id, raw_neighbors_for_source in raw_source_neighbors.items():
        # Every returned neighbor is already within the distance threshold.
        # Reaching the cap means more qualifying neighbors may exist.
        if len(raw_neighbors_for_source) >= safety_cap:
            saturated.add(left_id)

    for left_canonical_id, neighbors in by_component.items():
        raw_neighbors += len(neighbors)
        within_component_neighbors = [n for n in neighbors if n[2] <= max_distance]
        within_distance_neighbors += len(within_component_neighbors)
        if frontier_k is not None and len(neighbors) < frontier_k:
            raw_under_frontier_components += 1
        emitted_for_source = 0
        source_seen_components: set[str] = set()
        for _left_id, right_canonical_id, _distance in within_component_neighbors:
            if left_canonical_id == right_canonical_id:
                skipped_same_component += 1
                continue
            if right_canonical_id in source_seen_components:
                skipped_duplicate_component += 1
                continue
            source_seen_components.add(right_canonical_id)
            pair_key = _ordered_pair_key(left_canonical_id, right_canonical_id)
            if pair_key in excluded_pair_keys or pair_key in existing_decision_pair_keys:
                skipped_existing_decision += 1
                continue
            if pair_key in seen:
                continue
            if len(pair_keys) >= max_candidate_pairs:
                truncated = True
                break
            seen.add(pair_key)
            pair_keys.append(pair_key)
            left, right = pair_key.split(":")
            entity_ids.add(uuid.UUID(left))
            entity_ids.add(uuid.UUID(right))
            emitted_for_source += 1
            if frontier_k is not None and emitted_for_source >= frontier_k:
                break
        if frontier_k is not None and emitted_for_source < frontier_k:
            frontier_underfilled_components += 1
        if truncated:
            break

    # Coverage: how many of the type's live entities actually carry an
    # embedding for this model version. An entity without one cannot appear
    # in any ANN pair, so low coverage is a silent recall hole (new entities
    # ingested without an embedding refresh). Report it and warn loudly. A
    # bipartite pass measures both pools once per pass instead
    # (``pool_embedding_coverage``): the answer is the same for every shard.
    coverage_stats: dict[str, int] = {}
    if not pools.bipartite:
        total_entities, embedded_entities = pool_embedding_coverage(
            session,
            pools,
            pools.source,
            entity_type_name=entity_type_name,
            model_version=model_version,
        )
        coverage_stats = {
            "ann_total_entities": total_entities,
            "ann_embedded_entities": embedded_entities,
        }

    return BlockedCandidatePairsResult(
        pair_keys=pair_keys,
        entity_ids=entity_ids,
        model_inputs=model_inputs,
        stats={
            **({"embedding_input_count": len(model_inputs)} if model_inputs is not None else {}),
            "source": "embedding_ann_candidate_pairs",
            "embedding_model_version": model_version,
            "embedding_safety_cap": safety_cap,
            "embedding_max_distance": str(max_distance),
            "embedding_frontier_k": frontier_k or "disabled",
            "embedding_source_frontier_entities": (
                len(source_frontier_entity_ids) if source_frontier_entity_ids is not None else "all"
            ),
            "embedding_shard_count": shard_count,
            "embedding_shard_index": shard_index,
            "embedding_ivfflat_probes": ivfflat_probes,
            "embedding_ann_backend": ann_backend,
            "embedding_ann_cache_hit": (
                remote_result.cache_hit if remote_result is not None else "not_applicable"
            ),
            "candidate_pairs": len(pair_keys),
            "candidate_pairs_returned": len(pair_keys),
            "candidate_pairs_truncated": truncated,
            # Entities whose within-distance neighborhood exceeded the
            # safety cap -> route to the iterative/collective pass.
            "saturated_entities": len(saturated),
            "raw_neighbors_considered": raw_neighbors,
            "within_distance_neighbors": within_distance_neighbors,
            "same_component_neighbors_skipped": skipped_same_component,
            "duplicate_component_neighbors_skipped": skipped_duplicate_component,
            "existing_decision_neighbors_skipped": skipped_existing_decision,
            "frontier_underfilled_components": frontier_underfilled_components,
            "raw_under_frontier_components": raw_under_frontier_components,
            # ANN recall is only as good as embedding coverage; surface it
            # so a stale/partial refresh is visible, not silent.
            **coverage_stats,
        },
    )


def pool_embedding_coverage(
    session: Session,
    pools: CandidatePools,
    pool: CandidatePool,
    *,
    entity_type_name: str,
    model_version: str,
) -> tuple[int, int]:
    """``(live entities, entities embedded for model_version)`` of one pool; warns when low."""

    tenant_predicate = _embedding_tenant_predicate_sql(pools.tenant_id)
    coverage = session.execute(
        text(
            f"""
            SELECT
              (SELECT count(*) FROM entities e
                 WHERE {pool.entity_predicate("e")}
              ) AS total,
              (SELECT count(DISTINCT em.entity_id) FROM entity_embeddings em
                 JOIN entities embedded_entity ON embedded_entity.id = em.entity_id
                 WHERE {pool.embedding_predicate("em")}
                   AND em.model_version = :model_version
                   AND {tenant_predicate.format(alias="em")}
                   AND {pool.entity_predicate("embedded_entity")}
              ) AS embedded
            """
        ),
        {"model_version": model_version, **pools.params(), **branch_scope_sql_params()},
    ).one()
    total, embedded = int(coverage.total), int(coverage.embedded)
    if total and embedded < total and embedded / total < _ANN_COVERAGE_WARN_BELOW:
        logger.warning(
            "embedding ANN lane for %s is blind to %d of %d live entities in project %s "
            "(%.1f%% embedded for model_version %r); refresh embeddings to "
            "restore recall before trusting resolution coverage",
            entity_type_name,
            total - embedded,
            total,
            pool.project_id,
            100.0 * embedded / total,
            model_version,
        )
    return total, embedded


def _ordered_pair_key(left_id: str, right_id: str) -> str:
    left, right = sorted([left_id, right_id])
    return f"{left}:{right}"


def _existing_decision_pair_keys(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    contract_id: uuid.UUID | None,
    run: EntityResolutionRun | None,
    pair_keys: set[str],
) -> set[str]:
    return terminal_decision_pair_keys(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        contract_id=contract_id,
        run=run,
        pair_keys=pair_keys,
        batch_size=_EXISTING_DECISION_LOOKUP_BATCH_SIZE,
    )


__all__ = [
    "EMBEDDING_DIMENSION",
    "EmbedTexts",
    "embedding_blocked_candidate_pairs",
    "pool_embedding_coverage",
    "refresh_entity_embeddings",
    "render_entity_for_embedding",
]

"""Keep entity embeddings current for ANN-blocked resolution.

The ANN candidate lane blocks on ``entity_embeddings``; an entity ingested or
changed since the last refresh has no current vector and is invisible to it.
Two surfaces keep that from happening, both built on the idempotent
:func:`refresh_entity_embeddings` (it skips entities whose rendered text is
unchanged by hash and normally prunes embeddings of archived entities):

- :func:`refresh_contract_entity_embeddings` -- one contract. The resolution
  run calls this as a preflight so it can never block against a blind ANN lane.
- :func:`reconcile_project_entity_embeddings` -- every ANN contract in a
  project. The worker-backed reconcile job (queued from the admin API or the
  Ontology Studio control tool) and the CLI script both call this off the
  request path, so new/changed/merged entities are embedded proactively rather
  than only at the next resolution run, and the live app never blocks on
  embedding.

Because the refresh is keyed on rendered text, a merged canonical (new aliases/
properties -> new rendering) is re-embedded and the absorbed, now-archived
members are pruned the next time either surface runs.
"""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Callable
from typing import cast

from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    CandidatePool,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
    refresh_entity_embeddings,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
    EmbeddingBatch,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_refresh import (
    EMBEDDING_REFRESH_BATCH,
)
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    LOCAL_PROVIDER,
    effective_embedding_provider,
    entity_embedder_from_blocking_config,
)

logger = logging.getLogger(__name__)
REMOTE_EMBEDDING_REFRESH_BATCH = 16


def embedding_refresh_batch_size(blocking_config: dict | None) -> int:
    config = blocking_config or {}
    configured = config.get("embedding_batch_size")
    if isinstance(configured, int) and not isinstance(configured, bool):
        return configured
    if effective_embedding_provider(config) == LOCAL_PROVIDER:
        return EMBEDDING_REFRESH_BATCH
    return REMOTE_EMBEDDING_REFRESH_BATCH


def contract_uses_embedding_ann(contract: EntityResolutionContract) -> bool:
    rules = (contract.splink_blocking_config or {}).get("blocking_rules") or []
    return "embedding_ann" in rules


def refresh_contract_entity_embeddings(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract: EntityResolutionContract,
    actor_id: uuid.UUID | None = None,
    requester_authority: dict | None = None,
    batch_checkpoint: Callable[[], None] | None = None,
    prune_archived: bool = True,
    on_batch: Callable[[dict[str, int]], None] | None = None,
    pool: CandidatePool | None = None,
) -> dict[str, int] | None:
    """Embed new/changed entities for one contract's ANN lane (idempotent).

    Returns the refresh stats, or ``None`` when this contract does not use
    ``embedding_ann`` or does not declare an encoder. When ANN is configured but
    the encoder is not, we log loudly rather than silently leave the lane blind.

    ``pool`` refreshes one side of a cross-project pass instead of the
    contract's own type: that pool's type scope and readable records, in
    ``project_id`` (the caller selects the pool's branch scope).

    The contract is read once, up front: each batch commits, which expires it,
    and a caller in another branch scope (a cross-project target's Main) could
    not reload a branch-owned contract.
    """

    if not contract_uses_embedding_ann(contract):
        return None
    blocking_config = contract.splink_blocking_config
    entity_type_name = contract.entity_type_name
    built = entity_embedder_from_blocking_config(
        blocking_config,
        session=session,
        actor_id=actor_id,
        requester_authority=requester_authority,
        project_id=project_id,
        contract_id=getattr(contract, "id", None),
        contract_version=getattr(contract, "version", None),
    )
    if built is None:
        logger.warning(
            "embedding_ann blocking is configured for %s but no encoder is set "
            "(embedding_model/embedding_model_version); cannot refresh embeddings, "
            "so newly ingested entities stay invisible to the ANN lane",
            entity_type_name,
        )
        return None
    embed_texts, model_version = built
    if batch_checkpoint is not None:
        configured_embed_texts = embed_texts

        def embed_texts(
            texts: list[str], *, source_refs: list[dict] | None = None
        ) -> list[list[float]] | EmbeddingBatch:
            batch_checkpoint()
            if source_refs is None:
                return configured_embed_texts(texts)
            return cast(Callable[..., list[list[float]] | EmbeddingBatch], configured_embed_texts)(
                texts, source_refs=source_refs
            )

    stats = refresh_entity_embeddings(
        session,
        embed_texts,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        model_version=model_version,
        batch_size=embedding_refresh_batch_size(blocking_config),
        commit_per_batch=True,
        prune_archived=prune_archived,
        on_batch=on_batch,
        pool=pool,
    )
    logger.info(
        "entity embedding refresh for %s (model_version=%s): "
        "embedded=%d skipped=%d removed=%d of %d entities",
        entity_type_name,
        model_version,
        int(stats.get("embedded", 0)),
        int(stats.get("skipped", 0)),
        int(stats.get("removed", 0)),
        int(stats.get("entities", 0)),
    )
    return stats


def run_resolution_embedding_preflight(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract: EntityResolutionContract,
    actor_id: uuid.UUID | None = None,
    requester_authority: dict | None = None,
    batch_checkpoint: Callable[[], None] | None = None,
    on_batch: Callable[[dict[str, int]], None] | None = None,
    pool: CandidatePool | None = None,
) -> dict[str, int] | None:
    """Refresh ANN coverage unless an out-of-band reconcile already did so."""

    if os.environ.get("LODGE_SKIP_EMBEDDING_PREFLIGHT"):
        return None
    return refresh_contract_entity_embeddings(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        contract=contract,
        actor_id=actor_id,
        requester_authority=requester_authority,
        batch_checkpoint=batch_checkpoint,
        prune_archived=False,
        on_batch=on_batch,
        pool=pool,
    )


def reconcile_project_entity_embeddings(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    requester_authority: dict | None = None,
    batch_checkpoint: Callable[[], None] | None = None,
    on_contract_start: Callable[[str, int, int], None] | None = None,
    on_contract_complete: Callable[[str, dict[str, int] | None], None] | None = None,
) -> dict[str, dict[str, int]]:
    """Refresh embeddings for every enabled ANN contract in the project.

    The proactive companion to the resolution preflight: the reconcile worker
    runs this off the request path so embeddings stay current as the graph grows
    and merges, without the live app blocking on embedding. Returns
    per-entity-type refresh stats for the contracts that were refreshed.

    ``batch_checkpoint`` runs before every embedding batch and may raise to
    abort; ``on_contract_start`` / ``on_contract_complete`` report which object
    type is being worked and what it cost. The worker-backed job uses all three
    for cooperative cancellation and operator-visible progress. Every one is
    optional, so the CLI keeps its plain synchronous behavior.
    """

    contracts = list(
        session.exec(
            select(EntityResolutionContract)
            .where(col(EntityResolutionContract.project_id) == project_id)
            .where(col(EntityResolutionContract.enabled).is_(True))
            .order_by(col(EntityResolutionContract.entity_type_name))
        ).all()
    )
    results: dict[str, dict[str, int]] = {}
    total = len(contracts)
    for index, contract in enumerate(contracts):
        if on_contract_start is not None:
            on_contract_start(contract.entity_type_name, index, total)
        # refresh_contract_entity_embeddings no-ops (returns None) for non-ANN
        # contracts and ones without an encoder, so the loop need not pre-filter.
        stats = refresh_contract_entity_embeddings(
            session,
            tenant_id=tenant_id if tenant_id is not None else contract.tenant_id,
            project_id=project_id,
            contract=contract,
            actor_id=actor_id,
            requester_authority=(requester_authority or {}).get(str(contract.id)),
            batch_checkpoint=batch_checkpoint,
        )
        if stats is not None:
            results[contract.entity_type_name] = stats
        if on_contract_complete is not None:
            on_contract_complete(contract.entity_type_name, stats)
    return results


__all__ = [
    "contract_uses_embedding_ann",
    "reconcile_project_entity_embeddings",
    "refresh_contract_entity_embeddings",
    "run_resolution_embedding_preflight",
]

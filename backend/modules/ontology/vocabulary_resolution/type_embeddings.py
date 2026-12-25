"""Embedding-similarity fallback for open-vocabulary -> defined-type resolution.

The string/alias resolver (``resolve_*_surface``) misses SEMANTIC matches --
"firm" -> "organization", "doctor" -> "physician" -- because ``SequenceMatcher``
scores character overlap, not meaning. This module adds an embedding fallback:
embed the raw extracted surface and the project's candidate type definitions with
the same M2 encoder used for entity vectors, and resolve to the nearest type whose
cosine clears a calibrated threshold.

It is computed **on the fly** (no precomputed table): the defined-type set is
small, and rendered type vectors are cached per document via a shared context, so
each type is embedded once per extraction pass. A precomputed type-definition
embedding table is the efficiency optimization to add once the signal is validated
on the encoder environment; the resolver seam does not change when that lands.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

from backend.core.ontology.branch_visibility import owned_by_clause

if TYPE_CHECKING:
    from sqlmodel import Session

EmbedTexts = Callable[[list[str]], list[list[float]]]

# Calibratable. Cosine over the M2 encoder runs high for related strings, so this
# is deliberately above the encoder's "vaguely related" floor and is meant to be
# tuned against a labeled type set on the encoder env before it is relied on.
DEFAULT_TYPE_EMBEDDING_THRESHOLD = 0.85

EMBEDDING_MATCH_REASON = "embedding"


def render_entity_type_for_embedding(
    *,
    name: str,
    display_name: str | None,
    description: str | None,
    aliases: list[str] | None,
) -> str:
    """Render an entity type definition into the text the encoder embeds."""

    alias_str = ", ".join(sorted(a for a in (aliases or []) if str(a).strip()))
    parts = [f"{display_name or name} ({name})"]
    if description:
        parts.append(str(description).strip())
    if alias_str:
        parts.append(f"aliases: {alias_str}")
    return ": ".join(parts) if len(parts) == 1 else " | ".join(parts)


def render_relationship_type_for_embedding(
    *,
    name: str,
    display_name: str | None,
    description: str | None,
    aliases: list[str] | None,
    from_entity_type: str | None,
    to_entity_type: str | None,
) -> str:
    """Render a relationship type definition into the text the encoder embeds."""

    alias_str = ", ".join(sorted(a for a in (aliases or []) if str(a).strip()))
    endpoints = f"{from_entity_type or '*'} -> {to_entity_type or '*'}"
    parts = [f"{display_name or name} ({name})", endpoints]
    if description:
        parts.append(str(description).strip())
    if alias_str:
        parts.append(f"aliases: {alias_str}")
    return " | ".join(parts)


def _cosine(left: list[float], right: list[float]) -> float:
    dot = 0.0
    norm_left = 0.0
    norm_right = 0.0
    for a, b in zip(left, right):
        dot += a * b
        norm_left += a * a
        norm_right += b * b
    if norm_left == 0.0 or norm_right == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_left) * math.sqrt(norm_right))


@dataclass
class TypeEmbeddingContext:
    """Per-document encoder + vector cache for the type-resolution fallback.

    Built once per extraction pass and threaded into every ``resolve_*_surface``
    call, so each defined-type definition is embedded only once even though the
    resolver is invoked per extracted entity/relationship.
    """

    embed_texts: EmbedTexts
    entity_threshold: float = DEFAULT_TYPE_EMBEDDING_THRESHOLD
    relationship_threshold: float = DEFAULT_TYPE_EMBEDDING_THRESHOLD
    _cache: dict[str, list[float]] = field(default_factory=dict, repr=False)

    def _embed(self, texts: list[str]) -> list[list[float]]:
        ordered_missing = [t for t in dict.fromkeys(texts) if t not in self._cache]
        if ordered_missing:
            vectors = self.embed_texts(ordered_missing)
            # A short/partial encoder response would otherwise silently cache a
            # prefix and KeyError on the missing tail mid-extraction; fail loud.
            if len(vectors) != len(ordered_missing):
                raise ValueError(
                    f"encoder returned {len(vectors)} vectors for {len(ordered_missing)} inputs"
                )
            for text, vector in zip(ordered_missing, vectors):
                self._cache[text] = list(vector)
        return [self._cache[text] for text in texts]

    def best_match(
        self,
        *,
        raw_surface: str,
        rendered_by_name: dict[str, str],
        threshold: float,
    ) -> tuple[str, float] | None:
        """Nearest rendered candidate to ``raw_surface`` whose cosine >= threshold.

        Returns ``(type_name, cosine)`` or ``None`` when nothing clears the gate.
        """

        if not raw_surface.strip() or not rendered_by_name:
            return None
        names = list(rendered_by_name)
        vectors = self._embed([raw_surface, *(rendered_by_name[name] for name in names)])
        raw_vector = vectors[0]
        best_name: str | None = None
        best_cosine = threshold
        for name, vector in zip(names, vectors[1:]):
            cosine = _cosine(raw_vector, vector)
            if cosine >= best_cosine:
                best_cosine = cosine
                best_name = name
        return (best_name, best_cosine) if best_name is not None else None


def warm_type_embedding_cache(
    session: "Session",
    *,
    context: TypeEmbeddingContext,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    model_version: str,
) -> int:
    """Seed the per-pass context cache from the persistent embedding table.

    Renders every live type definition once, loads cached vectors for this
    encoder version, seeds hash-matching hits into ``context._cache``, embeds
    the misses in ONE encoder batch, and upserts them. Steady state:
    O(types) encoder calls per VOCABULARY CHANGE instead of per document.
    Returns the number of renders embedded (cache misses).
    """

    import hashlib

    from sqlmodel import col, select

    from backend.core.ontology.branch_scope import current_project_branch_id
    from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
    from backend.models.knowledge.ontology_type_embeddings import (
        TYPE_EMBEDDING_KIND_ENTITY,
        TYPE_EMBEDDING_KIND_RELATIONSHIP,
        OntologyTypeEmbedding,
    )
    from backend.models.knowledge.relationship_type_definitions import (
        RelationshipTypeDefinition,
    )

    def _scoped(stmt, model):
        stmt = stmt.where(col(model.project_id) == project_id)
        if tenant_id is None:
            return stmt.where(col(model.tenant_id).is_(None))
        return stmt.where(col(model.tenant_id) == tenant_id)

    renders: dict[tuple[str, str], str] = {}
    for row in session.exec(_scoped(select(EntityTypeDefinition), EntityTypeDefinition)).all():
        if row.deprecated_at is not None:
            continue
        renders[(TYPE_EMBEDDING_KIND_ENTITY, row.name)] = render_entity_type_for_embedding(
            name=row.name,
            display_name=row.display_name,
            description=row.description,
            aliases=row.type_aliases,
        )
    for row in session.exec(
        _scoped(select(RelationshipTypeDefinition), RelationshipTypeDefinition)
    ).all():
        if row.deprecated_at is not None:
            continue
        renders[(TYPE_EMBEDDING_KIND_RELATIONSHIP, row.name)] = (
            render_relationship_type_for_embedding(
                name=row.name,
                display_name=row.display_name,
                description=row.description,
                aliases=row.predicate_aliases,
                from_entity_type=row.from_entity_type,
                to_entity_type=row.to_entity_type,
            )
        )
    if not renders:
        return 0

    hashes = {
        key: hashlib.sha256(text.encode("utf-8")).hexdigest() for key, text in renders.items()
    }
    cached = {
        (row.kind, row.type_name): row
        for row in session.exec(
            _scoped(select(OntologyTypeEmbedding), OntologyTypeEmbedding).where(
                col(OntologyTypeEmbedding.model_version) == model_version
            )
        ).all()
    }
    misses: list[tuple[str, str]] = []
    for key, text in renders.items():
        row = cached.get(key)
        if row is not None and row.render_hash == hashes[key] and row.embedding:
            # Hash-matched hit: seed the in-memory cache, no encoder call.
            context._cache[text] = [float(v) for v in row.embedding]
        else:
            misses.append(key)
    if not misses:
        return 0

    miss_texts = [renders[key] for key in misses]
    vectors = context.embed_texts(miss_texts)
    if len(vectors) != len(miss_texts):
        raise ValueError(f"encoder returned {len(vectors)} vectors for {len(miss_texts)} inputs")
    # Race-safe Core upsert: parallel extraction workers warm the same cold
    # cache concurrently, and a plain ORM insert loses the race with an
    # IntegrityError that would abort the LOSER'S whole document (discarding
    # its paid extraction). ON CONFLICT DO UPDATE converges instead; values
    # are sorted by key for deterministic lock order across overlapping warms.
    # The Core path also bypasses the ambient-tenant ORM stamp - tenant is
    # stamped explicitly here, per the bulk-insert convention.
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from backend.models.base import new_uuid, utcnow

    now = utcnow()
    values = []
    for key, text, vector in sorted(zip(misses, miss_texts, vectors), key=lambda item: item[0]):
        as_list = [float(v) for v in vector]
        context._cache[text] = as_list
        values.append(
            {
                "id": new_uuid(),
                "created_at": now,
                "updated_at": now,
                "tenant_id": tenant_id,
                "project_id": project_id,
                "project_branch_id": current_project_branch_id(),
                "kind": key[0],
                "type_name": key[1],
                "render_hash": hashes[key],
                "model_version": model_version,
                "embedding": as_list,
            }
        )
    upsert = pg_insert(OntologyTypeEmbedding).values(values)
    session.execute(
        upsert.on_conflict_do_update(
            constraint="uq_ontology_type_embeddings_scope",
            set_={
                "render_hash": upsert.excluded.render_hash,
                "embedding": upsert.excluded.embedding,
                "updated_at": now,
            },
        )
    )
    # Hygiene: renamed/deleted definitions leave orphan rows behind; clear
    # them for this scope + encoder version in one statement.
    from sqlalchemy import delete as sa_delete
    from sqlalchemy import tuple_ as sa_tuple

    orphan_stmt = (
        sa_delete(OntologyTypeEmbedding)
        .where(col(OntologyTypeEmbedding.project_id) == project_id)
        .where(col(OntologyTypeEmbedding.model_version) == model_version)
        .where(
            sa_tuple(col(OntologyTypeEmbedding.kind), col(OntologyTypeEmbedding.type_name)).not_in(
                list(renders.keys())
            )
        )
    )
    orphan_stmt = orphan_stmt.where(
        owned_by_clause(OntologyTypeEmbedding, current_project_branch_id())
    )
    if tenant_id is None:
        orphan_stmt = orphan_stmt.where(col(OntologyTypeEmbedding.tenant_id).is_(None))
    else:
        orphan_stmt = orphan_stmt.where(col(OntologyTypeEmbedding.tenant_id) == tenant_id)
    session.execute(orphan_stmt)
    session.flush()
    return len(misses)


def project_type_embedding_context(
    session: "Session",
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_threshold: float = DEFAULT_TYPE_EMBEDDING_THRESHOLD,
    relationship_threshold: float = DEFAULT_TYPE_EMBEDDING_THRESHOLD,
) -> TypeEmbeddingContext | None:
    """Build the type-resolution embedding context from the project's M2 encoder.

    The encoder is configured per entity-resolution contract; every contract in a
    project shares the project's M2 encoder, so the oldest enabled contract that
    declares one supplies the embedder (ordered by ``created_at`` so the choice is
    deterministic across runs). Returns ``None`` when no contract configures an
    encoder -- the resolvers then use string/alias matching only (their
    pre-embedding behavior), so binding never hard-depends on the encoder.
    """

    from sqlmodel import col, select

    from backend.models.knowledge.identity_resolution import EntityResolutionContract
    from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
        EmbeddingBatch,
    )
    from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
        entity_embedder_from_blocking_config,
    )

    stmt = (
        select(EntityResolutionContract)
        .where(
            col(EntityResolutionContract.project_id) == project_id,
            col(EntityResolutionContract.enabled).is_(True),
        )
        .order_by(col(EntityResolutionContract.created_at))
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == tenant_id)
    for contract in session.exec(stmt).all():
        # session is required for the "active" embedding provider: it resolves
        # the project's configured embedder (credentials fresh at embed time).
        # Without it, active-provider contracts silently yield no context and
        # the type-resolution fallback degrades to string matching only.
        built = entity_embedder_from_blocking_config(
            contract.splink_blocking_config, session=session
        )
        if built is not None:
            embed_texts, model_version = built

            def embed_vectors(texts: list[str]) -> list[list[float]]:
                result = embed_texts(texts)
                if isinstance(result, EmbeddingBatch):
                    raise ValueError("Text-only type embeddings cannot discard source receipts")
                return result

            context = TypeEmbeddingContext(
                embed_texts=embed_vectors,
                entity_threshold=entity_threshold,
                relationship_threshold=relationship_threshold,
            )
            warm_type_embedding_cache(
                session,
                context=context,
                tenant_id=tenant_id,
                project_id=project_id,
                model_version=str(model_version),
            )
            return context
    return None


__all__ = [
    "warm_type_embedding_cache",
    "DEFAULT_TYPE_EMBEDDING_THRESHOLD",
    "EMBEDDING_MATCH_REASON",
    "EmbedTexts",
    "TypeEmbeddingContext",
    "project_type_embedding_context",
    "render_entity_type_for_embedding",
    "render_relationship_type_for_embedding",
]

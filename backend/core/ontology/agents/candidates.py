"""Candidate search helpers for semantic ontology resolution."""

from __future__ import annotations

import re
import uuid
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any, Optional

from sqlmodel import col, select

from backend.core.embeddings.base import EmbeddingProvider
from backend.core.vectors.base import VectorRecord, VectorStore
from backend.core.vectors.collections import ENTITY_VECTOR_COLLECTION
from backend.models.knowledge.entities import Entity

if TYPE_CHECKING:
    from backend.models.knowledge.entity_profiles import EntityProfile

_WS_RE = re.compile(r"\s+")
_LEGAL_NAME_PUNCT_RE = re.compile(r"[^a-z0-9&]+")
_DIRECT_NAME_VARIANT_THRESHOLD = 0.9


def comparable_types_or_none(
    session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    entity_type: str,
) -> Optional[frozenset[str]]:
    """The scoped type's comparable rigid family, or ``None`` for no widening.

    Bridges the agentic resolver to the shared type-scope policy: a concrete
    world type resolves to its family (so a parish surfaces an organization);
    the wildcard, pre-stratification, and unregistered cases collapse to
    ``None`` (unchanged exact-type behaviour, no cross-type widening).
    """

    from backend.modules.ontology.identity_resolution.type_scope import (
        AllWorld,
        comparable_entity_types,
    )

    comparable = comparable_entity_types(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type,
    )
    if isinstance(comparable, AllWorld):
        return None
    # A same-type-only family (pre-stratification / unregistered) keeps the
    # existing exact-type filter path -- widening to {itself} is a no-op, and
    # None avoids the extra post-filter work.
    normalized = str(entity_type or "").strip().lower()
    if comparable == frozenset({normalized}):
        return None
    return comparable


def _entity_vector_store(
    vectors: VectorStore,
    embedder: EmbeddingProvider,
) -> VectorStore:
    collection = getattr(vectors, "collection", None)
    if callable(collection):
        return collection(ENTITY_VECTOR_COLLECTION, embedder.dimension())
    return vectors


def _normalize_entity_name(value: str) -> str:
    value = _LEGAL_NAME_PUNCT_RE.sub(" ", value.lower())
    return _WS_RE.sub(" ", value.strip().lower())


def _entity_name_similarity(left: str, right: str) -> float:
    """General lexical recall score for same-type resolution candidates.

    This is not an identity decision. It only decides whether the existing
    entity should be shown to the LLM/review path. Identity still goes through
    governed resolution because exact or near-exact names can be distinct people
    or organizations.
    """

    left_normalized = _normalize_entity_name(left)
    right_normalized = _normalize_entity_name(right)
    if not left_normalized or not right_normalized:
        return 0.0
    if left_normalized == right_normalized:
        return 1.0
    left_tokens = set(left_normalized.split())
    right_tokens = set(right_normalized.split())
    if not left_tokens or not right_tokens:
        return 0.0
    intersection = left_tokens & right_tokens
    union = left_tokens | right_tokens
    token_containment = len(intersection) / min(len(left_tokens), len(right_tokens))
    token_jaccard = len(intersection) / len(union)
    sequence_ratio = SequenceMatcher(None, left_normalized, right_normalized).ratio()
    return max(sequence_ratio, (0.65 * token_containment) + (0.35 * token_jaccard))


def _entity_to_embed_text(entity: Entity, profile: "EntityProfile | None" = None) -> str:
    """Build searchable text from the consolidated profile when available.

    Every profile property remains searchable via embedding similarity.
    "John Smith, person, role: math teacher, affiliation: Lincoln Elementary,
     department: Grade 5, location: District 5, Madison WI"
    -> matches queries like "teacher from Lincoln" or "District 5 math"
    """
    if profile is None:
        profile = getattr(entity, "_lodge_entity_profile", None)
    display_name = profile.display_name if profile is not None else entity.canonical_name
    summary = profile.summary if profile is not None else entity.context_summary
    raw_props = (
        profile.profile_properties
        if profile is not None and isinstance(profile.profile_properties, dict)
        else entity.properties
    )
    parts = [f"{display_name} ({entity.entity_type})"]
    # Aliases are a sorted set, so the canonical name is not first; skip it by value.
    other_aliases = [alias for alias in entity.aliases or [] if alias != entity.canonical_name]
    if other_aliases:
        parts.append(f"also known as: {', '.join(other_aliases[:4])}")
    props = raw_props if isinstance(raw_props, dict) else {}
    for key, val in props.items():
        val_str = str(val) if val else ""
        if val_str:
            parts.append(f"{key}: {val_str}")
    if summary:
        parts.append(summary)
    if profile is not None and profile.provenance_summary:
        conflict_count = int(profile.provenance_summary.get("conflict_count") or 0)
        evidence_count = int(profile.provenance_summary.get("evidence_count") or 0)
        parts.append(f"profile evidence: {evidence_count}; conflicts: {conflict_count}")
    return ". ".join(parts)


async def _search_entity_candidates(
    embedder: EmbeddingProvider,
    vectors: VectorStore,
    project_id: uuid.UUID,
    entity_name: str,
    entity_context: str,
    entity_type: str,
    top_k: int = 5,
    tenant_id: Optional[uuid.UUID] = None,
    comparable_types: Optional[frozenset[str]] = None,
) -> list[dict]:
    """Semantic search for entity candidates in the registry.

    When ``comparable_types`` is given (the scoped type's rigid family), the
    vector store is searched WITHOUT the exact-type filter and the results are
    post-filtered to the comparable family, so a parish can surface an
    organization candidate. Without it, the search stays scoped to the exact
    type as before.
    """
    vectors = _entity_vector_store(vectors, embedder)
    query_text = f"{entity_name}, {entity_type}, {entity_context}"
    query_embedding = await embedder.embed_query(query_text)
    filter_metadata: dict[str, str] = {"project_id": str(project_id)}
    if comparable_types is None:
        filter_metadata["entity_type"] = entity_type
    results = await vectors.search(
        query_vector=query_embedding,
        top_k=top_k,
        filter_metadata=filter_metadata,
        tenant_id=tenant_id,
    )
    return [
        {
            "entity_id": r.id,
            "score": r.score,
            "content": r.content,
            "metadata": r.metadata,
        }
        for r in results
        if comparable_types is None
        or str((r.metadata or {}).get("entity_type") or "") in comparable_types
    ]


async def _filter_live_entity_candidates(
    session,
    vectors: VectorStore,
    candidates: list[dict],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    comparable_types: Optional[frozenset[str]] = None,
) -> list[dict]:
    live: list[dict] = []
    stale_vector_ids: list[str] = []
    for candidate in candidates:
        raw_id = candidate.get("entity_id")
        try:
            entity_id = uuid.UUID(str(raw_id))
        except (TypeError, ValueError):
            stale_vector_ids.append(str(raw_id))
            continue
        entity = session.get(Entity, entity_id)
        type_ok = (
            (
                entity.entity_type in comparable_types
                if comparable_types is not None
                else entity.entity_type == entity_type
            )
            if entity is not None
            else False
        )
        if (
            entity is not None
            and entity.project_id == project_id
            and entity.tenant_id == tenant_id
            and type_ok
            and entity.archived_at is None
        ):
            live.append(candidate)
        else:
            stale_vector_ids.append(str(raw_id))
    if stale_vector_ids:
        await vectors.delete(stale_vector_ids)
    return live


def _direct_live_entity_candidates(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    entity_name: str,
    limit: int = 10,
    comparable_types: Optional[frozenset[str]] = None,
) -> list[dict]:
    """Return exact/alias matches from the SQL corpus.

    Vector search is useful for fuzzy names, but exact legal names and aliases
    must never depend on embedding recall. This path makes already-known
    entities available to the resolver before creating a fresh canonical row.

    ``comparable_types`` (the scoped type's rigid family) widens the search
    beyond the exact type so a differently-typed same-real-world entity can be
    surfaced; without it the search stays scoped to the exact type.
    """

    normalized_name = _normalize_entity_name(entity_name)
    if not normalized_name:
        return []
    stmt = (
        select(Entity)
        .where(col(Entity.project_id) == project_id)
        .where(
            col(Entity.entity_type).in_(comparable_types)
            if comparable_types is not None
            else col(Entity.entity_type) == entity_type
        )
        .where(col(Entity.archived_at).is_(None))
        .order_by(col(Entity.updated_at).desc(), col(Entity.id).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
    matches: list[dict] = []
    for entity in session.scalars(stmt).all():
        names = [entity.canonical_name, *(entity.aliases or [])]
        match_kind = None
        score = 0.0
        for name in names:
            if not name:
                continue
            candidate_name = str(name)
            candidate_normalized = _normalize_entity_name(candidate_name)
            if candidate_normalized == normalized_name:
                match_kind = "direct_name_or_alias"
                score = 1.0
                break
            similarity = _entity_name_similarity(entity_name, candidate_name)
            if similarity >= _DIRECT_NAME_VARIANT_THRESHOLD:
                match_kind = "direct_name_variant"
                score = similarity
        if match_kind is not None:
            text = _entity_to_embed_text(entity)
            matches.append(
                {
                    "entity_id": str(entity.id),
                    "score": score,
                    "content": text,
                    "metadata": {
                        "project_id": str(project_id),
                        "entity_type": entity.entity_type,
                        "canonical_name": entity.canonical_name,
                        "match_kind": match_kind,
                    },
                }
            )
    matches.sort(key=lambda candidate: float(candidate.get("score") or 0.0), reverse=True)
    return matches[:limit]


def _merge_candidate_lists(*candidate_lists: list[dict]) -> list[dict]:
    merged: list[dict] = []
    seen: set[str] = set()
    for candidates in candidate_lists:
        for candidate in candidates:
            entity_id = str(candidate.get("entity_id") or "")
            if not entity_id or entity_id in seen:
                continue
            seen.add(entity_id)
            merged.append(candidate)
    return merged


def _candidate_trace(candidate: dict, *, source: str) -> dict[str, Any]:
    metadata = candidate.get("metadata") or {}
    return {
        "source": source,
        "entity_id": str(candidate.get("entity_id") or ""),
        "score": candidate.get("score"),
        "match_kind": metadata.get("match_kind"),
        "canonical_name": metadata.get("canonical_name"),
        "entity_type": metadata.get("entity_type"),
        "content": candidate.get("content"),
    }


async def _embed_entity(
    embedder: EmbeddingProvider,
    vectors: VectorStore,
    entity: Entity,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
    profile: "EntityProfile | None" = None,
) -> None:
    """Embed an entity's profile and upsert into the vector store."""
    vectors = _entity_vector_store(vectors, embedder)
    text = _entity_to_embed_text(entity, profile)
    embedding = await embedder.embed_query(text)
    canonical_name = profile.display_name if profile is not None else entity.canonical_name
    metadata: dict = {
        "project_id": str(project_id),
        "entity_type": entity.entity_type,
        "canonical_name": canonical_name,
    }
    if tenant_id is not None:
        metadata["tenant_id"] = str(tenant_id)
    await vectors.upsert(
        [
            VectorRecord(
                id=str(entity.id),
                embedding=embedding,
                metadata=metadata,
                content=text,
            )
        ]
    )

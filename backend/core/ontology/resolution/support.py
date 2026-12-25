"""Support helpers for entity resolution commit tools."""

import logging
import uuid
from collections.abc import Mapping
from typing import Any

from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ontology.agents.semantic import (
    ENTITY_COLLECTION,
)
from backend.core.vectors.base import VectorStore
from backend.models.knowledge.entities import Entity

logger = logging.getLogger(__name__)

_SEMANTIC_CREATE_REVIEW_THRESHOLD = 0.82


def _commit_create_search_query(
    *,
    name: str,
    entity_type: str,
    properties: dict[str, Any],
    context: str,
) -> str:
    parts = [
        f"Name: {name}",
        f"Type: {entity_type}",
    ]
    if properties:
        parts.append(f"Properties: {properties}")
    if context:
        parts.append(f"Context: {context}")
    return "\n".join(parts)


async def _semantic_live_entity_candidates_async(
    *,
    embedder: EmbeddingProvider,
    vectors: VectorStore,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    query: str,
    top_k: int,
    comparable_types: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    await vectors.ensure_collection(ENTITY_COLLECTION, embedder.dimension())
    embedding = await embedder.embed_query(query)
    filter_metadata: dict[str, str] = {"project_id": str(project_id)}
    if comparable_types is None:
        filter_metadata["entity_type"] = entity_type
    results = await vectors.search(
        query_vector=embedding,
        top_k=top_k,
        filter_metadata=filter_metadata,
        tenant_id=tenant_id,
    )
    return [
        {
            "entity_id": result.id,
            "score": result.score,
            "content": result.content,
            "metadata": result.metadata,
        }
        for result in results
        if comparable_types is None
        or str((result.metadata or {}).get("entity_type") or "") in comparable_types
    ]


def _filter_live_semantic_candidates(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    candidates: list[dict[str, Any]],
    comparable_types: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    live_candidates: list[dict[str, Any]] = []
    for candidate in candidates:
        try:
            candidate_id = uuid.UUID(str(candidate.get("entity_id")))
        except (TypeError, ValueError):
            continue
        entity = session.get(Entity, candidate_id)
        type_ok = (
            entity.entity_type in comparable_types
            if comparable_types is not None
            else entity.entity_type == entity_type
        ) if entity is not None else False
        if (
            entity is not None
            and entity.project_id == project_id
            and entity.tenant_id == tenant_id
            and type_ok
            and entity.archived_at is None
        ):
            live_candidates.append(candidate)
    return live_candidates


def _unique_person_last_name_candidate(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_name: str,
) -> uuid.UUID | None:
    """Return the one live person whose canonical/alias last name matches.

    Resolver agents sometimes extract a citation-style last name ("Pierson")
    even after seeing the full registry candidate ("W. Michel Pierson"). Exact
    matching correctly refuses to treat those strings as identical, but creating
    the bare surname is almost always worse when the project has exactly one
    live person with that last name.
    """

    from sqlmodel import col, select

    from backend.core.ontology.agents.semantic import _normalize_entity_name

    normalized_name = _normalize_entity_name(entity_name)
    if not normalized_name or " " in normalized_name:
        return None

    stmt = (
        select(Entity)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.entity_type) == "person")
        .where(col(Entity.archived_at).is_(None))
        .order_by(col(Entity.updated_at).desc(), col(Entity.id).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)

    matched_ids: list[uuid.UUID] = []
    for entity in session.scalars(stmt).all():
        names = [entity.canonical_name, *(entity.aliases or [])]
        for raw_name in names:
            normalized_candidate = _normalize_entity_name(str(raw_name or ""))
            if not normalized_candidate:
                continue
            candidate_parts = normalized_candidate.split()
            if len(candidate_parts) > 1 and candidate_parts[-1] == normalized_name:
                matched_ids.append(entity.id)
                break

    unique_ids = list(dict.fromkeys(matched_ids))
    if len(unique_ids) == 1:
        return unique_ids[0]
    return None


def _entity_name_supports_single_token_merge(
    *,
    name: str,
    entity_type: str,
    target: Entity,
) -> bool:
    """Reject unsafe merges for ambiguous one-token extracted names.

    LLM resolution can occasionally overfit context and merge a bare token like
    "Bosch" into the wrong nearby company. Multi-token names still go through
    the normal governed LLM path; this guard only handles the highest-risk
    one-token case where the target name itself should carry the evidence.
    """

    from backend.core.ontology.agents.semantic import _normalize_entity_name

    normalized_name = _normalize_entity_name(name)
    if not normalized_name or " " in normalized_name:
        return True

    target_names = [target.canonical_name, *(target.aliases or [])]
    normalized_targets = [
        _normalize_entity_name(str(target_name or ""))
        for target_name in target_names
        if str(target_name or "").strip()
    ]
    if normalized_name in normalized_targets:
        return True

    for normalized_target in normalized_targets:
        parts = normalized_target.split()
        if not parts:
            continue
        if entity_type == "person":
            if len(parts) > 1 and parts[-1] == normalized_name:
                return True
            continue
        if normalized_name in parts:
            return True
        acronym = "".join(part[0] for part in parts if part)
        if acronym == normalized_name:
            return True
    return False


def _coerce_document_uuid(raw: str | None) -> uuid.UUID | None:
    """Parse the ``document_id`` the resolver agent passed in.

    The tool schema types it as a string, so producers can hand in
    anything from a valid UUID to an empty string or a placeholder.
    Returns ``None`` for anything that doesn't round-trip through
    :class:`uuid.UUID`, plus the nil UUID (used as a sentinel by some
    callers) — matching the guard in the backfill script so
    live emission and backfill produce identical rows."""
    if not raw:
        return None
    try:
        parsed = uuid.UUID(str(raw))
    except (ValueError, AttributeError):
        return None
    if parsed.int == 0:
        return None
    return parsed


def _coerce_chunk_uuid(raw: str | None) -> uuid.UUID | None:
    """Parse the document chunk identifier required for source locators."""

    return _coerce_document_uuid(raw)


def _latest_source_materialization_id(session, *, kind, asset_id: uuid.UUID, tenant_id):
    from backend.modules.lineage import latest_materialization

    materialization = latest_materialization(
        session,
        asset_kind=kind,
        asset_id=asset_id,
        tenant_id=tenant_id,
    )
    return materialization.id if materialization is not None else None


def _document_source_locator_or_none(raw: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    from backend.modules.asset_locators import LocatorValidationError, validate_asset_locator
    from backend.modules.assets import AssetKind

    try:
        return validate_asset_locator(AssetKind.DOCUMENT, dict(raw))
    except LocatorValidationError:
        return None


def _emit_entity_lineage(
    session,
    *,
    run_id: uuid.UUID,
    entity_id: uuid.UUID,
    document_id: str | None,
    source_locator: Mapping[str, Any] | None = None,
    action: str,
) -> None:
    """Emit ``doc -> entity`` edge + run output on successful entity
    create/merge.

    Mirrors the backfill shape byte-for-byte (same ``edge_type``,
    same ``edge_metadata`` key set, same run-output tuple) so the two
    paths converge: re-running the backfill after live emission is a
    no-op via the shared dedup keys, and vice versa.

    The entity output and its lineage/run-output records are one
    provenance contract. A successful pipeline step with a missing
    document-to-entity edge is invalid, so write failures propagate
    to the caller."""
    # Deferred imports to keep the module's import-time surface lean
    # (audit log + tools get loaded by every agent worker).
    from backend.models.pipelines.pipeline_runs import PipelineRun
    from backend.modules.assets import AssetKind
    from backend.modules.lineage import record_edge, record_run_output

    with session.begin_nested():
        run = session.get(PipelineRun, run_id)
        tenant_id = run.tenant_id if run is not None else None
        record_run_output(
            session,
            pipeline_run_id=run_id,
            asset_kind=AssetKind.ENTITY,
            asset_id=entity_id,
            tenant_id=tenant_id,
        )
        doc_uuid = _coerce_document_uuid(document_id)
        if doc_uuid is not None:
            edge_metadata: dict[str, Any] = {"action": action}
            if source_locator:
                edge_metadata["source_locator"] = dict(source_locator)
            record_edge(
                session,
                upstream_kind=AssetKind.DOCUMENT,
                upstream_id=doc_uuid,
                downstream_kind=AssetKind.ENTITY,
                downstream_id=entity_id,
                edge_type="produces",
                tenant_id=tenant_id,
                edge_metadata=edge_metadata,
                locator=_document_source_locator_or_none(source_locator),
                downstream_locator={"properties": ["canonical_name"]},
            )

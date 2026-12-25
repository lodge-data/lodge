"""Registry search and profile tools for ontology resolution agents."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from backend.core.agent.contracts import Tool
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ontology.agents.semantic import (
    ENTITY_COLLECTION,
    _direct_live_entity_candidates,
    _merge_candidate_lists,
)
from backend.core.vectors.base import VectorStore
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_requirements import (
    PendingOperationRequirements,
    required_tuple_ids,
)
from backend.modules.permissions.data_access.record_admission import (
    UngovernedSession,
    assert_governed,
    operation_denials,
)

DEFAULT_PROFILE_RELATIONSHIP_LIMIT = 25
MAX_PROFILE_RELATIONSHIP_LIMIT = 100


def _entity_vectors(
    vectors: VectorStore,
    embedder: EmbeddingProvider,
) -> VectorStore:
    collection = getattr(vectors, "collection", None)
    if callable(collection):
        return collection(ENTITY_COLLECTION, embedder.dimension())
    return vectors


class SearchRegistryTool(Tool):
    """Semantic search against the entity registry."""

    def __init__(
        self,
        embedder: EmbeddingProvider,
        vectors: VectorStore,
        project_id: uuid.UUID,
        session_factory=None,
        tenant_id: Optional[uuid.UUID] = None,
    ):
        self._embedder = embedder
        self._vectors = _entity_vectors(vectors, embedder)
        self._project_id = project_id
        self._session_factory = session_factory
        self._tenant_id = tenant_id
        self._ready = False

    def name(self) -> str:
        return "search_registry"

    def schema(self) -> dict:
        return {
            "name": "search_registry",
            "description": (
                "Semantic search the entity registry. Find people, organizations, "
                "places by name, role, affiliation, or any context. Returns top matches "
                "ranked by relevance with scores, properties, and context."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query (name + any context clues)",
                    },
                    "entity_type": {
                        "type": "string",
                        "description": "Filter by type (person, organization, place, etc.)",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Number of results (default 5)",
                    },
                },
                "required": ["query"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        query = str(tool_input.get("query") or "").strip()
        if not query:
            return {"error": "query is required"}
        raw_top_k = tool_input.get("top_k", 5)
        try:
            top_k = int(raw_top_k)
        except (TypeError, ValueError):
            return {"error": "top_k must be an integer"}
        top_k = max(1, min(top_k, 10))

        if not self._ready:
            await self._vectors.ensure_collection(ENTITY_COLLECTION, self._embedder.dimension())
            self._ready = True

        filter_meta = {"project_id": str(self._project_id)}
        entity_type = None
        if tool_input.get("entity_type"):
            entity_type = str(tool_input["entity_type"]).strip().lower()
            filter_meta["entity_type"] = entity_type

        direct_candidates: list[dict[str, Any]] = []
        if self._session_factory is not None and entity_type:
            with self._session_factory() as session:
                direct_candidates = _direct_live_entity_candidates(
                    session,
                    project_id=self._project_id,
                    tenant_id=self._tenant_id,
                    entity_type=entity_type,
                    entity_name=query,
                    limit=top_k,
                )

        embedding = await self._embedder.embed_query(query)

        results = await self._vectors.search(
            query_vector=embedding,
            top_k=top_k,
            filter_metadata=filter_meta,
            tenant_id=self._tenant_id,
        )
        stale_ids: list[str] = []
        if self._session_factory is not None and results:
            with self._session_factory() as session:
                live_ids: set[str] = set()
                for result in results:
                    try:
                        entity = session.get(Entity, uuid.UUID(str(result.id)))
                    except (TypeError, ValueError):
                        entity = None
                    if (
                        entity is not None
                        and entity.project_id == self._project_id
                        and entity.tenant_id == self._tenant_id
                        and entity.archived_at is None
                    ):
                        live_ids.add(str(result.id))
                    else:
                        stale_ids.append(str(result.id))
                results = [result for result in results if str(result.id) in live_ids]
        if stale_ids:
            await self._vectors.delete(stale_ids)

        semantic_candidates = [
            {
                "entity_id": r.id,
                "score": r.score,
                "content": r.content,
                "metadata": r.metadata,
            }
            for r in results
        ]
        matches = _merge_candidate_lists(direct_candidates, semantic_candidates)[:top_k]

        return {
            "matches": [
                {
                    "entity_id": str(r["entity_id"]),
                    "score": round(float(r["score"]), 3),
                    "profile": r["content"],
                    "name": r["metadata"].get("canonical_name", ""),
                    "type": r["metadata"].get("entity_type", ""),
                }
                for r in matches
            ]
        }


class GetEntityProfileTool(Tool):
    """Read the full profile of a specific entity."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        generate_llm_summary: bool = True,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._generate_llm_summary = generate_llm_summary

    def name(self) -> str:
        return "get_entity_profile"

    def schema(self) -> dict:
        return {
            "name": "get_entity_profile",
            "description": (
                "Get full details of a specific entity: all properties, aliases, "
                "source documents, context, and relationships."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_id": {
                        "type": "string",
                        "description": "UUID of the entity to look up",
                    },
                    "relationship_limit": {
                        "type": "integer",
                        "description": (
                            "Max relationships to include in the profile response "
                            "(default 25, max 100)."
                        ),
                    },
                },
                "required": ["entity_id"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        import asyncio

        return await asyncio.to_thread(self._execute_sync, tool_input)

    def _execute_sync(self, tool_input: dict) -> Any:
        from backend.models.knowledge.entities import Entity
        from backend.modules.ontology.entity_profiles.service import (
            ensure_entity_profile,
            entity_profile_to_public_dict,
        )
        from backend.modules.ontology.read_models.entity_windows import (
            relationship_read_model_window_for_entity,
        )
        from backend.modules.permissions.data_access.operation_gate import OperationRefused

        entity_id = tool_input["entity_id"]
        relationship_limit = _bounded_int(
            tool_input.get("relationship_limit"),
            default=DEFAULT_PROFILE_RELATIONSHIP_LIMIT,
            minimum=1,
            maximum=MAX_PROFILE_RELATIONSHIP_LIMIT,
        )

        with self._session_factory() as session:
            entity = session.get(Entity, uuid.UUID(entity_id))
            if entity is None or entity.project_id != self._project_id:
                return {"error": "Entity not found"}

            try:
                profile = ensure_entity_profile(
                    session,
                    entity,
                    generate_llm_summary=self._generate_llm_summary,
                )
            except OperationRefused:
                return {"error": "Entity not found"}
            # The profile goes into a model's context, so it discloses only what
            # the ``agent`` operation admits. The tabular ingest agent usually
            # runs as the system, which holds no grant, so every agent
            # requirement withholds its target or field: a restriction that says
            # "not for models" beats matching convenience.
            refused = _agent_refusals(
                session,
                entity,
                [str(name) for name in (profile.profile_properties or {})],
            )
            if "" in refused:
                return {"error": "Entity not found"}
            relationship_window = _agent_relationship_window(
                session, entity, relationship_read_model_window_for_entity, relationship_limit
            )
            visible_properties = {
                name: value
                for name, value in (profile.profile_properties or {}).items()
                if name not in refused
            }
            profile_payload = entity_profile_to_public_dict(
                profile, properties=visible_properties, withheld=refused
            )
            session.commit()

            return {
                "id": str(entity.id),
                "name": profile_payload["display_name"],
                "type": entity.entity_type,
                "aliases": entity.aliases,
                "properties": profile_payload["properties"],
                "mention_count": entity.mention_count,
                "source_documents": entity.source_documents,
                "context_summary": profile_payload["summary"],
                "relationships": relationship_window.rows,
                "relationships_window": relationship_window.meta(),
                "profile": profile_payload,
            }


def _governed(session: Any) -> bool:
    try:
        assert_governed(session)
    except UngovernedSession:
        return False
    return True


def _system_agent_requirements(
    session: Any,
    project_id: uuid.UUID,
    kind: AssetKind,
    target_ids: list[uuid.UUID],
    properties: list[str] | None,
) -> set[uuid.UUID]:
    """Targets carrying an agent requirement, read as the system (owner evidence).

    One batched probe answers the common case of no requirement at all; only
    a batch that has one is narrowed per target. A pending requirement counts.
    """

    def required(ids: list[uuid.UUID]) -> bool:
        try:
            return bool(
                required_tuple_ids(session, project_id, kind, ids, "agent", properties=properties)
            )
        except PendingOperationRequirements:
            return True

    ids = list(dict.fromkeys(target_ids))
    if not ids or not required(ids):
        return set()
    return {target for target in ids if required([target])}


def _agent_relationship_window(session: Any, entity: Entity, read_window: Any, limit: int) -> Any:
    """The entity's relationships as the ``agent`` operation admits them.

    A governed session gates edges and endpoints inside the canonical SQL. A
    system session reads every visible edge and withholds edges, endpoints and
    edge properties that carry an agent requirement, since the system holds no
    grant that could satisfy one.
    """

    if _governed(session):
        return read_window(session, entity.id, operation="agent", limit=limit)
    window = read_window(session, entity.id, operation="read", limit=limit)
    edge_ids = [uuid.UUID(row["id"]) for row in window.rows]
    endpoint_ids = [
        uuid.UUID(row[key]) for row in window.rows for key in ("from_entity_id", "to_entity_id")
    ]
    refused_edges = _system_agent_requirements(
        session, entity.project_id, AssetKind.RELATIONSHIP, edge_ids, []
    )
    refused_endpoints = _system_agent_requirements(
        session, entity.project_id, AssetKind.ENTITY, endpoint_ids, []
    )
    field_restricted = _system_agent_requirements(
        session, entity.project_id, AssetKind.RELATIONSHIP, edge_ids, None
    )
    kept = []
    for row in window.rows:
        edge = uuid.UUID(row["id"])
        ends = {uuid.UUID(row["from_entity_id"]), uuid.UUID(row["to_entity_id"])}
        if edge in refused_edges or ends & refused_endpoints:
            continue
        if edge in field_restricted:
            row = {**row, "properties": {}}
        kept.append(row)
    # Counting edges past this page would include ones the model may not see.
    return type(window)(rows=kept, limit=window.limit, has_more=window.has_more, total=len(kept))


def _agent_refusals(session: Any, entity: Entity, property_names: list[str]) -> frozenset[str]:
    """Fields the ``agent`` operation refuses for ``entity``; ``""`` is the whole record.

    A governed session asks the canonical gate as its principal. A system session
    holds no grant, so any agent requirement on the record or a field refuses
    it; a pending requirement refuses the whole record.
    """

    if _governed(session):
        return operation_denials(
            session, entity.project_id, AssetKind.ENTITY, [entity.id], "agent"
        ).get(entity.id, frozenset())
    try:
        if required_tuple_ids(
            session, entity.project_id, AssetKind.ENTITY, [entity.id], "agent", properties=()
        ):
            return frozenset({""})
        if not property_names or not required_tuple_ids(
            session, entity.project_id, AssetKind.ENTITY, [entity.id], "agent", properties=None
        ):
            return frozenset()
        return frozenset(
            name
            for name in property_names
            if required_tuple_ids(
                session,
                entity.project_id,
                AssetKind.ENTITY,
                [entity.id],
                "agent",
                properties=[name],
            )
        )
    except PendingOperationRequirements:
        return frozenset({""})


def _bounded_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return min(max(parsed, minimum), maximum)

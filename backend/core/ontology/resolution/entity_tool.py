"""
Entity commit tool for the entity resolution agent.

The compatibility exports live in ``resolution_tools`` so older imports keep
working while this module owns the commit implementation.
"""

import logging
import uuid
from typing import Any

from backend.core.agent.contracts import Tool
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ontology.provenance.properties import document_chunk_source_locator
from backend.core.ontology.resolution.create import commit_entity_create
from backend.core.ontology.resolution.merge import commit_entity_merge
from backend.core.ontology.resolution.support import (
    _coerce_chunk_uuid,
    _coerce_document_uuid,
    _commit_create_search_query,
    _semantic_live_entity_candidates_async,
)
from backend.core.vectors.base import VectorStore

logger = logging.getLogger(__name__)


class CommitEntityTool(Tool):
    """Commit an entity resolution decision: create new or merge with existing."""

    def __init__(
        self,
        session_factory,
        embedder: EmbeddingProvider,
        vectors: VectorStore,
        project_id: uuid.UUID,
        run_id: uuid.UUID | None = None,
        allowed_entity_types: tuple[str, ...] = (),
    ):
        self._session_factory = session_factory
        self._embedder = embedder
        self._vectors = vectors
        self._project_id = project_id
        self._run_id = run_id
        self._allowed_entity_types = frozenset(
            value
            for item in allowed_entity_types
            if (value := str(item or "").strip().lower())
        )

    def name(self) -> str:
        return "commit_entity"

    def schema(self) -> dict:
        return {
            "name": "commit_entity",
            "description": (
                "Commit an entity resolution decision. Either create a new entity "
                "or merge a mention into an existing entity. Always provide structured "
                "properties. After committing, the entity is searchable for future matches."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["create", "merge"],
                        "description": "create = new entity, merge = same as existing",
                    },
                    "name": {
                        "type": "string",
                        "description": "Entity name as mentioned in text",
                    },
                    "type": {
                        "type": "string",
                        "description": "Entity type (person, organization, place, event, theme)",
                    },
                    "properties": {
                        "type": "object",
                        "description": "Structured properties (role, affiliation, location, etc.)",
                    },
                    "context": {
                        "type": "string",
                        "description": "Brief context quote from the source text",
                    },
                    "document_id": {
                        "type": "string",
                        "description": "Source document ID from the chunk header",
                    },
                    "chunk_id": {
                        "type": "string",
                        "description": (
                            "Source document chunk ID from the chunk header; required "
                            "so document entity evidence deep-links to the cited text"
                        ),
                    },
                    "merge_with_id": {
                        "type": "string",
                        "description": "UUID of existing entity (required if action=merge)",
                    },
                    "confidence": {
                        "type": "number",
                        "description": "Confidence in this decision (0.0-1.0)",
                    },
                    "reasoning": {
                        "type": "string",
                        "description": "Brief explanation of why this decision was made",
                    },
                },
                "required": ["action", "name", "type", "document_id", "chunk_id"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        import asyncio

        action = tool_input.get("action", "create")
        name = str(tool_input.get("name") or "").strip()
        etype = str(tool_input.get("type") or "").strip().lower()
        if action == "create" and name and etype:
            from backend.models.projects.projects import get_project_tenant_id

            semantic_candidates: list[dict[str, Any]] = []
            semantic_error: str | None = None
            properties = tool_input.get("properties")
            if not isinstance(properties, dict):
                properties = {}
            try:
                from backend.core.ontology.agents.candidates import comparable_types_or_none

                with self._session_factory() as session:
                    tenant_id = get_project_tenant_id(session, self._project_id)
                    comparable_types = comparable_types_or_none(
                        session,
                        tenant_id=tenant_id,
                        project_id=self._project_id,
                        entity_type=etype,
                    )
                semantic_candidates = await _semantic_live_entity_candidates_async(
                    embedder=self._embedder,
                    vectors=self._vectors,
                    project_id=self._project_id,
                    tenant_id=tenant_id,
                    entity_type=etype,
                    query=_commit_create_search_query(
                        name=name,
                        entity_type=etype,
                        properties=properties,
                        context=str(tool_input.get("context") or ""),
                    ),
                    top_k=5,
                    comparable_types=comparable_types,
                )
            except Exception as exc:  # noqa: BLE001 - advisory recall should not fail commit.
                logger.warning("semantic entity candidate recall failed: %s", exc)
                semantic_error = str(exc)[:500]
            tool_input = {
                **tool_input,
                "_commit_semantic_candidates": semantic_candidates,
                "_commit_semantic_error": semantic_error,
            }

        return await asyncio.to_thread(self._execute_sync, tool_input)

    def _execute_sync(self, tool_input: dict) -> Any:
        from backend.models.documents.documents import Document, DocumentChunk
        from backend.models.projects.projects import get_project_tenant_id

        action = tool_input.get("action", "create")
        name = tool_input.get("name", "").strip()
        etype = tool_input.get("type", "").strip().lower()
        props = tool_input.get("properties", {})
        context = tool_input.get("context", "")
        doc_id = tool_input.get("document_id", "")
        chunk_id = tool_input.get("chunk_id", "")
        merge_id = tool_input.get("merge_with_id")
        confidence = tool_input.get("confidence", 0.0)
        reasoning = tool_input.get("reasoning", "")

        if not name or not etype:
            return {"error": "name and type are required"}
        if self._allowed_entity_types and etype not in self._allowed_entity_types:
            return {
                "error": (
                    f"entity type {etype!r} is not allowed by this source ontology contract"
                )
            }
        doc_uuid = _coerce_document_uuid(doc_id)
        if doc_uuid is None:
            return {"error": "document_id is required for ontology projection writes"}
        chunk_uuid = _coerce_chunk_uuid(chunk_id)
        if chunk_uuid is None:
            return {"error": "chunk_id is required for document entity provenance"}
        source_locator = document_chunk_source_locator(chunk_id=chunk_uuid)
        if source_locator is None:
            return {"error": "chunk_id is required for document entity provenance"}

        with self._session_factory() as session:
            project_tenant_id = get_project_tenant_id(session, self._project_id)
            document = session.get(Document, doc_uuid)
            if (
                document is None
                or document.project_id != self._project_id
                or document.tenant_id != project_tenant_id
            ):
                return {"error": f"Document {doc_id} not found in this project"}
            chunk = session.get(DocumentChunk, chunk_uuid)
            if (
                chunk is None
                or chunk.document_id != doc_uuid
                or chunk.tenant_id != project_tenant_id
            ):
                return {"error": (f"Document chunk {chunk_id} not found for document {doc_id}")}
            if action == "merge" and merge_id:
                try:
                    merge_uuid = uuid.UUID(str(merge_id))
                except (TypeError, ValueError):
                    return {"error": f"merge_with_id must be a UUID, got {merge_id!r}"}
            else:
                merge_uuid = None

            if action == "merge" and merge_id and merge_uuid is not None:
                return commit_entity_merge(
                    session,
                    project_id=self._project_id,
                    run_id=self._run_id,
                    project_tenant_id=project_tenant_id,
                    doc_uuid=doc_uuid,
                    doc_id=doc_id,
                    chunk_uuid=chunk_uuid,
                    source_locator=source_locator,
                    merge_uuid=merge_uuid,
                    merge_id=str(merge_id),
                    name=name,
                    etype=etype,
                    props=props,
                    context=context,
                    confidence=confidence,
                    reasoning=reasoning,
                )

            return commit_entity_create(
                session,
                project_id=self._project_id,
                run_id=self._run_id,
                project_tenant_id=project_tenant_id,
                doc_uuid=doc_uuid,
                doc_id=doc_id,
                chunk_uuid=chunk_uuid,
                source_locator=source_locator,
                name=name,
                etype=etype,
                props=props,
                context=context,
                confidence=confidence,
                reasoning=reasoning,
                semantic_candidates=list(tool_input.get("_commit_semantic_candidates") or []),
                semantic_error=tool_input.get("_commit_semantic_error"),
            )

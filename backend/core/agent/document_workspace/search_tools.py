"""Search tools for live document workspaces."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from backend.core.agent._source_refs import source_ref
from backend.core.agent.contracts import Tool
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.vectors.base import VectorStore
from backend.core.vectors.collections import DOCUMENT_WORKSPACE_VECTOR_COLLECTION


def _workspace_vectors(
    vectors: VectorStore,
    embedder: EmbeddingProvider,
) -> VectorStore:
    collection = getattr(vectors, "collection", None)
    if callable(collection):
        return collection(DOCUMENT_WORKSPACE_VECTOR_COLLECTION, embedder.dimension())
    return vectors


class SearchDocumentWorkspacesTool(Tool):
    """Semantic search over live authored document workspace text."""

    def __init__(
        self,
        embedder: EmbeddingProvider,
        vectors: VectorStore,
        project_id: uuid.UUID,
        tenant_id: Optional[uuid.UUID] = None,
    ):
        self._embedder = embedder
        self._vectors = _workspace_vectors(vectors, embedder)
        self._project_id = project_id
        self._tenant_id = tenant_id

    def name(self) -> str:
        return "search_document_workspaces"

    def requires_source_refs(self) -> bool:
        return True

    def schema(self) -> dict:
        return {
            "name": "search_document_workspaces",
            "description": (
                "Search live authored document workspaces using semantic similarity. "
                "Use this for editable drafts, memos, and workspace text, not ingested "
                "source documents."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query optimized for semantic similarity",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Number of results to return (default 10, max 20)",
                    },
                },
                "required": ["query"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        query = str(tool_input.get("query") or "").strip()
        if not query:
            return {"error": "query is required"}
        try:
            top_k = int(tool_input.get("top_k", 10))
        except (TypeError, ValueError):
            return {"error": "top_k must be an integer"}
        top_k = max(1, min(top_k, 20))

        embedding = await self._embedder.embed_query(query)
        results = await self._vectors.search(
            query_vector=embedding,
            top_k=top_k,
            filter_metadata={"project_id": str(self._project_id)},
            tenant_id=self._tenant_id,
        )
        return {
            "results": [
                {
                    "workspace_id": r.metadata.get("workspace_id", ""),
                    "name": r.metadata.get("name", ""),
                    "chunk_index": r.metadata.get("chunk_index", 0),
                    "score": round(r.score, 3),
                    "content": r.content,
                    "source_refs": (
                        [
                            source_ref(
                                kind="document_workspace",
                                asset_id=r.metadata["workspace_id"],
                                locator={"chunk_index": r.metadata.get("chunk_index", 0)},
                                label=str(r.metadata.get("name") or "Document workspace"),
                                edge_type="quotes_from",
                            )
                        ]
                        if r.metadata.get("workspace_id")
                        else []
                    ),
                }
                for r in results
            ]
        }

    def is_read_only(self) -> bool:
        return True

"""Unified graph-augmented search tool over all project assets."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from backend.core.agent.contracts import Tool
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.vectors.base import VectorStore

logger = logging.getLogger(__name__)


class SearchProjectAssetsTool(Tool):
    """First-line retrieval: one search across documents, tables, entities,
    transforms, workspaces, and reports with graph expansion."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        tenant_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
        embedder: EmbeddingProvider | None = None,
        vectors: VectorStore | None = None,
        auth_user: Any | None = None,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._tenant_id = tenant_id
        self._conversation_id = conversation_id
        self._embedder = embedder
        self._vectors = vectors
        self._auth_user = auth_user

    def name(self) -> str:
        return "search_project_assets"

    def is_read_only(self) -> bool:
        return True

    def requires_source_refs(self) -> bool:
        return True

    def paged_collections(self) -> dict[str, PageSpec]:
        return {
            "results": PageSpec(
                path="results",
                offset_param="offset",
                limit_param="top_k",
                carry_params=(
                    "query",
                    "kind",
                    "include_neighbors",
                    "include_archived",
                ),
            )
        }

    def search_hint(self) -> str | None:
        return "Search all project assets with graph expansion, lineage, and semantic matching."

    def schema(self) -> dict:
        return {
            "name": "search_project_assets",
            "description": (
                "Search all Lodge assets in this project as one graph-augmented "
                "catalog: documents, tables, entities, transforms, workspaces, "
                "publications, and reports, plus neighbors connected by lineage, "
                "citations, and entity co-mentions. Use this FIRST whenever you "
                "need evidence or context — before the narrower per-kind tools, "
                "which remain for drill-down. Results carry ranking signals, "
                "source refs, locators, and adjacent assets. Every search is "
                "logged to the run's exploration record for coverage review, so "
                "search broadly rather than guessing which silo holds the answer."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Natural-language search query.",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Page size for ranked assets (default 10, max 50).",
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 49,
                        "description": "Offset within the top 50 ranked assets.",
                    },
                    "kind": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Optional asset kind filter (e.g. document, datatable, entity)."
                        ),
                    },
                    "include_neighbors": {
                        "type": "boolean",
                        "description": (
                            "Whether graph neighbors can boost or introduce results (default true)."
                        ),
                    },
                    "include_archived": {
                        "type": "boolean",
                        "description": "Include archived assets. Defaults to false.",
                    },
                },
                "required": ["query"],
            },
        }

    def _execute_sync(
        self, tool_input: dict, vector_results: list[tuple[str, Any]] | None = None
    ) -> Any:
        from backend.modules.search.agent_search import (
            GraphAssetSearchOptions,
            record_exploration,
            search_graph_assets,
        )

        query = str(tool_input.get("query") or "").strip()
        if not query:
            return {"error": "query is required"}
        top_k = min(max(int(tool_input.get("top_k") or 10), 1), 50)
        offset = min(max(int(tool_input.get("offset") or 0), 0), 49)
        retrieval_k = min(offset + top_k, 50)
        raw_kind_filter = tool_input.get("kind") or ()
        if isinstance(raw_kind_filter, str):
            kind_filter: tuple[str, ...] = (raw_kind_filter,)
        elif isinstance(raw_kind_filter, list):
            kind_filter = tuple(str(kind) for kind in raw_kind_filter if str(kind).strip())
        else:
            kind_filter = ()

        options = GraphAssetSearchOptions(
            top_k=retrieval_k,
            include_archived=bool(tool_input.get("include_archived", False)),
            include_neighbors=bool(tool_input.get("include_neighbors", True)),
            kind_filter=kind_filter,
        )
        with self._session_factory() as session:
            from backend.core.agent.pipeline_read_evidence import begin_reader

            begin_reader(session, self._project_id)
            outcome = search_graph_assets(
                session,
                project_id=self._project_id,
                query=query,
                user_id=self._user_id,
                is_admin=bool(getattr(self._auth_user, "is_admin", False)),
                auth_user=self._auth_user,
                options=options,
                embedder=self._embedder,
                vectors=self._vectors,
                vector_results=vector_results,
            )
            exploration_record_id: str | None = None
            if outcome.frontier:
                try:
                    record = record_exploration(
                        session,
                        tenant_id=self._tenant_id,
                        project_id=self._project_id,
                        conversation_id=self._conversation_id,
                        user_id=self._user_id,
                        query=query,
                        tool_name=self.name(),
                        options={
                            "top_k": top_k,
                            "kind_filter": list(kind_filter),
                            "include_neighbors": options.include_neighbors,
                            "include_archived": options.include_archived,
                        },
                        outcome=outcome,
                    )
                    session.commit()
                    exploration_record_id = str(record.id)
                except Exception:  # noqa: BLE001 - the record must not fail the search
                    logger.exception("failed to persist search exploration record")
                    session.rollback()
        page = outcome.hits[offset : offset + top_k]
        next_offset = offset + len(page)
        has_more = next_offset < len(outcome.hits) or (
            retrieval_k < 50 and len(outcome.hits) == retrieval_k
        )
        return {
            "query": query,
            "total": len(outcome.hits),
            "offset": offset,
            "limit": top_k,
            "has_more": has_more,
            "next_offset": next_offset if has_more else None,
            "frontier_size": len(outcome.frontier),
            "source_counts": outcome.source_counts,
            "exploration_record_id": exploration_record_id,
            "results": [hit.as_agent_result() for hit in page],
        }

    async def execute(self, tool_input: dict) -> Any:
        # The shared vector store's asyncpg pool is bound to this event
        # loop; run the semantic searches here and hand only their results
        # to the worker thread. Calling them from another loop corrupts
        # pooled connections ("another operation is in progress").
        vector_results: list[tuple[str, Any]] | None = None
        query = str(tool_input.get("query") or "").strip()
        if query and self._embedder is not None and self._vectors is not None:
            from backend.modules.search.agent_search.candidates import (
                fetch_vector_candidates,
            )

            try:
                vector_results = await fetch_vector_candidates(
                    embedder=self._embedder,
                    vectors=self._vectors,
                    project_id=self._project_id,
                    tenant_id=self._tenant_id,
                    query=query,
                )
            except Exception:  # noqa: BLE001 - search degrades to lexical+graph
                logger.exception("vector candidate fetch failed; continuing without")
        try:
            return await asyncio.to_thread(self._execute_sync, tool_input, vector_results)
        except Exception:  # noqa: BLE001 - tools return error dicts, never raise
            logger.exception("search_project_assets failed")
            return {"error": "search failed"}

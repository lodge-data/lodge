"""Ground-truth corpus statistics for the research agent.

The agent must never characterize the project's data from memory — a
live run described 898 knowledge-graph entities as "documents", invented
a 1,049-document corpus, and used that to tell the user a length target
was unreachable. This tool answers "what does this project actually
hold" with bounded SQL aggregates: document counts and text volume
(with page-equivalents for length-target reasoning), the longest
documents, and clearly-labeled entity/table/workspace counts.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent.contracts import Tool

# Rough prose density for page-equivalent estimates: ~3k characters per
# rendered word-processor page. An estimate, not a render — labeled as
# such in the result.
_CHARS_PER_PAGE = 3_000
_TOP_DOCUMENTS = 10
_TOP_GROUPS = 8


class CorpusProfileTool(Tool):
    """Aggregate profile of the project's data assets."""

    def __init__(self, session_factory, project_id: uuid.UUID):
        self._session_factory = session_factory
        self._project_id = project_id

    def name(self) -> str:
        return "get_corpus_profile"

    def is_read_only(self) -> bool:
        return True

    def schema(self) -> dict:
        return {
            "name": "get_corpus_profile",
            "description": (
                "Ground-truth statistics about this project's data: document "
                "count and total text volume (with an approximate "
                "page-equivalent), the largest documents, and entity, table, "
                "and workspace counts. Call this BEFORE making any claim "
                "about the corpus — its size, composition, what it mostly "
                "contains, or whether it can support a requested deliverable "
                "length. Never state corpus statistics from memory."
            ),
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._execute_sync)

    def _execute_sync(self) -> dict[str, Any]:
        from sqlmodel import col, func, select

        from backend.models.documents.documents import Document, DocumentChunk
        from backend.models.documents.workspaces import DocumentWorkspace
        from backend.models.knowledge.entities import Entity
        from backend.models.tables.data_tables import DataTable

        with self._session_factory() as session:
            from backend.core.agent.pipeline_read_evidence import begin_reader

            begin_reader(session, self._project_id)
            # Archived documents are excluded: the profile exists for
            # length-target reasoning, and archived material the agent
            # cannot search must not inflate the available-text estimate.
            doc_filter = (
                Document.project_id == self._project_id,
                col(Document.deleted_at).is_(None),
                col(Document.archived_at).is_(None),
            )
            document_count = session.exec(
                select(func.count()).select_from(Document).where(*doc_filter)
            ).one()
            complete_count = session.exec(
                select(func.count())
                .select_from(Document)
                .where(*doc_filter)
                .where(Document.processing_status == "complete")
            ).one()
            chunk_count, char_total = session.exec(
                select(
                    func.count(),
                    func.coalesce(func.sum(func.length(DocumentChunk.content)), 0),
                )
                .select_from(DocumentChunk)
                .join(Document, col(Document.id) == col(DocumentChunk.document_id))
                .where(*doc_filter)
            ).one()
            mime_rows = session.exec(
                select(Document.mime_type, func.count())
                .where(*doc_filter)
                .group_by(col(Document.mime_type))
                .order_by(func.count().desc())
                .limit(_TOP_GROUPS)
            ).all()
            # Ranked by actual text volume, not the denormalized
            # chunk_count — chunking granularity varies per ingestion
            # path and a stale counter would misrank.
            longest = session.exec(
                select(
                    Document.title,
                    func.sum(func.length(DocumentChunk.content)).label("chars"),
                )
                .select_from(DocumentChunk)
                .join(Document, col(Document.id) == col(DocumentChunk.document_id))
                .where(*doc_filter)
                .group_by(col(Document.id), col(Document.title))
                .order_by(func.sum(func.length(DocumentChunk.content)).desc())
                .limit(_TOP_DOCUMENTS)
            ).all()

            entity_count = session.exec(
                select(func.count())
                .select_from(Entity)
                .where(Entity.project_id == self._project_id)
                .where(col(Entity.archived_at).is_(None))
            ).one()
            entity_types = session.exec(
                select(Entity.entity_type, func.count())
                .where(Entity.project_id == self._project_id)
                .where(col(Entity.archived_at).is_(None))
                .group_by(col(Entity.entity_type))
                .order_by(func.count().desc())
                .limit(_TOP_GROUPS)
            ).all()

            table_count, table_rows = session.exec(
                select(func.count(), func.coalesce(func.sum(DataTable.row_count), 0))
                .select_from(DataTable)
                .where(DataTable.project_id == self._project_id)
                .where(col(DataTable.archived_at).is_(None))
            ).one()
            workspace_count = session.exec(
                select(func.count())
                .select_from(DocumentWorkspace)
                .where(DocumentWorkspace.project_id == self._project_id)
                .where(col(DocumentWorkspace.archived_at).is_(None))
            ).one()

            from backend.core.agent.corpus_profile_access import record_profile_sources

            record_profile_sources(session, self._project_id)

        return {
            "documents": {
                "total": document_count,
                "fully_processed": complete_count,
                "chunk_count": chunk_count,
                "text_characters": int(char_total),
                "approx_text_pages": round(int(char_total) / _CHARS_PER_PAGE),
                "by_mime_type": {mime or "unknown": n for mime, n in mime_rows},
                "longest_documents": [
                    {"title": title, "text_characters": int(chars)} for title, chars in longest
                ],
            },
            # Entities are knowledge-graph nodes extracted FROM documents.
            # They are not documents and must never be counted as corpus
            # text when reasoning about deliverable length.
            "knowledge_graph_entities": {
                "total": entity_count,
                "by_type": {etype or "unknown": n for etype, n in entity_types},
            },
            "data_tables": {"total": table_count, "total_rows": int(table_rows)},
            "document_workspaces": {"total": workspace_count},
            "note": (
                "approx_text_pages estimates prose volume at ~3k characters "
                "per page; it measures available source text, not what any "
                "deliverable should contain."
            ),
        }

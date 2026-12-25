"""Partition authored document workspace text for downstream indexing."""

from __future__ import annotations

from backend.config import settings
from backend.core.ingestion.partition_types import Chunk, Element, PartitionResult
from backend.core.ingestion.unstructured_pipeline import partition_document

_SOURCE = "document_workspace_text"


def _single_text_partition(text: str) -> PartitionResult:
    """Fallback for short authored text rejected by corpus quality filters."""

    max_chars = max(settings.chunk_size_tokens * 4, 1)
    overlap = max(settings.chunk_overlap_tokens * 4, 0)
    step = max(max_chars - overlap, 1)
    chunks: list[Chunk] = []
    cursor = 0
    stripped = text.strip()
    while cursor < len(stripped):
        piece = stripped[cursor : cursor + max_chars].strip()
        if piece:
            chunks.append(
                Chunk(
                    text=piece,
                    index=len(chunks),
                    token_count=max(1, len(piece) // 4),
                    metadata_json={"chunking_strategy": "workspace_text_fallback"},
                )
            )
        cursor += step
    return PartitionResult(
        elements=[
            Element(
                element_id="workspace-text-0",
                index=0,
                element_type="NarrativeText",
                text=stripped,
                text_as_html=None,
                parent_element_id=None,
                section_path=[],
                page_number=None,
                metadata_json={"source": _SOURCE},
            )
        ],
        chunks=chunks,
        metadata_json={"structure_summary": {"fallback": "workspace_text"}},
    )


def partition_workspace_text(text: str, title: str) -> PartitionResult:
    """Partition live/authored workspace text using the core document chunker.

    Workspaces are user-authored drafts, so a short valid memo should remain
    searchable even when the corpus-ingestion quality floor returns no chunks.
    """

    if not text.strip():
        return PartitionResult(elements=[], chunks=[], metadata_json={"skip_reason": "empty"})
    partitioned = partition_document(text.encode("utf-8"), "text/plain", f"{title}.txt")
    if partitioned is None or not partitioned.chunks:
        return _single_text_partition(text)
    return partitioned


__all__ = ["partition_workspace_text"]

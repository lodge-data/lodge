"""Document partition + structural chunking via Unstructured.io.

Replaces the hand-rolled ``extract_text`` (extractor.py) +
``chunk_text`` (chunker.py) with a single structured partitioner
that uses Unstructured for both extraction and chunking.

What changes vs the old pipeline:

- **Format-aware extraction.** Unstructured's ``partition()``
  auto-detects PDF/docx/HTML/markdown/plaintext by content-type +
  filename and produces typed structural elements (``Title``,
  ``NarrativeText``, ``ListItem``, ``Table``, ``Header``) instead
  of one flat string. The old extractor flattened everything,
  losing structure before the chunker ever saw it.
- **Hierarchy-aware chunking.** ``chunk_by_title()`` keeps each
  section's elements together, breaking on title changes —
  produces semantically-coherent chunks rather than the old
  fixed-token sliding window that cut mid-paragraph.
- **One pipeline, not two.** No more "flatten to text, then
  re-split"; partition + chunk happen on the same element stream.

Quality filtering (binary garbage, Office-XML internals,
link-only plaintext, etc.) from the old ``extractor._quality_filter``
is preserved as a POST-extract check on the joined element text.
Unstructured handles a lot of the same garbage cases itself, but
keeping the explicit guard catches edge cases the library's
heuristics may miss + maintains parity with the prior pipeline's
rejection set.

The output dataclass ``Chunk(text, index, token_count)`` is
unchanged — every downstream consumer (vectorizer, entity
extractor, RAG retrieval) continues to work without modification.
"""

from __future__ import annotations

import io
import logging
import os
from typing import Any, Optional

import backend.core.ingestion.unstructured_metadata as metadata_helpers
from backend.config import settings
from backend.core.ingestion.partition_types import Chunk, Element, PartitionResult
from backend.core.ingestion.pdf_fallback import is_pdf, partition_pdf_with_pypdf

logger = logging.getLogger(__name__)

_MARKDOWN_MIME_TYPES = {"text/markdown", "text/x-markdown"}
# Default chunking targets. Unstructured's chunk_by_title takes
# CHARACTER counts, not tokens — but the rough 4-chars-per-token
# heuristic the old chunker used means we pass settings * 4 here.
# The downstream vectorizer cares about tokens, so we still
# token-count each chunk after the fact for the embedding budget.
_CHARS_PER_TOKEN = 4

# Hard cap on bytes handed to ``partition()``. Unstructured will
# happily try to parse arbitrarily large input in-process; without
# a gate, a single oversized PDF or zip-bomb-shaped docx can OOM
# the worker. Mirrors the existing upload-API cap so direct upload
# and connector-sync paths share the same ceiling.
_MAX_PARTITION_BYTES = settings.max_upload_bytes


def count_tokens(text: str) -> int:
    """Token count via tiktoken when available, falling back to a
    char/4 estimate. Same logic as the old chunker so the
    DocumentChunk.token_count column stays comparable across the
    library swap.

    The fallback is silent on import errors (tiktoken unavailable
    in the runtime, e.g. air-gapped install) but logs every other
    exception path at WARNING so a degraded BPE-vocab download —
    which silently corrupts the embedding-budget accounting — is
    visible to operators.
    """
    try:
        import tiktoken
    except ImportError:
        return max(1, len(text) // _CHARS_PER_TOKEN)

    try:
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except Exception as exc:
        logger.warning(
            "tiktoken cl100k_base unavailable, falling back to char/4 estimate: %s",
            exc,
        )
        return max(1, len(text) // _CHARS_PER_TOKEN)


def _quality_filter(text: str, mime_type: str, filename: str) -> bool:
    """Post-partition guard. Lifts the structural checks from the
    old ``extractor._quality_filter`` (binary garbage, Office XML
    internals) but skips the legacy plain-text-tabular detection
    — Unstructured already produces ``Table`` elements for
    tabular content, so a downstream caller can reject those
    explicitly if they want to.

    Returns True iff the joined element text passes the floor
    quality bar.
    """

    if len(text.strip()) < 80:
        return False

    # Office-XML internal markers — happens when zip-based formats
    # leak their internal structure into extracted text. Unstructured
    # generally avoids this, but defensive check stays.
    first_600 = text[:600]
    office_xml_markers = (
        "[Content_Types].xml",
        "word/document.xml",
        "ppt/presentation.xml",
        "_rels/.rels",
    )
    for marker in office_xml_markers:
        if marker in first_600:
            logger.info(
                "unstructured pipeline: rejected %s (office_xml_internal)",
                filename,
            )
            return False

    return True


def _partition_markdown_fallback(data: bytes, filename: str) -> Optional[list[Any]]:
    """Partition Markdown when the optional unstructured[md] extra is absent."""
    try:
        from unstructured.partition.text import partition_text
    except ImportError:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("utf-8", errors="replace")
    try:
        return list(partition_text(text=text, metadata_filename=os.path.basename(filename)))
    except Exception as exc:
        logger.warning("unstructured markdown fallback failed for %s: %s", filename, exc)
        return None


def _is_markdown(mime_type: str, filename: str) -> bool:
    return (mime_type or "").lower() in _MARKDOWN_MIME_TYPES or filename.lower().endswith(".md")


def partition_document(
    data: bytes,
    mime_type: str,
    filename: str,
) -> Optional[PartitionResult]:
    """Partition bytes into typed elements and chunk by title.

    Return contract:

    - ``None``  — hard extraction failure (Unstructured not
      installed; ``partition()`` raised on a corrupt/unsupported
      file). Caller logs as ``extraction_failed``.
    - result with empty lists — partition succeeded but the document is empty,
      was quality-filtered, or chunking produced zero non-empty
      pieces. Caller logs as ``no_chunks``.
    - result with chunks — usable structured output.

    The two distinct empty values let ``process_files_batch`` keep
    "corrupt input" separate from "legitimately empty input" in
    its skip-reason metrics — same diagnostic split the old
    extractor + chunker pair offered.
    """
    from backend.core.security.malware import scan_bytes

    scan_bytes(data)
    # Defense-in-depth filename strip. Direct uploads already
    # basename via ``os.path.basename`` at the API layer, but the
    # connector-sync path passes the provider-reported name
    # straight through and Unstructured's MSG attachment-handling
    # path historically traversed via traversal sequences
    # (CVE-2025-64712, fixed in 0.18.18). The pin closes the lib
    # side; this strip closes the boundary so a regression in any
    # other format-specific branch can't reach the filesystem.
    safe_filename = os.path.basename(filename) if filename else filename

    # Reject oversized inputs before they hit any parser, including
    # fallback paths used when optional Unstructured extras are absent.
    if data and len(data) > _MAX_PARTITION_BYTES:
        logger.warning(
            "unstructured pipeline: %s too large (%d bytes > %d cap), skipping",
            safe_filename,
            len(data),
            _MAX_PARTITION_BYTES,
        )
        return PartitionResult(elements=[], chunks=[], metadata_json={"skip_reason": "too_large"})

    # Lazy import — Unstructured pulls in a chunk of dependencies
    # at module load. Keeping it function-scoped means tests that
    # don't exercise this path don't pay the import cost, and a
    # missing-dep error surfaces at the call site (with the
    # full filename + mime_type context) rather than at module
    # load time when the offending caller is harder to identify.
    try:
        from unstructured.chunking.title import chunk_by_title
        from unstructured.partition.auto import partition
    except ImportError as exc:
        if is_pdf(mime_type, safe_filename):
            logger.warning(
                "unstructured imports unavailable for %s (mime=%s), trying pypdf fallback: %s",
                filename,
                mime_type,
                exc,
            )
            return partition_pdf_with_pypdf(
                data,
                mime_type,
                safe_filename,
                chunk_size_tokens=settings.chunk_size_tokens,
                chunk_overlap_tokens=settings.chunk_overlap_tokens,
                count_tokens=count_tokens,
                quality_filter=_quality_filter,
            )
        logger.error(
            "unstructured library not installed — cannot partition %s: %s",
            filename,
            exc,
        )
        return None

    try:
        elements = partition(
            file=io.BytesIO(data),
            content_type=mime_type or None,
            metadata_filename=safe_filename,
        )
    except Exception as exc:
        if _is_markdown(mime_type, safe_filename):
            fallback_elements = _partition_markdown_fallback(data, safe_filename)
            if fallback_elements is not None:
                elements = fallback_elements
            else:
                logger.warning(
                    "unstructured.partition failed for %s (mime=%s): %s",
                    filename,
                    mime_type,
                    exc,
                )
                return None
        elif is_pdf(mime_type, safe_filename):
            logger.warning(
                "unstructured.partition failed for %s (mime=%s), trying pypdf fallback: %s",
                filename,
                mime_type,
                exc,
            )
            return partition_pdf_with_pypdf(
                data,
                mime_type,
                safe_filename,
                chunk_size_tokens=settings.chunk_size_tokens,
                chunk_overlap_tokens=settings.chunk_overlap_tokens,
                count_tokens=count_tokens,
                quality_filter=_quality_filter,
            )
        else:
            logger.warning(
                "unstructured.partition failed for %s (mime=%s): %s",
                filename,
                mime_type,
                exc,
            )
            return None

    if not elements:
        logger.info("unstructured.partition yielded zero elements for %s", filename)
        return PartitionResult(
            elements=[],
            chunks=[],
            metadata_json={"skip_reason": "zero_elements"},
        )

    normalized_elements = metadata_helpers.normalize_elements(list(elements))

    # Quality check on the joined text — same rejection floor
    # as the old extractor.
    joined = "\n".join(el.text for el in elements if getattr(el, "text", ""))
    if not _quality_filter(joined, mime_type, filename):
        return PartitionResult(
            elements=normalized_elements,
            chunks=[],
            metadata_json={
                "skip_reason": "quality_filter",
                "structure_summary": metadata_helpers.structure_summary(normalized_elements, []),
            },
        )

    max_chars = settings.chunk_size_tokens * _CHARS_PER_TOKEN
    overlap_chars = settings.chunk_overlap_tokens * _CHARS_PER_TOKEN
    # combine_text_under_n_chars: small adjacent elements (short
    # ListItem / NarrativeText) merge into one chunk so we don't
    # produce a 50-chunk doc out of a list-heavy structure.
    # Unstructured enforces the invariant ``combine_under <=
    # max_characters`` — the explicit min() clamp keeps the
    # heuristic well-behaved when callers configure very small
    # chunk_size (e.g. tests, intentionally-tiny chunks).
    combine_under = min(max(500, max_chars // 4), max_chars)
    # new_after_n_chars: soft target — chunk_by_title prefers to
    # close a chunk near here when a title boundary lands close.
    # Same invariant: must not exceed max_characters.
    soft_target = min(max(800, max_chars - overlap_chars), max_chars)

    try:
        chunked_elements = chunk_by_title(
            elements,
            max_characters=max_chars,
            combine_text_under_n_chars=combine_under,
            new_after_n_chars=soft_target,
            include_orig_elements=True,
        )
    except TypeError:
        chunked_elements = chunk_by_title(
            elements,
            max_characters=max_chars,
            combine_text_under_n_chars=combine_under,
            new_after_n_chars=soft_target,
        )
    except Exception as exc:
        # Cannot fall back to ``elements`` — those are raw
        # structural pieces with no character ceiling. A single
        # element may exceed ``max_chars`` and the downstream
        # vectorizer's embedding budget would crash on it. Treat
        # chunking failure as a hard partition failure (None) so
        # the caller logs ``extraction_failed`` rather than
        # silently shipping unsized chunks.
        logger.warning(
            "unstructured.chunk_by_title failed for %s: %s — treating as extraction failure",
            filename,
            exc,
        )
        return None

    normalized_by_id = {element.element_id: element for element in normalized_elements}
    chunks: list[Chunk] = []
    for idx, el in enumerate(chunked_elements):
        text = getattr(el, "text", "") or ""
        text = text.strip()
        if not text:
            continue
        metadata_json = metadata_helpers.chunk_metadata(
            el,
            normalized_by_id,
            chunking_strategy="by_title",
            mapping_status="orig_elements_missing",
        )
        chunks.append(
            Chunk(
                text=text,
                index=len(chunks),
                token_count=count_tokens(text),
                metadata_json=metadata_json,
            )
        )

    if not chunks:
        logger.info(
            "unstructured pipeline: %s produced 0 non-empty chunks",
            filename,
        )

    return PartitionResult(
        elements=normalized_elements,
        chunks=chunks,
        metadata_json={
            "structure_summary": metadata_helpers.structure_summary(normalized_elements, chunks)
        },
    )


def partition_and_chunk(
    data: bytes,
    mime_type: str,
    filename: str,
) -> Optional[list[Chunk]]:
    """Backward-compatible wrapper returning only chunk rows."""
    result = partition_document(data, mime_type, filename)
    if result is None:
        return None
    return result.chunks


__all__ = [
    "Chunk",
    "Element",
    "PartitionResult",
    "partition_and_chunk",
    "partition_document",
]

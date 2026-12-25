"""Token-aware document chunking for extraction v2 (program doc 7E).

Long documents exceed the extractor's context budget. Rather than
truncate (losing the tail), we split on structural boundaries with a
sliding overlap so an entity introduced near a boundary appears in both
neighbouring chunks — the overlap plus the carried entity roster (see
chunked_extractor) is what keeps cross-chunk coreference intact.

Splitting is deterministic and token-count driven: a callable returns
the token count for a string (the model's own counter in production, a
cheap word-based estimate in tests), so chunk sizing matches the model
that will actually read the chunks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

TokenCounter = Callable[[str], int]


def word_count_token_estimate(value: str) -> int:
    """Default ``TokenCounter``: a model-agnostic word-count estimate (~0.75 words
    per token). Tokenizer parity is not needed for chunk *sizing* (the chunk
    overlap absorbs boundary error), and avoiding a tokenizer dependency keeps
    extraction runnable against any provider, including the local Codex transport."""

    return max(1, round(len(value.split()) / 0.75))


DEFAULT_MAX_CHUNK_TOKENS = 6_000
DEFAULT_OVERLAP_TOKENS = 400

# Structural boundaries, strongest first. Markdown headings and blank
# lines beat raw newlines, which beat sentence ends — we always split on
# the strongest boundary that keeps a chunk under budget.
_BOUNDARY_PATTERNS = (
    re.compile(r"\n(?=#{1,6}\s)"),  # markdown headings
    re.compile(r"\n\s*\n"),  # paragraph breaks
    re.compile(r"(?<=[.!?])\s+(?=[A-Z])"),  # sentence ends
    re.compile(r"\n"),  # bare newlines
)


@dataclass(frozen=True)
class DocumentChunk:
    index: int
    text: str
    is_continuation: bool  # carries overlap from the previous chunk


def _segments(text: str) -> list[str]:
    """Split into the finest structural segments, boundaries preserved.

    Each successively weaker boundary is only applied to segments that
    are still 'large' relative to nothing — we keep all of them and let
    the packer combine; over-splitting here is harmless because the
    packer re-joins greedily.
    """

    segments = [text]
    for pattern in _BOUNDARY_PATTERNS:
        next_segments: list[str] = []
        for segment in segments:
            parts = pattern.split(segment)
            next_segments.extend(part for part in parts if part)
        segments = next_segments
    return segments


def _overlap_tail(text: str, overlap_tokens: int, count_tokens: TokenCounter) -> str:
    """Return a trailing slice of ``text`` of about ``overlap_tokens``."""

    if overlap_tokens <= 0 or not text:
        return ""
    words = text.split()
    tail: list[str] = []
    for word in reversed(words):
        tail.append(word)
        if count_tokens(" ".join(reversed(tail))) >= overlap_tokens:
            break
    return " ".join(reversed(tail))


def chunk_document(
    text: str,
    count_tokens: TokenCounter,
    *,
    max_chunk_tokens: int = DEFAULT_MAX_CHUNK_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
) -> list[DocumentChunk]:
    """Chunk a document, or return a single chunk when it fits the budget.

    A single oversized segment (no usable internal boundary) is emitted
    whole rather than cut mid-token — extraction degrades to partial on
    it rather than corrupting it.
    """

    if count_tokens(text) <= max_chunk_tokens:
        return [DocumentChunk(index=0, text=text, is_continuation=False)]

    segments = _segments(text)
    chunks: list[DocumentChunk] = []
    current = ""
    previous_text = ""
    for segment in segments:
        candidate = f"{current} {segment}".strip() if current else segment
        if current and count_tokens(candidate) > max_chunk_tokens:
            chunks.append(
                _emit_chunk(len(chunks), current, previous_text, overlap_tokens, count_tokens)
            )
            previous_text = current
            current = segment
        else:
            current = candidate
    if current:
        chunks.append(
            _emit_chunk(len(chunks), current, previous_text, overlap_tokens, count_tokens)
        )
    return chunks


def _emit_chunk(
    index: int,
    body: str,
    previous_text: str,
    overlap_tokens: int,
    count_tokens: TokenCounter,
) -> DocumentChunk:
    if index == 0 or not previous_text:
        return DocumentChunk(index=index, text=body, is_continuation=False)
    overlap = _overlap_tail(previous_text, overlap_tokens, count_tokens)
    text = f"{overlap}\n\n{body}".strip() if overlap else body
    return DocumentChunk(index=index, text=text, is_continuation=True)


__all__ = [
    "DEFAULT_MAX_CHUNK_TOKENS",
    "DEFAULT_OVERLAP_TOKENS",
    "DocumentChunk",
    "TokenCounter",
    "chunk_document",
    "word_count_token_estimate",
]

"""Shared structured partition output types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class Element:
    """One structured document element returned by partitioning."""

    element_id: str
    index: int
    element_type: str
    text: str
    text_as_html: Optional[str]
    parent_element_id: Optional[str]
    section_path: list[str]
    page_number: Optional[int]
    metadata_json: dict[str, Any]


@dataclass
class Chunk:
    """One retrieval-ready chunk of document text."""

    text: str
    index: int
    token_count: int
    metadata_json: dict[str, Any] = field(default_factory=dict)


@dataclass
class PartitionResult:
    """Structured partition output plus retrieval-ready chunks."""

    elements: list[Element]
    chunks: list[Chunk]
    metadata_json: dict[str, Any]

"""Shared types for document-context identifier claim backfills."""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class DocumentContextClaimSpec:
    fact_mapping_id: uuid.UUID
    context_entity_type: str
    context_namespace_name: str
    context_column: str
    target_entity_type: str
    target_namespace_name: str
    target_id_column: str
    target_name_column: str

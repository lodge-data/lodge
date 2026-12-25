"""Shared constants, dataclass, and small helpers for source entity
contribution projection."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any, Mapping

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.modules.ontology.projection.contract import ProjectionContractError

CONTRIBUTION_STATUS_EXTRACTED = "extracted"
CONTRIBUTION_STATUS_PROJECTED = "projected"

MAX_ENTITY_TYPE_LENGTH = 64
MAX_ENTITY_NAME_LENGTH = 512


@dataclass(frozen=True)
class ProjectedEntityContribution:
    """Projection outcome for one source contribution."""

    contribution: OntologyEntityContribution
    entity: Entity
    created: bool = False
    merged: bool = False
    reused: bool = False


def document_entity_contribution_key(
    *,
    document_id: uuid.UUID,
    chunk_id: uuid.UUID | None,
    entity_type: str,
    name: str,
    context: str,
) -> str:
    """Stable key for a document entity mention extracted from a chunk."""

    return _fingerprint_key(
        "document",
        str(document_id),
        str(chunk_id or "asset"),
        entity_type,
        name,
        context,
    )


def _fingerprint_key(*parts: str) -> str:
    payload = "\x1f".join(str(part).strip().lower() for part in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def entity_record_within_contract_limits(entity_name: str, entity_type: str) -> bool:
    """Whether a record's name/type fit the contribution length contract.

    Callers ingesting machine-extracted records (which can emit noise like a
    whole table captured as one "name") check this to skip or route a record
    instead of letting ``_nonempty`` raise and fail the whole batch.
    """

    return (
        len(entity_name.strip()) <= MAX_ENTITY_NAME_LENGTH
        and len(entity_type.strip()) <= MAX_ENTITY_TYPE_LENGTH
    )


def _entity_output_properties(properties: Mapping[str, Any] | None) -> list[str]:
    names = {"canonical_name"}
    for key in (properties or {}).keys():
        text = str(key).strip()
        if text:
            names.add(text)
    return sorted(names)


def _nonempty(value: str, field_name: str, *, max_length: int) -> str:
    text = str(value or "").strip()
    if not text:
        raise ProjectionContractError(f"{field_name} must be nonempty")
    if len(text) > max_length:
        raise ProjectionContractError(f"{field_name} must be at most {max_length} characters")
    return text


def _trim(value: str | None, *, max_length: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:max_length]

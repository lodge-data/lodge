"""Response schemas for what an entity write stored where, and its advisory hints.

Built by ``backend/modules/ontology/property_writes``. Documented, not enforced:
see ``backend/api/response_docs.py``.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import Field

from backend.api.response_docs import OpenResponse


class StoredObservation(OpenResponse):
    """One dated value written as an entity time-series observation."""

    property_name: str
    observation_id: uuid.UUID
    value: Any
    valid_from: str | None
    valid_to: str | None
    observed_at: str
    created: bool = Field(
        description="false when the same dated value was already recorded and was not duplicated."
    )


class EntityWriteStorage(OpenResponse):
    """Where each property in the request was stored."""

    properties: list[str] = Field(description="Property names written as flat values.")
    timeseries_observations: list[StoredObservation] = Field(
        description="Dated values of temporal properties, written as time-series observations."
    )


class EntityWriteHintMatch(OpenResponse):
    entity_id: uuid.UUID
    entity_type: str
    canonical_name: str


class EntityWriteHint(OpenResponse):
    """Advisory. The write was applied as sent, except where a hint says otherwise."""

    kind: str = Field(
        description=(
            '"relationship_suggestion": a text property value names another record, so a '
            "dated relationship is probably meant."
        )
    )
    entity_id: uuid.UUID | None = None
    property_name: str | None = None
    value: str | None = None
    matches: list[EntityWriteHintMatch] | None = Field(
        default=None,
        description="Bounded preview; use query_entities to inspect all matching visible records.",
    )
    message: str


__all__ = [
    "EntityWriteHint",
    "EntityWriteHintMatch",
    "EntityWriteStorage",
    "StoredObservation",
]

"""Validated wire models for project-scoped entity types."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from backend.api.admin_entity.type_field_docs import (
    DEFER_GEO_PLACEMENT_DESCRIPTION,
    GEO_BINDING_DESCRIPTION,
    GEO_TRACK_BINDING_DESCRIPTION,
    PROPERTIES_DESCRIPTION,
    TIME_BINDING_DESCRIPTION,
)
from backend.models.knowledge.entity_type_definitions import (
    STRATA,
    STRATUM_WORLD,
    SUMMARY_CARD_MAX_CHARS,
)

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _validate_color(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if not _HEX_COLOR_RE.match(value):
        raise ValueError(f"color {value!r} must match {_HEX_COLOR_RE.pattern}")
    return value


class EntityTypeCreate(BaseModel):
    project_id: uuid.UUID = Field(
        description="Project that owns this ontology type.",
    )
    name: str = Field(
        max_length=64,
        description=(
            "Stable identifier — lowercase letters, digits, "
            "underscores; first char a letter (e.g. 'person', "
            "'research_grant')."
        ),
    )
    display_name: str = Field(max_length=128)
    description: Optional[str] = Field(default=None, max_length=2048)
    properties: list[dict[str, Any]] = Field(
        default_factory=list,
        description=PROPERTIES_DESCRIPTION,
    )
    operational_config: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Operational state model for this ontology type. Expected shape: "
            "{enabled: bool, states: [{name, display_name?, description?, "
            "color?, icon?, terminal?}], initial_state?: string}."
        ),
    )
    geo_binding: dict[str, Any] = Field(
        default_factory=dict,
        description=GEO_BINDING_DESCRIPTION,
    )
    geo_track_binding: dict[str, Any] = Field(
        default_factory=dict,
        description=GEO_TRACK_BINDING_DESCRIPTION,
    )
    time_binding: dict[str, Any] = Field(
        default_factory=dict,
        description=TIME_BINDING_DESCRIPTION,
    )
    defer_geo_placement: bool = Field(
        default=False,
        description=DEFER_GEO_PLACEMENT_DESCRIPTION,
    )
    type_aliases: list[str] = Field(
        default_factory=list,
        description=(
            "Raw extracted types that canonicalize to this definition's "
            "name at ingest, e.g. ['team', 'football_team'] on "
            "'sports_team'. Mirrors predicate aliases."
        ),
    )
    stratum: str = Field(
        default=STRATUM_WORLD,
        description=(
            f"Schema layer for this type, one of {sorted(STRATA)!r}: "
            "'world' for resolved real-world entities, or 'operational' for "
            "process objects that are never resolved."
        ),
    )
    parent_type: Optional[str] = Field(
        default=None,
        max_length=64,
        description=(
            "Name of another entity type in the same project that is this "
            "type's DAG parent (subtype_of). Must share this type's stratum "
            "and not create a cycle."
        ),
    )
    icon: Optional[str] = Field(default=None, max_length=64)
    color: Optional[str] = Field(
        default=None,
        max_length=7,
        description="Hex color including the leading '#' (e.g. '#3b82f6').",
    )

    @field_validator("color")
    @classmethod
    def _check_color(cls, v: Optional[str]) -> Optional[str]:
        return _validate_color(v)


class EntityTypeUpdate(BaseModel):
    """Partial update — ``None`` means "don't touch". Cannot
    rotate ``name`` or ``tenant_id`` (scope-immutable; rotation
    requires DELETE + create)."""

    display_name: Optional[str] = Field(default=None, max_length=128)
    description: Optional[str] = Field(default=None, max_length=2048)
    properties: Optional[list[dict[str, Any]]] = Field(
        default=None, description=PROPERTIES_DESCRIPTION
    )
    operational_config: Optional[dict[str, Any]] = None
    geo_binding: Optional[dict[str, Any]] = Field(
        default=None,
        description=GEO_BINDING_DESCRIPTION,
    )
    geo_track_binding: Optional[dict[str, Any]] = Field(
        default=None,
        description=GEO_TRACK_BINDING_DESCRIPTION,
    )
    time_binding: Optional[dict[str, Any]] = Field(
        default=None,
        description=TIME_BINDING_DESCRIPTION,
    )
    defer_geo_placement: bool = Field(
        default=False,
        description=DEFER_GEO_PLACEMENT_DESCRIPTION,
    )
    type_aliases: Optional[list[str]] = None
    stratum: Optional[str] = Field(
        default=None,
        description=(
            f"Schema layer for this type, one of {sorted(STRATA)!r}. ``None`` leaves it unchanged."
        ),
    )
    parent_type: Optional[str] = Field(
        default=None,
        max_length=64,
        description=(
            "DAG parent (subtype_of) type name in the same project. ``None`` leaves it unchanged."
        ),
    )
    icon: Optional[str] = Field(default=None, max_length=64)
    color: Optional[str] = Field(default=None, max_length=7)
    summary_card: Optional[dict[str, Any]] = Field(
        default=None,
        description=(
            "What the node summary card shows for entities of this type: "
            "title_property, fields (ordered property names; omit for the "
            "curated facts, [] shows no properties), image (true for "
            "attached media or {'property': name}), stats, links "
            "([{label, href?, action?}]). ``{}`` and clearing both mean the "
            "built-in curated card."
        ),
    )
    avatar_property: Optional[str] = Field(
        default=None,
        max_length=128,
        description=(
            "A url or string property on this type holding an image URL. Each "
            "entity without an uploaded picture shows that image as its "
            "avatar: Lodge fetches it once through its egress guard and serves "
            "it from Lodge, so apps read it with getEntityAvatar(entityId) and "
            "map cards show it with image: true."
        ),
    )
    clear_fields: list[
        Literal[
            "parent_type",
            "icon",
            "color",
            "geo_binding",
            "geo_track_binding",
            "time_binding",
            "summary_card",
            "avatar_property",
        ]
    ] = Field(
        default_factory=list,
        description=(
            "Nullable metadata fields to explicitly clear; omitted nulls "
            "still leave values unchanged. Clearing ``geo_binding`` unbinds "
            "the type and removes its entities from the map in the same "
            "transaction. Clearing ``geo_track_binding`` makes the type "
            "static: its tracks stop being readable, and nothing is deleted, "
            "because the observations live in the source DataTable. Clearing "
            "``time_binding`` makes the type timeless again: every entity's "
            "valid window is cleared in the same transaction."
        ),
    )

    @field_validator("color")
    @classmethod
    def _check_color(cls, v: Optional[str]) -> Optional[str]:
        return _validate_color(v)

    @field_validator("summary_card")
    @classmethod
    def _check_summary_card(cls, v: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        # Display preference with a tolerant client parser; the only server
        # concern is that a runaway payload cannot bloat every ontology read.
        if v is not None and len(json.dumps(v)) > SUMMARY_CARD_MAX_CHARS:
            raise ValueError("summary_card exceeds the 16 KB limit")
        return v


class EntityTypeRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: Optional[uuid.UUID]
    name: str
    display_name: str
    description: Optional[str]
    properties: list[dict[str, Any]]
    operational_config: dict[str, Any]
    geo_binding: dict[str, Any]
    geo_track_binding: dict[str, Any]
    time_binding: dict[str, Any] = Field(default_factory=dict)
    operation_types: list[dict[str, Any]] = Field(default_factory=list)
    type_aliases: list[str]
    stratum: str
    parent_type: Optional[str]
    icon: Optional[str]
    color: Optional[str]
    summary_card: dict[str, Any]
    avatar_property: Optional[str] = None
    deprecated_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    created_by: Optional[uuid.UUID]


class GeoPlacementPageRead(BaseModel):
    """One slice of a resumable placement pass."""

    entity_type: str
    placed: int
    changed: int
    next_cursor: Optional[uuid.UUID]
    done: bool

"""Normalize raw extraction observations before canonical graph writes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.modules.assets import AssetKind
from backend.modules.ontology.vocabulary_resolution import (
    KIND_ENTITY_PROPERTY,
    KIND_ENTITY_TYPE,
    RawObservationInput,
    record_raw_observation,
    resolve_entity_type_surface,
    resolve_property_surface,
)
from backend.modules.ontology.vocabulary_resolution.type_embeddings import (
    TypeEmbeddingContext,
)


@dataclass(frozen=True)
class CanonicalExtractedEntity:
    """Extractor output that is safe for existing canonical writers."""

    name: str
    entity_type: str
    properties: dict[str, Any]
    context: str

    def as_raw_entity(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.entity_type,
            "properties": self.properties,
            "context": self.context,
        }


def resolve_extracted_entity_for_write(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    raw_entity: dict[str, Any],
    source_asset_kind: AssetKind | str,
    source_asset_id: uuid.UUID,
    source_locator: dict[str, Any] | None = None,
    source_materialization_id: uuid.UUID | None = None,
    materialization_run_id: uuid.UUID | None = None,
    projection_run_id: uuid.UUID | None = None,
    extractor: dict[str, Any] | None = None,
    embedding: TypeEmbeddingContext | None = None,
) -> CanonicalExtractedEntity | None:
    """Resolve a raw extracted entity to governed vocabulary before writes.

    Existing document projection paths write ``type`` and ``properties`` as
    canonical ontology data. The open-world extractor may emit natural labels,
    so every raw type/property is first stored as evidence and only
    high-confidence resolver matches are returned for canonical writes.

    ``embedding`` (built once per extraction pass via
    ``project_type_embedding_context``) adds a semantic fallback so a natural
    label the encoder recognizes ("firm" -> organization) resolves even when no
    name/alias/character-similarity surface clears the gate.
    """

    name = str(raw_entity.get("name") or "").strip()
    raw_type = str(raw_entity.get("type") or "").strip()
    context = str(raw_entity.get("context") or "")
    if not name or not raw_type:
        return None

    source_kind = (
        source_asset_kind.value if isinstance(source_asset_kind, AssetKind) else source_asset_kind
    )
    type_resolution = resolve_entity_type_surface(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        raw_type=raw_type,
        embedding=embedding,
    )
    type_observation = record_raw_observation(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        observation=RawObservationInput(
            observation_kind=KIND_ENTITY_TYPE,
            raw_name=raw_type,
            raw_value={"entity_name": name, "type": raw_type},
            context=context,
            source_asset_kind=source_kind,
            source_asset_id=source_asset_id,
            source_locator=source_locator,
            source_materialization_id=source_materialization_id,
            materialization_run_id=materialization_run_id,
            projection_run_id=projection_run_id,
            extractor=extractor or {},
        ),
        resolution=type_resolution,
    )
    canonical_type = type_resolution.canonical_entity_type
    if not type_resolution.resolved or canonical_type is None:
        return None

    canonical_properties: dict[str, Any] = {}
    raw_properties = raw_entity.get("properties") or {}
    if not isinstance(raw_properties, dict):
        raw_properties = {}
    for raw_field, raw_value in raw_properties.items():
        raw_field_name = str(raw_field).strip()
        if not raw_field_name:
            continue
        field_resolution = resolve_property_surface(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type=canonical_type,
            raw_field=raw_field_name,
            raw_value=raw_value,
        )
        record_raw_observation(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            observation=RawObservationInput(
                observation_kind=KIND_ENTITY_PROPERTY,
                # Bound: raw_name is VARCHAR(512) and keys are unbounded LLM
                # output; the full key survives in raw_value.
                raw_name=raw_field_name[:512],
                raw_value={"value": raw_value},
                context=context,
                entity_type_name=canonical_type,
                source_asset_kind=source_kind,
                source_asset_id=source_asset_id,
                source_locator=source_locator,
                source_materialization_id=source_materialization_id,
                materialization_run_id=materialization_run_id,
                projection_run_id=projection_run_id,
                extractor={
                    **(extractor or {}),
                    "type_observation_id": str(type_observation.id),
                },
            ),
            resolution=field_resolution,
        )
        canonical_field = field_resolution.canonical_property_name
        if field_resolution.resolved and canonical_field is not None:
            canonical_properties[canonical_field] = raw_value
        else:
            # Fields ALWAYS attach: an unresolved key lands verbatim in the
            # JSONB display model (open-world capture) while only canonical
            # keys get typed/filterable rows (curated surface). The raw
            # observation above is the triage queue entry that upgrades it.
            canonical_properties.setdefault(raw_field_name, raw_value)

    return CanonicalExtractedEntity(
        name=name,
        entity_type=canonical_type,
        properties=canonical_properties,
        context=context,
    )
